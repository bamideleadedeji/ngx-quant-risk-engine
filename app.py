import os
import json
import math
from datetime import datetime, timezone, timedelta
import pandas as pd
import plotly.express as px
import streamlit as st
from ngx_live_prices import fetch_official_ngx_closes

st.set_page_config(page_title="NGX Quant Risk Engine", page_icon="📈", layout="wide")

STATE_FILE = "ngx_portfolio_state.json"
ORDER_AUDIT_FILE = "ngx_trade_audit.csv"
PORTFOLIO_AUDIT_FILE = "ngx_portfolio_audit.csv"
FEE_RATE = 0.0155

DEFAULT_HOLDINGS = [
    {"Ticker": "BUAFOODS", "Company": "BUA Foods Plc", "Units": 50.0, "Avg_Cost": 700.00, "Live_Price": 760.60, "Target_Weight_Pct": 16.0},
    {"Ticker": "SEPLAT", "Company": "Seplat Energy Plc", "Units": 2.0, "Avg_Cost": 16000.10, "Live_Price": 16241.90, "Target_Weight_Pct": 16.0},
    {"Ticker": "GTCO", "Company": "Guaranty Trust Holding Co.", "Units": 200.0, "Avg_Cost": 120.90, "Live_Price": 117.00, "Target_Weight_Pct": 16.0},
    {"Ticker": "MTNN", "Company": "MTN Nigeria Comm. Plc", "Units": 15.0, "Avg_Cost": 825.00, "Live_Price": 837.00, "Target_Weight_Pct": 12.0},
    {"Ticker": "ZENITHBANK", "Company": "Zenith Bank Plc", "Units": 100.0, "Avg_Cost": 116.60, "Live_Price": 114.00, "Target_Weight_Pct": 12.0},
    {"Ticker": "OKOMUOIL", "Company": "Okomu Oil Palm Plc", "Units": 10.0, "Avg_Cost": 1148.60, "Live_Price": 1137.09, "Target_Weight_Pct": 10.0},
    {"Ticker": "UNILEVER", "Company": "Unilever Nigeria Plc", "Units": 90.0, "Avg_Cost": 111.92, "Live_Price": 112.20, "Target_Weight_Pct": 10.0},
    {"Ticker": "TRANSCOHOT", "Company": "Transcorp Hotels Plc", "Units": 20.0, "Avg_Cost": 275.30, "Live_Price": 290.50, "Target_Weight_Pct": 8.0},
]


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                df = pd.DataFrame(data.get("holdings", DEFAULT_HOLDINGS))
                if not df.empty:
                    return df, float(data.get("free_cash_ngn", 0.0))
        except Exception:
            pass
    return pd.DataFrame(DEFAULT_HOLDINGS), 0.0


def save_state(df, cash):
    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "free_cash_ngn": float(cash),
        "holdings": df.to_dict(orient="records"),
    }
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def rolling_30d_turnover(curr):
    if not os.path.exists(PORTFOLIO_AUDIT_FILE):
        return curr
    try:
        h = pd.read_csv(PORTFOLIO_AUDIT_FILE)
        h["Timestamp_UTC"] = pd.to_datetime(h["Timestamp_UTC"], errors="coerce", utc=True)
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        recent = h[h["Timestamp_UTC"] >= cutoff]
        return float(recent["Cycle_Turnover_Pct"].sum()) + curr
    except Exception:
        return curr
