import streamlit as st

DEFAULTS = {
    "exchange_a": "csx",
    "exchange_b": "wazirx",
    "trading_pairs": ["USDT-INR"],
    "min_profitability": 0.0125,
    "relaxed_min_profitability": 0.008,
    "cash_floor_quote": 100.0,
    "trigger_on": "gross",
    "taker_fee_pct": {"csx": 0.05, "wazirx": 0.0},
    "gst_pct": 0.0,
    "tds_pct": 1.0,
    "order_amount_quote": 500.0,
    "total_amount_quote": 500.0,
    "min_order_amount_quote": 100.0,
    "max_book_age": 10.0,
    "cooldown": 10,
    "max_trades_per_hour": 10,
    "max_loss_quote": 50.0,
    "max_consecutive_failures": 3,
    "rebalance_below_quote": 500.0,
    "rebalance_alerts": True,
    "manual_kill_switch": False,
    # Advanced: CrossArbConfig defaults
    "fill_timeout": 15.0,
    "cleanup_timeout": 20.0,
    "flatten_timeout": 20.0,
    "cancel_settle_delay": 0.25,
    "mismatch_policy": "flatten",
    "leg_order": "simultaneous",
    "slippage_ticks": 0,
    "dust_threshold_quote": 0.0,
}

TRIGGER_OPTIONS = ["gross", "net"]
MISMATCH_OPTIONS = ["flatten", "hold"]
LEG_ORDER_OPTIONS = ["simultaneous", "buy_first", "sell_first"]


def _pct(fraction: float) -> float:
    return round(float(fraction) * 100, 6)


def _option_index(options: list, value) -> int:
    value = str(value).lower()
    return options.index(value) if value in options else 0


def break_even_gross_pct(buy_fee_pct: float, sell_fee_pct: float, gst_pct: float, tds_pct: float) -> float:
    """Gross gap (%) at which cross_arb's net_pct is zero: fees carry GST, TDS is on the sale only."""
    gst = 1 + gst_pct / 100
    buy_fee, sell_fee = buy_fee_pct / 100 * gst, sell_fee_pct / 100 * gst
    return ((1 + buy_fee) / (1 - sell_fee - tds_pct / 100) - 1) * 100


