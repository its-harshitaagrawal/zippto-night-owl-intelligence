"""Ask the data: type a business question in plain English.

The question goes to dashboard/ask_engine.py. Analysis questions (why, experiment, scenarios, Flip Point,
forecast) run one approved, tested function; any other metric x dimension question goes to the query
planner (dashboard/ask_sql.py), which writes one read-only SELECT from the metric catalogue, checks it
against the schema and runs it on the published aggregates. No language model writes numbers, and the
user's text never becomes SQL. This page only lays the answer out."""
import streamlit as st

import ask_engine as E
import theme as T

KIND = {  # band style, label
    "observed": ("actual", "Observed result"),
    "simulation": ("sim", "Simulation · not an observed result"),
    "forecast": ("sim", "Forecast · not an observed result"),
    "association": ("assume", "Observed association · not proof of cause"),
    "recommendation": ("assume", "Recommendation · decision rules on the forecast"),
    "clarify": ("assume", "Needs one more detail"),
    "unsupported": ("assume", "Data unavailable · not in the approved data"),
}


def _sim_selection():
    """The Decision simulator's current selection from the shared session state, or None if it was never opened."""
    s = st.session_state
    if "keep_sim_preset" not in s:
        return None
    return {"preset": s["keep_sim_preset"],
            "state": {k[len("keep_"):]: v for k, v in s.items() if isinstance(k, str) and k.startswith("keep_sim_")}}


def _submit(text):
    text = (text or "").strip()
    if not text:
        return
    hist = st.session_state.setdefault("ask_history", [])
    ctx = hist[-1][1].context if hist else {}
    with st.spinner("Working out the answer…"):
        try:
            q = E.parse(text, ctx)
            q.sim = _sim_selection()                         # read now, so a changed selection is never stale
            a = E.answer(q)
        except Exception as e:  # noqa: BLE001  never show a half-made number
            a = E.Answer(E.Query(text=text), "unsupported", "Something went wrong while answering, so no number is shown.",
                         notes=[f"Error: {type(e).__name__}. Try rephrasing, or pick a suggested question."])
    hist.append((text, a))


def _clicked(text):
    st.session_state["ask_pending"] = text


def _render(text, a, i, latest):
    band, label = KIND[a.kind]
    if a.query.intent == "generic_query" and a.kind == "observed":
        label = "Observed result · calculated by a read-only query on the published aggregates"
    elif a.kind == "observed" and str(a.query.intent).startswith("experiment"):
        label = "Measured experimental result · the randomised free-delivery test (Stage 6)"
    elif a.kind == "simulation" and a.query.intent in ("combined_scenario", "fee_other"):
        label = "Simulation · includes an unverified assumption (see notes)"
    st.html(f'<div class="no-kicker" style="margin:0.6rem 0 0.2rem">You asked</div>'
            f'<div style="font-size:1.05rem;margin-bottom:0.4rem">{text}</div>')
    T.band(band, label)
    T.takeaway(a.headline, loss=False)
    if a.query.from_context:
        T.note("Follow-up: took the " + " and ".join(a.query.from_context) + " from your previous question.")
    if a.chart is not None:
        a.chart.update_layout(height=240, showlegend=False, bargap=0.45, margin=dict(l=8, r=8, t=10, b=8))
        st.plotly_chart(a.chart, width="stretch", key=f"ask_chart_{i}",     # unique key: the same question can repeat
                        config={"displayModeBar": False, "displaylogo": False})
    if a.table:
        T.table(a.table, a.header or ["", ""], numeric=tuple(range(1, len(a.header or [0, 0]))))
    if a.table2:
        if a.table2_kind == "actual":
            T.band("actual", a.table2_label or "Observed data · split by night and day")
        else:
            T.band("sim", a.table2_label or "Simulated · weeks 17–20 forecast, not observed")
        T.table(a.table2, a.header2, numeric=tuple(range(1, len(a.header2))))
    for kind, lab, hdr, rows in a.extra:
        T.band("actual" if kind == "actual" else "sim", lab)
        T.table(rows, hdr, numeric=tuple(range(1, len(hdr))))
    for n in a.notes:
        T.note(n)
    if a.why:
        T.note(f"<b>{'Definition' if a.query.intent == 'generic_query' else 'Why it matters'}.</b> {a.why}")
    if a.next_questions:
        st.html('<div class="no-kicker" style="margin:0.5rem 0 0.2rem">'
                + ("Try one of these" if a.kind in ("clarify", "unsupported") else "Next, you could ask") + "</div>")
        cols = st.columns(min(3, len(a.next_questions)))
        for j, nq in enumerate(a.next_questions[:3]):
            cols[j % 3].button(nq, key=f"nq_{i}_{j}", on_click=_clicked, args=(nq,), disabled=not latest,
                               use_container_width=True)
    if a.audit and a.kind != "clarify":
        with st.expander("How this was calculated"):
            rows = [[k.title(), ", ".join(f"{x}: {y}" for x, y in v.items()) if isinstance(v, dict) else str(v)]
                    for k, v in a.audit.items() if k != "sql"]
            T.table(rows, ["", ""])
            if a.audit.get("sql"):
                st.caption("The query that produced these numbers (read-only, run on the published aggregates):")
                st.code(a.audit["sql"], language="sql")