def log_audit_records(tickets, m, eff_cash):
    utc_now = datetime.now(timezone.utc)
    wat_now = utc_now + timedelta(hours=1)
    order_rows = []
    for t in tickets:
        order_rows.append({
            "Timestamp": utc_now.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "Ticker": t["Ticker"],
            "Side": t["Action"],
            "Units": t["Units"],
            "Limit_Price_NGN": t["Limit_NGN"],
            "Total_Value_NGN": t["Value_NGN"],
            "Status": "DASHBOARD_LOGGED",
            "Rationale": t["Drift"],
        })
    pd.DataFrame(order_rows).to_csv(
        ORDER_AUDIT_FILE, mode="a", header=not os.path.exists(ORDER_AUDIT_FILE), index=False
    )
    tel_row = [{
        "Timestamp_UTC": utc_now.strftime("%Y-%m-%d %H:%M:%S"),
        "Timestamp_WAT": wat_now.strftime("%Y-%m-%d %H:%M:%S"),
        "Price_Feed_Status": "STREAMLIT_LOG",
        "Total_Portfolio_NGN": round(m["tot_port"], 2),
        "Equities_Value_NGN": round(m["eq_val"], 2),
        "Pre_Rebalance_Cash_NGN": round(eff_cash, 2),
        "Post_Rebalance_Cash_NGN": round(m["post_cash"], 2),
        "Max_Drift_Before_Pct": round(m["max_drift"], 2),
        "Mean_Abs_Drift_Before_Pct": round(m["mad_before"], 2),
        "Projected_Mean_Abs_Drift_After_Pct": round(m["mad_after"], 2),
        "Est_Brokerage_Fees_NGN": round(m["fees"], 2),
        "Fee_Drag_Pct": round(m["fee_pct"], 3),
        "Cycle_Turnover_Pct": round(m["turnover"], 2),
        "Rolling_30D_Turnover_Pct": round(m["turn_30d"], 2),
        "Orders_Generated": len(tickets),
    }]
    pd.DataFrame(tel_row).to_csv(
        PORTFOLIO_AUDIT_FILE, mode="a", header=not os.path.exists(PORTFOLIO_AUDIT_FILE), index=False
    )


def compute_rebalance(df_in, cash_in, drift_band, buy_buf, sell_buf, min_floor):
    df = df_in.copy()
    df["Cost_Value"] = df["Units"] * df["Avg_Cost"]
    df["Market_Value"] = df["Units"] * df["Live_Price"]
    df["Return_Pct"] = ((df["Live_Price"] - df["Avg_Cost"]) / df["Avg_Cost"].replace(0, 1)) * 100.0
    eq_val = float(df["Market_Value"].sum())
    tot_port = eq_val + cash_in
    w_sum = float(df["Target_Weight_Pct"].sum())
    df["Norm_Target_Pct"] = (df["Target_Weight_Pct"] / w_sum * 100.0) if w_sum > 0 else 0.0
    df["Actual_Weight_Pct"] = (df["Market_Value"] / tot_port * 100.0) if tot_port > 0 else 0.0
    df["Drift_Pct"] = df["Actual_Weight_Pct"] - df["Norm_Target_Pct"]
    df["Dollar_Drift_NGN"] = df["Market_Value"] - (tot_port * (df["Norm_Target_Pct"] / 100.0))

    sells, buys = [], []
    proj_cash = cash_in
    sell_gross, buy_gross, fees = 0.0, 0.0, 0.0
    proj_units = dict(zip(df["Ticker"], df["Units"]))

    ow = df[df["Drift_Pct"] >= drift_band].sort_values("Drift_Pct", ascending=False)
    for _, r in ow.iterrows():
        px = float(r["Live_Price"])
        lim = round(px * (1.0 - sell_buf / 100.0), 2)
        qty = min(int(math.floor(float(r["Dollar_Drift_NGN"]) / px)), int(math.floor(float(r["Units"]))))
        val = qty * lim
        if qty >= 1 and val >= min_floor:
            f = val * FEE_RATE
            proj_cash += (val - f)
            sell_gross += val
            fees += f
            proj_units[r["Ticker"]] = max(0.0, float(proj_units[r["Ticker"]]) - qty)
            sells.append({
                "Phase": "1-TRIM", "Ticker": r["Ticker"], "Action": "SELL",
                "Units": qty, "Close_NGN": px, "Limit_NGN": lim,
                "Value_NGN": round(val, 2), "Drift": f"{r['Drift_Pct']:+.2f}%",
            })

    post_cash = proj_cash
    uw = df[df["Drift_Pct"] <= -drift_band].sort_values("Drift_Pct", ascending=True)
    tot_def = float(abs(uw["Dollar_Drift_NGN"]).sum()) if not uw.empty else 0.0
    if proj_cash >= min_floor and tot_def > 0:
        for _, r in uw.iterrows():
            alloc = proj_cash * (abs(float(r["Dollar_Drift_NGN"])) / tot_def)
            px = float(r["Live_Price"])
            lim = round(px * (1.0 + buy_buf / 100.0), 2)
            qty = int(math.floor(alloc / (lim * (1.0 + FEE_RATE))))
            val = qty * lim
            if qty >= 1 and val >= min_floor:
                f = val * FEE_RATE
                buy_gross += val
                fees += f
                post_cash = max(0.0, post_cash - (val + f))
                proj_units[r["Ticker"]] = float(proj_units[r["Ticker"]]) + qty
                buys.append({
                    "Phase": "2-BUY", "Ticker": r["Ticker"], "Action": "BUY",
                    "Units": qty, "Close_NGN": px, "Limit_NGN": lim,
                    "Value_NGN": round(val, 2), "Drift": f"{r['Drift_Pct']:+.2f}%",
                })

    df["Post_Market_Value"] = df["Ticker"].map(proj_units) * df["Live_Price"]
    post_tot = float(df["Post_Market_Value"].sum()) + post_cash
    post_wt = (df["Post_Market_Value"] / post_tot * 100.0) if post_tot > 0 else 0.0
    df["Post_Drift_Pct"] = post_wt - df["Norm_Target_Pct"]
    turnover = ((sell_gross + buy_gross) / (2.0 * tot_port) * 100.0) if tot_port > 0 else 0.0
    metrics = {
        "tot_port": tot_port,
        "eq_val": eq_val,
        "pnl": eq_val - float(df["Cost_Value"].sum()),
        "proj_cash": proj_cash,
        "post_cash": post_cash,
        "max_drift": float(df["Drift_Pct"].abs().max()),
        "mad_before": float(df["Drift_Pct"].abs().mean()),
        "mad_after": float(df["Post_Drift_Pct"].abs().mean()),
        "fees": fees,
        "fee_pct": (fees / tot_port * 100.0) if tot_port > 0 else 0.0,
        "turnover": turnover,
        "turn_30d": rolling_30d_turnover(turnover),
    }
    return df, sells + buys, metrics
