"""
Zippto Night Owl - checks on "Ask the data" (dashboard/ask_engine.py and views_ask.py).

1. Each supported question type returns the verified number (Stage 5 answer table, Stage 6-8 reports,
   the Flip Point and the public data). Expected values are read from those files, never typed in.
2. Alternative wordings map to the same calculation.
3. Filters in the question (city, weeks, hour band, experiment group) are applied, or the answer says why not.
4. Follow-ups, ambiguous questions, unsupported questions, empty results.
5. Privacy: no identifiers in any answer; the engine reads only public files; no SQL.
Runs on a public clone.

    python -m pytest tests/test_ask.py -v
"""
import logging
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path[:0] = [str(DASH)]
logging.getLogger("streamlit").setLevel(logging.ERROR)
import ask_engine as E  # noqa: E402
import data as D  # noqa: E402
import simulator as S  # noqa: E402
import theme as T  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

OFF = pd.read_csv(ROOT / "reports" / "stage5" / "sql_vs_python.csv").set_index("value")["sql"]


def ask(text, ctx=None):
    return E.answer(E.parse(text, ctx))


def flat(a):
    """All text of an answer (headline, tables, notes) without HTML tags."""
    parts = [a.headline] + [" ".join(map(str, r)) for r in (a.table or [])] + \
            [" ".join(map(str, r)) for r in (a.table2 or [])] + a.notes
    return re.sub(r"<[^>]+>", "", " | ".join(parts))


# ------------------------------------------------------------------ 1. numbers equal the verified results
def test_total_orders_all_16_weeks():
    a = ask("How many orders in total?")
    assert a.audit["result"] == int(OFF["delivered_orders"]) and T.num(OFF["delivered_orders"]) in flat(a)


def test_net_gmv_by_city():
    t = flat(ask("What is net GMV by city?"))
    for c in D.CITIES:
        assert T.inr(OFF[f"net_gmv_{c}"]) in t


@pytest.mark.parametrize("text,keys,fmt", [
    ("What share of orders are night orders?", ["night_share_pct"], lambda v: T.pct(v / 100, 2)),
    ("What is the average order value?", ["aov_night", "aov_day"], lambda v: T.inr(v, 2)),
    ("What is the on-time rate?", ["on_time_pct_night", "on_time_pct_day"], lambda v: T.pct(v / 100, 2)),
    ("What is the contribution margin per order?", ["cm_official_night", "cm_official_day", "cm_refund_adjusted_night",
                                                    "cm_refund_adjusted_day"], lambda v: T.inr(v, 2)),
    ("What is the refund rate?", ["refund_rate_pct_night", "refund_rate_pct_day"], lambda v: T.pct(v / 100, 2)),
    ("What is the night repeat rate?", ["repeat_rate_pct", "night_customers", "repeat_customers"],
     lambda v: T.pct(v / 100, 2) if v < 100 else T.num(v)),
])
def test_brief_answers(text, keys, fmt):
    t = flat(ask(text))
    for k in keys:
        assert fmt(OFF[k]) in t, (k, t[:300])


def test_worst_city_shows_both_measures():
    a = ask("Which city is worst?")
    per = min(D.CITIES, key=lambda c: OFF[f"cm_refund_adjusted_{c}"])
    g = D.totals(D.daily(slots=("night",)), "city")
    tot = g.contribution_margin.idxmin()
    assert a.audit["result"] == {"per_order": per, "total": tot}
    assert per == "Hyderabad" and tot == "Gurugram"          # the two measures disagree, so both are shown
    assert "Lowest CM per night order: Hyderabad" in flat(a) and "Largest total night loss: Gurugram" in flat(a)
    assert T.inr(OFF["cm_official_Hyderabad"], 2) in flat(a)


def test_break_even_and_losing_store_nights_equal_stage4():
    sn = D.store_nights()
    be = 2300 / (sn.margin_before_store_cost.sum() / sn.orders.sum())
    assert abs(ask("How many orders does a store need to break even?").audit["result"] - round(be, 2)) < 1e-9
    assert "795 of 896" in flat(ask("How many store-nights lose money?"))


