from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    database_url: str = "sqlite:///./stock_analysis.db"

    # Ollama
    ollama_base_url: str = "http://10.0.0.47:11434"
    ollama_model: str = "mistral"
    ollama_timeout: int = 30

    # API Keys (optional, loaded from .env)
    fred_api_key: str = ""

    # Sentiment pipeline
    # Skip headlines older than this many days before sending to Ollama.
    # Stale news has no bearing on a 5-day directional prediction and just
    # burns LLM time. Default 7d (~one news cycle); empirically about 60% of
    # Finviz headlines fall within this window.
    sentiment_max_headline_age_days: int = 7
    # Max concurrent Ollama calls *per ticker* inside analyze_ticker. Combined
    # with analyze_all's ticker-level concurrency (default 3), Ollama sees up
    # to ticker_concurrency * headline_concurrency in-flight requests. With
    # OLLAMA_NUM_PARALLEL=1 on the host, Ollama still serializes internally
    # but the asyncio overlap removes Python-side dead time between calls.
    # If OLLAMA_NUM_PARALLEL is bumped on the homelab, this is the dial that
    # actually exploits the extra slots.
    sentiment_headline_concurrency: int = 4

    # Trading constraints
    # Absolute per-trade cap. Used when `max_position_ratio` is 0 (legacy mode).
    # When ratio > 0, `effective_per_trade_cap` overrides this to keep per-trade
    # auto-scaled to the daily pool — important for live trading at smaller
    # capital ($1k pool ÷ 5 = $200/trade, not stuck at $1k from the default).
    max_position_size: float = 1000.0
    # Per-trade cap as a fraction of `daily_capital_cap`. 0 disables (use
    # max_position_size directly). 0.20 = up to 5 concurrent positions per day.
    # Live $1k starter config: cap=1000, ratio=0.25 → $250/trade. Paper $5k
    # current config: cap=5000, ratio=0.0 → $1000/trade (preserves today's
    # behavior — set ratio=0.2 to make it derived instead).
    max_position_ratio: float = 0.0
    # Total daily capital cap across ALL recommendations, direction-blind.
    # Bull and bear share one pool — the long-term aim is max profit-potential,
    # not balanced hedging (bullish_side_build memo, 2026-05-12). Capital
    # consumed per rec is `max(position_size, max_loss)` so credit spreads
    # count collateral (max_loss), not credit received.
    # Raised 25k -> 50k on 2026-07-14: with 10-session holds and ~$6-7k/day of
    # new positions, the open-position deduction pinned the book at the 25k
    # cap (~0-2 trades/day) and stretched the D014 bull-arm evidence gate into
    # September. The paper cap models pipeline capacity, not live risk — live
    # $1k mode overrides via env.
    daily_capital_cap: float = 50000.0
    # Drop watchlist tickers whose latest close > this threshold BEFORE running
    # ML. Default 0.0 = disabled. At $250/trade, a $500 stock can't fit a long
    # share or short (with 1.5x margin), so its ranked slot is wasted on a
    # no-sizer-match. Live $1k mode should set this near `effective_per_trade_cap`
    # (e.g. 250) — paper mode leaves it off. Caveat: blanket skip also drops
    # spread/option setups on expensive tickers, where the sizer might have
    # succeeded; acceptable trade-off when top-K slots are scarce.
    max_ticker_price: float = 0.0
    # Enable fractional-share orders for long stock when whole-share qty
    # rounds down to 0 (price > per-trade cap). Alpaca supports fractional
    # for long positions only, and ONLY as market orders without brackets —
    # so stop-loss/take-profit are dropped and execution becomes market-on-
    # submit. Default off. Turn on for $1k live so a $400 stock at $250/trade
    # can still be sized at ~0.6 shares. Min notional $1 (Alpaca constraint).
    enable_fractional_shares: bool = False
    # Daily Ollama sentiment job (04:00 ET). Off by default since 2026-12-07:
    # weight_sentiment=0 and sentiment features are excluded from directional
    # training, so the job fed nothing; measured rank IC was ~0 (5d +0.009,
    # 10d -0.024 over 58 days) for ~1.3h GPU/day. The job stays registered and
    # records "skipped (disabled)"; set ENABLE_SENTIMENT_JOB=true to resume.
    enable_sentiment_job: bool = False
    min_confidence: float = 0.75  # Deprecated — kept for back-compat; see min_directional_lift / min_sentiment_confidence below

    # ntfy.sh topic for pipeline push alerts (same topic Alertmanager and the
    # backup scripts use — unauthenticated public topic, obscure-suffix guard,
    # so never put secrets in alert bodies). Empty string disables push alerts.
    ntfy_topic: str = "https://ntfy.sh/andym-homelab-9a7b9dce"

    # Alpaca
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_base_url: str = "https://paper-api.alpaca.markets"  # Paper trading default
    alpaca_trading_enabled: bool = False

    # Trading safety rails
    trading_mode: str = "disabled"  # disabled, paper, live
    max_daily_loss: float = 200.0
    # Raised 5 → 20 on 2026-07-10, 20 → 30 on 2026-07-20: the book sat pinned
    # at 20/20 for days, blocking every new pair_short and starving the pair
    # arm (closest to gate eligibility) of entries — calendar would beat the
    # trade count. 17 open vs the $50k cap left headroom. DB system_settings
    # can still override.
    max_open_positions: int = 30
    max_daily_orders: int = 20
    # Concentration caps checked by safety_rails before any submit. Per
    # underlying: open PaperTrades on one ticker (2026-10-08 book had 4x LMT).
    # Per sector: fraction of max_open_positions in one yfinance sector — bull
    # put spreads in one sector all hit max loss together in a selloff. 0
    # disables either. Tickers without a sector (ETFs) are not sector-capped.
    max_open_per_ticker: int = 2
    max_sector_fraction: float = 0.20
    allowed_hours_only: bool = True
    blocked_tickers: list[str] = []
    auto_execute_enabled: bool = False
    min_score_threshold: float = 0.7
    # Bear-side exec floor (2026-07-10): drop composites are structurally lower
    # than rise composites (5% vs 17% label base rate), so a direction-blind
    # threshold silently excluded every pair_short rec (pairs score 0.31-0.35
    # vs the 0.45 bull floor). Same scale-mismatch class as the 5/18 ranker
    # fix, one layer down.
    min_score_threshold_bear: float = 0.30

    # Auth
    jwt_secret: str = "change-me-in-production"
    jwt_access_expire_minutes: int = 1440  # 24 hours
    jwt_refresh_expire_days: int = 30
    default_admin_username: str = "admin"
    default_admin_password: str = "admin"

    # Phase 9 — feature flags
    skip_near_earnings: bool = False  # If true, scheduler filters out earnings_within_3d=True

    # Recommendation gating (replaces hardcoded score < 0.5 gate that produced zero recs
    # on a calibrated rare-event classifier — composite score now ranks, dir_prob gates)
    directional_base_rate: float = 0.175  # P(label=1) on training set; "drop > 3% in 5d"
    # lift=1.3 → 0.2275 floor. Empirically (v3, May 2026) catches the watchlist's
    # top 2-4 most-bearish picks per day. Bump to 1.5 (0.2625) for stricter quality
    # at the cost of zero recs on flat markets; drop to 1.0 for any-above-baseline.
    min_dir_prob_lift: float = 1.3
    # Max recs emitted PER DIRECTION (drop/rise); 5 → up to 10 total.
    # Lowered 10 → 5 on 2026-07-07: money-layer sweep showed K=3-5 carries the
    # best per-trade expectancy (rise +1.59%/1.50% at K=3/5 vs +1.44% at K=10).
    recommendations_top_k: int = 5
    # Regime-aware selection mix. The fixed even top_k per direction selects the
    # same 5 bull + 5 bear regardless of the market. In a down-tape, absolute
    # P&L on longs/spreads suffers even when the (excess-label) model likes them
    # — 2026-07-29: bull_spreads on crashing semis lost -$3.4k. When on, scale
    # per-direction selection by SPY 50d-SMA regime: the with-tape (favored)
    # direction selects regime_top_k_favored, the counter-tape regime_top_k_
    # disfavored. down-tape → bear favored, up-tape → bull favored; unknown/base
    # falls back to recommendations_top_k both sides. Default off (even).
    enable_regime_selection: bool = False
    regime_top_k_favored: int = 7
    regime_top_k_disfavored: int = 3
    # Auto-liquidate residue: submit closing market orders for broker positions
    # no strategy owns (orphaned option/spread legs, exercise/assignment stock).
    # Detection is always on; liquidation is an outward broker action so it is
    # gated here and defaults off. Complements the on-close unwind (PR #54) by
    # clearing residue that predates the unwind or arrives via exercise.
    auto_liquidate_residue: bool = False

    # Bear-side pair trading (money_layer + bear_monetization sweeps, 2026-07-07):
    # bear picks carry relative alpha (-0.54%/10d vs universe) but naked shorts
    # and credit spreads lose absolutely in a rising tape. Short pick + equal-$
    # long hedge = +0.47%/10d market-neutral. When enabled, bear recs route to
    # strategy "pair_short" instead of the spread/options/short cascade.
    enable_pair_short: bool = True
    pair_hedge_symbol: str = "SPY"

    # Time-based exit for stock strategies (long/short/pair_short): close after
    # N trading sessions. An earlier sweep kept H=10 for per-trade edge
    # (rise +1.59% at H=10 vs +0.43% at H=5). The 2026-08-13 long/rise-book exit
    # sweep (48 configs, sweep_exits2.py) re-ran the tradeoff: H=10 and H=5 give
    # ~equal TOTAL P&L (~$10.4k vs ~$10.3k) because H=5 does ~2x the trades at
    # ~half the per-trade return, but H=5 has higher Sharpe (0.94 vs 0.83) and
    # ~2x turnover. With the hard 30-position cap saturating (bulls hold slots,
    # blocking new entries incl. all bears), turnover is the binding constraint,
    # so H=5 is chosen to free slots faster. 3% trailing stops tested WORSE
    # (whipsaw, Sharpe 0.32-0.58) — not adopted. Stop 5% / target 10% unchanged.
    time_exit_sessions: int = 5
    # Catastrophic early exit for option/spread positions (options, call_options,
    # spread, bull_spread). These otherwise ONLY exit at expiry — a large adverse
    # move rides to near-total loss unmanaged. Close early when the UNDERLYING
    # moves this fraction against the position from entry (direction-signed).
    # Triggered on underlying move, NOT option mark-to-market: the MTM helpers
    # use intrinsic value only, which shows an OTM long option at full loss from
    # day 1 and would fire spuriously. 0.15 = exit on a 15% adverse underlying
    # move; at that point a defined-risk spread is near max loss. 0.0 disables.
    catastrophic_underlying_move: float = 0.15
    # Catastrophic early exit for SPREADS (spread, bull_spread). Unlike single-
    # leg options, a defined-risk spread reaches max loss at a small underlying
    # move, so the underlying-move trigger only fired once the spread was already
    # at ~max loss (2026-07-29: 4 bull_spreads booked exactly -max_loss). Instead
    # close a spread when its mark-to-market loss reaches this fraction of
    # max_loss — cutting BEFORE max loss and freeing the capital. Spread MTM
    # nets across legs so it has no OTM full-loss artifact. 0.60 = exit at 60%
    # of max risk. 0.0 disables the spread catastrophic exit.
    catastrophic_spread_loss_fraction: float = 0.60
    # Take-profit for CREDIT spreads (bull_spread put credit): close once the
    # spread has captured this fraction of its entry credit, marked at live
    # option mids (Black-Scholes on 20d realized vol when unquoted — never
    # intrinsic, which reads an OTM credit spread as 100% profit on day 1).
    # 0.0 disables. sweep_bull_premium exit-management arm (2026-10-08, delta
    # 0.25, 30 DTE walked daily, K=10, vrp 1.0, with the 0.60 stop): hold-to-
    # expiry +0.109/trade over 19.7 sessions (0.0055/session) vs TP 0.50
    # +0.074 over 9.0 (0.0082/session, +48%), win 0.82 -> 0.87, p5 -0.75 ->
    # -0.69. TP 0.75 matched per-session (0.0081) but holds 3 sessions longer.
    spread_take_profit_fraction: float = 0.50
    # Regime funding tilt. The 2026-07-27 regime split found both monetized
    # strategies POSITIVE in both SPY-50dSMA regimes, but rise's per-$ edge
    # jumps in down-tape (~+3.3%/10d vs +1.0% up; bear pair +0.73% vs +0.41%).
    # When on AND SPY is below its 50d SMA, fund rise candidates first so the
    # binding daily cap captures more of that edge. NEVER gates a direction off
    # (both are positive everywhere) and never changes per-trade size (the
    # $1k/trade rule holds) — it only reorders funding priority. Default off so
    # it is measurable in paper first; the down-tape sample was thin (n~130) so
    # the magnitude is uncertain even though the direction is robust.
    enable_regime_tilt: bool = False
    # Per-direction capital reservation. Funding is score-ordered and bull
    # scores systematically exceed bear scores (different model scales —
    # 2026-07-27: bull avg 0.53 vs bear 0.33, non-overlapping), so a tight daily
    # cap funds all bulls first and starves the cheaper bears, blocking bear
    # gate evidence. When >0 AND both directions have candidates, cap each
    # direction at (1 - reserve) of available_cap so the other side keeps a
    # guaranteed floor. 0.30 = each side guaranteed 30%, 40% first-come. 0.0
    # disables (pure score-order, current behavior). Range 0.0-0.5.
    per_direction_capital_reserve: float = 0.0
    # Per-direction SLOT reservation on the max_open_positions count cap — the
    # count-cap twin of per_direction_capital_reserve. The count cap is a second,
    # independent saturation gate (2026-08-13/2026-09-17): even with the capital
    # reserve funding bears, execution runs score-desc and bulls fill all 30
    # slots first, so funded bears block at N/N. When >0 AND the peer direction
    # has pending demand this batch, hold a floor of slots for the peer so bears
    # can still enter. Reserves only the still-unfilled part of the peer floor,
    # and only when the peer actually has demand, so a one-sided day never idles
    # slots. 0.30 = each side guaranteed 30% of the cap. 0.0 disables (pure
    # count-cap, current behavior). Range 0.0-0.5.
    per_direction_position_reserve: float = 0.0
    # Spread-vs-options routing in SpreadBuilder. The legacy gates
    # (`directional_signal > 0.6` / `score >= 0.5`) were written when the
    # directional model emitted uncalibrated probs and dir_prob could swing
    # 0.0-0.9. Post sigmoid calibration drop_prob clusters at base rate 0.05
    # (range ~0.04-0.10) and rise_prob at base rate 0.175 (range ~0.18-0.27),
    # so the absolute gates were structurally unreachable — 0 bull_spreads
    # ever emitted, and bear spreads only emitted via the unrelated
    # `vol_signal > 0.6 + dir_signal < 0.4` iron-condor branch.
    # Replacement: per-direction *relative* lift thresholds + a calibrated
    # composite-score floor that matches the actual production score range.
    drop_base_rate: float = 0.05  # vol-normalized drop label (v7) pos_rate
    # rise_base_rate reuses `directional_base_rate` above (0.175).
    # Position sizing confidence scaling. Legacy sizers scaled position size by
    # min(score*2, 1.0) — calibrated for the composite scale (bear ~0.31-0.55).
    # Under dir-only scoring (weights 1/0/0, 2026-09-08) raw dir probs are
    # ~0.02-0.35, so score*2 collapses sizing to <1 share for most bears (every
    # bear rejected 2026-09-09). OFF = risk-governed full size; selection is
    # already gated upstream by top_k + score floors. 2026-09-09.
    enable_confidence_scaling: bool = False
    spread_directional_lift: float = 1.3  # multiplier on direction base-rate
    spread_min_score: float = 0.30  # composite-score fallback, calibrated to today's range
    # Marketable-limit pricing for multi-leg spread orders. MLEG DAY limits
    # priced at chain mid filled ~17% (1/6 over 2026-07-09/10) — mid has no
    # urgency premium, so debit spreads sat unfilled until DAY expiry and the
    # orphan sweep closed their PaperTrades with NULL pnl. Fix: price the
    # limit `fraction` of the way from the net mid toward the net natural
    # price (sum of buy-leg asks minus sell-leg bids; for credit spreads,
    # concede that fraction of the mid credit toward the natural credit).
    # 0.0 = mid (old behavior), 1.0 = full natural. Requires per-leg bid/ask
    # in legs_json; falls back to mid pricing when quotes are missing.
    spread_marketable_fraction: float = 0.35
    # Marketability buffer for equity (long/short) entry limit orders, as a
    # fraction of entry_price. The mapper only knows the reference price, not
    # live bid/ask, so a flat pad crosses the spread: buy limit = entry*(1+f),
    # short-sell limit = entry*(1-f). 0.0 = old mid-limit behavior that left
    # entries sitting `new` and expiring unfilled (observed 2026-07-24: equity
    # buys never hit their mid limit intraday, bracket sells stuck `held`).
    # 0.002 = 20 bps, covers typical liquid-name spreads while bounding worst-
    # case slippage vs a naked market order. Exit stop/target are NOT padded.
    equity_marketable_fraction: float = 0.002
    # Structure for bull options-spread recs: "put_credit" (default) or
    # "call_debit". P11-001 sweep (2026-07-14): with the documented ~15%
    # equity VRP priced in, put credit beats call debit (+0.144 vs +0.090
    # per dollar of collateral, 76% vs 36% win rate, regime-stable) — the
    # debit book pays the premium sellers harvest. Flag kept for rollback
    # and research comparisons.
    bull_spread_structure: str = "put_credit"
    # Put-credit sell-leg placement by absolute put delta. 0 = legacy fixed
    # 0.98×/0.93× spot targets snapped to the nearest chain strike. Audit
    # 2026-09-29: legacy legs sat ~1.9% OTM (~0.40-0.45 delta), credit ~33% of
    # width → ~67% breakeven win rate; live went 4W/12 with every loser at full
    # max loss, and nearest-strike snapping put some sell legs ABOVE spot on $5
    # grids. At 0.25 delta the leg sits ~4-8% OTM (credit ~17-24% of width).
    # The strike is chosen at-or-below the target, never rounded toward spot.
    bull_put_sell_delta: float = 0.25
    # Long-leg distance below the sell strike, as a fraction of spot (nearest
    # chain strike). 0.05 matches the legacy 0.98 → 0.93 width.
    bull_put_width_pct: float = 0.05
    # Reject put-credit spreads whose credit is below this fraction of width —
    # guards against stale/junk chain quotes, not an edge filter.
    bull_put_min_credit_ratio: float = 0.10
    # Minimum chain open interest on BOTH put-credit legs. Delta-0.25 strikes
    # sit 5-10% OTM; on thin names they had no live market at the 10:00 ET
    # submit and order_mapper dropped them (2026-10-05..07: LYFT x3, CHTR x2,
    # OI 4-54 per leg; legs that filled had OI 130-4400). 0 disables. Chain
    # bid/ask can't be used here — they are 0 at the 07:30 ET rec run.
    bull_put_min_open_interest: int = 100
    # Absolute composite-score floor applied by rec_ranker.select_candidates before
    # the top-K cap. The 2026-05-14 joint backtest at top_k=10 with no floor had
    # mean hit rate 25-30% (vs 60% break-even at -1.5/+1.0 payoffs) because slots
    # got filled with low-conviction picks on flat days. Default 0.0 = no filter
    # (preserves pre-fix behavior). Sweep backtest at 0.55 / 0.60 / 0.65 to pick.
    recommendations_min_score: float = 0.0

    # P10-004 — replaces the structurally-unreachable absolute `min_confidence=0.75`
    # gate (which used abs(prob-0.5)*2 — bounded ~0.48 for our calibrated rare-event
    # dir_prob range of [0.10, 0.27]). Now: directional confidence is gated upstream
    # by min_dir_prob_lift (rec_ranker.py); the per-rec gate uses a *relative*
    # bearish-lift floor as a safety net when callers bypass the ranker.
    # Formula: directional_lift = max(0, dir_prob - base_rate) / (1 - base_rate)
    # 0.05 ≈ dir_prob >= 0.216 (slightly looser than the ranker's 0.2275 default).
    min_directional_lift: float = 0.05
    # Sentiment confidence is LLM-self-reported per article and clusters around
    # 0.80 in production (qwen3.5:9b). Floor 0.40 filters genuinely-noisy results
    # without unreachability problems.
    min_sentiment_confidence: float = 0.40

    # Ensemble score weights. The 2026-09-08 IC audit found the composite score
    # anti-ranked (IC −0.24) because 60% of it was non-directional: `vol_signal`
    # is direction-blind (cannot pick direction) and sentiment was unvalidated.
    # Default is now directional-only (1/0/0) so the score IS the directional
    # model's probability. Vol + sentiment are still computed and logged to
    # signal_scores for IC comparison, but carry zero weight. Re-weight only a
    # signal whose standalone IC is demonstrably positive.
    weight_directional: float = 1.0
    weight_volatility: float = 0.0
    weight_sentiment: float = 0.0

    # Watchlist
    # Expanded May 2026 from ~50 mega-caps to ~150 names. Mega-caps alone are
    # too stable to often cross the >3%-drop-in-5d label, leaving the rare-event
    # classifier with too few above-floor candidates per day. Bias of additions
    # is toward higher-beta names (semis, biotech, retail, REITs, EV, fintech).
    default_watchlist: list[str] = [
        # --- Mega-cap tech (existing) ---
        "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA", "AMD", "INTC", "CRM",
        # --- Mega-cap finance (existing) ---
        "JPM", "BAC", "GS", "MS", "WFC", "C", "BLK", "SCHW",
        # --- Mega-cap healthcare (existing) ---
        "JNJ", "UNH", "PFE", "ABBV", "MRK", "LLY", "BMY",
        # --- Mega-cap consumer (existing) ---
        "WMT", "COST", "HD", "NKE", "SBUX", "MCD", "DIS",
        # --- Energy (existing) ---
        "XOM", "CVX", "COP", "SLB", "EOG",
        # --- Industrial (existing) ---
        "CAT", "BA", "HON", "GE", "MMM",

        # --- Tech / semis (expansion) ---
        "TSM", "AVGO", "QCOM", "TXN", "AMAT", "MU", "ASML", "LRCX", "KLAC",
        "ADBE", "ORCL", "IBM", "CSCO", "NOW", "PANW",
        # --- Software / internet (expansion) ---
        "NFLX", "PYPL", "SHOP", "SNAP", "PINS", "ROKU", "SPOT", "UBER", "LYFT",
        # SQ removed 2026-07-02: Block renamed its ticker to XYZ in Jan 2025,
        # Yahoo stopped serving SQ ("possibly delisted" on every fetch).
        # XYZ (Block) added 2026-07-07 to restore fintech coverage.
        "ZM", "DOCU", "XYZ",
        # --- Communication services (expansion) ---
        "T", "VZ", "CMCSA", "TMUS", "CHTR",
        # --- Consumer discretionary (expansion) ---
        "TGT", "LOW", "TJX", "ROST", "BBY", "GM", "F", "EBAY", "ETSY", "ABNB",
        "BKNG", "MAR",
        # --- High-volatility fintech / EV (expansion) ---
        "COIN", "HOOD", "SOFI", "RIVN",
        # --- Consumer staples (expansion) ---
        "PG", "KO", "PEP", "MO", "PM", "KHC",
        # --- Healthcare / biotech (expansion) ---
        "ABT", "TMO", "DHR", "MRNA", "BIIB", "REGN", "VRTX", "GILD", "AMGN", "CVS",
        # --- Financials / payments (expansion) ---
        "BRK-B", "USB", "PNC", "TFC", "HBAN", "AIG", "PRU", "MET", "ALL", "V", "MA",
        # --- Industrials (expansion) ---
        "UPS", "FDX", "RTX", "LMT", "NOC", "GD", "DE", "EMR",
        # --- Energy (expansion) ---
        "HAL", "OXY", "MPC", "PSX", "VLO",
        # --- Materials (expansion) ---
        "FCX", "NEM", "LIN", "APD",
        # --- REITs (expansion) ---
        "PLD", "AMT", "EQIX", "CCI", "O", "SPG",
        # --- Homebuilders (expansion) ---
        "DHI", "LEN", "NVR", "PHM",

        # --- Macro context (existing) ---
        "SPY", "QQQ", "IWM", "^VIX",
        # --- Sector ETFs (P9-003, existing) ---
        "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLB", "XLU", "XLC", "XLRE",
    ]

    @property
    def effective_per_trade_cap(self) -> float:
        """Per-trade dollar cap, derived from cap × ratio when ratio > 0.

        Set ratio=0 (default) to use max_position_size verbatim — preserves
        legacy behavior. Set ratio>0 to auto-scale per-trade with the daily
        pool: cap=$1000, ratio=0.25 → $250/trade. Avoids the trap of dropping
        cap to $1k for live trading and leaving per-trade at $1k (one
        position fills the entire pool).
        """
        if self.max_position_ratio > 0:
            return self.daily_capital_cap * self.max_position_ratio
        return self.max_position_size


