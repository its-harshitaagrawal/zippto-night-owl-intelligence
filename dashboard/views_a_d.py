"""Sections A-D: overview, night vs day, cities, store-nights."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import data as D
import filters as F
import theme as T
from theme import inr, lakh, num, pct


def _cls(v):
    return "no-neg" if v < 0 else ""


def _m(v, d=2):
    """Money with loss colouring, for HTML."""
    return f'<span class="{_cls(v)}">{inr(v, d)}</span>'


def _hline0(fig):
    fig.add_hline(y=0, line_width=1, line_color=T.INK, opacity=0.55)
    return fig


def _end_labels(fig, df, x, y, series, colors, fmt):
    """Direct labels at the right end of each line (identity is never colour alone)."""
    last = df.sort_values(x).groupby(series).tail(1)
    for _, r in last.iterrows():
        fig.add_annotation(x=r[x], y=r[y], text=f"{r[series]}  {fmt(r[y])}", showarrow=False, xanchor="left",
                           xshift=8, font=dict(size=12, color=T.INK))
    return fig


def _empty_night(f):
    st.info(f"There are no night orders in {f.period_label}. Night delivery started on 28 September 2026 "
            "(week 9). Choose a period that includes it.")
    st.stop()


# =============================================================================== A. Overview
OVERVIEW_FILTER_NOTE = ("This overview is fixed: all cities, since launch, both experiment groups. To filter by city, "
                        "period, experiment group or hour band, use the sidebar on <b>Night vs day</b>, <b>Cities</b> or "
                        "<b>Store-nights</b>; <b>Customers</b> has a filterable repeat rate, and <b>Ask the data</b> takes "
                        "filters in the question.")


def overview():
    st.sidebar.html(f'<div class="no-kicker" style="margin-top:0">Filters</div><div class="no-note">{OVERVIEW_FILTER_NOTE}</div>')
    T.masthead("Data 3 Aug – 22 Nov 2026 · night delivery launched 28 Sep 2026 · figures since launch unless stated")
    T.kicker("A · Executive overview")
    s = D.slot_totals()                                         # all cities, since launch, both groups
    n, d = s.loc["night"], s.loc["day"]
    sn = D.store_nights()
    per_sn = n["orders"] / len(sn)
    be = D.STORE_NIGHT_COST / n["margin_before_store_per_order"]
    all_orders = D.daily(d0=D.FIRST)["orders"].sum()
    q8 = D.report(5, "q08").iloc[0]
    rw = D.report(7, "repeat_windows").set_index("window_days")
    exp_net = D.offer_value("Net change, whole free-delivery group, 8 weeks (Rs)")

    st.markdown("# Night delivery adds orders, but loses money doing it")
    T.lede(f"Since launch, each delivered night order lost <b class='no-neg'>{inr(n['cm_per_order'], 2)}</b> after "
           f"its share of the fixed store cost, while each day order earned <b>{inr(d['cm_per_order'], 2)}</b>. "
           f"A night store needs about <b>{be:.0f} orders</b> a night to cover its {inr(D.STORE_NIGHT_COST)} cost; "
           f"it averaged <b>{per_sn:.1f}</b>. Free delivery added orders but cost more margin than it brought in.")
    T.note("<b>Where to filter:</b> " + OVERVIEW_FILTER_NOTE)

    T.figures([
        ("Delivered orders", num(all_orders), f"all 16 weeks · {num(s['orders'].sum())} since launch"),
        ("Net GMV since launch", T.crore(s["net_gmv"].sum()), "after discounts and refunds"),
        ("Night share of orders", pct(n["orders"] / s["orders"].sum(), 2), f"{num(n['orders'])} night orders"),
        ("Average order value", f"{inr(n['aov'])} / {inr(d['aov'])}", "night / day"),
    ])
    T.figures([
        ("Contribution margin per order", f"<span class='no-neg'>{inr(n['cm_per_order'], 2)}</span> / "
         f"{inr(d['cm_per_order'], 2)}", f"night / day · official formula {inr(n['cm_official_per_order'], 2)} / "
         f"{inr(d['cm_official_per_order'], 2)}"),
        ("Night repeat rate", pct(q8["repeat_rate_pct"] / 100, 2),
         f"{num(q8['repeat_customers'])} of {num(q8['night_customers'])} night customers ordered on 2+ nights"),
        ("On time", f"{pct(n['on_time_rate'])} / {pct(d['on_time_rate'])}", "night (15-min promise) / day (10-min)"),
        ("Free-delivery test, net effect", f"<span class='no-neg'>{lakh(exp_net)}</span>",
         "night margin over 8 weeks vs charging ₹25"),
    ])
    T.takeaway(f"<b>What to do.</b> Stop blanket free night delivery: it raised night orders per customer by "
               f"{pct(D.effect('Night orders per assigned user')['relative_lift'])} but would need "
               f"{pct(D.offer_value('Break-even lift in night orders needed to keep margin flat (%)') / 100)} to pay "
               f"for itself. Keep Bengaluru and Mumbai and fix their density; Gurugram and Hyderabad are far from "
               f"break-even even in the best tested case.", loss=False)

    c1, c2 = st.columns([1.25, 1], gap="large")
    with c1:
        st.markdown("### Night margin per order, by city and week")
        w = D.totals(D.daily(slots=("night",)), ["week", "city"]).reset_index()
        fig = go.Figure()
        for c in D.CITIES:
            x = w[w.city == c]
            fig.add_scatter(x=x.week, y=x.cm_per_order, name=c, mode="lines+markers",
                            line=dict(color=T.CITY[c], width=2), marker=dict(size=8),
                            hovertemplate=c + " · week %{x}<br>%{y:,.2f} ₹ per order<extra></extra>")
        _hline0(fig)
        _end_labels(fig, w, "week", "cm_per_order", "city", T.CITY, lambda v: inr(v, 0))
        T.chart(fig, 330, xaxis=dict(title="Week (9 = launch week)", tickvals=list(range(9, 17)), range=[8.7, 18.6]),
                yaxis=dict(title="₹ per night order", tickprefix="₹"), showlegend=True, hovermode="closest")
        T.note("Contribution margin after rider, packaging, refunds and each order's share of the "
               "₹2,300 store-night cost. Below the dark line, the city loses money on an average night order.")
    with c2:
        st.markdown("### Where a night order's money goes")
        _waterfall(n, "Night order, since launch")
        T.note(f"Average per delivered night order. The fixed store-night cost ({inr(n['store_per_order'], 2)} "
               f"per order) is the step that turns a positive margin into a loss; at {be:.0f} orders a night it "
               f"would fall to {inr(D.STORE_NIGHT_COST / be, 2)}.")

    st.markdown("### Recommendation by city")
    rec = D.recommendations().set_index("city").loc[D.CITIES]
    rows = []
    for c, r in rec.iterrows():
        rows.append([f"<b>{c}</b>", f'<span class="no-label">{r["recommendation"]}</span>',
                     pct(r["share_of_break_even"], 0), _m(r["forecast_night_cm_4wk"], 0),
                     str(r["reason"]).replace("Rs ", "₹")])
    T.table(rows, ["City", "Call", "Of break-even", "Night CM, 23 Nov – 20 Dec (forecast)", "Why"], numeric=(2, 3))
    T.note("Calls come from the Stage 10 decision rules (unchanged). EXIT CANDIDATE means a decision to take, "
           "not a decision taken. Forecast = Stage 8, weeks 17–20 (23 Nov – 20 Dec 2026, based on data up to "
           "22 Nov 2026), if nothing changes.")


def _waterfall(row, name, height=330):
    T.bridge([("Net revenue", row["net_revenue_per_order"], "start"),
              ("Rider", -row["rider_per_order"], "step"),
              ("Packaging", -row["packaging_per_order"], "step"),
              ("Refund<br>loss", -row["refund_loss_per_order"], "step"),
              ("Store-night<br>share", -row["store_per_order"], "step"),
              ("Contribution<br>margin", row["cm_per_order"], "total")], height)


# =============================================================================== B. Night vs day
def night_vs_day():
    f = F.sidebar(uses=("city", "period", "group", "band"),
                  note="This section always compares night with day, so the time-of-day filter is not used. "
                       "The hour-band filter applies to the hourly chart and the hour-band table, both by whole weeks. "
                       "The hour-band table follows the experiment-group filter; the hourly chart always shows both "
                       "groups.")
    F.require(f, ("cities", "groups"))
    T.masthead(f"{', '.join(f.cities) if len(f.cities) < 4 else 'All cities'} · {f.period_label}")
    T.kicker("B · Night vs day")
    s = D.slot_totals(cities=f.cities, d0=f.d0, d1=f.d1, groups=f.groups)
    n, d = s.loc["night"], s.loc["day"]
    st.markdown("# Smaller baskets, higher costs, a fixed bill")
    if not n["orders"] > 0:
        T.lede("No night orders in this period: night delivery started on 28 September 2026.")
    else:
        T.lede(f"A night basket is <b>{inr(d['aov'] - n['aov'])}</b> smaller than a day basket, a night rider costs "
               f"<b>{inr(n['rider_per_order'] - d['rider_per_order'], 2)}</b> more per order, and each night order "
               f"carries <b>{inr(n['store_per_order'], 2)}</b> of fixed store cost that day orders do not.")

    rows, spec = [], [
        ("Delivered orders", "orders", lambda v: num(v)),
        ("Share of orders", None, None),
        ("Net GMV", "net_gmv", lambda v: lakh(v)),
        ("Average order value (GMV per order)", "aov", lambda v: inr(v, 2)),
        ("Net revenue per order (goods margin + fee)", "net_revenue_per_order", lambda v: inr(v, 2)),
        ("Rider cost per order", "rider_per_order", lambda v: inr(v, 2)),
        ("Packaging per order", "packaging_per_order", lambda v: inr(v, 2)),
        ("Store-night cost per order", "store_per_order", lambda v: inr(v, 2)),
        ("Refund rate (refunded / GMV)", "refund_rate", lambda v: pct(v, 2)),
        ("Refund margin loss per order (22% of refund)", "refund_loss_per_order", lambda v: inr(v, 2)),
        ("Contribution margin per order", "cm_per_order", lambda v: _m(v, 2)),
        ("CM per order, official formula (no refund deduction)", "cm_official_per_order", lambda v: _m(v, 2)),
        ("On-time rate", "on_time_rate", lambda v: pct(v, 1)),
    ]
    tot = s["orders"].sum()
    for label, col, fmt in spec:
        if col is None:
            rows.append([label, pct(n["orders"] / tot, 2) if tot else "n/a", pct(d["orders"] / tot, 2) if tot else "n/a"])
        else:
            rows.append([label] + [fmt(v) if pd.notna(v) else "n/a" for v in (n[col], d[col])])
    c1, c2 = st.columns([1, 1.15], gap="large")
    with c1:
        st.markdown("### Side by side")
        T.table(rows, ["", "Night", "Day"], numeric=(1, 2))
        T.note("Night orders have a 15-minute delivery promise; day orders have a 10-minute delivery promise. "
               "So the on-time rates above measure different promises and should not be compared directly.")
        b = D.on_time_benchmark(cities=f.cities, groups=f.groups)
        if {"night", "day"} <= set(b.index):
            st.markdown("### Common 10-minute benchmark")
            T.table([["Delivered within its own promise", f"{pct(b.loc['night', 'on_time_rate'])} (15 min)",
                      f"{pct(b.loc['day', 'on_time_rate'])} (10 min)"],
                     ["<b>Delivered within 10 minutes</b>", f"<b>{pct(b.loc['night', 'within_10_rate'])}</b>",
                      f"<b>{pct(b.loc['day', 'within_10_rate'])}</b>"],
                     ["Average delivery time", f"{b.loc['night', 'avg_minutes']:.1f} min",
                      f"{b.loc['day', 'avg_minutes']:.1f} min"]],
                    ["Since launch", "Night", "Day"], numeric=(1, 2))
            T.note("A separate measure, not the approved on-time rate: the same 10-minute threshold for night and "
                   "day. Always since launch (28 Sep – 22 Nov); follows the city and group filters, not the period "
                   "filter. Source: reports/ontime/on_time_benchmark.csv.")
    with c2:
        st.markdown("### Orders by hour of day (IST)")
        w0, w1 = D.weeks_for(f.d0, f.d1)
        h = D.hourly(cities=f.cities, w0=w0, w1=w1)
        h = h[h["hour"].isin(f.hours)]
        hh = h.groupby(["hour", "slot"])["orders"].sum().reset_index()
        fig = go.Figure()
        for slot, col, name in [("night", T.NIGHT, "Night (00–04)"), ("day", T.DAY, "Day")]:
            x = hh[hh.slot == slot]
            fig.add_bar(x=x.hour, y=x.orders, name=name, marker_color=col,
                        hovertemplate="%{x}:00 IST<br>%{y:,} orders<extra>" + name + "</extra>")
        T.chart(fig, 300, xaxis=dict(title="Hour starting (IST)", dtick=2, range=[-0.6, 23.6]),
                yaxis=dict(title="Delivered orders"), bargap=0.15)
        T.note(f"Weeks {w0}–{w1}{' (whole weeks covering your dates)' if (f.d0, f.d1) != (F.week_start(w0), F.week_start(w1) + pd.Timedelta(days=6).to_pytimedelta()) else ''}"
               f". No orders at all between 04:00 and 06:00 IST. Both experiment groups."
               + ("" if len(f.bands) == len(F.BANDS) else f" Hour bands shown: {', '.join(f.bands)}."))

        st.markdown("### Margin per order, week by week")
        w = D.totals(D.daily(cities=f.cities, d0=f.d0, d1=f.d1, groups=f.groups), ["week", "slot"]).reset_index()
        fig = go.Figure()
        for slot, col, name in [("night", T.NIGHT, "Night"), ("day", T.DAY, "Day")]:
            x = w[w.slot == slot]
            fig.add_scatter(x=x.week, y=x.cm_per_order, name=name, mode="lines+markers",
                            line=dict(color=col, width=2), marker=dict(size=8),
                            hovertemplate=name + " · week %{x}<br>₹%{y:,.2f} per order<extra></extra>")
        _hline0(fig)
        T.chart(fig, 280, xaxis=dict(title="Week", dtick=1), yaxis=dict(title="₹ per order", tickprefix="₹"))
    _hour_band_table(f, *D.weeks_for(f.d0, f.d1))          # full width: 11 columns


def _hour_band_table(f, w0, w1):
    st.markdown("### By hour band (IST)")
    if not f.bands:
        T.note("Pick at least one hour band in the filters on the left.")
        return
    b = D.band_totals(cities=f.cities, w0=w0, w1=w1, bands=f.bands, groups=f.groups)
    allb = D.band_totals(cities=f.cities, w0=w0, w1=w1, groups=f.groups)
    total = allb["orders"].sum()
    rows = [[f'<b style="white-space:nowrap">{band}</b>', num(r["orders"]), pct(r["orders"] / total, 1) if total else "n/a",
             lakh(r["gmv"]), inr(r["aov"], 2) if r["orders"] else "n/a",
             inr(r["net_revenue_per_order"], 2) if r["orders"] else "n/a",
             inr(r["rider_per_order"], 2) if r["orders"] else "n/a", inr(r["store_per_order"], 2) if r["orders"] else "n/a",
             _m(r["cm_per_order"], 2) if r["orders"] else "n/a", _m(r["contribution_margin"], 0),
             pct(r["on_time_rate"], 1) if r["orders"] else "n/a"]
            for band, r in b.iterrows()]
    T.table(rows, ["Band", "Orders", "Share of orders", "GMV", "Order value", "Net revenue / order", "Rider / order",
                   "Store cost / order", "CM / order", "Total CM", "On time"], numeric=tuple(range(1, 11)))
    grp = "both experiment groups" if len(f.groups) == 2 else D.GROUP_LABEL[f.groups[0]] + " group only"
    T.note(f"Weeks {w0}–{w1}, {grp}, approved definitions (per-order values = band totals ÷ band "
           "orders). 00–02 and 02–04 are the night slot and carry the ₹2,300 store-night cost; day bands carry none. "
           "04–11 has no orders before 06:00. Share of orders is out of all five bands. GMV is before discounts and "
           "refunds. On time = delivered within the order's own promise (15 min at night, 10 min by day), so night and "
           "day rates measure different promises.")


# =============================================================================== C. Cities
def cities():
    f = F.sidebar(uses=("city", "period", "group"),
                  note="Night orders only. Orders per store-night always counts both experiment groups, "
                       "because stores serve everyone.")
    F.require(f, ("cities", "groups"))
    T.masthead(f"Night orders · {f.period_label}")
    T.kicker("C · City unit economics")
    t = D.totals(D.daily(cities=f.cities, d0=f.d0, d1=f.d1, slots=("night",), groups=f.groups), "city")
    t = t[t["orders"] > 0]
    if t.empty:
        _empty_night(f)
    t = t.reindex([c for c in D.CITIES if c in t.index])
    sn = D.store_nights(cities=f.cities, d0=f.d0, d1=f.d1)
    density = sn.groupby("city")["orders"].agg(["sum", "size"])
    t["orders_per_store_night"] = density["sum"] / density["size"]
    t["break_even"] = D.STORE_NIGHT_COST / t["margin_before_store_per_order"]
    worst, best = t["cm_per_order"].idxmin(), t["cm_per_order"].idxmax()

    st.markdown("# Every city makes about the same per order before the store bill")
    spread = t["margin_before_store_per_order"]
    T.lede(f"Before the fixed store cost, a night order earns <b>{inr(spread.min())}–{inr(spread.max())}</b> in every "
           f"city. What separates <b>{best}</b> from <b>{worst}</b> is volume: the same ₹2,300 a night is shared by "
           f"{t.loc[best, 'orders_per_store_night']:.1f} orders in {best} and "
           f"{t.loc[worst, 'orders_per_store_night']:.1f} in {worst}.")

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("### Margin per night order")
        x = t.sort_values("cm_per_order")
        fig = go.Figure(go.Bar(y=x.index, x=x.cm_per_order, orientation="h",
                               marker_color=[T.LOSS if v < 0 else T.ACCENT for v in x.cm_per_order],
                               text=[inr(v, 2) for v in x.cm_per_order], textposition="outside",
                               hovertemplate="%{y}<br>₹%{x:,.2f} per night order<extra></extra>"))
        fig.add_vline(x=0, line_width=1, line_color=T.INK, opacity=0.55)
        lo = min(0, x.cm_per_order.min()) * 1.3 - 5
        hi = max(0, x.cm_per_order.max()) * 1.3 + 5
        T.chart(fig, 260, xaxis=dict(title="Contribution margin, ₹ per night order", tickprefix="₹", range=[lo, hi]),
                showlegend=False)
    with c2:
        st.markdown("### Margin before store cost vs store cost per order")
        x = t.sort_values("cm_per_order")
        fig = go.Figure()
        fig.add_bar(y=x.index, x=x.store_per_order, orientation="h", name="Store-night cost per order",
                    marker_color="#C98B80", hovertemplate="%{y}<br>₹%{x:,.2f} store cost per order<extra></extra>")
        fig.add_bar(y=x.index, x=x.margin_before_store_per_order, orientation="h", name="Margin before store cost",
                    marker_color=T.ACCENT, hovertemplate="%{y}<br>₹%{x:,.2f} margin per order<extra></extra>")
        T.chart(fig, 260, barmode="group", xaxis=dict(title="₹ per night order", tickprefix="₹"), bargap=0.3,
                legend=dict(traceorder="reversed"),
                bargroupgap=0.08)
    T.takeaway(f"<b>The loss is a density problem, not a pricing or basket problem.</b> A {worst} store would need "
               f"{t.loc[worst, 'break_even']:.0f} orders a night to break even and averages "
               f"{t.loc[worst, 'orders_per_store_night']:.1f}.", loss=True)

    st.markdown("### City detail")
    rows = []
    for c, r in t.iterrows():
        rows.append([f"<b>{c}</b>", num(r["orders"]), lakh(r["net_gmv"]), inr(r["net_revenue_per_order"], 2),
                     inr(r["rider_per_order"], 2), inr(r["packaging_per_order"], 2), inr(r["refund_loss_per_order"], 2),
                     inr(r["store_per_order"], 2), _m(r["cm_per_order"], 2), _m(r["contribution_margin"], 0),
                     f"{r['orders_per_store_night']:.1f}", f"{r['break_even']:.1f}"])
    T.table(rows, ["City", "Night orders", "Net GMV", "Net revenue / order", "Rider", "Packaging", "Refund loss",
                   "Store cost", "CM / order", "Total CM", "Orders / store-night", "Break-even"],
            numeric=tuple(range(1, 12)))
    T.note("Per-order columns are totals divided by orders (never an average of averages). Refund loss = 22% "
           "of the refunded amount, attributed to the original order's night. Break-even = ₹2,300 ÷ margin "
           "before store cost per order.")


# =============================================================================== D. Store-nights
def store_nights():
    f = F.sidebar(uses=("city", "period"),
                  note="Store-nights have no day part and no experiment split (a store serves both groups).")
    F.require(f, ("cities",))
    T.masthead(f"Night stores · {f.period_label}")
    T.kicker("D · Store-night profitability")
    sn = D.store_nights(cities=f.cities, d0=f.d0, d1=f.d1)
    if sn.empty:
        _empty_night(f)
    losing = (sn["contribution_margin"] < 0).sum()
    m_per = sn["margin_before_store_cost"].sum() / sn["orders"].sum()
    be = D.STORE_NIGHT_COST / m_per
    avg = sn["orders"].mean()

    st.markdown(f"# {pct(losing / len(sn), 0)} of store-nights lose money")
    T.lede(f"Each night store costs a flat <b>{inr(D.STORE_NIGHT_COST)}</b> to open, however busy it is. At "
           f"{inr(m_per, 2)} margin per order before that cost, a store needs <b>{be:.1f}</b> orders to break "
           f"even. The average store-night had <b>{avg:.1f}</b>.")
    T.figures([
        ("Store-nights", num(len(sn)), f"{sn['store_id'].nunique()} stores × {sn['date'].nunique()} nights"),
        ("Losing store-nights", num(losing), pct(losing / len(sn), 1) + " of them"),
        ("Fixed cost", inr(D.STORE_NIGHT_COST), "per store per night (cost sheet)"),
        ("Orders per store-night", f"{avg:.1f}", f"break-even {be:.1f} · busiest {sn['orders'].max():.0f}"),
        ("Night CM, these store-nights", f"<span class='{_cls(sn['contribution_margin'].sum())}'>"
         f"{lakh(sn['contribution_margin'].sum())}</span>", f"store cost {lakh(sn['store_night_cost'].sum())}"),
    ])

    st.markdown("### Every store, every night")
    piv = sn.pivot_table(index="store_id", columns="date", values="contribution_margin")
    cnt = sn.pivot_table(index="store_id", columns="date", values="orders")
    order = sn.groupby("store_id")["contribution_margin"].sum().sort_values().index
    piv, cnt = piv.loc[order], cnt.loc[order]
    city_of = sn.drop_duplicates("store_id").set_index("store_id")["city"]
    lim = float(np.nanmax(np.abs(piv.values)))
    fig = go.Figure(go.Heatmap(
        z=piv.values, x=[d.strftime("%d %b") for d in piv.columns], y=[f"{s} · {city_of[s]}" for s in piv.index],
        customdata=cnt.values, colorscale=T.DIVERGING, zmid=0, zmin=-lim, zmax=lim, xgap=1, ygap=1,
        colorbar=dict(title=dict(text="CM", side="top"), thickness=10, len=0.8, outlinewidth=0,
                      tickvals=[-2000, -1000, 0, 1000, 2000], ticktext=["−₹2,000", "−₹1,000", "₹0", "₹1,000", "₹2,000"]),
        hovertemplate="%{y}<br>%{x}<br>%{customdata} orders · CM ₹%{z:,.0f}<extra></extra>"))
    T.chart(fig, max(300, 26 * len(piv) + 90), xaxis=dict(showgrid=False, tickangle=0, nticks=10),
            yaxis=dict(showgrid=False, autorange="reversed", tickfont=dict(size=11)))
    T.note("Red = the store lost money that night, teal = it made money; the colour scale is centred on ₹0. "
           "Stores are sorted from biggest total loss (top) to smallest.")

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("### Actual orders vs break-even, by store")
        g = sn.groupby(["store_id", "city"]).agg(orders=("orders", "sum"), nights=("orders", "size"),
                                                  margin=("margin_before_store_cost", "sum")).reset_index()
        g["avg"] = g["orders"] / g["nights"]
        g["be"] = D.STORE_NIGHT_COST / (g["margin"] / g["orders"])
        g = g.sort_values("avg")
        fig = go.Figure()
        for _, r in g.iterrows():
            fig.add_shape(type="line", x0=r["avg"], x1=r["be"], y0=r["store_id"], y1=r["store_id"],
                          line=dict(color=T.RULE, width=2))
        fig.add_scatter(x=g["be"], y=g["store_id"], mode="markers", name="Break-even",
                        marker=dict(symbol="line-ns-open", size=14, color=T.INK, line=dict(width=2)),
                        hovertemplate="%{y}<br>break-even %{x:.1f} orders<extra></extra>")
        fig.add_scatter(x=g["avg"], y=g["store_id"], mode="markers", name="Actual average", showlegend=False,
                        marker=dict(size=10, color=[T.CITY[c] for c in g["city"]], line=dict(color=T.PAPER, width=2)),
                        customdata=g["city"], hovertemplate="%{y} · %{customdata}<br>%{x:.1f} orders a night<extra></extra>")
        T.chart(fig, max(300, 24 * len(g) + 80), xaxis=dict(title="Orders per store-night", rangemode="tozero"),
                yaxis=dict(showgrid=False, tickfont=dict(size=11)))
        T.note("Dot = the store's actual average orders per night; dash = its break-even. Dot colour = city (Bengaluru teal, Mumbai blue, Gurugram amber, Hyderabad plum). No store reaches "
               "its break-even line on average." if (g["avg"] < g["be"]).all() else
               "Dot colour = city (Bengaluru teal, Mumbai blue, Gurugram amber, Hyderabad plum).")
    with c2:
        st.markdown("### How store-nights are spread")
        fig = go.Figure()
        neg, pos = sn[sn.contribution_margin < 0], sn[sn.contribution_margin >= 0]
        bins = dict(start=-2500, end=2500, size=100)
        fig.add_histogram(x=neg.contribution_margin, xbins=bins, name="Lost money", marker_color=T.LOSS,
                          hovertemplate="CM ₹%{x}<br>%{y} store-nights<extra></extra>")
        fig.add_histogram(x=pos.contribution_margin, xbins=bins, name="Made money", marker_color=T.ACCENT,
                          hovertemplate="CM ₹%{x}<br>%{y} store-nights<extra></extra>")
        fig.add_vline(x=0, line_width=1, line_color=T.INK, opacity=0.55)
        T.chart(fig, 320, barmode="overlay", bargap=0.08, xaxis=dict(title="Contribution margin per store-night",
                tickprefix="₹"), yaxis=dict(title="Store-nights"))
        st.markdown("### Stores")
        rows = [[f"{r.store_id}", r.city, num(r.nights), f"{r.avg:.1f}", f"{r.be:.1f}",
                 num((sn[sn.store_id == r.store_id].contribution_margin < 0).sum())]
                for r in g.sort_values("avg", ascending=False).itertuples()]
        T.table(rows, ["Store", "City", "Nights", "Avg orders", "Break-even", "Losing nights"], numeric=(2, 3, 4, 5))

    _drill_down(sn)


def _drill_down(sn):
    """City -> store -> store-night, from the same filtered store-night table."""
    st.markdown("### Drill down: city → store → night")
    T.lede("Pick a city, then one of its stores, then one night, to see where that night's money went.")
    cities = [c for c in D.CITIES if c in set(sn.city)]
    c1, c2, c3 = st.columns(3, gap="medium")
    with c1:
        city = st.selectbox("City", cities, key="dd_city")
    cs = sn[sn.city == city]
    by_store = cs.groupby("store_id").agg(orders=("orders", "sum"), nights=("orders", "size"),
                                          cm=("contribution_margin", "sum"),
                                          margin=("margin_before_store_cost", "sum"))
    by_store = by_store.sort_values("cm")
    with c2:
        store = st.selectbox("Store", list(by_store.index), key="dd_store",
                             format_func=lambda s: f"{s} · {by_store.loc[s, 'nights']} nights · CM "
                                                   f"{inr(by_store.loc[s, 'cm'])}")
    ss = cs[cs.store_id == store].sort_values("date")
    with c3:
        dates = list(ss.date)
        night = st.selectbox("Night", dates, index=len(dates) - 1, key="dd_night",
                             format_func=lambda d: f"{d:%a %d %b} · {ss.loc[ss.date == d, 'orders'].iloc[0]} orders")

    # level 1: the city's stores
    T.table([[f"<b>{s}</b>" if s == store else s, num(r.nights), num(r.orders), f"{r.orders / r.nights:.1f}",
              f"{D.STORE_NIGHT_COST / (r.margin / r.orders):.1f}",
              f'<span class="{_cls(r.cm)}">{inr(r.cm)}</span>']
             for s, r in by_store.iterrows()],
            [f"{city} stores", "Nights", "Orders", "Orders per night", "Break-even orders", "Night CM"],
            numeric=(1, 2, 3, 4, 5))

    # level 2: the store, night by night
    m = ss.margin_before_store_cost.sum() / ss.orders.sum()
    be = D.STORE_NIGHT_COST / m
    fig = go.Figure()
    fig.add_bar(x=ss.date, y=ss.contribution_margin,
                marker_color=[T.LOSS if v < 0 else T.ACCENT for v in ss.contribution_margin],
                marker_line=dict(color=T.INK, width=[2 if d == night else 0 for d in ss.date]),
                customdata=ss.orders, hovertemplate="%{x|%a %d %b}<br>%{customdata} orders · CM ₹%{y:,.0f}<extra></extra>")
    _hline0(fig)
    st.markdown(f"### {store}, night by night")
    T.chart(fig, 260, showlegend=False, bargap=0.2, yaxis=dict(title="Night CM", tickprefix="₹"),
            xaxis=dict(showgrid=False))
    lost = (ss.contribution_margin < 0).sum()
    T.note(f"{store} lost money on {lost} of its {len(ss)} nights in this period. At {inr(m, 2)} margin per order "
           f"before the store cost, it needs {be:.1f} orders a night to break even; it averaged "
           f"{ss.orders.mean():.1f} (busiest {ss.orders.max()}). The outlined bar is the night you picked.")

    # level 3: one store-night, rupee by rupee
    r = ss[ss.date == night].iloc[0]
    st.markdown(f"### {store}, {night:%A %d %b %Y}: {r.orders} orders")
    T.bridge([("Net revenue", r.net_revenue, "start"), ("Rider", -r.rider_cost, "step"),
              ("Packaging", -r.packaging_cost, "step"), ("Refund<br>loss", -r.refund_margin_loss, "step"),
              ("Store-night<br>cost", -r.store_night_cost, "step"),
              ("Contribution<br>margin", r.contribution_margin, "total")], 320, ytitle="₹ this night", text_d=0)
    T.note("Totals for the whole store-night, from the aggregated public file (no order-level data). Net revenue "
           "is goods margin plus delivery fee; refund loss is 22% of refunds; the store-night cost is the flat "
           f"{inr(D.STORE_NIGHT_COST)} from the cost sheet.")
