"""Section G: the decision simulator."""

import plotly.graph_objects as go
import streamlit as st

import data as D
import simulator as S
import theme as T
from theme import inr, lakh, num, pct

CUSTOM = S.CUSTOM
KEYS = {  # widget key -> Scenario field
    "sim_offer": "offer", "sim_fee": "fee", "sim_lift": "lift", "sim_ret": "store_retention",
    "sim_close": "close_hour", "sim_hshift": "hour_shift", "sim_cbh": "cost_by_hours", "sim_nights": "nights_per_week",
    "sim_nshift": "night_shift", "sim_demand": "demand_change", "sim_store_cost": "store_cost_per_night",
}
STORE_KEY = "sim_stores_{}"


def _ui_values(sc):
    """Scenario -> widget values (percentages shown as whole numbers)."""
    v = {k: getattr(sc, f) for k, f in KEYS.items()}
    for k in ("sim_ret", "sim_hshift", "sim_nshift", "sim_demand"):
        v[k] = round(v[k] * 100)
    for c in D.CITIES:
        v[STORE_KEY.format(c)] = int(sc.stores[c])
    v["sim_rider_on"], v["sim_pack_on"] = sc.rider_per_order is not None, sc.packaging_per_order is not None
    return v


def _load(sc):
    for k, val in _ui_values(sc).items():
        st.session_state[k] = val
        st.session_state["keep_" + k] = val


def _on_preset():
    name = st.session_state.sim_preset
    st.session_state.keep_sim_preset = name
    if name != CUSTOM:
        _load(S.preset(name))


def _restore():
    defaults = _ui_values(S.Scenario())
    defaults.update({"sim_rider": 58.0, "sim_pack": 7.0, "sim_preset": list(S.PRESETS)[0],
                     "sim_fp_period": "recent", "sim_fp_fee": "observed"})
    for k, val in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = st.session_state.get("keep_" + k, val)


def _keep():
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and k.startswith("sim_"):
            st.session_state["keep_" + k] = st.session_state[k]
    # once a lever moves away from the chosen preset, call it custom
    name = st.session_state.sim_preset
    if name != CUSTOM:
        want = _ui_values(S.preset(name))
        if any(st.session_state[k] != v for k, v in want.items()):
            st.session_state.keep_sim_preset = CUSTOM


def _scenario():
    return S.scenario_from_widgets(st.session_state)


def _assumptions(sc, inp):
    """Plain-language list of every assumption the current settings rely on."""
    out = []
    if sc.offer == "uniform" and sc.fee not in (0.0, 25.0):
        out.append(f"A ₹{sc.fee:.0f} fee was never tested. Demand is drawn on a straight line between the measured "
                   "₹0 and ₹25 results.")
    if sc.offer != "current":
        out.append(f"The free-delivery lift is the {'recent (weeks 13–16)' if sc.lift == 'late' else 'whole-test (weeks 9–16)'} "
                   f"measured value, {pct(float(inp['lift_' + sc.lift].iloc[0]))}, applied to the Stage 8 forecast.")
    if any(0 < k < 4 for k in sc.stores.values()):
        out.append(f"Closing stores: the remaining stores keep {pct(sc.store_retention, 0)} of the closed stores' "
                   "orders. Never tested.")
    if any(k == 0 for k in sc.stores.values()):
        out.append("A city with 0 stores has no night orders and no store cost.")
    if sc.close_hour < 4:
        out.append(f"Closing at {sc.close_hour:02d}:00 loses the later hours' orders (measured hour shares); "
                   f"{pct(sc.hour_shift, 0)} of them move earlier (assumption).")
        out.append("Store-night cost falls with the hours (what-if; the cost sheet says it does not)."
                   if sc.cost_by_hours else "Store-night cost stays ₹2,300 (cost sheet).")
    if sc.nights_per_week < 7:
        out.append(f"Running {sc.nights_per_week} nights a week: {pct(sc.night_shift, 0)} of the closed nights' orders "
                   "move to open nights. Never tested.")
    if sc.demand_change:
        out.append(f"Demand {pct(sc.demand_change, 0, sign=True)} versus the Stage 8 forecast: your assumption.")
    if sc.rider_per_order is not None:
        out.append(f"Rider cost {inr(sc.rider_per_order, 2)} per order instead of the measured cost.")
    if sc.packaging_per_order is not None:
        out.append(f"Packaging {inr(sc.packaging_per_order, 2)} per order instead of ₹7.")
    if sc.store_cost_per_night != 2300:
        out.append(f"Store-night cost {inr(sc.store_cost_per_night)} instead of the cost sheet's ₹2,300.")
    return out