# Non-equity tickers on the watchlist (macro context + sector ETFs + indexes).
# They have no earnings, no fundamentals, no insider filings — data fetchers
# that only make sense for operating companies should skip them instead of
# burning a 404 per ticker per run (earnings fetch logged 11 ETF 404s every
# Sunday before this existed).
ETF_TICKERS: frozenset[str] = frozenset({
    "SPY", "QQQ", "IWM", "^VIX",
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLB", "XLU", "XLC", "XLRE",
})

# Static ticker → sector-ETF map (P9-003). Tickers not listed default to SPY.
SECTOR_ETF_MAP: dict[str, str] = {
    # Tech → XLK
    "AAPL": "XLK", "MSFT": "XLK", "NVDA": "XLK", "AMD": "XLK", "INTC": "XLK", "CRM": "XLK",
    "TSM": "XLK", "AVGO": "XLK", "QCOM": "XLK", "TXN": "XLK", "AMAT": "XLK", "MU": "XLK",
    "ASML": "XLK", "LRCX": "XLK", "KLAC": "XLK", "ADBE": "XLK", "ORCL": "XLK", "IBM": "XLK",
    "CSCO": "XLK", "NOW": "XLK", "PANW": "XLK", "ZM": "XLK", "DOCU": "XLK",
    # Communication services → XLC
    "GOOGL": "XLC", "META": "XLC", "DIS": "XLC", "NFLX": "XLC", "T": "XLC", "VZ": "XLC",
    "CMCSA": "XLC", "TMUS": "XLC", "CHTR": "XLC", "SNAP": "XLC", "PINS": "XLC",
    "ROKU": "XLC", "SPOT": "XLC",
    # Consumer discretionary → XLY
    "AMZN": "XLY", "TSLA": "XLY", "HD": "XLY", "NKE": "XLY", "SBUX": "XLY", "MCD": "XLY",
    "TGT": "XLY", "LOW": "XLY", "TJX": "XLY", "ROST": "XLY", "BBY": "XLY", "GM": "XLY",
    "F": "XLY", "EBAY": "XLY", "ETSY": "XLY", "ABNB": "XLY", "BKNG": "XLY", "MAR": "XLY",
    "RIVN": "XLY", "UBER": "XLY", "LYFT": "XLY", "DHI": "XLY", "LEN": "XLY", "NVR": "XLY",
    "PHM": "XLY",
    # Consumer staples → XLP
    "WMT": "XLP", "COST": "XLP", "PG": "XLP", "KO": "XLP", "PEP": "XLP", "MO": "XLP",
    "PM": "XLP", "KHC": "XLP",
    # Financials → XLF (incl. payments / fintech)
    "JPM": "XLF", "BAC": "XLF", "GS": "XLF", "MS": "XLF", "WFC": "XLF", "C": "XLF",
    "BLK": "XLF", "SCHW": "XLF", "BRK-B": "XLF", "USB": "XLF", "PNC": "XLF", "TFC": "XLF",
    "HBAN": "XLF", "AIG": "XLF", "PRU": "XLF", "MET": "XLF", "ALL": "XLF", "V": "XLF",
    "MA": "XLF", "PYPL": "XLF", "SQ": "XLF", "XYZ": "XLF", "SHOP": "XLF", "COIN": "XLF",
    "HOOD": "XLF", "SOFI": "XLF",
    # Healthcare → XLV
    "JNJ": "XLV", "UNH": "XLV", "PFE": "XLV", "ABBV": "XLV", "MRK": "XLV",
    "LLY": "XLV", "BMY": "XLV", "ABT": "XLV", "TMO": "XLV", "DHR": "XLV", "MRNA": "XLV",
    "BIIB": "XLV", "REGN": "XLV", "VRTX": "XLV", "GILD": "XLV", "AMGN": "XLV", "CVS": "XLV",
    # Energy → XLE
    "XOM": "XLE", "CVX": "XLE", "COP": "XLE", "SLB": "XLE", "EOG": "XLE",
    "HAL": "XLE", "OXY": "XLE", "MPC": "XLE", "PSX": "XLE", "VLO": "XLE",
    # Industrials → XLI
    "CAT": "XLI", "BA": "XLI", "HON": "XLI", "GE": "XLI", "MMM": "XLI",
    "UPS": "XLI", "FDX": "XLI", "RTX": "XLI", "LMT": "XLI", "NOC": "XLI", "GD": "XLI",
    "DE": "XLI", "EMR": "XLI",
    # Materials → XLB
    "FCX": "XLB", "NEM": "XLB", "LIN": "XLB", "APD": "XLB",
    # Real Estate → XLRE
    "PLD": "XLRE", "AMT": "XLRE", "EQIX": "XLRE", "CCI": "XLRE", "O": "XLRE", "SPG": "XLRE",
}


def sector_etf_for(ticker: str) -> str:
    """Return the sector ETF for a ticker, defaulting to SPY when unknown."""
    return SECTOR_ETF_MAP.get(ticker, "SPY")

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
