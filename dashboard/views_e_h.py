"""Sections E, F and the methods page: customers, the free-delivery experiment, methods & data."""
import json
from datetime import timedelta

import plotly.graph_objects as go
import streamlit as st

import data as D
import filters as F
import theme as T
from theme import inr, lakh, num, pct

FIXED_NOTE = ("These results come from customer-level analysis that stays private; only its aggregated results are "
              "published, so the filters do not apply to this section. All cities, since launch.")


def _fixed_sidebar():
    st.sidebar.html(f'<div class="no-kicker" style="margin-top:0">Filters</div><div class="no-note">{FIXED_NOTE}</div>')


def _v(x):
    """Balance-table value: numbers formatted, text kept."""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    return num(f) if f >= 1000 else f"{f:.2f}" if f >= 10 else f"{f:.3f}"


def _p(p):
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}" if p < 0.1 else f"p = {p:.2f}"


def _repeat_weeks(f):
    """Whole weeks for the selected period, or (None, reason). Never swaps in a different period."""
    w0, w1 = D.weeks_for(f.d0, f.d1)
    whole = f.d0 == F.week_start(w0) and f.d1 == F.week_start(w1) + timedelta(days=6)
    if not whole:
        return None, ("The repeat rate is not available for these dates: it is pre-computed for whole weeks "
                      "(Monday to Sunday) only. Choose a period by weeks.")
    if w1 < 9:
        return None, "There are no night orders in this period: night delivery started in week 9 (28 Sep 2026)."
    note = (f" Weeks {w0}–8 have no night orders (night delivery started in week 9), so this is the same as weeks 9–{w1}."
            if w0 < 9 else "")
    return (max(w0, 9), w1, note), None


def _repeat_rate_block(f):
    st.markdown("### Repeat rate for your filters")
    T.band("actual", "Measured · follows the city, period, experiment group and hour band filters")
    night = [b for b in f.bands if b in D.NIGHT_BANDS]
    day = [b for b in f.bands if b not in D.NIGHT_BANDS]
    msg = None
    if not f.cities or not f.groups:
        msg = "Pick at least one city and one experiment group in the filters on the left."
    elif not night:
        msg = ("Not applicable for day hour bands: the repeat rate counts night orders only. "
               "Choose 00–02 and/or 02–04.") if day else "Pick at least one night hour band (00–02 or 02–04)."
    weeks, why = _repeat_weeks(f)
    if msg is None and why:
        msg = why
    if msg is None:
        w0, w1, wnote = weeks
        res = D.repeat_rate(cities=f.cities, groups=f.groups, bands=night, w0=w0, w1=w1)
        if res is None:
            msg = "Not available: this selection includes a group of fewer than 10 customers, which is not published."
    if msg:
        T.note(msg)
        return
    c, r, rate = res
    scope = (f"{', '.join(f.cities) if len(f.cities) < 4 else 'All cities'} · "
             f"{' and '.join(D.GROUP_LABEL[g] for g in f.groups) if len(f.groups) < 2 else 'both groups'} · "
             f"{' + '.join(night) if len(night) < 2 else '00–04 (both night bands)'} · weeks {w0}–{w1}")
    T.figures([("Night repeat rate", pct(rate, 2), f"{num(r)} of {num(c)} night customers ordered 2+ times"),
               ("Selection", f"weeks {w0}–{w1}", scope)])
    T.note("Definition (approved, unchanged): of customers with at least 1 delivered night order in the selected "
           "cities, experiment groups, night hour bands and weeks, the share with 2 or more delivered night orders "
           "in that same selection. With no filters it is the official 85.72%. <b>Shorter week ranges usually give "
           "lower repeat rates</b>, because customers have less time to order again."
           + (" Day hour bands are not applicable and are left out." if day else "") + wnote
           + " Source: data/public/repeat_rate.csv (customer counts only; groups under 10 suppressed).")