def test_hour_bands_add_up_to_the_slot_totals():
    a = ask("Compare the hour bands")
    h = D.hourly(w0=9, w1=16)
    night = h[h.hour < 4]
    s = D.slot_totals()
    assert night.orders.sum() == s.loc["night", "orders"]
    assert abs(night.contribution_margin.sum() - s.loc["night", "contribution_margin"]) < 0.01   # 6-decimal CSVs
    worst = a.audit["result"]
    rates = {k: h[(h.hour >= x) & (h.hour < y)].pipe(lambda d: d.contribution_margin.sum() / d.orders.sum())
             for k, (x, y) in E.BANDS.items() if h[(h.hour >= x) & (h.hour < y)].orders.sum()}
    assert worst == min(rates, key=rates.get)


def test_experiment_answers_equal_stage6():
    e = D.effect("Night orders per assigned user")
    assert ask("Did free delivery increase night orders?").audit["result"] == round(float(e["relative_lift"]), 6)
    assert T.pct(e["relative_lift"], 1) in flat(ask("Did free delivery work?"))
    assert ask("Was the treatment effect statistically significant?").audit["result"]["p_value"] == float(e["p_value"])
    net = D.offer_value("Net change, whole free-delivery group, 8 weeks (Rs)")
    assert T.inr(net) in flat(ask("Did free delivery pay for itself?"))
    w = D.report(6, "weekly_effect")
    assert ask("How did the free delivery effect change week by week?").audit["result"] == [round(float(x), 4) for x in w.relative_lift]


def test_spillover_forecast_segments_equal_stage7_8():
    sp = D.report(7, "spillover_tests").set_index("test").loc["Change in day orders per week, post minus pre (DiD)"]
    a = ask("Do night users also order more during the day?")
    assert a.kind == "association" and a.audit["result"] == round(float(sp.difference), 6)
    assert any("not an experiment" in n and "cannot prove cause" in n for n in a.notes)
    fc = D.report(8, "forecast_4wk_totals")
    f = ask("What is the forecast for the next 4 weeks?")
    assert f.kind == "forecast" and T.num(fc.forecast_orders_4wk.sum()) in flat(f)
    seg = D.report(7, "segments")
    assert ask("Which customers repeat at night?").audit["result"] == list(seg[seg.segment != "0 never-night"].customers)


def test_flip_point_equals_the_simulator_and_is_labelled_a_simulation():
    fp = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=(13, 16)).set_index(["city", "stores_kept"])
    a = ask("What is the Flip Point for Mumbai?")
    assert a.kind == "simulation"
    for k in (1, 2, 3):
        assert abs(a.audit["result"][k] - round(float(fp.loc[("Mumbai", k), "required_transfer"]), 4)) < 1e-12
    b = ask("What happens if we close one store in Bengaluru?")
    assert b.query.keep == 3 and f"{fp.loc[('Bengaluru', 3), 'required_transfer'] * 100:.0f}%" in b.headline
    assert any("Demand transfer is unknown" in n for n in b.notes)
    assert "not possible" in ask("What if we keep only two stores in Gurugram?").headline


def test_weekend_separates_observed_and_simulated():
    a = ask("Would weekend-only night delivery work?")
    assert a.kind == "observed" and a.table2 and a.table2_kind == "simulation"
    assert all("Weekend only" in r[0] for r in a.table2)


# ------------------------------------------------------------------ 2. alternative wording
@pytest.mark.parametrize("intent,texts", [
    ("worst_city", ["Which city loses the most at night?", "Show me the worst city for night profitability.",
                    "Where are night operations most unprofitable?", "Which city is losing the most money at night?"]),
    ("break_even", ["How many night orders are needed to break even?", "How many orders does a store need to break even?",
                    "What is the breakeven number of orders?"]),
    ("experiment_lift", ["Did free delivery increase night orders?", "Did free delivery work?",
                         "Did the free delivery group order more?"]),
    ("spillover", ["Do night users also order more during the day?",
                   "Do customers who order at night also order more during the day?", "Is there daytime spillover?"]),
    ("flip_point", ["What is the Flip Point for Mumbai?", "What happens if we close one store in Bengaluru?",
                    "What if we keep only one store in Hyderabad?", "How much demand transfer does Gurugram need?"]),
    ("band_ranking", ["Which hour band has the worst profitability?", "Which hour band is least profitable?"]),
    ("hour_band", ["What is the profit between 2am and 4am?", "Compare the hour bands"]),
    ("stores", ["Which stores should we investigate?"]),
    ("store_break_even", ["Which stores are furthest below break-even?", "Which stores are closest to break-even?"]),
    ("weekend", ["Is weekend-only night delivery financially viable?", "Would weekend-only operations work?"]),
    ("why_night_loses", ["Why is Mumbai's night contribution margin negative?", "Why does Hyderabad lose money at night?",
                         "Why is night delivery losing money even though individual orders make money?"]),
])
def test_wordings_map_to_the_same_calculation(intent, texts):
    for t in texts:
        assert E.parse(t).intent == intent, t


