"""
Ask the Data - experiment reporting: frequency vs retention (ITT) and labelled significance (26 Dec).

Every retention figure is recomputed here from the private model with an independent pandas calculation; the significance
numbers are recomputed from per-customer night orders. Existing Stage 6 benchmarks must stay unchanged.
"""
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import data as D  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
Q = "Did free night delivery actually increase customer retention, or did it only temporarily increase order frequency?"
RET = D.report(6, "retention_itt").set_index("metric")


def flat(a):
    return re.sub(r"<[^>]+>", "", a.headline + " " + " ".join(" ".join(map(str, r)) for _, _, _, rows in a.extra for r in rows))


def test_existing_benchmarks_unchanged():
    a = E.ask(Q)
    r = a.audit["result"]
    e = D.effect("Night orders per assigned user")
    assert round(r["overall_lift"], 3) == 0.149 and round(e.lift_ci_low, 3) == 0.104 and round(e.lift_ci_high, 3) == 0.197
    assert round(r["week_9"], 3) == 0.366 and abs(r["week_16"]) < 0.0005
    h = re.sub(r"<[^>]+>", "", a.headline)
    assert "14.9%" in h and "10.4% to 19.7%" in h and "36.6%" in h and "0.0%" in h and "no extra daytime ordering" in h


def test_answer_separates_frequency_retention_acquisition_penetration():
    a = E.ask(Q)
    assert a.query.intent == "experiment_persistence"
    labels = [lab for _, lab, _, _ in a.extra]
    assert labels[0].startswith("Conclusion") and "new intention-to-treat measures" in labels[1] and "weekly night customers" in labels[2]
    concl = {row[0].split(" (")[0]: row[1] for row in a.extra[0][3]}
    assert set(concl) >= {"Frequency", "Penetration", "Acquisition", "Retention", "Repeat ordering within the 8 weeks"}
    assert concl["Frequency"].startswith("Increased, but temporarily")
    pen, late = RET.loc["Placed at least one night order (penetration)"], RET.loc["Ordered at night in weeks 13-16 (still active late)"]
    assert concl["Penetration"].startswith("Not increased") == (pen.p_value >= 0.05)
    assert concl["Retention"].startswith("Not increased") == (late.p_value >= 0.05)
    assert "Frequency vs retention" in a.headline
    # the existing verified findings stay in their own table, apart from the new measures
    assert a.table2_label.startswith("Observed data · existing Stage 6 and Stage 7 findings")


def test_penetration_equals_stage6_conversion():
    conv = D.effect("Night conversion (>= 1 night order)")
    pen = RET.loc["Placed at least one night order (penetration)"]
    assert np.isclose(pen.free_delivery, conv.free_delivery) and np.isclose(pen.control, conv.control)
    assert np.isclose(pen.p_value, conv.p_value, rtol=1e-6)


def test_weekly_file_is_consistent():
    w = D.report(6, "retention_itt_weekly")
    assert set(w.week) == set(range(9, 17))
    assert (w.active_night_customers == w.returning_night_customers + w.first_time_night_customers).all()
    for g, x in w.groupby("experiment_group"):
        ever = RET.loc["Placed at least one night order (penetration)", g]
        assert np.isclose(x.first_time_night_customers.sum() / x.assigned.iloc[0], ever)   # first-timers add up to everyone who ever ordered
    assert w.active_night_customers.min() >= 10                                             # no small cells


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_retention_recomputed_independently_from_the_database():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    a = con.execute("select customer_id, experiment_group from dim_experiment_assignment").df()
    o = con.execute("select customer_id, week from fact_orders where is_night").df()
    con.close()
    n = o.groupby("customer_id").week.agg(["size", "nunique", "min"])
    e = o.assign(h1=o.week <= 12, h2=o.week >= 13).groupby("customer_id")[["h1", "h2"]].any()
    c = a.set_index("customer_id").join(n).join(e).fillna({"size": 0, "nunique": 0, "h1": False, "h2": False})
    calc = {"Placed at least one night order (penetration)": c["size"] >= 1,
            "Placed two or more night orders (repeat)": c["size"] >= 2,
            "Ordered at night in two or more different weeks": c["nunique"] >= 2,
            "Ordered at night in both weeks 9-12 and weeks 13-16": c.h1.astype(bool) & c.h2.astype(bool),
            "Ordered at night in weeks 13-16 (still active late)": c.h2.astype(bool),
            "First night order in weeks 13-16 (late starters)": c["min"].between(13, 16)}
    for metric, flag in calc.items():
        for g in ("free_delivery", "control"):
            assert np.isclose(flag[c.experiment_group == g].mean(), RET.loc[metric, g]), (metric, g)
    w16 = o[o.week == 16].customer_id.unique()
    for g in ("free_delivery", "control"):
        ids = c.index[c.experiment_group == g]
        assert np.isclose(np.isin(ids, w16).mean(), RET.loc["Ordered at night in week 16 (last week)", g])


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_significance_numbers_recomputed_from_the_database():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    x = con.execute("""select a.experiment_group g, count(o.customer_id) n from dim_experiment_assignment a
                       left join fact_orders o on o.customer_id = a.customer_id and o.is_night group by a.customer_id, 1""").df()
    con.close()
    f, c = x[x.g == "free_delivery"].n, x[x.g == "control"].n
    d = f.mean() - c.mean()
    se = math.sqrt(f.var(ddof=1) / len(f) + c.var(ddof=1) / len(c))
    stats = pytest.importorskip("scipy.stats")
    p = stats.ttest_ind(f, c, equal_var=False).pvalue    # Welch t-test, as in Stage 6
    e = D.effect("Night orders per assigned user")
    assert np.isclose(d, e.difference) and np.isclose(d / c.mean(), e.relative_lift)
    assert abs((d - 1.96 * se) - e.diff_ci_low) < 2e-4 and abs((d + 1.96 * se) - e.diff_ci_high) < 2e-4
    assert np.isclose(p, e.p_value, rtol=1e-6) and f"{p:.1e}" == f"{e.p_value:.1e}"


def test_significance_answer_labels_each_interval():
    a = E.ask("Is the free delivery effect statistically significant?")
    e = D.effect("Night orders per assigned user")
    h = re.sub(r"<[^>]+>", "", a.headline)
    assert f"{e.difference:.4f}" in h and f"95% CI for this absolute difference: {e.diff_ci_low:.4f} to {e.diff_ci_high:.4f}" in h
    assert f"95% bootstrap CI for the relative lift: {E.pct(e.lift_ci_low, 1)} to {E.pct(e.lift_ci_high, 1)}" in h
    assert f"Welch t-test p = {e.p_value:.1e}" in h
    rows = {r[0]: r for r in a.table}
    assert rows["2. 95% CI for the absolute difference"][1] == f"{e.diff_ci_low:.4f} to {e.diff_ci_high:.4f}"
    assert rows["4. 95% CI for the relative lift"][2] == "bootstrap over customers"
    n = " ".join(a.notes)
    assert "does not show that free delivery was profitable" in n and "8 weeks" in n and "same stores and riders" in n
    assert a.audit["result"]["p_value"] == float(e.p_value)