def simulator():
    st.sidebar.html('<div class="no-kicker" style="margin-top:0">Filters</div><div class="no-note">The simulator '
                    'covers all four cities for weeks 17–20: 23 Nov – 20 Dec 2026, forecast from data up to 22 Nov 2026. '
                    'Its settings are on the page.</div>')
    T.masthead("Weeks 17–20 (23 Nov – 20 Dec 2026, forecast from data up to 22 Nov) · Stage 8 forecast, Stage 10 engine")
    T.kicker("G · Decision simulator")
    st.markdown("# What would make night delivery pay?")
    T.lede("Start from what was measured, change the levers, and see what weeks 17–20 (23 Nov – 20 Dec 2026) would "
           "have looked like, based on data up to 22 Nov 2026. "
           "Measured inputs, your assumptions and simulated results are kept apart and labelled.")
    inp, comps = D.engine_inputs(), D.components()
    sn = D.store_nights()
    base = S.simulate(inp, comps, S.Scenario())

    T.band("actual", "Actual · measured since launch")
    T.figures([
        ("Night orders, 8 weeks", num(sn["orders"].sum()), "28 Sep – 22 Nov 2026"),
        ("Night CM, 8 weeks", f"<span class='no-neg'>{lakh(sn['contribution_margin'].sum())}</span>",
         f"{num((sn['contribution_margin'] < 0).sum())} of {num(len(sn))} store-nights lost money"),
        ("Forecast night orders, weeks 17–20", num(base["orders"].sum()), "Stage 8, if nothing changes"),
        ("Forecast night CM, weeks 17–20", f"<span class='no-neg'>{lakh(base['contribution_margin'].sum())}</span>",
         "Stage 8, if nothing changes"),
    ])

    _restore()
    st.session_state.sim_preset = st.session_state.get("keep_sim_preset", st.session_state.sim_preset)
    left, right = st.columns([0.9, 1.35], gap="large")
    with left:
        T.band("assume", "Your assumptions")
        st.selectbox("Start from a scenario", list(S.PRESETS) + [CUSTOM], key="sim_preset", on_change=_on_preset,
                     help="The ten scenarios of the Stage 10 decision engine. Moving any lever makes it custom.")
        st.markdown("**Night stores per city** (today 4 each)")
        for c in D.CITIES:
            st.segmented_control(c, [0, 1, 2, 3, 4], key=STORE_KEY.format(c), width="stretch")
        st.slider("If stores close, share of their orders the remaining stores keep (%)", 0, 100, step=5,
                  key="sim_ret", help="Assumption. 100% = every customer orders from another store instead.")
        st.radio("Delivery fee", ["current", "uniform"], key="sim_offer", horizontal=True,
                 format_func={"current": "Today: half free, half ₹25", "uniform": "One fee for everyone"}.get)
        st.slider("Fee for everyone (₹)", 0, 25, step=1, key="sim_fee", disabled=st.session_state.sim_offer != "uniform",
                  help="Only ₹0 and ₹25 were tested; values in between are interpolated.")
        st.radio("Free-delivery lift to use", ["late", "whole"], key="sim_lift", horizontal=True,
                 format_func=lambda v: f"Recent, weeks 13–16 ({pct(float(inp['lift_late'].iloc[0]))})" if v == "late"
                 else f"Whole test, weeks 9–16 ({pct(float(inp['lift_whole'].iloc[0]))})",
                 help="Measured in the experiment. The lift faded, so the recent value is the default.")
        with st.expander("Hours, nights and demand"):
            st.select_slider("Night closes at (IST)", options=[1, 2, 3, 4], key="sim_close",
                             format_func=lambda h: f"{h:02d}:00" + (" (today)" if h == 4 else ""))
            st.slider("Share of lost late orders that move earlier (%)", 0, 100, step=5, key="sim_hshift")
            st.toggle("Store cost falls with fewer hours (what-if)", key="sim_cbh")
            st.slider("Nights open per week", 1, 7, key="sim_nights")
            st.slider("Share of closed nights' orders that move to open nights (%)", 0, 100, step=5, key="sim_nshift")
            st.slider("Demand vs forecast (%)", -30, 30, step=5, key="sim_demand")
        with st.expander("Costs"):
            st.toggle("Override rider cost (measured ₹58.00 per night order)", key="sim_rider_on")
            st.number_input("Rider cost per order (₹)", 0.0, 200.0, step=1.0, key="sim_rider",
                            disabled=not st.session_state.sim_rider_on)
            st.toggle("Override packaging (measured ₹7.00 per order)", key="sim_pack_on")
            st.number_input("Packaging per order (₹)", 0.0, 50.0, step=0.5, key="sim_pack",
                            disabled=not st.session_state.sim_pack_on)
            st.number_input("Store-night cost (₹)", 0.0, 10000.0, step=100.0, key="sim_store_cost",
                            help="Cost sheet: ₹2,300 per store per night.")
    _keep()
    sc = _scenario()
    res = S.simulate(inp, comps, sc)
    tot = res[["orders", "net_revenue", "rider_cost", "packaging_cost", "refund_loss", "store_cost",
               "contribution_margin", "store_nights"]].sum()
    delta = tot["contribution_margin"] - base["contribution_margin"].sum()

    with right:
        T.band("sim", "Simulated · 23 Nov – 20 Dec 2026")
        open_ = res[res.night_stores > 0]
        m_per = open_["margin_before_store_cost"].sum() / open_["orders"].sum() if open_["orders"].sum() else float("nan")
        per_sn = tot["orders"] / tot["store_nights"] if tot["store_nights"] else float("nan")
        T.figures([
            ("Night orders", num(tot["orders"]), f"{num(tot['orders'] - base['orders'].sum())} vs forecast"
             if round(tot["orders"] - base["orders"].sum()) else "same as forecast"),
            ("Net revenue", lakh(tot["net_revenue"]), "goods margin + fees"),
            ("Rider + packaging", lakh(tot["rider_cost"] + tot["packaging_cost"]), f"refund loss {inr(tot['refund_loss'])}"),
            ("Store cost", lakh(tot["store_cost"]), f"{num(tot['store_nights'])} store-nights"),
        ])
        T.figures([
            ("Night contribution margin", f"<span class='{'no-neg' if tot['contribution_margin'] < 0 else 'no-pos'}'>"
             f"{lakh(tot['contribution_margin'], sign=True)}</span>", "4 weeks, all cities"),
            ("Change vs nothing changes", f"<span class='{'no-neg' if delta < -0.5 else 'no-pos' if delta > 0.5 else ''}'>{lakh(delta, sign=True)}</span>",
             f"baseline {lakh(base['contribution_margin'].sum())}"),
            ("Orders per store-night", "n/a" if per_sn != per_sn else f"{per_sn:.1f}",
             "open stores only" if tot["store_nights"] else "no stores open"),
            ("Break-even per store-night", "n/a" if m_per != m_per or m_per <= 0 else
             f"{(res['cost_per_store_night'].iloc[0]) / m_per:.1f}", f"margin {inr(m_per, 2)} per order before store cost"
             if m_per == m_per else ""),
        ])
        if res["beyond_observed"].any():
            cities = ", ".join(res.loc[res.beyond_observed, "city"])
            st.warning(f"{cities}: stores would need to be busier than on any night so far. The data cannot say "
                       "whether that is possible, so read this result as a best case.")

        st.markdown("### Night CM by city: nothing changes vs your scenario")
        fig = go.Figure()
        fig.add_bar(y=base.city, x=base.contribution_margin, orientation="h", name="Nothing changes (forecast)",
                    marker_color=T.DAY, hovertemplate="%{y}<br>₹%{x:,.0f}<extra>Nothing changes</extra>")
        fig.add_bar(y=res.city, x=res.contribution_margin, orientation="h", name="Your scenario",
                    marker_color=[T.LOSS if v < 0 else T.ACCENT for v in res.contribution_margin],
                    hovertemplate="%{y}<br>₹%{x:,.0f}<extra>Your scenario</extra>")
        fig.add_vline(x=0, line_width=1, line_color=T.INK, opacity=0.55)
        T.chart(fig, 280, barmode="group", yaxis=dict(autorange="reversed", showgrid=False),
                xaxis=dict(title="Night contribution margin, 4 weeks", tickprefix="₹"), bargap=0.28, bargroupgap=0.05,
                margin=dict(l=8, r=60, t=36, b=8))
        T.note("Grey = Stage 8 forecast with today's setup. Coloured = your scenario (red where the city loses money).")

        st.markdown("### Orders per store-night vs what is needed")
        r = res[res.night_stores > 0]
        fig = go.Figure()
        for _, x in r.iterrows():
            fig.add_shape(type="line", x0=x.orders_per_store_night, x1=x.break_even_per_store_night, y0=x.city,
                          y1=x.city, line=dict(color=T.RULE, width=2))
        fig.add_scatter(x=r.busiest_ever, y=r.city, mode="markers", name="Busiest night so far",
                        marker=dict(symbol="diamond-open", size=11, color=T.MUTED, line=dict(width=1.5)),
                        hovertemplate="%{y}<br>busiest store-night so far: %{x:.0f} orders<extra></extra>")
        fig.add_scatter(x=r.break_even_per_store_night, y=r.city, mode="markers", name="Break-even",
                        marker=dict(symbol="line-ns-open", size=16, color=T.INK, line=dict(width=2)),
                        hovertemplate="%{y}<br>break-even %{x:.1f} orders<extra></extra>")
        fig.add_scatter(x=r.orders_per_store_night, y=r.city, mode="markers", name="Scenario",
                        marker=dict(size=12, color=[T.CITY[c] for c in r.city], line=dict(color=T.PAPER, width=2)),
                        hovertemplate="%{y}<br>%{x:.1f} orders per store-night<extra></extra>")
        T.chart(fig, 240, xaxis=dict(title="Orders per store-night", rangemode="tozero"),
                yaxis=dict(autorange="reversed", showgrid=False))

    st.markdown("### City detail, weeks 17–20 (23 Nov – 20 Dec 2026)")
    rows = []
    for _, x in res.iterrows():
        rows.append([f"<b>{x.city}</b>", num(x.night_stores), num(x.orders), inr(x.net_revenue), inr(x.rider_cost),
                     inr(x.packaging_cost), inr(x.refund_loss), inr(x.store_cost),
                     f'<span class="{"no-neg" if x.contribution_margin < 0 else ""}">{inr(x.contribution_margin)}</span>',
                     "–" if x.orders_per_store_night != x.orders_per_store_night else f"{x.orders_per_store_night:.1f}",
                     "–" if x.break_even_per_store_night != x.break_even_per_store_night else f"{x.break_even_per_store_night:.1f}"])
    T.table(rows, ["City", "Stores", "Orders", "Net revenue", "Rider", "Packaging", "Refund loss", "Store cost",
                   "Night CM", "Orders / store-night", "Break-even"], numeric=tuple(range(1, 11)))
    a = _assumptions(sc, inp)
    T.band("assume", "Assumptions in this result")
    if a:
        st.html('<ul class="no-note" style="margin-top:0.2rem">' + "".join(f"<li>{x}</li>" for x in a) + "</ul>")
    else:
        T.note("None beyond the measured inputs: this is the Stage 8 forecast with the measured costs.")
    T.note("Measured inputs: Stage 8 forecast of night orders per city; free-delivery share of night orders, net "
           "revenue, rider, packaging and refund loss per order for each experiment group since launch; the "
           "free-delivery lift from the experiment; ₹2,300 per store-night. Not modelled: any effect of the levers "
           "on delivery times, refunds or day orders, because none was measured.")

    forecast_section()
    flip_point_section(sc, inp)


