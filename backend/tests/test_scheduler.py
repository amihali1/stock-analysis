"""Regression tests for the APScheduler wiring.

These exist because on 2026-05-08 job_sentiment silently produced no entry
in last_job_runs — the only async-def job in the file was registered fine
but never executed. The failure mode was invisible from the health
endpoint. Tests here assert (a) every expected job id is registered and
(b) every job callable, when invoked, records something in last_job_runs.
"""

from __future__ import annotations

import os

import pytest

from src.api.routes import health as health_module
from src.pipeline import scheduler as scheduler_module


EXPECTED_JOB_IDS = {
    "fetch_prices",
    "compute_indicators",
    "fetch_options",
    "fetch_insider_transactions",
    "fetch_wikipedia_pageviews",
    "sentiment",
    "recommendations",
    "execute_recommendations",
    "portfolio_sync",
    "portfolio_sync_close",
    "monitor_exits",
    "paper_exits",
    "fetch_prices_close",
    "paper_exits_close",
    "paper_validation",
    "retrain_models",
    "fetch_earnings",
    "compute_ic",
}


@pytest.fixture
def clean_scheduler():
    """Reset the module-level scheduler + last_job_runs between tests."""
    scheduler_module.scheduler.remove_all_jobs()
    health_module.last_job_runs.clear()
    yield
    scheduler_module.scheduler.remove_all_jobs()
    health_module.last_job_runs.clear()


def test_init_scheduler_registers_all_expected_jobs(clean_scheduler, monkeypatch):
    monkeypatch.setattr(scheduler_module.scheduler, "start", lambda: None)
    scheduler_module.init_scheduler()
    registered = {job.id for job in scheduler_module.scheduler.get_jobs()}
    assert registered == EXPECTED_JOB_IDS


@pytest.mark.skipif(
    bool(os.getenv("CI")),
    reason=(
        "Invokes real production scheduler callables which fan out to yfinance, "
        "Wikipedia, SEC, and the homelab Ollama at 10.0.0.47. On GitHub-hosted "
        "runners Ollama is unroutable and per-ticker TCP timeouts across the "
        "158-ticker default watchlist push the job out past the 6h CI ceiling. "
        "Run locally (without CI=1) to exercise the real bodies."
    ),
)
@pytest.mark.parametrize(
    "job_callable, job_name",
    [
        (scheduler_module.job_fetch_prices, "fetch_prices"),
        (scheduler_module.job_compute_indicators, "compute_indicators"),
        (scheduler_module.job_fetch_options, "fetch_options"),
        (scheduler_module.job_fetch_insider_transactions, "fetch_insider_transactions"),
        (scheduler_module.job_fetch_wikipedia_pageviews, "fetch_wikipedia_pageviews"),
        (scheduler_module.job_sentiment, "sentiment"),
        (scheduler_module.job_fetch_earnings, "fetch_earnings"),
        (scheduler_module.job_generate_recommendations, "recommendations"),
        (scheduler_module.job_execute_recommendations, "execute_recommendations"),
        (scheduler_module.job_sync_portfolio, "portfolio_sync"),
        (scheduler_module.job_retrain_models, "retrain_models"),
    ],
)
def test_job_records_entry_in_last_job_runs(job_callable, job_name, clean_scheduler):
    """Every job must call _record_run on both success and failure paths.

    We don't care whether the job succeeds in the test environment — we care
    that *some* entry lands in last_job_runs. A missing entry means the
    callable bailed before its try/except (the silent-failure mode that hid
    sentiment breakage on 2026-05-08).
    """
    job_callable()
    assert job_name in health_module.last_job_runs


def test_job_sentiment_is_synchronous(clean_scheduler):
    """job_sentiment must be a sync callable, not a coroutine function.

    Async jobs in AsyncIOScheduler can silently no-op if the loop captured
    at startup isn't the loop running the tick. The sync wrapper around
    asyncio.run() is the contract that guards against that regression.
    """
    import inspect
    assert not inspect.iscoroutinefunction(scheduler_module.job_sentiment)