# =============================================================================== E. Customers
def customers():
    f = F.sidebar(uses=("city", "period", "group", "band"),
                  note="These filters apply only to the block <b>Repeat rate for your filters</b>. Everything else on "
                       "this page comes from private customer-level analysis that is published only as fixed totals: "
                       "all cities, since launch.")
    T.masthead("Customers assigned to the test: 42,000 · night customers since launch")
    T.kicker("E · Customer behaviour")
    seg = D.report(7, "segments").set_index("segment")
    q8 = D.report(5, "q08").iloc[0]
    rw = D.report(7, "repeat_windows").set_index("window_days")
    pooled = D.report(7, "pooled_return_rate")["pooled_active_share"]
    assigned = D.assigned().sum()
    night = seg.drop("0 never-night")
    reg = seg.loc["3 regular"]

    st.markdown("# Night customers come back, but the regulars are not enough to fill a store")
    T.lede(f"<b>{num(q8['night_customers'])}</b> of {num(assigned)} customers ({pct(q8['night_customers'] / assigned)}) "
           f"ordered at night. About <b>{pct(pooled.mean(), 0)}</b> of them order again in any later week, and "
           f"the {num(reg['customers'])} regulars (4+ night orders) place <b>{pct(reg['share_of_night_orders'], 0)}</b> "
           f"of night orders. Night ordering did not take away from their day orders.")
    T.band("actual", "Measured")
    T.figures([
        ("Night customers", num(q8["night_customers"]), f"{pct(q8['night_customers'] / assigned)} of assigned customers"),
        ("Ordered on 2+ nights", pct(q8["repeat_rate_pct"] / 100, 2), "to 22 Nov; later starters had less time"),
        ("Repeat within 14 days", pct(rw.loc[14, "repeat_rate"]), f"{num(rw.loc[14, 'eligible'])} eligible customers"),
        ("Repeat within 28 days", pct(rw.loc[28, "repeat_rate"]), f"{num(rw.loc[28, 'eligible'])} eligible customers"),
        ("Active again in a later week", f"{pct(pooled.min(), 0)}–{pct(pooled.max(), 0)}", "flat from week 1 to week 7"),
    ])

    _repeat_rate_block(f)

    c1, c2 = st.columns([1.05, 1], gap="large")
    with c1:
        st.markdown("### Segments")
        rows = []
        for s, r in night.iterrows():
            rows.append([s.split(" ", 1)[1].capitalize(), num(r["customers"]), pct(r["share_of_night_customers"], 0),
                         num(r["night_orders"]), pct(r["share_of_night_orders"], 0),
                         inr(r["night_var_margin_per_customer"]), f'<span class="no-neg">{inr(r["night_cm_per_customer"])}</span>',
                         pct(r["share_free_delivery"], 0)])
        T.table(rows, ["Segment", "Customers", "Share", "Night orders", "Share", "Night margin before store cost",
                       "Night CM after store cost", "In free group"], numeric=tuple(range(1, 8)))
        T.note("One-time = 1 night order, occasional = 2–3, regular = 4 or more (since launch). Per customer, "
               "8 weeks. Every segment earns a positive margin before the fixed store cost; the store cost, shared "
               "out per order, turns each one negative.")
        st.markdown("### Free delivery moves customers into the regular segment")
        mix = D.report(7, "segment_mix_by_group").set_index("segment").drop("0 never-night")
        fig = go.Figure()
        for g, col, name in [("control", T.CONTROL, "Control (₹25 fee)"), ("free_delivery", T.FREE, "Free delivery")]:
            fig.add_bar(x=[s.split(" ", 1)[1] for s in mix.index], y=mix[g], name=name, marker_color=col,
                        text=[pct(v, 1) for v in mix[g]], textposition="outside",
                        hovertemplate="%{x}<br>%{y:.1%} of the group's assigned customers<extra>" + name + "</extra>")
        T.chart(fig, 270, barmode="group", yaxis=dict(title="Share of assigned customers", tickformat=".0%",
                range=[0, mix.values[:, :2].max() * 1.3]), bargap=0.35, bargroupgap=0.06)
        T.note(f"Randomised comparison (chi-square {_p(mix['chi2_p_value'].iloc[0])}). The free group has more "
               "regulars and fewer one-time customers; the share who ever ordered at night barely moved (section F).")
    with c2:
        st.markdown("### Weekly return by first-order week")
        cm = D.report(7, "cohort_matrix").set_index("cohort_week")
        z = cm.drop(columns="0")
        sizes = D.report(7, "cohort_retention").query("weeks_since_first == 0").set_index("cohort_week")["cohort_size"]
        fig = go.Figure(go.Heatmap(
            z=z.values, x=[int(c) for c in z.columns], y=[f"Week {w} · {num(sizes[w])}" for w in z.index],
            colorscale=[[0, "#EAF2EF"], [1, "#1F5C4F"]], zmin=0.25, zmax=0.40, xgap=2, ygap=2,
            text=[[pct(v, 0) if v == v else "" for v in row] for row in z.values], texttemplate="%{text}",
            textfont=dict(size=11), colorbar=dict(thickness=10, tickformat=".0%", outlinewidth=0),
            hovertemplate="%{y} customers<br>%{x} weeks later: %{z:.1%} ordered at night<extra></extra>"))
        T.chart(fig, 300, xaxis=dict(title="Weeks after first night order", side="bottom", dtick=1),
                yaxis=dict(autorange="reversed", showgrid=False, title=""))
        T.note("Each row is the customers whose first night order fell in that week. Blank cells are weeks that "
               "had not happened yet by 22 Nov.")

        st.markdown("### Did night orders replace day orders?")
        T.band("assume", "Observational, not randomised")
        wd = D.report(7, "weekly_day_orders")
        base = {"never-night": seg.loc["0 never-night", "customers"], "night customer": night["customers"].sum()}
        wd["per_customer"] = wd["day_orders"] / wd["customer_type"].map(base)
        fig = go.Figure()
        for ct, col, name in [("night customer", T.NIGHT, "Night customers"), ("never-night", T.DAY, "Never ordered at night")]:
            x = wd[wd.customer_type == ct]
            fig.add_scatter(x=x.week, y=x.per_customer, name=name, mode="lines+markers", line=dict(color=col, width=2),
                            marker=dict(size=8), hovertemplate=name + " · week %{x}<br>%{y:.3f} day orders each<extra></extra>")
        fig.add_vline(x=8.5, line_width=1, line_dash="dot", line_color=T.MUTED)
        fig.add_annotation(x=8.6, y=1, yref="paper", text="night launch", showarrow=False, xanchor="left",
                           font=dict(size=11, color=T.MUTED))
        T.chart(fig, 260, xaxis=dict(title="Week", tickvals=list(range(1, 17)), range=[0.5, 16.5]),
                yaxis=dict(title="Day orders per customer per week", range=[0.40, 0.46]))
        sp = D.report(7, "spillover_tests").set_index("test")
        did = sp.loc["Change in day orders per week, post minus pre (DiD)"]
        pre = sp.loc["Pre-launch day orders per week (selection check)"]
        T.note(f"Before launch both groups ordered by day at the same rate ({_p(pre['p_value'])}). After launch, "
               f"night customers' day orders changed by {T.signed(did['difference'], 4)} a week relative to never-night "
               f"customers (95% CI {T.signed(did['ci_low'], 4)} to {T.signed(did['ci_high'], 4)}, {_p(did['p_value'])}): no "
               "measurable spillover either way. This compares night with never-night customers; it is not an "
               "effect of free delivery.")

    st.markdown("### Night adoption by city")
    nc = D.report(7, "night_customers_by_city").set_index("city").loc[D.CITIES]
    rows = [[f"<b>{c}</b>", num(r["night_customers"]), num(r["customers_in_city"]), pct(r["night_adoption_rate"]),
             f"{r['night_orders_per_customer']:.2f}", pct(r["regular_share"], 0),
             f'<span class="no-neg">{inr(r["night_cm_per_customer"])}</span>', inr(r["post_day_cm_per_customer"])]
            for c, r in nc.iterrows()]
    T.table(rows, ["City", "Night customers", "Customers", "Adoption", "Night orders each", "Regulars",
                   "Night CM each", "Day CM each (since launch)"], numeric=tuple(range(1, 8)))
    T.takeaway("Customers behave much the same in every city: similar adoption, frequency and share of regulars. "
               "The cities differ in how many customers there are per store, which is what decides store-night "
               "profit (section D).")