def forecast_section():
    st.markdown("## The forecast the simulator starts from")
    T.lede("Night orders per week: actual for weeks 9–16, then the Stage 8 forecast for weeks 17–20 "
           "(23 Nov – 20 Dec 2026, based on data up to 22 Nov 2026), with its 95% interval.")
    act = D.daily(slots=("night",)).groupby(["city", "week"])["orders"].sum().reset_index()
    fc = D.report(8, "forecast_weekly")
    fig = go.Figure()
    for c in D.CITIES:
        a, f = act[act.city == c], fc[fc.city == c]
        col = T.CITY[c]
        fig.add_scatter(x=list(f.week) + list(f.week[::-1]), y=list(f.high_95) + list(f.low_95[::-1]),
                        fill="toself", fillcolor=col, opacity=0.13, mode="lines", line=dict(width=0), hoverinfo="skip",
                        showlegend=False)
        fig.add_scatter(x=a.week, y=a.orders, mode="lines+markers", name=c, line=dict(color=col, width=2),
                        marker=dict(size=7), hovertemplate=c + " · week %{x}<br>%{y:,} night orders (actual)<extra></extra>")
        fig.add_scatter(x=[a.week.iloc[-1]] + list(f.week), y=[a.orders.iloc[-1]] + list(f.forecast_orders),
                        mode="lines", line=dict(color=col, width=2, dash="dot"), showlegend=False,
                        customdata=[[a.orders.iloc[-1], a.orders.iloc[-1]]] + f[["low_95", "high_95"]].values.tolist(),
                        hovertemplate=c + " · week %{x}<br>%{y:,.0f} forecast (95%: %{customdata[0]:,.0f}–"
                                          "%{customdata[1]:,.0f})<extra></extra>")
    fig.add_vrect(x0=16.5, x1=20.5, fillcolor=T.PANEL, opacity=0.5, line_width=0, layer="below")
    fig.add_annotation(x=18.5, y=1, yref="paper", text="Forecast", showarrow=False, yanchor="bottom",
                       font=dict(size=12, color=T.MUTED))
    T.chart(fig, 340, xaxis=dict(title="Week", dtick=1, range=[8.6, 20.6]),
            yaxis=dict(title="Night orders per week", rangemode="tozero"))
    tot = D.report(8, "forecast_4wk_totals")
    bt = D.report(8, "backtest_summary").query("chosen").iloc[0]
    T.note(f"Forecast method: {bt.method.lower()}, chosen by backtest (WAPE {pct(bt.mean_wape, 2)}). Weeks 17–20 total: "
           f"{num(tot.forecast_orders_4wk.sum())} night orders. Solid = actual, dotted = forecast, shading = 95% "
           "interval. A forecast, not an observed result.")