def test_record_run_increments_error_counter_only_on_error(clean_scheduler):
    """`_record_run` must bump pipeline_job_errors_total when status is error.

    This counter is the only Prometheus signal that survives the scheduler's
    handler-level try/except swallowing — without it, a hard job failure looks
    identical to a successful run in the metrics view. Regression case:
    2026-05-14 07:30 EDT scheduler run failed with a VARCHAR truncation,
    `_record_run("recommendations", "error")` fired, and zero alerts triggered
    because nothing was incrementing on the error path.
    """
    from src.metrics import pipeline_job_errors_total

    before = pipeline_job_errors_total.labels(job="recommendations")._value.get()
    scheduler_module._record_run("recommendations", "ok (10 recs)")
    assert pipeline_job_errors_total.labels(job="recommendations")._value.get() == before

    scheduler_module._record_run("recommendations", "skipped (no credentials)")
    assert pipeline_job_errors_total.labels(job="recommendations")._value.get() == before

    scheduler_module._record_run("recommendations", "error")
    assert pipeline_job_errors_total.labels(job="recommendations")._value.get() == before + 1


def test_recommendations_counter_emits_both_directions(clean_scheduler):
    """`pipeline_recommendations_generated_total` must expose a series for each
    direction so a regime shutout (e.g. 0 bear / 10 bull on 2026-05-14) is
    visible in Grafana — not indistinguishable from "metric missing".

    The scheduler bumps the counter unconditionally for both directions at the
    end of each `job_generate_recommendations` run, including `.inc(0)` for
    the shutout side. This test asserts the counter is labeled by direction
    and that incrementing one label leaves the other untouched.
    """
    from src.metrics import pipeline_recommendations_generated_total

    bear_before = pipeline_recommendations_generated_total.labels(direction="bear")._value.get()
    bull_before = pipeline_recommendations_generated_total.labels(direction="bull")._value.get()

    pipeline_recommendations_generated_total.labels(direction="bear").inc(0)
    pipeline_recommendations_generated_total.labels(direction="bull").inc(10)
    assert pipeline_recommendations_generated_total.labels(direction="bear")._value.get() == bear_before
    assert pipeline_recommendations_generated_total.labels(direction="bull")._value.get() == bull_before + 10

    pipeline_recommendations_generated_total.labels(direction="bear").inc(3)
    assert pipeline_recommendations_generated_total.labels(direction="bear")._value.get() == bear_before + 3
    assert pipeline_recommendations_generated_total.labels(direction="bull")._value.get() == bull_before + 10


class _RecLike:
    """Tiny stand-in for a Recommendation row — only the fields _rec_capital_cost reads."""
    def __init__(self, position_size, max_loss):
        self.position_size = position_size
        self.max_loss = max_loss


def test_rec_capital_cost_takes_max_of_position_and_loss():
    """Credit spreads write `position_size = credit received` (small) and
    `max_loss = collateral` (larger). The capital cost is the collateral.
    Long stock/options write `position_size = capital deployed` (larger) and
    `max_loss = stop-loss-bounded` (smaller). The capital cost is the deployed.
    `max()` handles both without a per-strategy lookup."""
    # Credit spread shape
    assert scheduler_module._rec_capital_cost(_RecLike(50.0, 450.0)) == 450.0
    # Long stock shape (capital deployed >> stop-loss max loss)
    assert scheduler_module._rec_capital_cost(_RecLike(1000.0, 50.0)) == 1000.0
    # Long call (both equal — premium = max loss = capital)
    assert scheduler_module._rec_capital_cost(_RecLike(300.0, 300.0)) == 300.0
    # Null safety
    assert scheduler_module._rec_capital_cost(_RecLike(None, 500.0)) == 500.0
    assert scheduler_module._rec_capital_cost(_RecLike(500.0, None)) == 500.0