st.sidebar.title("🌐 Broker & Execution Controls")
broker_view = st.sidebar.radio(
    "Select Broker Portfolio View",
    [
        "CardinalStone NGX (14 Stocks)",
        "Bamboo App (8 NGX + 3 US)",
        "Raenest App (2 US Stocks)",
        "Stanbic IBTC (Dangote IPO • 40 Units)", "All Global Brokers (23 Assets • 4 Custodians)"
    ],
    index=0
)
usd_ngn_side = st.sidebar.number_input("USD/NGN FX Rate (Bamboo/Raenest)", 500.0, 5000.0, 1550.0, 10.0)
st.sidebar.markdown("---")
cash_in = st.sidebar.number_input("Cleared CardinalStone NGN Cash (₦)", 0.0, 500000000.0, 0.0, 500.0, format="%.2f")
drift_band = st.sidebar.slider("Rebalance Drift Band (%)", 1.5, 10.0, 3.0, 0.5)
buy_buf = st.sidebar.slider("12:00 AM Buy Buffer (%)", 0.50, 3.00, 1.25, 0.25)
sell_buf = st.sidebar.slider("12:00 AM Sell Buffer (%)", 0.00, 2.50, 1.00, 0.25)
min_floor = st.sidebar.number_input("Min CardinalStone Order (₦)", 500.0, 25000.0, 1500.0, 250.0)

st.title("📈 NGX Self-Funding Portfolio & Midnight CardinalStone Order Engine")

with open("ngx_portfolio_state.json", "r", encoding="utf-8-sig") as _bf:
    _bstate = json.load(_bf)

