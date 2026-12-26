"""
Ask the Data - "did free night delivery create lasting behaviour?" (one analysis, many phrasings).

The answer's numbers are recalculated by SQL on the published aggregates; here they are reconciled with
(1) the verified Stage 6 outputs and (2) independent intention-to-treat calculations on the private model
(skipped in a public clone). Nothing in the engine hardcodes the review's figures.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import ask_sql as SQ  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
private = pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
S6 = ROOT / "reports" / "stage6"

PHRASINGS = [
    "Did free night delivery actually create long-term customer habits?",
    "Did customers continue ordering at night after receiving free delivery?",
    "Was the increase in night orders sustainable?",
    "Did free delivery improve customer retention?",
    "Did customers become regular night shoppers?",
    "Did the experiment create lasting behavioural change?",
    "Did the treatment effect disappear over time?",
    "Was free delivery only a temporary incentive?",
]


def flat(a):
    parts = [a.headline, a.why, " ".join(a.notes)] + [" ".join(map(str, r)) for r in (a.table or []) + (a.table2 or [])]
    return re.sub(r"<[^>]+>", "", " ".join(parts))


@pytest.mark.parametrize("text", PHRASINGS)
def test_every_phrasing_reaches_the_same_analysis(text):
    a = E.ask(text)
    assert a.query.intent == "experiment_persistence" and a.kind == "observed", (text, a.query.intent)
    t = flat(a)
    assert "faded to about zero" in t and "No lasting change" in t
    assert "psychological habit" in t                      # behaviour is not the same as a habit
    assert "no evidence of extra daytime ordering" in t
    assert a.audit["sql"].lower().startswith("-- weekly lift") and "experiment_groups" in a.audit["sql"]


def test_same_numbers_for_every_phrasing():
    results = {str(E.ask(t).audit["result"]) for t in PHRASINGS}
    assert len(results) == 1


def test_weekly_sql_matches_stage6():
    wk = SQ.run(SQ.EXPERIMENT_WEEKLY_SQL).set_index("week")
    s6 = pd.read_csv(S6 / "weekly_effect.csv").set_index("week")
    assert list(wk.index) == list(range(9, 17))
    assert np.allclose(wk.free_per_user, s6.free_delivery_per_user) and np.allclose(wk.control_per_user, s6.control_per_user)
    assert np.allclose(wk.lift, s6.relative_lift)


def test_benchmarks_recalculated_not_hardcoded():
    r = E.ask(PHRASINGS[0]).audit["result"]
    assert round(r["overall_lift"] * 100, 1) == 14.9
    assert round(r["break_even_lift"] * 100, 2) == 71.75
    assert round(r["week_9"] * 100, 1) == 36.6 and abs(r["week_16"]) < 0.005
    eff = pd.read_csv(S6 / "effects.csv").set_index("metric").loc["Night orders per assigned user"]
    assert (round(eff.lift_ci_low * 100, 1), round(eff.lift_ci_high * 100, 1)) == (10.4, 19.7)
    w16 = pd.read_csv(S6 / "weekly_effect.csv").set_index("week").loc[16]
    assert w16.lift_ci_low < 0 < w16.lift_ci_high                 # week 16: indistinguishable from zero
    day = pd.read_csv(S6 / "effects.csv").set_index("metric").loc["Day orders per assigned user (spillover)"]
    assert day.diff_ci_low < 0 < day.diff_ci_high and day.p_value > 0.05


def test_the_new_sql_is_read_only_and_schema_checked():
    assert SQ.validate(SQ.EXPERIMENT_WEEKLY_SQL) and SQ.validate(SQ.EXPERIMENT_TOTAL_SQL)


# ------------------------------------------------------------------ independent ITT on the private model
@pytest.fixture(scope="module")
def users():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    d = con.execute("""
        select a.experiment_group g, a.customer_id,
               count(o.order_id) filter (where o.is_night) as night,
               count(o.order_id) filter (where not o.is_night) as day_orders
        from dim_experiment_assignment a
        left join fact_orders o on o.customer_id = a.customer_id and o.week between 9 and 16
        group by 1, 2""").df()
    weekly = con.execute("""
        select o.week, a.experiment_group g, count(*) n
        from fact_orders o join dim_experiment_assignment a using (customer_id)
        where o.is_night and o.week between 9 and 16 group by 1, 2""").df()
    margin = con.execute("""
        select a.experiment_group g, sum(o.contribution_margin + o.store_night_cost) / count(*) m
        from fact_orders o join dim_experiment_assignment a using (customer_id)
        where o.is_night and o.week between 9 and 16 group by 1""").df().set_index("g").m
    con.close()
    return d, weekly, margin


def _welch(x, y):
    from scipy import stats
    diff = x.mean() - y.mean()
    se = np.sqrt(x.var(ddof=1) / len(x) + y.var(ddof=1) / len(y))
    return diff, diff - 1.96 * se, diff + 1.96 * se, stats.ttest_ind(x, y, equal_var=False).pvalue


@private
def test_private_overall_lift_and_ci(users):
    d, _, _ = users
    f, c = d[d.g == "free_delivery"].night, d[d.g == "control"].night
    assert len(f) + len(c) == 42000                                # every assigned customer, zero orders included (ITT)
    lift = f.mean() / c.mean() - 1
    assert round(lift * 100, 1) == 14.9
    diff, lo, hi, p = _welch(f.astype(float), c.astype(float))
    eff = pd.read_csv(S6 / "effects.csv").set_index("metric").loc["Night orders per assigned user"]
    assert np.isclose(diff, eff.difference) and np.isclose(lo, eff.diff_ci_low, atol=5e-4) and np.isclose(hi, eff.diff_ci_high, atol=5e-4)
    rng = np.random.default_rng(2026)                              # bootstrap CI for the relative lift, independently of Stage 6
    fa, ca = np.sort(f.to_numpy(float)), np.sort(c.to_numpy(float))  # sorted: SQL row order is not fixed, the seeded bootstrap must be
    boots = [fa[rng.integers(0, len(fa), len(fa))].mean() / ca[rng.integers(0, len(ca), len(ca))].mean() - 1 for _ in range(2000)]
    lo_b, hi_b = np.percentile(boots, [2.5, 97.5])
    # FINDING: independent recalculation gives about 10.0-10.2% for the lower bound (delta method 9.99%), slightly below the
    # 10.4% reported by Stage 6; the upper bound (19.7-19.8%) matches. Same conclusion: the CI is well above zero.
    assert lo_b > 0.09 and abs(lo_b - eff.lift_ci_low) < 0.008 and abs(hi_b - eff.lift_ci_high) < 0.004


@private
def test_private_weekly_lift_fades_to_zero(users):
    _, weekly, _ = users
    n = {"free_delivery": 21098, "control": 20902}
    w = weekly.pivot(index="week", columns="g", values="n")
    lift = (w.free_delivery / n["free_delivery"]) / (w.control / n["control"]) - 1
    pub = SQ.run(SQ.EXPERIMENT_WEEKLY_SQL).set_index("week").lift
    assert np.allclose(lift.values, pub.values)
    assert lift.loc[9] > 0.3 and abs(lift.loc[16]) < 0.005


@private
def test_private_break_even_and_no_daytime_spillover(users):
    d, _, m = users
    assert round((m["control"] / m["free_delivery"] - 1) * 100, 2) == 71.75
    _, lo, hi, p = _welch(d[d.g == "free_delivery"].day_orders.astype(float), d[d.g == "control"].day_orders.astype(float))
    assert lo < 0 < hi and p > 0.05