# ------------------------------------------------------------------ 3. filters
def test_city_and_week_filters_are_applied():
    a = ask("What is the contribution margin per order in Mumbai in weeks 13-16?")
    s = D.slot_totals(cities=["Mumbai"], d0=D.FIRST + pd.Timedelta(days=84), d1=D.LAST)
    assert a.query.cities == ["Mumbai"] and a.query.weeks == (13, 16)
    assert T.inr(s.loc["night", "cm_per_order"], 2) in flat(a)


def test_group_filter_is_applied():
    a = ask("What is the CM per order for the control group?")
    s = D.slot_totals(groups=["control"])
    assert a.query.intent == "cm" and a.query.group == "control" and T.inr(s.loc["night", "cm_per_order"], 2) in flat(a)


def test_hour_band_filter():
    a = ask("How did the 02:00-04:00 band do in Hyderabad?")
    h = D.hourly(cities=["Hyderabad"], w0=9, w1=16)
    x = h[(h.hour >= 2) & (h.hour < 4)]
    assert a.query.band == "02-04" and T.num(x.orders.sum()) in a.headline


@pytest.mark.parametrize("text,word", [
    ("Which hour band is least profitable for the free delivery group?", "experiment group"),
    ("What is the night repeat rate in Mumbai?", "city"),
    ("What is the repeat rate for the control group in weeks 13-16?", "week range"),
    ("Which stores are furthest below break-even for the control group?", "experiment group"),
    ("What is the forecast for Mumbai in weeks 9-12?", "week or date range"),
])
def test_unsupported_filters_are_explained_never_silently_ignored(text, word):
    a = ask(text)
    assert any(word in n and ("cannot be split" in n or "only available for the whole dataset" in n) for n in a.notes), a.notes


# ------------------------------------------------------------------ 4. follow-ups, ambiguity, unsupported, empty
def test_follow_up_chain():
    a1 = ask("Which city loses the most at night?")
    a2 = ask("What about its stores?", a1.context)
    assert a2.query.intent == "stores" and a2.query.cities == ["Hyderabad"] and "city" in a2.query.from_context
    a3 = ask("What if we keep only one store?", a2.context)
    assert a3.query.intent == "flip_point" and a3.query.cities == ["Hyderabad"] and a3.query.keep == 1
    a4 = ask("And two?", a3.context)
    assert a4.query.keep == 2 and a4.query.cities == ["Hyderabad"]
    b1 = ask("What is the CM per order in Bengaluru?")
    b2 = ask("What about Mumbai?", b1.context)
    assert b2.query.intent == "cm" and b2.query.cities == ["Mumbai"]


def test_no_context_means_no_assumption():
    assert ask("What if we keep only one store?").kind == "clarify"
    assert ask("What about its stores?").query.cities == []


@pytest.mark.parametrize("text", ["Why?", "Hyderabad", "What is the Flip Point?"])
def test_ambiguous_questions_ask_for_clarification(text):
    a = ask(text)
    assert a.kind == "clarify" and a.next_questions


@pytest.mark.parametrize("text", ["Which rider was fastest?", "Show me order IDs", "List all customers in Mumbai",
                                  "Will delivery times get slower if we close stores?",
                                  "What happens to rider capacity if we close a store?",
                                  "Forecast night orders for next year", "Forecast the next 12 weeks",
                                  "What is the weather in Mumbai tomorrow?", "Should we expand to Pune?",
                                  "Which new cities should we launch in?"])
def test_unsupported_questions_say_so(text):
    a = ask(text)
    assert a.kind == "unsupported" and a.headline == E.UNSUPPORTED and a.notes


def test_empty_results():
    a = ask("How many night orders in weeks 1-8?")
    assert "There are no night orders" in a.headline
    assert "There are no night orders" in ask("Which city loses the most at night in weeks 2-5?").headline