def user_inputs() -> dict:
    cfg = {**DEFAULTS, **{k: v for k, v in st.session_state.get("default_config", {}).items() if v is not None}}
    saved = st.session_state.get("default_config", {})
    relaxed_saved = saved.get("relaxed_min_profitability", DEFAULTS["relaxed_min_profitability"])
    max_loss_saved = saved.get("max_loss_quote", DEFAULTS["max_loss_quote"])
    fees_saved = {k: float(v) for k, v in (cfg.get("taker_fee_pct") or {}).items()}

    left, right = st.columns(2)

    with left:
        with st.expander("Markets", expanded=True):
            c1, c2 = st.columns(2)
            with c1:
                exchange_a = st.text_input("Exchange A", value=cfg["exchange_a"]).strip()
            with c2:
                exchange_b = st.text_input("Exchange B", value=cfg["exchange_b"]).strip()
            trading_pairs_raw = st.text_input(
                "Trading Pairs", value=", ".join(cfg["trading_pairs"]),
                help="Comma-separated, Hummingbot format. Each pair must be listed on both exchanges.")
            trading_pairs = [p.strip().upper() for p in trading_pairs_raw.split(",") if p.strip()]

        with st.expander("When to Trade", expanded=True):
            c1, c2 = st.columns(2)
            with c1:
                min_profitability = st.number_input(
                    "Min Profitability (fraction)", min_value=0.0, max_value=1.0, step=0.0005, format="%.4f",
                    value=float(cfg["min_profitability"]),
                    help="min_profitability, as a fraction: 0.0125 = 1.25%. Always trade a gap of this size or more.")
                st.caption(f"= {_pct(min_profitability):.2f}%")
                min_profitability_pct = _pct(min_profitability)
                trigger_on = st.selectbox(
                    "Trigger On", TRIGGER_OPTIONS, index=_option_index(TRIGGER_OPTIONS, cfg["trigger_on"]),
                    help="gross: the raw gap between the venues. net: after fees, GST and TDS.")
            with c2:
                relaxed_enabled = st.checkbox(
                    "Relaxed threshold", value=relaxed_saved is not None,
                    help="Trade smaller gaps only on cash already made today (IST).")
                relaxed_min_profitability = st.number_input(
                    "Relaxed Min Profitability (fraction)", min_value=0.0, max_value=1.0, step=0.0005, format="%.4f",
                    value=float(relaxed_saved if relaxed_saved is not None else DEFAULTS["relaxed_min_profitability"]),
                    disabled=not relaxed_enabled,
                    help="relaxed_min_profitability, as a fraction: 0.008 = 0.8%. Gaps from this up to Min "
                         "Profitability trade only while today's cash stays at or above the cash floor.")
                st.caption(f"= {_pct(relaxed_min_profitability):.2f}%")
                relaxed_pct = _pct(relaxed_min_profitability)
                cash_floor_quote = st.number_input(
                    "Cash Floor (quote)", min_value=0.0, step=50.0, value=float(cfg["cash_floor_quote"]),
                    disabled=not relaxed_enabled,
                    help="cash_floor_quote: today's realised cash must stay at or above this for relaxed trades.")

        with st.expander("Costs", expanded=True):
            st.caption("Percentages, as measured live. A venue with no fee is treated as free.")
            c1, c2 = st.columns(2)
            with c1:
                fee_a = st.number_input(f"Taker Fee {exchange_a or 'A'} (%)", min_value=0.0, step=0.01,
                                        format="%.3f", value=fees_saved.get(exchange_a, 0.0))
                gst_pct = st.number_input("GST on Fees (%)", min_value=0.0, step=1.0, format="%.2f",
                                          value=float(cfg["gst_pct"]),
                                          help="Added on top of the fee. 0 if the venue's fee already includes GST.")
            with c2:
                fee_b = st.number_input(f"Taker Fee {exchange_b or 'B'} (%)", min_value=0.0, step=0.01,
                                        format="%.3f", value=fees_saved.get(exchange_b, 0.0))
                tds_pct = st.number_input("TDS on Sales (%)", min_value=0.0, step=0.1, format="%.2f",
                                          value=float(cfg["tds_pct"]), help="Withheld on every sale.")

    with right:
        with st.expander("Size", expanded=True):
            c1, c2, c3 = st.columns(3)
            with c1:
                order_amount_quote = st.number_input(
                    "Order Amount (quote)", min_value=0.0, step=100.0, value=float(cfg["order_amount_quote"]),
                    help="order_amount_quote: most money per trade.")
            with c2:
                total_amount_quote = st.number_input(
                    "Total Amount (quote)", min_value=0.0, step=100.0, value=float(cfg["total_amount_quote"]),
                    help="total_amount_quote: most money in running trades at once, across every pair.")
            with c3:
                min_order_amount_quote = st.number_input(
                    "Min Order Amount (quote)", min_value=0.0, step=10.0,
                    value=float(cfg["min_order_amount_quote"]),
                    help="CSX refuses orders below ₹60, WazirX below ₹50.")

        with st.expander("Safety", expanded=True):
            c1, c2, c3 = st.columns(3)
            with c1:
                max_book_age = st.number_input(
                    "Max Book Age (s)", min_value=0.0, step=1.0, value=float(cfg["max_book_age"]),
                    help="An order book unchanged for this long counts as stale and is not traded on.")
                max_trades_per_hour = st.number_input(
                    "Max Trades / Hour", min_value=1, step=1, value=int(cfg["max_trades_per_hour"]))
            with c2:
                cooldown = st.number_input("Cooldown (s)", min_value=0, step=1, value=int(cfg["cooldown"]),
                                           help="Seconds between trades on a pair.")
                max_consecutive_failures = st.number_input(
                    "Max Consecutive Failures", min_value=1, step=1, value=int(cfg["max_consecutive_failures"]))
            with c3:
                max_loss_enabled = st.checkbox("Daily loss limit", value=max_loss_saved is not None)
                max_loss_quote = st.number_input(
                    "Max Loss (quote)", min_value=0.0, step=10.0,
                    value=float(max_loss_saved if max_loss_saved is not None else DEFAULTS["max_loss_quote"]),
                    disabled=not max_loss_enabled,
                    help="max_loss_quote: stop for the day after this realised loss.")
            manual_kill_switch = st.checkbox("Manual Kill Switch", value=bool(cfg["manual_kill_switch"]),
                                             help="Start with the controller stopped.")

        with st.expander("Inventory", expanded=True):
            c1, c2 = st.columns(2)
            with c1:
                rebalance_below_quote = st.number_input(
                    "Rebalance Below (quote)", min_value=0.0, step=100.0,
                    value=float(cfg["rebalance_below_quote"]),
                    help="Show a REBALANCE line when a balance falls below this.")
            with c2:
                rebalance_alerts = st.checkbox("Rebalance Alerts", value=bool(cfg["rebalance_alerts"]))

        with st.expander("Advanced Execution", expanded=False):
            c1, c2 = st.columns(2)
            with c1:
                leg_order = st.selectbox(
                    "Leg Order", LEG_ORDER_OPTIONS, index=_option_index(LEG_ORDER_OPTIONS, cfg["leg_order"]),
                    help="simultaneous: both orders at once. buy_first/sell_first: for venues slow to report fills.")
                mismatch_policy = st.selectbox(
                    "Mismatch Policy", MISMATCH_OPTIONS,
                    index=_option_index(MISMATCH_OPTIONS, cfg["mismatch_policy"]),
                    help="When legs fill different amounts: flatten trades the difference away; hold keeps it "
                         "and pauses the pair.")
                slippage_ticks = st.number_input("Slippage Ticks", min_value=0, step=1,
                                                 value=int(cfg["slippage_ticks"]))
                dust_threshold_quote = st.number_input("Dust Threshold (quote)", min_value=0.0, step=1.0,
                                                       value=float(cfg["dust_threshold_quote"]))
            with c2:
                fill_timeout = st.number_input("Fill Timeout (s)", min_value=0.0, step=1.0,
                                               value=float(cfg["fill_timeout"]))
                cleanup_timeout = st.number_input("Cleanup Timeout (s)", min_value=0.0, step=1.0,
                                                  value=float(cfg["cleanup_timeout"]))
                flatten_timeout = st.number_input("Flatten Timeout (s)", min_value=0.0, step=1.0,
                                                  value=float(cfg["flatten_timeout"]))
                cancel_settle_delay = st.number_input("Cancel Settle Delay (s)", min_value=0.0, step=0.05,
                                                      format="%.2f", value=float(cfg["cancel_settle_delay"]))

    # Validation
    if not exchange_a or not exchange_b:
        st.error("Both exchanges are required.")
    elif exchange_a == exchange_b:
        st.error("Exchange A and Exchange B must be different.")
    if not trading_pairs:
        st.error("Add at least one trading pair.")
    if min_order_amount_quote > order_amount_quote:
        st.error("Min Order Amount is larger than Order Amount: no trade could be placed.")
    if order_amount_quote > total_amount_quote:
        st.warning("Order Amount is larger than Total Amount: trades will be capped at the Total Amount.")
    if relaxed_enabled and relaxed_pct >= min_profitability_pct:
        st.info("Relaxed Min Profitability is not below Min Profitability, so the controller ignores it.")

    return {
        "controller_name": "cross_arb",
        "controller_type": "generic",
        "candles_config": [],
        "exchange_a": exchange_a,
        "exchange_b": exchange_b,
        "trading_pairs": trading_pairs,
        "min_profitability": round(min_profitability, 8),
        "relaxed_min_profitability": round(relaxed_min_profitability, 8) if relaxed_enabled else None,
        "cash_floor_quote": cash_floor_quote,
        "trigger_on": trigger_on,
        "taker_fee_pct": {exchange_a: fee_a, exchange_b: fee_b},
        "gst_pct": gst_pct,
        "tds_pct": tds_pct,
        "order_amount_quote": order_amount_quote,
        "total_amount_quote": total_amount_quote,
        "min_order_amount_quote": min_order_amount_quote,
        "max_book_age": max_book_age,
        "cooldown": int(cooldown),
        "max_trades_per_hour": int(max_trades_per_hour),
        "max_loss_quote": max_loss_quote if max_loss_enabled else None,
        "max_consecutive_failures": int(max_consecutive_failures),
        "manual_kill_switch": manual_kill_switch,
        "rebalance_below_quote": rebalance_below_quote,
        "rebalance_alerts": rebalance_alerts,
        "fill_timeout": fill_timeout,
        "cleanup_timeout": cleanup_timeout,
        "flatten_timeout": flatten_timeout,
        "cancel_settle_delay": cancel_settle_delay,
        "mismatch_policy": mismatch_policy,
        "leg_order": leg_order,
        "slippage_ticks": int(slippage_ticks),
        "dust_threshold_quote": dust_threshold_quote,
    }