# =============================================================================== F. Experiment
def experiment():
    _fixed_sidebar()
    T.masthead("Randomised test · 42,000 customers · weeks 9–16 · free night delivery vs ₹25 fee")
    T.kicker("F · Free delivery experiment")
    a = D.assigned()
    e = D.report(6, "effects").set_index("metric")
    opu = e.loc["Night orders per assigned user"]
    conv = e.loc["Night conversion (>= 1 night order)"]
    vm = e.loc["Night variable margin per assigned user"]
    tm = e.loc["Total margin per assigned user (night variable + day CM)"]
    bal = D.report(6, "balance").set_index("check")
    srm = bal.iloc[0]
    be_lift = D.offer_value("Break-even lift in night orders needed to keep margin flat (%)") / 100
    net = D.offer_value("Net change, whole free-delivery group, 8 weeks (Rs)")
    evl = D.report(6, "early_vs_late").iloc[0]

    st.markdown("# Free delivery bought orders at a loss")
    T.lede(f"Customers offered free night delivery placed <b>{pct(opu['relative_lift'])}</b> more night orders "
           f"(95% CI {pct(opu['lift_ci_low'])} to {pct(opu['lift_ci_high'])}), but the "
           f"₹25 fee they no longer paid outweighed the margin on the extra orders. To break even the lift would have "
           f"to be <b>{pct(be_lift)}</b>, and it faded from {pct(evl['lift_weeks_9_12'])} in weeks 9–12 to "
           f"{pct(evl['lift_weeks_13_16'])} in weeks 13–16.")
    T.band("actual", "Measured · randomised")
    T.figures([
        ("Customers assigned", f"{num(a['free_delivery'])} / {num(a['control'])}",
         f"free / control · split check {_p(srm['p_value'])}"),
        ("Night orders per assigned customer", f"{opu['free_delivery']:.3f} / {opu['control']:.3f}", "free / control, 8 weeks"),
        ("Lift in night orders", pct(opu["relative_lift"], 1, sign=True),
         f"95% CI {pct(opu['lift_ci_low'])}–{pct(opu['lift_ci_high'])} · {_p(opu['p_value'])}"),
        ("Lift in night adoption", pct(conv["relative_lift"], 1, sign=True), f"not significant · {_p(conv['p_value'])}"),
        ("Break-even lift", pct(be_lift), "needed to keep night margin flat"),
        ("Net effect, 8 weeks", f"<span class='no-neg'>{lakh(net)}</span>", "night margin, whole free group"),
    ])

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("### Effect on each primary measure")
        metrics = [("Night adoption (≥1 night order)", conv), ("Night orders per customer", opu),
                   ("Night margin per customer (before store cost)", vm),
                   ("Total margin per customer (night + day)", tm)]
        fig = go.Figure()
        for i, (label, r) in enumerate(metrics):
            sig = r["p_value"] < 0.05
            col = (T.ACCENT if r["relative_lift"] > 0 else T.LOSS) if sig else T.MUTED
            fig.add_shape(type="line", x0=r["lift_ci_low"], x1=r["lift_ci_high"], y0=label, y1=label,
                          line=dict(color=col, width=3))
            fig.add_scatter(x=[r["relative_lift"]], y=[label], mode="markers+text", marker=dict(size=11, color=col),
                            text=[pct(r["relative_lift"], 1, sign=True)], textposition="top center",
                            textfont=dict(size=12, color=T.INK), showlegend=False,
                            hovertemplate=f"{label}<br>%{{x:+.1%}} (95% CI {pct(r['lift_ci_low'])} to "
                                          f"{pct(r['lift_ci_high'])}) · {_p(r['p_value'])}<extra></extra>")
        fig.add_vline(x=0, line_width=1, line_color=T.INK, opacity=0.55)
        T.chart(fig, 300, xaxis=dict(title="Relative change, free vs control (95% CI)", tickformat="+.0%", range=[-0.42, 0.3]),
                yaxis=dict(autorange="reversed", showgrid=False), margin=dict(l=8, r=16, t=20, b=8))
        T.note("Grey = not statistically significant at 5%. Night margin and total margin include the ₹25 fee the "
               "control group paid; the store-night cost is left out because the offer cannot change it.")

        st.markdown("### Why the extra orders did not pay")
        vol = D.offer_value("Volume effect per assigned user (Rs)")
        price = D.offer_value("Price effect per assigned user (Rs)")
        T.bridge([("Margin on<br>extra orders", vol, "step"), ("Fee given up on<br>all free orders", price, "step"),
                  ("Net change", vol + price, "total")], 270, ytitle="₹ per assigned customer, 8 weeks")
        T.note(f"Per customer in the free group over 8 weeks. Across all {num(a['free_delivery'])} of them: "
               f"{num(D.offer_value('Extra night orders, whole free-delivery group (8 weeks)'))} extra night orders, "
               f"{inr(D.offer_value('Fees given up on free-delivery night orders, 8 weeks (Rs)'))} of fees given up, "
               f"{lakh(net)} net.")
    with c2:
        st.markdown("### The lift fades week by week")
        w = D.report(6, "weekly_effect")
        fig = go.Figure()
        fig.add_scatter(x=list(w.week) + list(w.week[::-1]), y=list(w.lift_ci_high) + list(w.lift_ci_low[::-1]),
                        fill="toself", fillcolor="rgba(0,130,107,0.12)", line=dict(width=0), hoverinfo="skip", mode="lines",
                        name="95% CI", showlegend=True)
        fig.add_scatter(x=w.week, y=w.relative_lift, mode="lines+markers", name="Lift in night orders",
                        line=dict(color=T.FREE, width=2), marker=dict(size=8),
                        customdata=w[["lift_ci_low", "lift_ci_high", "p_value"]].values,
                        hovertemplate="Week %{x}: %{y:+.1%}<br>95% CI %{customdata[0]:+.1%} to %{customdata[1]:+.1%}"
                                      "<br>p = %{customdata[2]:.3f}<extra></extra>")
        fig.add_hline(y=be_lift, line_width=1, line_dash="dot", line_color=T.LOSS)
        fig.add_annotation(x=16, y=be_lift, text=f"break-even {pct(be_lift, 0)}", showarrow=False, yshift=10,
                           xanchor="right", font=dict(size=11, color=T.LOSS))
        fig.add_hline(y=0, line_width=1, line_color=T.INK, opacity=0.55)
        T.chart(fig, 330, xaxis=dict(title="Week", dtick=1), yaxis=dict(title="Free vs control, night orders per customer",
                tickformat="+.0%", range=[-0.12, 0.8]))
        T.note(f"Weeks 9–12 vs 13–16: the effect fell by {abs(evl['effect_change_orders_per_user']):.3f} night orders "
               f"per customer per four weeks ({_p(evl['p_value'])}). By week 16 there is no difference.")

        st.markdown("### Were the groups comparable?")
        rows = [[k, _v(r["free_delivery"]), _v(r["control"]),
                 "" if r["smd"] != r["smd"] else T.signed(r["smd"], 3), _p(r["p_value"])] for k, r in bal.iterrows()]
        T.table(rows, ["Check", "Free delivery", "Control", "Std. diff.", "p"], numeric=(3, 4))
        T.note("Differences under 0.1 standardised difference count as balanced. Two pre-launch measures are "
               "statistically different but tiny (about 0.03), so the comparison stands.")

    T.takeaway(f"<b>Conclusion.</b> Free night delivery raised orders per customer by {pct(opu['relative_lift'])} but "
               f"reduced margin per customer: {inr(vm['difference'], 2)} at night and {inr(tm['difference'], 2)} in "
               f"total ({_p(tm['p_value'])}). It should stop as a blanket offer. If a targeted version is tried, it "
               "needs its own test.", loss=True)