if broker_view != "CardinalStone NGX (14 Stocks)":
    st.subheader(f"🏦 {broker_view} — Live Holdings Breakdown")
    _cs_h = _bstate.get("holdings", [])
    _bb_ngx = _bstate.get("bamboo_ngx_holdings", [])
    _us_all = _bstate.get("us_holdings", [])

    if broker_view == "Bamboo App (8 NGX + 3 US)":
        _b1, _b2 = st.columns(2)
        _df_bb_ngx = pd.DataFrame(_bb_ngx)
        _df_bb_ngx["Value_NGN"] = (_df_bb_ngx["Units"] * _df_bb_ngx["Live_Price"]).round(2)
        _df_bb_ngx["PnL_NGN"] = ((_df_bb_ngx["Live_Price"] - _df_bb_ngx["Avg_Cost"]) * _df_bb_ngx["Units"]).round(2)

        _df_bb_us = pd.DataFrame([u for u in _us_all if "Bamboo" in u["Broker"]])
        _df_bb_us["Value_USD"] = (_df_bb_us["Shares"] * _df_bb_us["Est_Price_USD"]).round(2)
        _df_bb_us["Value_NGN"] = (_df_bb_us["Value_USD"] * usd_ngn_side).round(2)

        _b1.metric("Bamboo Nigerian Stocks (8)", f"₦{_df_bb_ngx['Value_NGN'].sum():,.2f}", delta=f"₦{_df_bb_ngx['PnL_NGN'].sum():+,.2f}")
        _b2.metric("Bamboo US Stocks/ETFs (3)", f"${_df_bb_us['Value_USD'].sum():,.2f} (₦{_df_bb_us['Value_NGN'].sum():,.2f})")

        st.markdown("#### 🇳🇬 Bamboo Nigerian Stocks (8 Holdings)")
        st.dataframe(_df_bb_ngx[["Ticker", "Company", "Units", "Avg_Cost", "Live_Price", "Value_NGN", "PnL_NGN"]], use_container_width=True)
        st.markdown("#### 🇺🇸 Bamboo US Monthly Dividend Stocks/ETFs (3 Holdings)")
        st.dataframe(_df_bb_us[["Ticker", "Shares", "Avg_Cost_USD", "Est_Price_USD", "Value_USD", "Value_NGN", "Ann_Yield_Pct", "Freq"]], use_container_width=True)

    elif broker_view == "Raenest App (2 US Stocks)":
        _df_rn = pd.DataFrame([u for u in _us_all if "Raenest" in u["Broker"]])
        _df_rn["Value_USD"] = (_df_rn["Shares"] * _df_rn["Est_Price_USD"]).round(2)
        _df_rn["Cost_USD"] = (_df_rn["Shares"] * _df_rn["Avg_Cost_USD"]).round(2)
        _df_rn["PnL_USD"] = (_df_rn["Value_USD"] - _df_rn["Cost_USD"]).round(2)
        _df_rn["Value_NGN"] = (_df_rn["Value_USD"] * usd_ngn_side).round(2)

        _r1, _r2 = st.columns(2)
        _r1.metric("Raenest US Portfolio (USD)", f"${_df_rn['Value_USD'].sum():,.2f}", delta=f"${_df_rn['PnL_USD'].sum():+,.2f}")
        _r2.metric("Raenest NGN Equivalent", f"₦{_df_rn['Value_NGN'].sum():,.2f}", delta=f"@ ₦{usd_ngn_side:,.0f}/$")
        st.dataframe(_df_rn[["Ticker", "Shares", "Avg_Cost_USD", "Est_Price_USD", "Value_USD", "PnL_USD", "Value_NGN", "Ann_Yield_Pct", "Freq"]], use_container_width=True)

    elif broker_view == "Stanbic IBTC (Dangote IPO • 40 Units)":
        _sb_list = _bstate.get("stanbic_ngx_holdings", [])
        _df_sb = pd.DataFrame(_sb_list)
        _df_sb["Value_NGN"] = (_df_sb["Units"] * _df_sb["Live_Price"]).round(2)
        _df_sb["Cost_NGN"] = (_df_sb["Units"] * _df_sb["Avg_Cost"]).round(2)
        _s1, _s2 = st.columns(2)
        _s1.metric("Stanbic IBTC NGX Value (CSCS 0160346473)", f"₦{_df_sb['Value_NGN'].sum():,.2f}", delta="40 Dangote Refinery IPO Shares")
        _s2.metric("Allotment Cost Basis (Sep 14, 2026)", f"₦{_df_sb['Cost_NGN'].sum():,.2f}", delta="CHN: C000653572BL")
        st.dataframe(_df_sb[["Ticker", "Company", "CSCS", "CHN", "Units", "Avg_Cost", "Live_Price", "Value_NGN"]], use_container_width=True)

    elif broker_view == "All Global Brokers (23 Assets • 4 Custodians)":
        _cs_val = sum(x["Units"] * x["Live_Price"] for x in _cs_h) + float(_bstate.get("free_cash_ngn", 0.0))
        _bb_ngx_val = sum(x["Units"] * x["Live_Price"] for x in _bb_ngx)
        _sb_ngx_val = sum(x["Units"] * x["Live_Price"] for x in _bstate.get("stanbic_ngx_holdings", []))
        _bb_us_val = sum(x["Shares"] * x["Est_Price_USD"] * usd_ngn_side for x in _us_all if "Bamboo" in x["Broker"])
        _rn_us_val = sum(x["Shares"] * x["Est_Price_USD"] * usd_ngn_side for x in _us_all if "Raenest" in x["Broker"])

        _g1, _g2, _g3, _g4, _g5 = st.columns(5)
        _g1.metric("CardinalStone (14)", f"₦{_cs_val:,.2f}")
        _g2.metric("Bamboo NGX (8)", f"₦{_bb_ngx_val:,.2f}")
        _g3.metric("Stanbic IPO (1)", f"₦{_sb_ngx_val:,.2f}")
        _g4.metric("Bamboo US (3)", f"₦{_bb_us_val:,.2f}", delta=f"${_bb_us_val/usd_ngn_side:,.2f}")
        _g5.metric("Raenest US (2)", f"₦{_rn_us_val:,.2f}", delta=f"${_rn_us_val/usd_ngn_side:,.2f}")
        st.success(f"🌍 Total 4-Custodian Global Portfolio Value (23 Assets): ₦{(_cs_val + _bb_ngx_val + _sb_ngx_val + _bb_us_val + _rn_us_val):,.2f}")
    st.markdown("---")
