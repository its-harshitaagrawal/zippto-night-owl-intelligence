"""
ZIPPTO | NIGHT OWL INTELLIGENCE - Stage 9 dashboard.

Run from the project root:
    streamlit run dashboard/app.py

Six pages, chosen in the sidebar. Filters (city, week range, night/day) sit in the
sidebar too; each page says which filters it uses. All numbers come from
dashboard/data.py, which reads only the verified Stage 3-8 outputs.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import data as d  # noqa: E402
import decision_engine as eng  # noqa: E402

st.set_page_config(page_title="Zippto | Night Owl Intelligence", layout="wide")

INK, INK_2, GRID = "#191919", "#666666", "#e7e7e7"
BLUE, ORANGE, RED, GREY = "#257de0", "#f47230", "#dc3c3d", "#9c9c9c"
CITY_COLOR = {"Bengaluru": "#257de0", "Mumbai": "#f47230", "Gurugram": "#00b894", "Hyderabad": "#f2a600"}
SLOT_COLOR = {"night": BLUE, "day": ORANGE}
PAGES = ["1. Executive overview", "2. Unit economics", "3. City x hour", "4. Free-delivery experiment",
         "5. Customers and habit", "6. Forecast", "7. City recommendations", "8. Operations simulator",
         "9. Customer value", "10. Ask Night Owl", "11. Executive scorecard"]


# --------------------------------------------------------------------------
# Cached data access (each query runs once per filter combination)
# --------------------------------------------------------------------------
@st.cache_resource
def con():
    return d.connect()


@st.cache_data
def live(fn_name, cities, w0, w1, slots):
    return getattr(d, fn_name)(con().cursor(), d.params(cities, w0, w1, slots))  # one cursor per run


@st.cache_data
def kpis(cities, w0, w1):
    return d.kpis(con().cursor(), d.params(cities, w0, w1))


@st.cache_data
def report(stage, name):
    return d.report(stage, name)


def layout(fig, title=None, height=380, **kw):
    fig.update_layout(template="simple_white", height=height, title=dict(text=title, x=0, font=dict(size=15)),
                      font=dict(color=INK, size=12), margin=dict(l=10, r=10, t=50 if title else 10, b=10),
                      legend=dict(orientation="h", y=-0.2), hoverlabel=dict(bgcolor="white"), **kw)
    fig.update_yaxes(showgrid=True, gridcolor=GRID)
    return fig


def show(fig):
    st.plotly_chart(fig, width="stretch")


def pct(v, d_=1):
    return "–" if v is None or pd.isna(v) else f"{v * 100:.{d_}f}%"


def money(v, d_=0):
    return "–" if v is None or pd.isna(v) else d.inr(v, d_)


def filters_note(*used):
    all_f = {"city": "City", "weeks": "Weeks", "slot": "Night/day"}
    off = [all_f[k] for k in all_f if k not in used]
    txt = "Filters used here: " + ", ".join(all_f[k] for k in used) if used else "Filters do not apply to this page"
    if used and off:
        txt += f". Not used: {', '.join(off)}."
    st.caption(txt)


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------
st.sidebar.markdown("### ZIPPTO | NIGHT OWL\n**INTELLIGENCE**")
_start = st.query_params.get("page", "1")          # e.g. ...?page=4 opens page 4
_start = int(_start) - 1 if _start.isdigit() and 1 <= int(_start) <= len(PAGES) else 0
page = st.sidebar.radio("Page", PAGES, index=_start, key="page")
st.sidebar.divider()
cities = st.sidebar.multiselect("City", d.CITIES, default=d.CITIES, key="cities")
w0, w1 = st.sidebar.select_slider("Weeks", options=list(range(1, 17)), value=(d.LAUNCH_WEEK, d.LAST_WEEK),
                                  key="weeks",
                                  help="Weeks 1-8 are before launch (no night delivery). Weeks 9-16 = 28 Sep - 22 Nov 2026.")
slot_label = st.sidebar.radio("Night or day", list(d.SLOTS), key="slot")
slots = d.SLOTS[slot_label]
st.sidebar.caption("Night = 00:00-03:59 IST. CM = contribution margin after the 22% refund-loss adjustment "
                   "(Stage 2 decision). All money in rupees.")

st.title("ZIPPTO | NIGHT OWL INTELLIGENCE")
if not cities:
    st.warning("Choose at least one city in the sidebar.")
    st.stop()
C = tuple(cities)
S = tuple(slots)


# --------------------------------------------------------------------------
# Page 1 - Executive overview
# --------------------------------------------------------------------------
def page_overview():
    st.header("Executive overview")
    filters_note("city", "weeks")
    k = kpis(C, w0, w1)
    if k["night_orders"] == 0:
        st.warning("No night orders in the selected weeks. Night delivery launched in week 9.")
        return
    exp = d.experiment_headline()
    fc = report(8, "forecast_4wk_totals")
    fc = fc[fc["city"].isin(cities)]
    be = live("break_even", C, w0, w1, S)

    st.info(f"**Night delivery loses money.** In the selected cities and weeks, the average night order earns "
            f"**{money(k['night_cm_per_order'], 2)}** against **{money(k['day_cm_per_order'], 2)}** for a day order, "
            f"and **{k['store_nights_losing']:,} of {k['store_nights']:,}** store-nights lost money. Free delivery "
            f"raised night orders by {pct(exp['lift'])}, far below the {exp['break_even_lift']:.0f}% needed to pay for itself.")
    c = st.columns(4)
    c[0].metric("Night orders", d.indian(k["night_orders"]), f"{pct(k['night_share_of_orders'])} of all orders",
                delta_color="off", delta_arrow="off")
    c[1].metric("Night CM per order", money(k["night_cm_per_order"], 2),
                f"Day: {money(k['day_cm_per_order'], 2)}", delta_color="off", delta_arrow="off",
                help=f"Literal official formula (no refund deduction): {money(k['night_cm_per_order_literal'], 2)}")
    c[2].metric("Total night CM", money(k["night_cm_total"]))
    c[3].metric("Store-nights losing money", f"{k['store_nights_losing']:,} of {k['store_nights']:,}",
                pct(k["store_nights_losing"] / k["store_nights"]), delta_color="off", delta_arrow="off")
    c = st.columns(4)
    c[0].metric("Orders per store-night", f"{k['avg_orders_per_store_night']:.1f}",
                f"Break-even {be['break_even_orders_per_store_night'].min():.0f}-"
                f"{be['break_even_orders_per_store_night'].max():.0f}", delta_color="off", delta_arrow="off")
    c[1].metric("Free-delivery lift in night orders", pct(exp["lift"]),
                f"95% CI {pct(exp['lift_lo'])} to {pct(exp['lift_hi'])}", delta_color="off", delta_arrow="off",
                help="Randomised experiment, all 42,000 customers, all cities (filters do not apply).")
    c[2].metric("Free-delivery effect on night margin", money(exp["net_night_margin_change"]),
                help="8 weeks, whole free-delivery group, all cities (Stage 6).")
    c[3].metric("Forecast night CM, weeks 17-20", money(fc["expected_night_cm_4wk"].sum()),
                help="Stage 8 forecast for the selected cities, if nothing changes.")

    wk = live("weekly", C, w0, w1, ("night",))
    fig = go.Figure()
    for city in cities:
        x = wk[wk["city"] == city]
        fig.add_scatter(x=x["week"], y=x["contribution_margin"], name=city, mode="lines+markers",
                        line=dict(color=CITY_COLOR[city], width=2), marker=dict(size=8),
                        hovertemplate="Week %{x}<br>Night CM ₹%{y:,.0f}<extra>" + city + "</extra>")
    fig.add_hline(y=0, line_color=INK_2, line_width=1)
    show(layout(fig, "Night contribution margin per week, by city", yaxis_title="₹ per week", xaxis_title="Week"))


# --------------------------------------------------------------------------
# Page 2 - Unit economics
# --------------------------------------------------------------------------
STEPS = [("gmv", "GMV"), ("discount", "Discount"), ("cost_of_goods", "Cost of goods (78%)"),
         ("delivery_fee", "Delivery fee"), ("rider_cost", "Rider"), ("packaging_cost", "Packaging"),
         ("store_night_cost", "Store-night cost"), ("refund_margin_loss", "Refund loss")]


def page_unit_economics():
    st.header("Unit economics: where each rupee goes")
    filters_note("city", "weeks", "slot")
    wf = live("waterfall", C, w0, w1, S)
    if wf.empty:
        st.warning("No orders match these filters.")
        return
    cols = st.columns(len(wf))
    for col, r in zip(cols, wf.itertuples()):
        vals = [getattr(r, s) for s, _ in STEPS]
        fig = go.Figure(go.Waterfall(
            x=[lab for _, lab in STEPS] + ["Contribution margin"], y=vals + [r.contribution_margin],
            measure=["relative"] * len(STEPS) + ["total"], connector=dict(line=dict(color=GRID)),
            increasing=dict(marker_color=BLUE), decreasing=dict(marker_color=RED), totals=dict(marker_color=GREY),
            text=[f"{round(v, 2) + 0.0:+,.2f}" for v in vals] + [f"{r.contribution_margin:,.2f}"], textposition="outside",
            hovertemplate="%{x}: ₹%{y:,.2f}<extra></extra>"))
        with col:
            show(layout(fig, f"Average {r.slot} order (₹)", height=420, showlegend=False))

    st.subheader("By city")
    cs = live("city_slot", C, w0, w1, S)
    t = cs.assign(orders=cs["orders"].map(d.indian), aov=cs["aov"].map(lambda v: money(v, 2)),
                  cm_per_order=cs["cm_per_order"].map(lambda v: money(v, 2)),
                  contribution_margin=cs["contribution_margin"].map(money))
    st.dataframe(t.rename(columns={"city": "City", "slot": "Slot", "orders": "Orders", "aov": "Average order value",
                                   "cm_per_order": "CM per order", "contribution_margin": "Total CM"}),
                 hide_index=True, width="stretch")

    if "night" in slots:
        c1, c2 = st.columns(2)
        sn = live("store_nights", C, w0, w1, S)
        with c1:
            fig = go.Figure(go.Histogram(x=sn["contribution_margin"], nbinsx=40, marker_color=BLUE,
                                         marker_line=dict(color="white", width=1),
                                         hovertemplate="CM ₹%{x}<br>%{y} store-nights<extra></extra>"))
            fig.add_vline(x=0, line_color=RED, line_width=2)
            show(layout(fig, f"Profit per store-night ({(sn['contribution_margin'] < 0).sum():,} of {len(sn):,} below zero)",
                        xaxis_title="Night CM per store-night (₹)", yaxis_title="Store-nights"))
        with c2:
            be = live("break_even", C, w0, w1, S)
            fig = go.Figure()
            fig.add_bar(x=be["city"], y=be["avg_orders_per_store_night"], name="Average orders per store-night",
                        marker_color=BLUE, text=be["avg_orders_per_store_night"].map("{:.1f}".format),
                        hovertemplate="%{x}: %{y:.1f} orders<extra></extra>")
            fig.add_scatter(x=be["city"], y=be["break_even_orders_per_store_night"], mode="markers",
                            name="Break-even", marker=dict(symbol="line-ew", size=40, line=dict(width=3, color=RED)),
                            hovertemplate="%{x} break-even: %{y:.1f}<extra></extra>")
            show(layout(fig, "Orders per store-night vs break-even", yaxis_title="Orders per store-night"))


# --------------------------------------------------------------------------
# Page 3 - City x hour
# --------------------------------------------------------------------------
def page_city_hour():
    st.header("City x hour")
    filters_note("city", "weeks", "slot")
    ch = live("city_hour", C, w0, w1, S)
    if ch.empty:
        st.warning("No orders match these filters.")
        return
    measure = st.radio("Show", ["CM per order", "Orders", "Total CM"], horizontal=True, key="measure")
    col = {"CM per order": "cm_per_order", "Orders": "orders", "Total CM": "contribution_margin"}[measure]
    grid = ch.pivot(index="city", columns="ist_hour", values=col).reindex([c for c in d.CITIES if c in cities])
    if measure == "Orders":
        scale, mid = [[0, "#eaf3fd"], [1, "#0d4a91"]], None
    else:
        scale, mid = [[0, RED], [0.5, "#f3f3f3"], [1, BLUE]], 0
    text = grid.map(lambda v: "" if pd.isna(v) else (f"{v:,.0f}" if measure != "CM per order" else f"{v:,.1f}"))
    fig = go.Figure(go.Heatmap(z=grid.values, x=[f"{h:02d}" for h in grid.columns], y=grid.index, colorscale=scale,
                               zmid=mid, text=text.values, texttemplate="%{text}", xgap=2, ygap=2,
                               hovertemplate="%{y}, %{x}:00 IST<br>" + measure + ": %{z:,.2f}<extra></extra>"))
    show(layout(fig, f"{measure} by city and IST hour", height=360, xaxis_title="Hour (IST)"))
    st.caption("Red = losing money, blue = making money. Night hours are 00-03. The store-night cost is shared "
               "evenly across a night's orders, so it weighs on every night hour.")


# --------------------------------------------------------------------------
# Page 4 - Experiment
# --------------------------------------------------------------------------
def page_experiment():
    st.header("Free night delivery experiment")
    filters_note()
    st.caption("Randomised test: 42,000 customers, half given free night delivery from 28 Sep 2026. "
               "Analysed by assigned group (intention-to-treat) over weeks 9-16, all cities.")
    exp = d.experiment_headline()
    c = st.columns(3)
    c[0].metric("Lift in night orders per customer", pct(exp["lift"]),
                f"95% CI {pct(exp['lift_lo'])} to {pct(exp['lift_hi'])}", delta_color="off", delta_arrow="off")
    c[1].metric("Lift needed to break even", f"{exp['break_even_lift']:.1f}%")
    c[2].metric("Effect on night margin, 8 weeks", money(exp["net_night_margin_change"]))

    e = report(6, "effects")
    t = pd.DataFrame({"Metric": e["metric"],
                      "Free delivery": e["free_delivery"].map(lambda v: f"{v:,.4f}"),
                      "Control": e["control"].map(lambda v: f"{v:,.4f}"),
                      "Difference": e["difference"].map(lambda v: f"{v:+,.4f}"),
                      "95% CI": [f"{a:+,.4f} to {b:+,.4f}" for a, b in zip(e["diff_ci_low"], e["diff_ci_high"])],
                      "p-value": e["p_value"].map(lambda p: "< 0.0001" if p < 0.0001 else f"{p:.4f}"),
                      "Relative lift": e["relative_lift"].map(lambda v: pct(v))})
    st.dataframe(t, hide_index=True, width="stretch")

    wk = report(6, "weekly_effect")
    fig = go.Figure()
    fig.add_scatter(x=list(wk["week"]) + list(wk["week"][::-1]),
                    y=list(wk["lift_ci_high"] * 100) + list(wk["lift_ci_low"][::-1] * 100),
                    mode="lines", fill="toself", fillcolor="rgba(37,125,224,0.18)", line=dict(width=0), name="95% CI",
                    hoverinfo="skip")
    fig.add_scatter(x=wk["week"], y=wk["relative_lift"] * 100, mode="lines+markers", name="Lift",
                    line=dict(color=BLUE, width=2), marker=dict(size=8),
                    hovertemplate="Week %{x}: %{y:.1f}%<extra></extra>")
    fig.add_hline(y=0, line_color=INK_2, line_width=1)
    show(layout(fig, "Weekly lift in night orders: the novelty fades", yaxis_title="Lift vs control (%)",
                xaxis_title="Week"))

    eco = report(6, "offer_economics")
    eco["value"] = eco.apply(lambda r: f"{r['value']:,.2f}" if "(Rs)" in r["item"] or "(%)" in r["item"]
                             else f"{r['value']:,.4f}", axis=1)
    with st.expander("Offer economics and balance checks"):
        st.dataframe(eco.rename(columns={"item": "Item", "value": "Value"}), hide_index=True, width="stretch")
        st.dataframe(report(6, "balance"), hide_index=True, width="stretch")


# --------------------------------------------------------------------------
# Page 5 - Customers
# --------------------------------------------------------------------------
SEG_LABEL = {"0 never-night": "Never-night", "1 one-time": "One-time (1)", "2 occasional": "Occasional (2-3)",
             "3 regular": "Regular (4+)"}


def page_customers():
    st.header("Customers: habit, spillover and segments")
    filters_note("city")
    cust = report(7, "customer_table")
    cust = cust[cust["city"].isin(cities)]
    g = cust.groupby("segment")
    seg = pd.DataFrame({"Customers": g.size(), "Night orders": g["night_orders"].sum(),
                        "Day CM per customer": g["post_day_cm"].mean(),
                        "Night margin before store cost": g["night_var_margin"].mean(),
                        "Night CM per customer": g["night_cm"].mean()}).reindex(list(SEG_LABEL)).fillna(0)
    seg["Total CM per customer"] = seg["Day CM per customer"] + seg["Night CM per customer"]
    c = st.columns(3)
    nc = (cust["night_orders"] > 0).sum()
    c[0].metric("Night customers", d.indian(nc), f"{pct(nc / len(cust))} of customers", delta_color="off", delta_arrow="off")
    c[1].metric("Regulars' share of night orders",
                pct(seg.loc["3 regular", "Night orders"] / max(seg["Night orders"].sum(), 1)))
    pooled = report(7, "pooled_return_rate")
    c[2].metric("Come back in a later week", pct(pooled["pooled_active_share"].mean()),
                "all cities, weeks +1 to +7", delta_color="off", delta_arrow="off")

    fig = go.Figure()
    x = [SEG_LABEL[s] for s in seg.index]
    for colname, color in [("Day CM per customer", BLUE), ("Night margin before store cost", ORANGE)]:
        fig.add_bar(x=x, y=seg[colname], name=colname, marker_color=color,
                    hovertemplate="%{x}: ₹%{y:,.0f}<extra>" + colname + "</extra>")
    store = seg["Night CM per customer"] - seg["Night margin before store cost"]
    fig.add_bar(x=x, y=store, name="Share of store-night cost", marker_color=GREY,
                hovertemplate="%{x}: ₹%{y:,.0f}<extra>Store-night cost</extra>")
    top = seg[["Day CM per customer", "Night margin before store cost"]].max(axis=1) + 45
    fig.add_scatter(x=x, y=top, mode="text", showlegend=False, hoverinfo="skip",
                    text=seg["Total CM per customer"].map(lambda v: "Total CM " + money(v)),
                    textfont=dict(size=13, color=INK))
    fig.update_layout(barmode="group", bargap=0.25)
    show(layout(fig, "Margin per customer by night segment, 8 weeks since launch", height=420,
                yaxis_title="₹ per customer"))

    c1, c2 = st.columns(2)
    with c1:
        m = report(7, "cohort_matrix").set_index("cohort_week").drop(columns="0") * 100
        txt = m.map(lambda v: "" if pd.isna(v) else f"{v:.0f}%")
        fig = go.Figure(go.Heatmap(z=m.values, x=[f"+{k}" for k in m.columns], y=[f"Week {w}" for w in m.index],
                                   colorscale=[[0, "#eaf3fd"], [1, "#0d4a91"]], zmin=0, zmax=50, xgap=2, ygap=2,
                                   text=txt.values, texttemplate="%{text}",
                                   hovertemplate="%{y} cohort, %{x} weeks: %{z:.1f}%<extra></extra>"))
        fig.update_yaxes(autorange="reversed")
        show(layout(fig, "Share ordering at night again (all cities)", height=380,
                    xaxis_title="Weeks since first night order"))
    with c2:
        wk = report(7, "weekly_day_orders")
        n = {"night customer": int((report(7, "customer_table")["night_orders"] > 0).sum())}
        n["never-night"] = 42_000 - n["night customer"]
        fig = go.Figure()
        for t, col in [("night customer", BLUE), ("never-night", ORANGE)]:
            x = wk[wk["customer_type"] == t]
            fig.add_scatter(x=x["week"], y=x["day_orders"] / n[t], name=t.capitalize(), mode="lines+markers",
                            line=dict(color=col, width=2), hovertemplate="Week %{x}: %{y:.3f}<extra></extra>")
        fig.add_vline(x=8.5, line_dash="dash", line_color=INK_2)
        fig.update_yaxes(rangemode="tozero")
        show(layout(fig, "Day orders per customer per week (all cities)", height=380, xaxis_title="Week"))
    st.caption("No daytime spillover: night customers ordered by day just like everyone else, before and after launch "
               "(Stage 7 difference-in-differences, p = 0.09). The cohort chart and the day-orders chart use all cities.")


# --------------------------------------------------------------------------
# Page 6 - Forecast
# --------------------------------------------------------------------------
def page_forecast():
    st.header("Night demand forecast, weeks 17-20 (23 Nov - 20 Dec 2026)")
    filters_note("city")
    hist = report(8, "daily_city_history").groupby(["city", "week"])["night_orders"].sum().reset_index()
    fw = report(8, "forecast_weekly")
    tot = report(8, "forecast_4wk_totals")
    sel = [c for c in d.CITIES if c in cities]
    fig = make_subplots(rows=1, cols=len(sel), subplot_titles=sel, shared_yaxes=False)
    for i, city in enumerate(sel, start=1):
        h, f = hist[hist["city"] == city], fw[fw["city"] == city]
        fig.add_scatter(x=list(f["week"]) + list(f["week"][::-1]), y=list(f["high_95"]) + list(f["low_95"][::-1]),
                        mode="lines", fill="toself", fillcolor="rgba(37,125,224,0.18)", line=dict(width=0), name="95% range",
                        showlegend=i == 1, hoverinfo="skip", row=1, col=i)
        fig.add_scatter(x=h["week"], y=h["night_orders"], mode="lines+markers", name="Actual",
                        line=dict(color=INK, width=2), showlegend=i == 1, row=1, col=i,
                        hovertemplate="Week %{x}: %{y:,.0f}<extra>Actual</extra>")
        fig.add_scatter(x=[16] + list(f["week"]), y=[h["night_orders"].iloc[-1]] + list(f["forecast_orders"]),
                        mode="lines+markers", name="Forecast", line=dict(color=BLUE, width=2, dash="dash"),
                        showlegend=i == 1, row=1, col=i, hovertemplate="Week %{x}: %{y:,.0f}<extra>Forecast</extra>")
        fig.update_yaxes(rangemode="tozero", row=1, col=i)
    st.subheader("Night orders per week: actual and forecast")
    fig = layout(fig, None, height=380)
    fig.update_layout(margin=dict(t=40))
    show(fig)

    t = tot[tot["city"].isin(cities)]
    st.dataframe(pd.DataFrame({
        "City": t["city"], "Forecast orders (4 weeks)": t["forecast_orders_4wk"].map(d.indian),
        "95% range": [f"{d.indian(a)} - {d.indian(b)}" for a, b in zip(t["low_95"], t["high_95"])],
        "Orders per store-night": t["orders_per_store_night"].map("{:.1f}".format),
        "Break-even": t["break_even_per_store_night"].map("{:.1f}".format),
        "% of break-even": t["share_of_break_even"].map(pct),
        "Expected night CM": t["expected_night_cm_4wk"].map(money)}), hide_index=True, width="stretch")
    st.caption(f"Total for the selected cities: {d.indian(t['forecast_orders_4wk'].sum())} night orders, expected night CM "
               f"{money(t['expected_night_cm_4wk'].sum())}. Method chosen by backtest: average of the last 7 nights. "
               "Assumes nothing changes (same stores, prices and offer).")
    with st.expander("How the method was chosen (backtest)"):
        b = report(8, "backtest_summary")
        st.dataframe(pd.DataFrame({"Method": b["method"], "Daily WAPE": b["mean_wape"].map(lambda v: pct(v, 2)),
                                   "Bias": b["mean_bias"].map(lambda v: f"{v * 100:+.2f}%"),
                                   "Weekly error": b["mean_weekly_abs_pct_error"].map(lambda v: pct(v, 2)),
                                   "95% range caught actual": b["interval_coverage"].map(lambda v: pct(v, 0)),
                                   "Chosen": b["chosen"].map({True: "Yes", False: ""})}),
                     hide_index=True, width="stretch")



# ==========================================================================
# Stage 10 - Night Owl Decision Intelligence Engine (pages 7-11)
# ==========================================================================
REC_COLOR = {"SCALE": "#008a17", "OPTIMISE": BLUE, "INVESTIGATE": "#f2a600", "EXIT CANDIDATE": RED}


@st.cache_data
def engine_inputs():
    return eng.load_inputs(con().cursor())


@st.cache_data
def engine_recommendations():
    return eng.recommend(engine_inputs())


@st.cache_data
def engine_presets():
    return eng.run_presets(engine_inputs())


@st.cache_data
def engine_hours():
    return eng.hour_actions(con().cursor())


@st.cache_data
def engine_customer_value():
    return eng.customer_value()


def page_recommendations():
    st.header("City recommendations")
    filters_note("city")
    st.caption("Next 4 weeks (Stage 8 forecast). Rules are fixed in src/decision_engine.py and shown below; "
               "labels are inputs to a decision, not the decision.")
    rec = engine_recommendations()
    rec = rec[rec["city"].isin(cities)]
    cols = st.columns(max(len(rec), 1))
    for col, r in zip(cols, rec.itertuples()):
        with col:
            st.markdown(f"<div style='border-left:6px solid {REC_COLOR[r.recommendation]};padding:4px 10px'>"
                        f"<b>{r.city}</b><br><span style='font-size:1.3em;color:{REC_COLOR[r.recommendation]}'>"
                        f"<b>{r.recommendation}</b></span><br>{pct(r.share_of_break_even, 0)} of break-even</div>",
                        unsafe_allow_html=True)
            st.caption(r.reason.replace("Rs ", "₹"))
    with st.expander("The rules"):
        for k, v in eng.RULES.items():
            st.markdown(f"- **{k}**: {v}")

    st.subheader("City x night hour: keep or cut?")
    mode = st.radio("Store cost", ["Cost sheet: ₹2,300 per store-night, whatever the hours",
                                   "What-if: store cost falls in proportion to hours open"], key="cost_mode")
    by_hours = mode.startswith("What-if")
    h = engine_hours()
    h = h[h["city"].isin(cities)]
    val = "value_cost_by_hours" if by_hours else "value_cost_fixed"
    act = "action_cost_by_hours" if by_hours else "action_cost_fixed"
    grid = h.pivot(index="city", columns="ist_hour", values=val).reindex([c for c in d.CITIES if c in cities])
    lab = h.pivot(index="city", columns="ist_hour", values=act).reindex(grid.index)
    text = [[f"{lab.iloc[i, j]}<br>₹{grid.iloc[i, j]:,.0f}" for j in range(grid.shape[1])] for i in range(grid.shape[0])]
    lim = max(abs(grid.values).max(), 1)
    fig = go.Figure(go.Heatmap(z=grid.values, x=[f"{c:02d}:00" for c in grid.columns], y=grid.index,
                               colorscale=[[0, RED], [0.5, "#f3f3f3"], [1, BLUE]], zmin=-lim, zmax=lim,
                               text=text, texttemplate="%{text}", xgap=3, ygap=3,
                               hovertemplate="%{y} %{x}<br>Value per store-night ₹%{z:,.0f}<extra></extra>"))
    show(layout(fig, "Value of keeping each hour open, per store-night (₹)", height=320, xaxis_title="Hour (IST)"))
    st.caption("Value = orders in that hour per store-night × margin before store cost"
               + (" − ₹575 (a quarter of ₹2,300)." if by_hours else ". Under the cost sheet, closing an hour saves "
                  "nothing, so every hour that earns any margin is worth keeping.")
               + " Hours are not the problem: store-nights with too few orders are.")


def page_simulator():
    st.header("Operations simulator: next 4 weeks of night delivery")
    filters_note("city")
    inp = engine_inputs()
    st.caption("Start: the Stage 8 forecast with nothing changed. Blue labels = measured in this data. "
               "Orange labels = assumptions the data never tested; change them to see how much they matter.")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown(":blue[**Measured levers**]")
        offer = st.radio("Night delivery fee", ["current", "none", "all"], key="sim_offer",
                         format_func={"current": "Today: half free, half pay ₹25",
                                      "none": "Stop free delivery: everyone pays ₹25",
                                      "all": "Free night delivery for everyone"}.get)
        lift = st.radio("Free-delivery lift to use", ["late", "whole"], key="sim_lift",
                        format_func={"late": f"Recent (weeks 13-16): {inp['lift_late'].iloc[0]:.1%}",
                                     "whole": f"Whole test (weeks 9-16): {inp['lift_whole'].iloc[0]:.1%}"}.get)
    with c2:
        st.markdown(":orange[**Untested levers**]")
        stores = {c: st.slider(f"Night stores in {c}", 0, 4, 4, key=f"sim_st_{c}") for c in d.CITIES if c in cities}
        close_hour = st.select_slider("Night service ends at", options=[1, 2, 3, 4], value=4, key="sim_close",
                                      format_func=lambda h: f"{h:02d}:00")
    with c3:
        st.markdown(":orange[**Assumptions**]")
        retention = st.slider("Orders kept when a store closes (%)", 0, 100, 100, 5, key="sim_ret") / 100
        shift = st.slider("Orders from cut hours that move earlier (%)", 0, 100, 0, 5, key="sim_shift") / 100
        cost_mode = st.radio("Store cost when hours are cut", ["fixed", "by_hours"], key="sim_cost",
                             format_func={"fixed": "Unchanged (cost sheet)", "by_hours": "Falls pro rata (what-if)"}.get)
    sim = eng.simulate(inp, stores=stores, offer=offer, lift=lift, close_hour=close_hour, store_retention=retention,
                       hour_shift=shift, cost_mode=cost_mode)
    base = eng.simulate(inp)
    sim, base = sim[sim["city"].isin(cities)], base[base["city"].isin(cities)]
    k = st.columns(4)
    k[0].metric("Night CM, 4 weeks", money(sim["night_cm_4wk"].sum()),
                # ASCII "-" so Streamlit colours a fall red (it does not recognise the typographic minus)
                money(sim["night_cm_4wk"].sum() - base["night_cm_4wk"].sum()).replace("−", "-") + " vs today")
    k[1].metric("Night orders, 4 weeks", d.indian(sim["orders_4wk"].sum()),
                d.indian(sim["orders_4wk"].sum() - base["orders_4wk"].sum()) + " vs today", delta_color="off")
    k[2].metric("Store-nights", d.indian(sim["store_nights"].sum()))
    k[3].metric("Cities at or above break-even", f"{int((sim['night_cm_4wk'] >= 0).sum())} of {len(sim)}")
    if sim["busier_than_ever_observed"].any():
        busy = ", ".join(sim.loc[sim["busier_than_ever_observed"], "city"])
        st.warning(f"⚠ {busy}: stores would be busier on an average night than on the busiest night ever recorded. "
                   "The data cannot say whether riders and stores could handle that, or keep delivery times.")
    fig = go.Figure()
    fig.add_bar(x=base["city"], y=base["night_cm_4wk"], name="Today (nothing changes)", marker_color=GREY,
                hovertemplate="%{x}: ₹%{y:,.0f}<extra>Today</extra>")
    fig.add_bar(x=sim["city"], y=sim["night_cm_4wk"], name="This scenario", marker_color=BLUE,
                text=sim["night_cm_4wk"].map(money), textposition="outside",
                hovertemplate="%{x}: ₹%{y:,.0f}<extra>Scenario</extra>")
    fig.add_hline(y=0, line_color=INK_2, line_width=1)
    fig.update_layout(barmode="group")
    show(layout(fig, "Night contribution margin by city, next 4 weeks (₹)", height=380))
    st.dataframe(pd.DataFrame({
        "City": sim["city"], "Night stores": sim["night_stores"], "Orders (4 weeks)": sim["orders_4wk"].map(d.indian),
        "Orders per store-night": sim["orders_per_store_night"].map(lambda v: "–" if pd.isna(v) else f"{v:.1f}"),
        "Break-even": sim["break_even_per_store_night"].map(lambda v: "–" if pd.isna(v) else f"{v:.1f}"),
        "Margin per order before store cost": sim["margin_per_order_before_store_cost"].map(lambda v: money(v, 2)),
        "Night CM": sim["night_cm_4wk"].map(money)}), hide_index=True, width="stretch")
    with st.expander("Ready-made scenarios (all cities)"):
        pre = engine_presets()
        st.dataframe(pd.DataFrame({"Scenario": pre["scenario"], "Night CM, 4 weeks": pre["night_cm_4wk"].map(money),
                                   "Change vs today": pre["change_vs_nothing_changes"].map(money),
                                   "Stores busier than ever seen": pre["any_store_busier_than_observed"].map(
                                       {True: "⚠ yes", False: ""})}), hide_index=True, width="stretch")
    with st.expander("How the simulator works"):
        st.markdown(
            "- **Demand** starts from the Stage 8 forecast per city.\n"
            "- **Fee lever (measured):** free-delivery customers place more night orders (the lift you pick, from "
            "the randomised test). Stopping free delivery removes that lift from their orders and adds the ₹25 fee "
            "to their margin; free delivery for all adds the lift to control customers and removes their ₹25.\n"
            "- **Stores (untested):** fewer stores means fewer ₹2,300 costs; the orders of closed stores are kept "
            "at the % you choose.\n"
            "- **Hours (untested):** ending at 01:00-03:00 removes later orders (using each city's hour mix) unless "
            "you move some earlier. The cost sheet charges ₹2,300 per store-night, so by default closing earlier "
            "saves no store cost.\n"
            "- With every control at its default, the result equals the Stage 8 expected loss exactly (tested).")


def page_customer_value():
    st.header("Customer value: what night customers are worth")
    filters_note("city")
    v = engine_customer_value()
    v = v[v["city"].isin(cities)]
    seg_names = {"1 one-time": "One-time (1)", "2 occasional": "Occasional (2-3)", "3 regular": "Regular (4+)"}
    fig = go.Figure()
    for seg, color in zip(seg_names, [GREY, ORANGE, BLUE]):
        x = v[v["segment"] == seg]
        fig.add_bar(x=x["city"], y=x["night_margin_before_store_cost"], name=seg_names[seg], marker_color=color,
                    hovertemplate="%{x}: ₹%{y:,.0f}<extra>" + seg_names[seg] + "</extra>")
    fig.update_layout(barmode="stack")
    show(layout(fig, "Night margin before store cost by segment, 8 weeks (₹)", height=380))
    t = v.assign(segment=v["segment"].map(seg_names))
    st.dataframe(pd.DataFrame({
        "City": t["city"], "Segment": t["segment"], "Customers": t["customers"].map(d.indian),
        "Night orders": t["night_orders"].map(d.indian),
        "Night margin per customer (before store cost)": t["night_margin_per_customer"].map(lambda x: money(x, 0)),
        "Share of city's night margin": t["share_of_city_night_margin"].map(pct),
        "Day CM per customer": t["day_cm_per_customer"].map(money)}), hide_index=True, width="stretch")
    st.caption("Regulars (4+ night orders) bring most of the night margin. Day CM per customer is the same in every "
               "segment (Stage 7 found no daytime spillover), so stopping night delivery is not expected to cost day "
               "margin. That last point is an inference: the data never shows night delivery being switched off.")


def page_ask():
    st.header("Ask Night Owl")
    st.caption("Pick an approved question. Each one runs a fixed, tested SQL query on the read-only database; "
               "nothing typed here can change the data or run other SQL.")
    qs = eng.approved_questions()
    key = st.selectbox("Question", list(qs), format_func=lambda k: qs[k][0], key="ask_q")
    question, sql, takes_city = qs[key]
    city = st.selectbox("City", d.CITIES, key="ask_city") if takes_city else None
    res = eng.ask(con().cursor(), key, city)
    st.dataframe(res, hide_index=True, width="stretch")
    with st.expander("See the SQL"):
        st.code(sql, language="sql")


def page_scorecard():
    st.header("Executive scorecard")
    st.caption("All cities, since launch (weeks 9-16), plus the 4-week outlook. Filters do not apply.")
    k = kpis(tuple(d.CITIES), d.LAUNCH_WEEK, d.LAST_WEEK)
    exp = d.experiment_headline()
    pre = engine_presets().set_index("scenario")
    rec = engine_recommendations()
    st.error(f"**Verdict: night delivery as run today loses money.** {money(k['night_cm_total'])} in 8 weeks "
             f"({money(k['night_cm_per_order'], 2)} per order vs {money(k['day_cm_per_order'], 2)} by day); "
             f"{k['store_nights_losing']} of {k['store_nights']} store-nights lost money.")
    c = st.columns(4)
    c[0].metric("Orders per store-night", f"{k['avg_orders_per_store_night']:.1f}", "break-even about 49-51",
                delta_color="off", delta_arrow="off")
    c[1].metric("Free-delivery lift", pct(exp["lift"]), f"needs {exp['break_even_lift']:.0f}% to pay",
                delta_color="off", delta_arrow="off")
    c[2].metric("Daytime spillover", "None found", "Stage 7, p = 0.09", delta_color="off", delta_arrow="off")
    c[3].metric("Expected loss, next 4 weeks", money(pre.iloc[0]["night_cm_4wk"]))
    st.subheader("Per city")
    for r in rec.itertuples():
        st.markdown(f"<span style='color:{REC_COLOR[r.recommendation]}'><b>{r.city}: {r.recommendation}</b></span> "
                    f"({money(r.forecast_night_cm_4wk)} expected in the next 4 weeks). "
                    f"{r.reason.replace('Rs ', '₹')}", unsafe_allow_html=True)
    st.subheader("What the levers are worth (next 4 weeks, all cities)")
    sel = [s for s in pre.index if s[0] in "13789"]
    st.dataframe(pd.DataFrame({"Action": sel, "Night CM": [money(pre.loc[s, "night_cm_4wk"]) for s in sel],
                               "Change vs today": [money(pre.loc[s, "change_vs_nothing_changes"]) for s in sel]}),
                 hide_index=True, width="stretch")
    st.caption("Stopping free delivery is backed by a randomised test. Closing stores or hours is not: treat those "
               "figures as best cases to test in a pilot, not as forecasts.")


{PAGES[0]: page_overview, PAGES[1]: page_unit_economics, PAGES[2]: page_city_hour, PAGES[3]: page_experiment,
 PAGES[4]: page_customers, PAGES[5]: page_forecast, PAGES[6]: page_recommendations, PAGES[7]: page_simulator,
 PAGES[8]: page_customer_value, PAGES[9]: page_ask, PAGES[10]: page_scorecard}[page]()
st.divider()
st.caption("Sources: data/model/night_owl.duckdb (Stage 3), the verified results in reports/stage4-stage8 and the "
           "Stage 10 engine (src/decision_engine.py).")