def ask():
    st.sidebar.html('<div class="no-kicker" style="margin-top:0">Filters</div>'
                    '<div class="no-note">No sidebar filters here: put the city, weeks, hour band or experiment group '
                    'in your question (for example “in Mumbai, weeks 13–16”). Without them: all cities, since launch.</div>')
    T.masthead("Questions in plain English · approved calculations only")
    T.kicker("Ask the data")
    st.markdown("# Ask the data")
    T.lede("Ask a business question in plain English. Analysis questions run a calculation already defined and tested in this "
           "project; any other question about a metric (orders, GMV, margin, refunds, delivery time, rider cost…) by city, store, "
           "week, weekday, hour, hour band, night/day or experiment group becomes a read-only query on the privacy-checked "
           "aggregates, which you can inspect under each answer. No AI model writes numbers. If something can't be answered "
           "reliably, it says exactly why.")

    if "ask_pending" in st.session_state:
        _submit(st.session_state.pop("ask_pending"))
    with st.form("ask_form", clear_on_submit=True, border=False):
        c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
        text = c1.text_input("Your question", placeholder="e.g. Which city loses the most at night?", key="ask_text")
        go = c2.form_submit_button("Ask", use_container_width=True)
    if go:
        _submit(text)

    hist = st.session_state.get("ask_history", [])
    if not hist:
        st.markdown("### Suggested questions")
        topics = list(E.SUGGESTED.items())
        for start in range(0, len(topics), 3):                  # three topics per row, so the questions stay readable
            cols = st.columns(3, gap="medium")
            for (topic, qs), col in zip(topics[start:start + 3], cols):
                with col:
                    st.html(f'<div class="no-kicker" style="margin:0.6rem 0 0.3rem">{topic}</div>')
                    for j, q in enumerate(qs):
                        st.button(q, key=f"sug_{topic}_{j}", on_click=_clicked, args=(q,), use_container_width=True)
        T.note("Any metric in the catalogue (docs/data_dictionary_full.md) by any of nine dimensions, with filters for city, weeks, "
               "night/day, hour band, experiment group and store. Also supported: orders, net GMV, order value, refunds, contribution margin, on-time, night vs day; city ranking "
               "and break-even; the five hour bands; stores and store-nights; repeat rate, segments and daytime "
               "spillover (whole dataset); the free-delivery experiment; the 4-week forecast; trends, peak hours, best and "
               "worst stores and nights, fees and discounts, data cleaning; city recommendations; the simulator scenarios, "
               "the Flip Point, weekend-only nights and what a new store would need (simulations). Not available: rider- or order-level questions, delivery-time "
               "effects of closing stores, forecasts beyond 4 weeks, repeat-rate breakdowns, other cities or store sites.")
        return

    text, a = hist[-1]
    _render(text, a, len(hist) - 1, latest=True)
    if st.button("Start over", key="ask_reset"):
        st.session_state["ask_history"] = []
        st.rerun()
    if len(hist) > 1:
        st.markdown("### Earlier in this session")
        for i in range(len(hist) - 2, -1, -1):
            t, b = hist[i]
            with st.expander(t):
                _render(t, b, i, latest=False)