def _cap_db(positions, owned_tickers=()):
    """In-memory session with AlpacaPositions + open PaperTrades owning the
    given tickers. _open_position_capital now excludes positions whose
    underlying no open trade owns (residue), so ownership must be modeled.
    positions: list of (ticker, market_value, side)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from src.db.models import Base, AlpacaPosition, PaperTrade, Stock

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for tk in set(owned_tickers):
        db.add(Stock(ticker=tk))
        db.add(PaperTrade(ticker=tk, direction="long", strategy="long",
                          status="open", entry_price=1.0))
    for tk, mv, side in positions:
        db.add(AlpacaPosition(ticker=tk, qty=1.0, side=side, market_value=mv))
    db.commit()
    return db


def test_open_position_capital_sums_longs_at_market_value():
    """A $400 long and a $250 long (both owned) contribute full market_value
    (no margin multiplier on longs)."""
    db = _cap_db([("AAPL", 400.0, "long"), ("MSFT", 250.0, "long")],
                 owned_tickers=["AAPL", "MSFT"])
    assert scheduler_module._open_position_capital(db) == 650.0


def test_open_position_capital_weights_shorts_by_margin():
    """A $200 short (owned) locks 1.5x margin = $300. Matches size_short which
    writes margin_required (not market_value) as position_size."""
    db = _cap_db([("AAPL", 200.0, "short")], owned_tickers=["AAPL"])
    assert scheduler_module._open_position_capital(db) == 300.0


def test_open_position_capital_handles_mixed_and_negative_market_value():
    """Alpaca returns negative market_value for shorts. abs() before scaling.
    Mixed owned account: $300 long + $100 short → 300 + 100 * 1.5 = 450."""
    db = _cap_db([("AAPL", 300.0, "long"), ("MSFT", -100.0, "short")],
                 owned_tickers=["AAPL", "MSFT"])
    assert scheduler_module._open_position_capital(db) == 450.0


def test_open_position_capital_empty_account_is_zero():
    """No positions → no deduction."""
    db = _cap_db([])
    assert scheduler_module._open_position_capital(db) == 0.0


def test_open_position_capital_handles_null_fields():
    """Safety: a row with null market_value or null side must not blow up."""
    db = _cap_db([("AAPL", None, "long"), ("MSFT", 100.0, None)],
                 owned_tickers=["AAPL", "MSFT"])
    assert scheduler_module._open_position_capital(db) == 100.0


def test_open_position_capital_excludes_residue():
    """Residue (a broker position no open trade owns) is excluded so orphaned
    legs can't push open capital over the cap and shut out recs (2026-07-30).
    AAPL owned -> counted; ZZZ unowned -> residue, excluded."""
    db = _cap_db([("AAPL", 400.0, "long"), ("ZZZ", 500.0, "short")],
                 owned_tickers=["AAPL"])
    assert scheduler_module._open_position_capital(db) == 400.0


def test_latest_close_helper_works_against_real_session():
    """Regression: _latest_close referenced PriceHistory without importing it
    (scheduler imports models inside job bodies) — NameError on first bear
    pair-routing call, caught only by a prod dry-run on 2026-07-07."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from datetime import date as _date
    from src.db.models import Base, PriceHistory, Stock

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Stock(ticker="SPY"))
    db.add(PriceHistory(ticker="SPY", date=_date(2026, 7, 6), close=500.0))
    db.add(PriceHistory(ticker="SPY", date=_date(2026, 7, 7), close=505.0))
    db.commit()

    assert scheduler_module._latest_close(db, "SPY") == 505.0
    assert scheduler_module._latest_close(db, "MISSING") is None
    db.close()