tab1, tab2, tab3, tab4 = st.tabs(["⚖️ Rebalancer & Order Ticket", "📊 5-Metric Portfolio Telemetry", "📋 Trade Audit Ledger", "📅 2027 Dividend & Cross-Broker Rebalancer"])

with tab1:
    df_saved, saved_cash = load_state()
    eff_cash = cash_in if cash_in > 0 else saved_cash
    if st.button("🔄 Sync Official NSENG Closing Prices"):
        live_map, msg = fetch_official_ngx_closes(df_saved["Ticker"].tolist())
        if live_map:
            df_saved["Live_Price"] = df_saved.apply(lambda r: live_map.get(str(r["Ticker"]).upper(), r["Live_Price"]), axis=1)
            save_state(df_saved, eff_cash)
            st.success(msg)
        if not live_map:
            st.warning(msg)

    edited_df = st.data_editor(df_saved, use_container_width=True, num_rows="dynamic", key="ngx_ed")
    if st.button("💾 Save Updated Holdings & Cash"):
        save_state(edited_df, eff_cash)
        st.success("Saved updated holdings and cash.")

    calc_df, tickets, m = compute_rebalance(edited_df, eff_cash, drift_band, buy_buf, sell_buf, min_floor)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total NGX Portfolio", f"₦{m['tot_port']:,.2f}", delta=f"₦{m['pnl']:+,.2f}")
    c2.metric("Post-Rebalance Cash", f"₦{m['post_cash']:,.2f}", delta=f"Pre: ₦{eff_cash:,.2f}")
    c3.metric("Mean Drift (Before → After)", f"{m['mad_before']:.2f}% → {m['mad_after']:.2f}%", delta=f"Max: {m['max_drift']:.2f}%")
    c4.metric("Est. Fees & Turnover", f"₦{m['fees']:,.2f} ({m['fee_pct']:.2f}%)", delta=f"Turn: {m['turnover']:.2f}%")

    col_a, col_b = st.columns(2)
    with col_a:
        cols_show = ["Ticker", "Units", "Live_Price", "Market_Value", "Actual_Weight_Pct", "Norm_Target_Pct", "Drift_Pct"]
        st.dataframe(calc_df[cols_show], use_container_width=True)
    with col_b:
        fig_pie = px.pie(calc_df, names="Ticker", values="Market_Value", title="Current NGX Allocation", hole=0.4)
        st.plotly_chart(fig_pie, use_container_width=True)

    st.subheader("Tonight's 12:00 AM WAT CardinalStone Order Ticket")
    if tickets:
        st.dataframe(pd.DataFrame(tickets), use_container_width=True)
        if st.button("📝 Record Order Ticket & Portfolio Telemetry"):
            log_audit_records(tickets, m, eff_cash)
            st.success("Recorded to audit ledgers!")
    if not tickets:
        st.info("Portfolio balanced within drift band.")

with tab2:
    if os.path.exists(PORTFOLIO_AUDIT_FILE):
        st.dataframe(pd.read_csv(PORTFOLIO_AUDIT_FILE).sort_index(ascending=False), use_container_width=True)
    if not os.path.exists(PORTFOLIO_AUDIT_FILE):
        st.info("No telemetry logged yet.")