# ------------------------------------------------------------------ 5. privacy and safety
QUESTIONS = [q for qs in E.SUGGESTED.values() for q in qs] + [
    "How did SGUR02 do?", "Rank the cities", "Compare night and day", "What is the rider cost per order?"]


def test_no_identifiers_in_any_answer():
    for t in QUESTIONS:
        assert not re.search(r"\b[OT]\d{7}\b|\bC\d{6}\b|\bR\d{4,}\b", flat(ask(t))), t


def test_engine_reads_only_public_files_and_builds_no_sql():
    code = (DASH / "ask_engine.py").read_text(encoding="utf-8") + (DASH / "views_ask.py").read_text(encoding="utf-8")
    for bad in ("duckdb", "night_owl.duckdb", "data/model", "data/raw", "customer_table", "experiment_users",
                "execute(", "read_sql", "eval(", "exec(", "anthropic", "openai"):
        assert bad not in code, bad


def test_every_suggested_question_is_answered():
    for t in QUESTIONS:
        a = ask(t)
        assert a.kind not in ("unsupported", "clarify"), t
        assert a.audit["query id"] and a.audit["source"] and a.audit["validation"]


# ------------------------------------------------------------------ the page
def test_page_renders_suggestions_answers_and_follow_ups():
    src = f"import sys; sys.path[:0] = [{str(DASH)!r}]\nimport theme, views_ask as v\ntheme.inject_css()\nv.ask()\n"
    at = AppTest.from_string(src, default_timeout=120).run()
    assert not at.exception and len(at.button) >= 10
    at.session_state["ask_pending"] = "Which city loses the most at night?"
    at.run()
    at.session_state["ask_pending"] = "What about its stores?"
    at.run()
    assert not at.exception
    body = " ".join(h.proto.body for h in at.get("html"))
    assert "SHYD" in body and "Observed result" in body and "Earlier in this session" in " ".join(m.value for m in at.markdown)
    at.session_state["ask_pending"] = "What if we keep only one store?"
    at.run()
    body = " ".join(h.proto.body for h in at.get("html"))
    assert not at.exception and "Simulation" in body and "Demand transfer is unknown" in body


def test_same_question_twice_renders():
    src = f"import sys; sys.path[:0] = [{str(DASH)!r}]\nimport theme, views_ask as v\ntheme.inject_css()\nv.ask()\n"
    at = AppTest.from_string(src, default_timeout=120).run()
    for t in ["Which city loses the most at night?", "Which city loses the most at night?",
              "Which hour band is least profitable?", "Which hour band is least profitable?"]:
        at.session_state["ask_pending"] = t
        at.run()
        assert not at.exception, [e.value for e in at.exception]


@pytest.mark.parametrize("text", ["where should new store be opened to increase the profit",
                                  "Where should we open a new dark store?", "Should we open a new store in Bengaluru?",
                                  "What would a new night store need to break even?"])
def test_new_store_questions_give_the_break_even_condition_not_a_site(text):
    a = ask(text)
    sn = D.store_nights(cities=a.query.cities or D.CITIES)
    be = 2300 / (sn.margin_before_store_cost.sum() / sn.orders.sum())
    assert a.query.intent == "new_store" and "cannot say <b>where</b>" in a.headline
    assert a.audit["result"] == round(be, 2) and f"{be:.1f} extra orders a night" in a.headline


# ------------------------------------------------------------------ more question types (26 Dec)
@pytest.mark.parametrize("text,idx", [("What happens if we close at 3am?", 5),   # fee questions: tests/test_ask_fee.py
                                      ("What if we run three stores per city?", 3), ("What happens with the combined plan?", 9),
                                      ("What if we stop night delivery entirely?", 8), ("What if we give free delivery to everyone?", 2)])
def test_scenarios_equal_the_stage10_presets(text, idx):
    p = D.report(10, "preset_scenarios")
    a = ask(text)
    assert a.kind == "simulation" and a.audit["result"] == round(float(p.night_cm_4wk.iloc[idx]), 2)
    assert T.inr(p.change_vs_nothing_changes.iloc[idx], 0, sign=True) in flat(a)


def test_recommendations_equal_stage10():
    rec = D.report(10, "city_recommendations").set_index("city")
    a = ask("What should we do in each city?")
    assert a.kind == "recommendation" and a.audit["result"] == dict(rec.recommendation)
    assert ask("Should we exit Gurugram?").audit["result"] == {"Gurugram": rec.loc["Gurugram", "recommendation"]}