def test_spy_regime_up_down_unknown():
    """_spy_regime returns 'up'/'down' by SPY vs its latest 50d SMA, 'unknown'
    when data is missing. Drives the regime funding tilt (2026-07-27 sweep)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from datetime import date as _date
    from src.db.models import Base, PriceHistory, TechnicalIndicator, Stock

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()

    # No data -> unknown
    assert scheduler_module._spy_regime(db) == "unknown"

    db.add(Stock(ticker="SPY"))
    db.add(PriceHistory(ticker="SPY", date=_date(2026, 7, 7), close=505.0))
    db.add(TechnicalIndicator(ticker="SPY", date=_date(2026, 7, 7), sma_50=500.0))
    db.commit()
    assert scheduler_module._spy_regime(db) == "up"  # 505 > 500

    db.add(PriceHistory(ticker="SPY", date=_date(2026, 7, 8), close=495.0))
    db.add(TechnicalIndicator(ticker="SPY", date=_date(2026, 7, 8), sma_50=500.0))
    db.commit()
    assert scheduler_module._spy_regime(db) == "down"  # latest 495 < 500
    db.close()


def test_regime_tilt_default_off():
    """The regime funding tilt ships default-off so it is paper-measurable
    before it changes live allocation. Flip only as a conscious decision."""
    from src.config import Settings
    assert Settings.model_fields["enable_regime_tilt"].default is False


def test_per_direction_capital_reserve_default_off():
    """Per-direction capital reservation ships at 0.0 (pure score-order, current
    behavior). Raising it guarantees each direction a floor of the daily cap so
    the bear arm is not starved by higher-scoring bulls — a conscious sizing
    decision, measurable in paper first."""
    from src.config import Settings
    assert Settings.model_fields["per_direction_capital_reserve"].default == 0.0


def test_regime_selection_defaults():
    """Regime-aware selection ships off (even top_k both sides); the 7/3 mix
    activates only when enabled. Flip is a conscious trading decision."""
    from src.config import Settings
    assert Settings.model_fields["enable_regime_selection"].default is False
    assert Settings.model_fields["regime_top_k_favored"].default == 7
    assert Settings.model_fields["regime_top_k_disfavored"].default == 3


def test_auto_liquidate_residue_default_off():
    """Residue auto-liquidation is an outward broker action — ships off.
    Detection stays always-on; only submission is gated."""
    from src.config import Settings
    assert Settings.model_fields["auto_liquidate_residue"].default is False


def test_daily_capital_cap_default_locked():
    """Lock the default so config drift is a deliberate, test-visible act.
    History: $5k direction-blind pool (bullish_side_build memo, 2026-05-12),
    raised to $25k for paper mode in 9b1a39f (2026-05-27), raised to $50k on
    2026-07-14 — the open-position deduction pinned the book at $25k
    (~0-2 new trades/day) and stretched the D014 bull-arm evidence gate into
    September; the paper cap models pipeline capacity, not live risk. If this
    fails, someone changed the cap — update this test only alongside a
    conscious sizing decision. Revisit before live trading.

    Asserts the field DEFAULT, not get_settings() — the resolved value picks up
    .env / environment overrides, which made this test fail on any machine with
    a local override (and would let a prod override mask a default drift)."""
    from src.config import Settings
    assert Settings.model_fields["daily_capital_cap"].default == 50000.0


def test_max_ticker_price_default_off():
    """Default disables the watchlist price filter — paper mode at $5k/$1k
    per-trade can afford most names, and the filter sacrifices spread setups
    on expensive tickers. Live $1k mode opts in by setting it explicitly.

    Field default, not get_settings() — see test_daily_capital_cap_default_is_5000."""
    from src.config import Settings
    assert Settings.model_fields["max_ticker_price"].default == 0.0


def test_job_sentiment_skips_when_disabled(clean_scheduler, monkeypatch):
    """With enable_sentiment_job off, the job must not touch Ollama and must
    still record a skip so the health endpoint shows it ran."""
    from src.config import get_settings

    monkeypatch.setattr(get_settings(), "enable_sentiment_job", False)

    def _boom():
        raise AssertionError("sentiment body must not run when disabled")

    monkeypatch.setattr(scheduler_module, "_job_sentiment_async", _boom)
    scheduler_module.job_sentiment()
    assert health_module.last_job_runs["sentiment"].startswith("skipped (disabled)")


def test_sentiment_upsert_failure_does_not_drop_batch(clean_scheduler, monkeypatch):
    """A single ticker's sentiment upsert blowing up must not silently drop the
    remaining tickers in the batch. Regression target: prior to this fix the
    `for ticker in results.items()` loop in `_job_sentiment_async` had no
    per-iteration try/except, so a constraint violation or transient DB error
    on one ticker would bubble up to the outer except and skip every ticker
    after it. The fix isolates each upsert and rolls back the session so
    subsequent iterations start clean.
    """
    import asyncio

    from src.metrics import pipeline_job_errors_total

    fake_results = {
        "AAPL": {"ticker": "AAPL", "scores_computed": 3, "composite_sentiment": 0.2},
        "BAD":  {"ticker": "BAD",  "scores_computed": 5, "composite_sentiment": -0.1},
        "NVDA": {"ticker": "NVDA", "scores_computed": 2, "composite_sentiment": 0.5},
    }

    class _FakeAnalyzer:
        def __init__(self, *a, **kw): pass
        async def analyze_all(self, *a, **kw): return fake_results
        def close(self): pass

    upserted: list[str] = []

    def _fake_upsert(db, ticker, on_date, **kwargs):
        if ticker == "BAD":
            raise RuntimeError("simulated DB failure for BAD")
        upserted.append(ticker)

    monkeypatch.setattr(scheduler_module, "_record_run", lambda *a, **kw: None)
    monkeypatch.setattr("src.pipeline.sentiment.SentimentAnalyzer", _FakeAnalyzer)
    monkeypatch.setattr("src.features.sentiment.upsert_daily_sentiment", _fake_upsert)

    err_before = pipeline_job_errors_total.labels(job="sentiment_upsert")._value.get()

    asyncio.run(scheduler_module._job_sentiment_async())

    assert "AAPL" in upserted, "tickers before the failure must persist"
    assert "NVDA" in upserted, "tickers after the failure must NOT be dropped"
    assert "BAD" not in upserted

    err_after = pipeline_job_errors_total.labels(job="sentiment_upsert")._value.get()
    assert err_after == err_before + 1, "per-ticker failure must bump pipeline_job_errors_total"