with tab3:
    if os.path.exists(ORDER_AUDIT_FILE):
        st.dataframe(pd.read_csv(ORDER_AUDIT_FILE).sort_index(ascending=False), use_container_width=True)
    if not os.path.exists(ORDER_AUDIT_FILE):
        st.info("No orders logged yet.")


with tab4:
    st.subheader("📅 2027 Cross-Broker Dividend & Cash-Deployment Rebalancer (CardinalStone + Bamboo + Raenest)")
    with open("ngx_portfolio_state.json", "r", encoding="utf-8-sig") as _f:
        _st_data = json.load(_f)

    _cs_list = _st_data.get("holdings", [])
    _bb_list = _st_data.get("bamboo_ngx_holdings", []) + _st_data.get("stanbic_ngx_holdings", [])
    _us_list = _st_data.get("us_holdings", [])

    _div_meta = {
        "OKOMUOIL":   (26.50, "Apr (Final) / Nov (Interim)", 20.0),
        "BUAFOODS":   (13.00, "May (Final)", 15.0),
        "SEPLAT":     (245.0, "Quarterly (Mar/Jun/Sep/Dec)", 14.0),
        "ZENITHBANK": (10.25, "Apr (Final) / Oct (Interim)", 15.0),
        "TRANSCOHOT": (1.30,  "Feb (Final) / Jul (Interim)", 10.0),
        "GTCO":       (8.03,  "Apr (Final) / Sep (Interim)", 11.0),
        "MTNN":       (15.00, "Apr (Final)", 10.0),
        "UNILEVER":   (3.25,  "Apr (Final)", 5.0),
    }

    _merged = {}
    for _r in _cs_list:
        _t = _r["Ticker"]
        _merged.setdefault(_t, {"Ticker": _t, "Company": _r["Company"], "CS_Units": 0.0, "BB_Units": 0.0, "Price": _r["Live_Price"], "Cost": 0.0})
        _merged[_t]["CS_Units"] += float(_r["Units"])
        _merged[_t]["Price"] = float(_r["Live_Price"])
        _merged[_t]["Cost"] += float(_r["Units"]) * float(_r["Avg_Cost"])

    for _r in _bb_list:
        _t = _r["Ticker"]
        _merged.setdefault(_t, {"Ticker": _t, "Company": _r["Company"], "CS_Units": 0.0, "BB_Units": 0.0, "Price": _r["Live_Price"], "Cost": 0.0})
        _merged[_t]["BB_Units"] += float(_r["Units"])
        _merged[_t]["Cost"] += float(_r["Units"]) * float(_r["Avg_Cost"])

    _rows = []
    for _t, _v in _merged.items():
        _tot_u = _v["CS_Units"] + _v["BB_Units"]
        _val = _tot_u * _v["Price"]
        _dps, _win, _tgt = _div_meta.get(_t, (0.0, "Annual / TBD", 0.0))
        _net_div = _tot_u * _dps * 0.90  # 10% NGX WHT
        _rows.append({
            "Ticker": _t,
            "CS_Units": int(_v["CS_Units"]),
            "Bamboo_Units": int(_v["BB_Units"]),
            "Total_Units": int(_tot_u),
            "Price_NGN": round(_v["Price"], 2),
            "Total_Value_NGN": round(_val, 2),
            "Unrealized_PnL_NGN": round(_val - _v["Cost"], 2),
            "Est_2027_Net_Div_NGN": round(_net_div, 2),
            "Ex_Div_Window": _win,
            "Target_Wt_Pct": _tgt,
        })

    _df_all = pd.DataFrame(_rows).sort_values("Total_Value_NGN", ascending=False)
    _tot_ngx_val = _df_all["Total_Value_NGN"].sum()
    _df_all["Actual_Wt_Pct"] = (_df_all["Total_Value_NGN"] / _tot_ngx_val * 100.0).round(2)
    _tot_ngx_div = _df_all["Est_2027_Net_Div_NGN"].sum()

    c_fx, c_dep = st.columns(2)
    with c_fx:
        _usd_ngn = st.number_input("Live USD/NGN Rate (for Bamboo & Raenest US)", min_value=500.0, max_value=5000.0, value=1550.0, step=10.0)
    with c_dep:
        _new_cash = st.number_input("New Naira Cash Deposit to Deploy (₦)", min_value=0.0, max_value=10000000.0, value=20000.0, step=5000.0)

    _us_rows = []
    for _u in _us_list:
        _u_val_usd = float(_u["Shares"]) * float(_u["Est_Price_USD"])
        _u_net_div_usd = _u_val_usd * (float(_u["Ann_Yield_Pct"]) / 100.0) * 0.70  # 30% US NRA WHT
        _us_rows.append({
            "Ticker": _u["Ticker"],
            "Broker": _u["Broker"],
            "Shares": _u["Shares"],
            "Est_Value_USD": round(_u_val_usd, 2),
            "Est_Value_NGN": round(_u_val_usd * _usd_ngn, 2),
            "Est_2027_Net_Div_NGN": round(_u_net_div_usd * _usd_ngn, 2),
            "Payout_Freq": _u["Freq"],
        })
    _df_us = pd.DataFrame(_us_rows)
    _tot_us_ngn = _df_us["Est_Value_NGN"].sum() if not _df_us.empty else 0.0
    _tot_us_div_ngn = _df_us["Est_2027_Net_Div_NGN"].sum() if not _df_us.empty else 0.0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Unified NGX Book (18 Stocks)", f"₦{_tot_ngx_val:,.2f}", delta="CS + Bamboo NGX")
    m2.metric("US Dollar Sleeve (5 Assets)", f"₦{_tot_us_ngn:,.2f}", delta=f"${_tot_us_ngn/_usd_ngn:,.2f} USD")
    m3.metric("Total Global Net Worth", f"₦{_tot_ngx_val + _tot_us_ngn + 66.16:,.2f}")
    m4.metric("Est. 2027 Net Dividends", f"₦{_tot_ngx_div + _tot_us_div_ngn:,.2f}/yr", delta="After 10% NGX / 30% US WHT")

    st.markdown("### 1. Unified NGX Holdings & 2027 Net Dividend Calendar (After 10% WHT)")
    st.dataframe(_df_all, use_container_width=True)

    st.markdown(f"### 2. Recommended Whole-Share Buy Ticket for ₦{_new_cash:,.2f} Deposit (Exact CardinalStone 1.455% + ₦6.45/Ticket Fees)")
    _fee_rate = 0.01455
    _investable = (_new_cash + 66.16) / (1.0 + _fee_rate)
    _post_tot = _tot_ngx_val + _investable
    _elig = _df_all[_df_all["Target_Wt_Pct"] > 0].copy()
    _elig["Target_Val"] = _post_tot * (_elig["Target_Wt_Pct"] / 100.0)
    _elig["Shortfall_NGN"] = (_elig["Target_Val"] - _elig["Total_Value_NGN"]).clip(lower=0.0)
    _tot_short = _elig["Shortfall_NGN"].sum()

    _buy_tickets = []
    _rem_cash = _investable
    if _tot_short > 0 and _investable > 0:
        for _, _row in _elig.sort_values("Shortfall_NGN", ascending=False).iterrows():
            if _row["Shortfall_NGN"] <= 0:
                continue
            _alloc = _investable * (_row["Shortfall_NGN"] / _tot_short)
            _qty = int(_alloc // _row["Price_NGN"])
            if _qty >= 1 and (_qty * _row["Price_NGN"]) <= _rem_cash:
                _gross = round(_qty * _row["Price_NGN"], 2)
                _fees = round(_gross * _fee_rate + 6.45, 2)
                _rem_cash -= _gross
                _buy_tickets.append({
                    "Ticker": _row["Ticker"],
                    "Buy_Units": _qty,
                    "Est_Price_NGN": _row["Price_NGN"],
                    "Gross_Cost_NGN": _gross,
                    "Est_Fees_NGN": _fees,
                    "Total_Outlay_NGN": round(_gross + _fees, 2),
                    "Ex_Div_Window": _row["Ex_Div_Window"],
                })

    if _buy_tickets:
        st.dataframe(pd.DataFrame(_buy_tickets), use_container_width=True)
    else:
        st.info("Increase deposit amount to afford at least 1 whole share of an underweight blue-chip stock.")

    st.markdown("### 3. Bamboo & Raenest US Dollar Dividend Sleeve (After 30% US NRA WHT)")
    st.dataframe(_df_us, use_container_width=True)