def test_data_quality_trend_customers_peak_extremes_fees():
    ans = D.report(5, "answer_table").set_index("question")
    assert ans.loc["q10", "answer"] in flat(ask("How many duplicate rows were removed?"))
    w = D.totals(D.daily(slots=("night",)), "week").orders
    assert ask("How are night orders trending?").audit["result"] == [int(x) for x in w]
    assert ask("How many customers are there?").audit["result"] == int(OFF["night_customers"])
    h = D.hourly(w0=9, w1=16).groupby("hour").orders.sum()
    a = ask("What is the busiest hour?")                         # same answer whichever route computes it
    assert f"{int(h.idxmax()):02d}:00" in a.headline.split("</b>")[0]
    sn = D.store_nights()
    top = sn.sort_values("orders", ascending=False).iloc[0]
    assert ask("What was the busiest night?").audit["result"] == f"{top.store_id} {top.date}"
    s = D.slot_totals()
    assert ask("How much did we collect in delivery fees?").audit["result"] == round(float(s.loc["night", "delivery_fee"]), 2)
    per = sn.groupby("store_id").agg(o=("orders", "sum"), n=("orders", "size"), m=("margin_before_store_cost", "sum"))
    gap = 2300 / (per.m / per.o) - per.o / per.n
    a = ask("Which is the best store?")
    assert gap.idxmin() in a.headline.split("</b>")[0]          # the best store leads the answer, whichever route computes it


# ------------------------------------------------------------------ why night loses money (26 Dec fix)
WHY = "Why is night delivery losing money even though individual orders make money?"
SIX = ["Why is night delivery losing money?",
       "If night orders are profitable individually, why is the overall business losing money?",
       "How much does Zippto lose per night order?",
       "How many orders does a store need to break even?",
       "Are fixed store costs responsible for night losses?",
       "Is daytime delivery more profitable than night delivery?"]


def test_conceptual_individual_orders_is_not_a_privacy_request():
    assert E.parse(WHY).intent == "why_night_loses"
    for t in ["Show me individual orders", "List all customers", "Show me order IDs", "Give me every customer's details"]:
        assert ask(t).kind == "unsupported", t


def test_why_answer_retrieves_the_verified_metrics():
    a = ask(WHY)
    r = a.audit["result"]
    sn = D.store_nights()
    s = D.slot_totals()
    assert r["night_cm"] == round(OFF["cm_refund_adjusted_night"], 4) and r["day_cm"] == round(OFF["cm_refund_adjusted_day"], 4)
    assert r["night_total"] == round(float(s.loc["night", "contribution_margin"]), 2)
    assert r["losing"] == int((sn.contribution_margin < 0).sum()) and r["store_nights"] == len(sn) == 896
    assert r["avg_orders"] == round(float(sn.orders.mean()), 2)
    assert r["break_even"] == round(2300 / (sn.margin_before_store_cost.sum() / sn.orders.sum()), 2)
    t = flat(a)
    for v in (T.inr(OFF["cm_refund_adjusted_night"], 2), T.inr(OFF["cm_refund_adjusted_day"], 2), "₹2,300", f"{sn.orders.mean():.1f} orders",
              f"{r['losing']} of 896", T.lakh(s.loc["night", "contribution_margin"])):
        assert v in t, v


@pytest.mark.parametrize("text", SIX)
def test_six_variations_answer_with_consistent_metrics(text):
    a = ask(text)
    assert a.kind == "observed", (text, a.kind)
    t = flat(a)
    sn = D.store_nights()
    be = 2300 / (sn.margin_before_store_cost.sum() / sn.orders.sum())
    # each variation states at least one of the shared, verified figures, with identical values
    shared = [T.inr(OFF["cm_refund_adjusted_night"], 2), T.inr(OFF["cm_refund_adjusted_day"], 2), f"{be:.1f}"]
    assert any(v in t for v in shared), (text, t[:200])
    if "break even" not in text:
        assert T.inr(OFF["cm_refund_adjusted_night"], 2) in t, text


def test_six_variations_classification():
    assert [E.parse(t).intent for t in SIX] == ["why_night_loses", "why_night_loses", "cm", "break_even",
                                                 "why_night_loses", "night_vs_day"]