# ============================================================================ the Flip Point
FP_PERIOD = {"recent": "Weeks 13–16 (26 Oct – 22 Nov)", "since_launch": "Weeks 9–16 (since launch)"}
FP_FEE = {"observed": "As it ran: half the customers had free delivery", "uniform25": "₹25 fee for everyone"}


def _fp_pct(r):
    return "–" if r != r else "none needed" if r <= 0 else f"{r * 100:.0f}%"


def flip_point_section(sc, inp):
    st.markdown("## The Flip Point")
    T.lede("Don't guess which stores to close. Calculate what must be true for the decision to work: the share of a "
           "closed store's night orders that must move to the stores that stay open for the city to break even.")
    st.warning("**Demand transfer is unknown.** The model calculates the retention required for break-even; it does "
               "not predict how many customers will actually transfer to the remaining stores. Delivery-time effects, "
               "service coverage and rider-capacity effects from store consolidation are not established by the "
               "historical data.")
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.radio("Period the calculation uses", list(FP_PERIOD), key="sim_fp_period", format_func=FP_PERIOD.get,
                 help="Weeks 13–16 is after the free-delivery novelty faded, so it is the default.")
    with c2:
        lift = float(inp["lift_late"].iloc[0])
        st.radio("Delivery fee", list(FP_FEE), key="sim_fp_fee", format_func=FP_FEE.get,
                 help=f"₹25 for everyone uses the control group's margin per order and removes the measured recent "
                      f"lift ({pct(lift)}) from the free group's orders, as the simulator above does.")
    weeks = S.FLIP_PERIODS[st.session_state.sim_fp_period]
    fp = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=weeks, fee=st.session_state.sim_fp_fee,
                      lift=lift, store_cost=sc.store_cost_per_night, rider_per_order=sc.rider_per_order,
                      packaging_per_order=sc.packaging_per_order)
    closing = fp[fp.stores_closed > 0]
    nights = int(fp["nights"].iloc[0])
    T.note(f"Stores are kept busiest first (by night orders in the period). Break-even uses each city's margin per "
           f"order before store cost over the {nights} nights, the {inr(sc.store_cost_per_night)} store-night cost and "
           f"the cost settings above. Moved orders are assumed to earn the same margin as the city's other orders.")

    # ---- frontier: one small panel per city, bars = required transfer, line = 100% boundary
    from plotly.subplots import make_subplots
    cap = 1.25
    fig = make_subplots(rows=1, cols=4, shared_yaxes=True, subplot_titles=D.CITIES, horizontal_spacing=0.03)
    for i, c in enumerate(D.CITIES, start=1):
        x = closing[closing.city == c].sort_values("stores_kept")
        sel = sc.stores[c]
        ys, cols, txt, line = [], [], [], []
        for _, r in x.iterrows():
            v = r["required_transfer"]
            ys.append(min(max(v, 0), cap))
            cols.append(T.ACCENT if r["status"] == "Possible" else "#D99A8E" if r["status"] == "Not possible"
                        else T.CITY[c])
            txt.append("none" if r["status"] == "Already profitable" else
                       f"{v * 100:.0f}%" if v <= cap else f"{v * 100:.0f}% ↑")
            line.append(3 if r["stores_kept"] == sel else 0)
        fig.add_bar(x=[f"Keep {k}" for k in x.stores_kept], y=ys, marker_color=cols, text=txt, textposition="outside",
                    textfont=dict(size=11, color=T.INK), constraintext="none", cliponaxis=False, marker_line=dict(color=T.INK, width=line), showlegend=False,
                    customdata=x[["orders_closed", "break_even_per_store_night"]].values,
                    hovertemplate=c + " · %{x}<br>%{text} of the closed stores' orders must move<br>"
                                  "%{customdata[1]:.1f} orders per kept store-night needed<extra></extra>",
                    row=1, col=i)
        fig.add_hline(y=1, line_dash="dot", line_color=T.LOSS, line_width=1, row=1, col=i)
    fig.add_annotation(x=0, xref="paper", y=1, yref="y", text="100%: every closed-store order moves",
                       showarrow=False, xanchor="left", yshift=9, font=dict(size=11, color=T.LOSS))
    fig.update_yaxes(tickformat=".0%", range=[0, cap + 0.18])
    T.chart(fig, 330, bargap=0.35, margin=dict(l=8, r=8, t=40, b=8))
    T.note("Bar = share of the closed stores' orders that must move to the kept stores for the city's night margin to "
           "reach zero over the period. Green: possible (100% or less). Pink: not possible under these assumptions, "
           "because even every closed-store order would not be enough (bars above 125% are cut off, marked ↑). "
           "“none” means the kept stores already cover their cost without any transfer. The outlined bar is the "
           "store count set in the simulator.")

    # ---- table
    rows = []
    order = closing.assign(_c=closing.city.map(D.CITIES.index)).sort_values(["_c", "stores_kept"],
                                                                           ascending=[True, False])
    for _, r in order.iterrows():
        cm = S.flip_cm(r, sc.store_retention, sc.store_cost_per_night)
        above = r["break_even_per_store_night"] / r["max_orders_per_store_night"] - 1
        sim = (r.orders_kept + sc.store_retention * r.orders_closed) / (r.stores_kept * r.nights)
        rows.append([f"<b>{r.city}</b>", f"{r.stores_kept} of {r.stores_kept + r.stores_closed}",
                     num(r.orders_kept), num(r.orders_closed), inr(r.margin_per_order, 2),
                     f"{r.break_even_per_store_night:.1f}", f"<b>{_fp_pct(r.required_transfer)}</b>", r.status,
                     f"{r.max_orders_per_store_night:.0f}",
                     (f'<span class="no-neg">+{above * 100:.0f}%</span>' if above > 0 else "within"),
                     (f'<span class="no-neg">{sim:.1f} (+{(sim / r.max_orders_per_store_night - 1) * 100:.0f}%)</span>'
                      if sim > r.max_orders_per_store_night else f"{sim:.1f}"),
                     f'<span class="{T.money_class(cm)}">{inr(cm)}</span>'])
    T.table(rows, ["City", "Stores kept", "Orders, kept stores", "Orders, closed stores", "Margin / order",
                   "Orders per store-night to break even", "Required transfer", "Status",
                   "Busiest store-night so far", "Break-even vs busiest",
                   f"Orders per kept store-night if {pct(sc.store_retention, 0)} move",
                   f"Night CM if {pct(sc.store_retention, 0)} move"],
            numeric=(2, 3, 4, 5, 6, 8, 9, 10, 11))
    T.note(f"Orders and CM cover the {nights} nights of the chosen period. The last two columns use the simulator's "
           f"retention setting ({pct(sc.store_retention, 0)}), which is an assumption. Red figures are above "
           "the busiest store-night so far (% above it in brackets). “Busiest store-night so far” is an observed "
           "benchmark since launch, not a proven capacity limit.")

    # ---- capacity warning for the store counts set in the simulator
    warn = []
    for c in D.CITIES:
        k = sc.stores[c]
        r = closing[(closing.city == c) & (closing.stores_kept == k)]
        if r.empty:
            continue
        r = r.iloc[0]
        sim = (r.orders_kept + sc.store_retention * r.orders_closed) / (k * r.nights)
        need = r.break_even_per_store_night
        mx = r.max_orders_per_store_night
        if max(sim, need) > mx:
            warn.append(f"**{c}, {k} store{'s' if k > 1 else ''}:** average {r.avg_orders_per_store_night:.1f} orders "
                        f"per store-night in the period, busiest {mx:.0f}. Your retention setting gives {sim:.1f} per kept "
                        f"store-night ({(sim / mx - 1) * 100:+.0f}% vs the busiest) and break-even needs {need:.1f} "
                        f"({(need / mx - 1) * 100:+.0f}%).")
    if warn:
        st.warning("**Beyond anything observed.** " + " ".join(warn) + " The busiest store-night is an observed "
                   "benchmark, not a known capacity limit, but no store has handled this volume so far.")