# =============================================================================== Methods & data
GRAIN = {"orders_daily": "city × date × day/night × experiment group",
         "orders_hourly": "city × week × IST hour",
         "store_nights": "store × night (since launch)",
         "experiment_groups": "experiment group"}


def methods():
    st.sidebar.html('<div class="no-kicker" style="margin-top:0">Filters</div>'
                    '<div class="no-note">No filters on this page.</div>')
    T.masthead("How the numbers were made")
    T.kicker("Methods & data")
    st.markdown("# Definitions, sources and checks")
    T.lede("Every number on this dashboard comes from one of two places: aggregated tables built from the private, "
           "cleaned order database, or the verified result files of the analysis stages. Nothing is typed in by hand.")
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("### Definitions (unchanged from the analysis)")
        T.table([
            ["Night", "Orders placed 00:00–03:59 IST. Legacy timestamps in UTC were converted to IST first."],
            ["Delivered order", "One row per order ID: 3,702 repeated rows of an order ID already seen were removed; test orders and "
                                "cancelled orders excluded. 316,981 delivered orders."],
            ["Refunds", "Linked to the original order (refund ID = order ID + '-R') and counted on that order's "
                        "date, city and store."],
            ["Net revenue", "Goods margin after discount plus the delivery fee."],
            ["Contribution margin (CM)", "Net revenue − rider cost − ₹7 packaging − share of the ₹2,300 store-night "
                                         "cost − 22% of any refund. The official formula without the refund "
                                         "deduction is shown alongside as a sensitivity."],
            ["Store-night cost", "Flat ₹2,300 per night store per night (cost sheet), shared equally by that store's "
                                 "delivered night orders. 16 stores × 56 nights = 896 store-nights."],
            ["Experiment", "42,000 customers randomised to free night delivery or a ₹25 fee. Per-customer measures "
                           "divide by all assigned customers, not only those who ordered."],
            ["Statistics", "Welch t-tests and two-proportion z-tests; confidence intervals for lifts by bootstrap; "
                           "95% level throughout."],
        ], ["Term", "Meaning"])
        st.markdown("### Gaps: what is not shown, and why")
        T.table([
            ["Hourly chart by experiment group", "Not published: one city-week-hour-group cell had only 9 orders, "
                                                 "below the privacy threshold of 10."],
            ["Free-text order search (old 'Ask Night Owl' page)", "Needs row-level orders, which stay private."],
            ["Rider-level or customer-level views", "Identifiers are never published."],
            ["Fees between ₹0 and ₹25", "Never tested. The simulator draws a straight line between the two tested "
                                        "points and labels it as an assumption."],
            ["Customer filters (section E, F)", "These results need customer-level data; only the verified "
                                                "aggregates are published."],
        ], ["Not shown", "Reason"])
    with c2:
        st.markdown("### Data on this site")
        man = json.loads((D.PUBLIC / "manifest.json").read_text(encoding="utf-8"))
        rows = [[f"<code>data/public/{k}.csv</code>", num(v["rows"]), num(v.get("suppressed_rows", 0)),
                 GRAIN.get(k, "")] for k, v in man["tables"].items()]
        T.table(rows, ["File", "Rows", "Suppressed", "One row per"], numeric=(1, 2))
        T.note(f"Built by <code>src/build_public_data.py</code> from the private database. Any row covering fewer "
               f"than {man['min_orders_per_row']} orders would have its numbers blanked; none needed it. No customer, "
               "rider or order identifiers. Store codes are kept because stores are business units, not people.")
        st.markdown("### How it is checked")
        T.table([
            ["Public tables = private database", "Every cell is rebuilt from the private database and compared; "
                                                 "totals and the business answers they can reproduce (Q1–Q7, Q9, Q12) must match exactly."],
            ["SQL = Python", "Each stage's key numbers are computed twice, in DuckDB SQL and in pandas."],
            ["Simulator = Stage 10 engine", "All ten engine scenarios reproduce the engine's results exactly."],
            ["Dashboard figures = official answers", "Headline figures are tested against the verified answer table."],
            ["Final QA", "15 checks re-derived from the raw data, all passing."],
        ], ["Check", "What it proves"])
        st.markdown("### Read more")
        T.table([
            [f'<a href="{T.REPO}/blob/main/docs/cfo_memo.md" target="_blank">CFO memo</a>', "The recommendation, written for the CFO."],
            [f'<a href="{T.REPO}/blob/main/reports/zippto_night_owl_report.pdf" target="_blank">Full report (PDF)</a>',
             "All 15 stages, methods and results."],
            [f'<a href="{T.REPO}/blob/main/docs/ai_judgment.md" target="_blank">AI judgment log</a>',
             "Where AI help was wrong and how it was caught."],
            [f'<a href="{T.REPO}" target="_blank">Code repository</a>', "Pipeline, SQL, tests and this dashboard."],
        ], ["Document", "What it is"])
