"""
Frequency vs retention in the free-night-delivery experiment (intention-to-treat).

Every rate uses the randomised assignment (dim_experiment_assignment, 21,098 free delivery / 20,902 control) as its
denominator, so group differences keep the randomisation. Retention is measured from which customers ordered in which
weeks, never from order counts alone. One clearly labelled exception is the "among customers who started" view, which
conditions on converting and is therefore not randomised.

Outputs (aggregated by experiment group, no customer rows):
    reports/stage6/retention_itt.csv          one row per metric: both groups, difference, 95% CI, p-value
    reports/stage6/retention_itt_weekly.csv   one row per week and group: active, returning and first-time night customers
Run: python src/experiment_retention.py
"""
import math
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "reports" / "stage6"

PER_CUSTOMER = """
with a as (select customer_id, experiment_group from dim_experiment_assignment),
n as (select customer_id, week from fact_orders where is_night)
select a.customer_id, a.experiment_group,
       count(n.week) as night_orders,
       count(distinct n.week) as night_weeks,
       max(case when n.week between 9 and 12 then 1 else 0 end) as active_9_12,
       max(case when n.week between 13 and 16 then 1 else 0 end) as active_13_16,
       min(n.week) as first_week
from a left join n using (customer_id)
group by 1, 2
"""

WEEKLY = """
with a as (select customer_id, experiment_group from dim_experiment_assignment),
w as (select distinct customer_id, week from fact_orders where is_night),
f as (select customer_id, min(week) as first_week from w group by 1)
select w.week, a.experiment_group,
       count(*) as active_night_customers,
       sum(case when w.week > f.first_week then 1 else 0 end) as returning_night_customers,
       sum(case when w.week = f.first_week then 1 else 0 end) as first_time_night_customers
from w join a using (customer_id) join f using (customer_id)
group by 1, 2 order by 1, 2
"""


def _z(p):
    return 0.5 * math.erfc(-p / math.sqrt(2))


def two_props(x1, n1, x0, n0):
    """Difference in proportions (free - control), 95% Wald CI, two-sided z-test p-value (pooled)."""
    p1, p0 = x1 / n1, x0 / n0
    d = p1 - p0
    se = math.sqrt(p1 * (1 - p1) / n1 + p0 * (1 - p0) / n0)
    pp = (x1 + x0) / (n1 + n0)
    se0 = math.sqrt(pp * (1 - pp) * (1 / n1 + 1 / n0))
    p = 2 * (1 - _z(abs(d) / se0)) if se0 > 0 else float("nan")
    return p1, p0, d, d - 1.959964 * se, d + 1.959964 * se, p


def build(con):
    c = con.execute(PER_CUSTOMER).df()
    g = {k: v for k, v in c.groupby("experiment_group")}
    F, C = g["free_delivery"], g["control"]
    rows = []

    def add(metric, what, x1, n1, x0, n0, denominator, randomised=True):
        p1, p0, d, lo, hi, p = two_props(x1, n1, x0, n0)
        rows.append({"metric": metric, "measures": what, "free_delivery": p1, "control": p0, "difference": d, "ci_low": lo,
                     "ci_high": hi, "p_value": p, "free_n": n1, "control_n": n0, "denominator": denominator,
                     "randomised_comparison": randomised, "method": "two-proportion z-test, 95% Wald CI"})

    add("Placed at least one night order (penetration)", "penetration",
        (F.night_orders >= 1).sum(), len(F), (C.night_orders >= 1).sum(), len(C), "all assigned customers")
    add("Placed two or more night orders (repeat)", "repeat",
        (F.night_orders >= 2).sum(), len(F), (C.night_orders >= 2).sum(), len(C), "all assigned customers")
    add("Ordered at night in two or more different weeks", "repeat",
        (F.night_weeks >= 2).sum(), len(F), (C.night_weeks >= 2).sum(), len(C), "all assigned customers")
    add("Ordered at night in both weeks 9-12 and weeks 13-16", "retention",
        ((F.active_9_12 == 1) & (F.active_13_16 == 1)).sum(), len(F), ((C.active_9_12 == 1) & (C.active_13_16 == 1)).sum(), len(C),
        "all assigned customers")
    add("Ordered at night in weeks 13-16 (still active late)", "retention",
        (F.active_13_16 == 1).sum(), len(F), (C.active_13_16 == 1).sum(), len(C), "all assigned customers")
    add("First night order in weeks 13-16 (late starters)", "acquisition",
        F.first_week.between(13, 16).sum(), len(F), C.first_week.between(13, 16).sum(), len(C), "all assigned customers")
    w = con.execute(WEEKLY).df().set_index(["week", "experiment_group"])
    last = int(w.index.get_level_values(0).max())
    add(f"Ordered at night in week {last} (last week)", "persistence",
        w.loc[(last, "free_delivery"), "active_night_customers"], len(F), w.loc[(last, "control"), "active_night_customers"], len(C),
        "all assigned customers")
    add(f"Returning night customer in week {last} (had ordered at night in an earlier week)", "persistence",
        w.loc[(last, "free_delivery"), "returning_night_customers"], len(F), w.loc[(last, "control"), "returning_night_customers"], len(C),
        "all assigned customers")
    f9, c9 = F[F.active_9_12 == 1], C[C.active_9_12 == 1]
    add("Of customers who ordered at night in weeks 9-12, share who ordered again in weeks 13-16", "retention (conditional)",
        (f9.active_13_16 == 1).sum(), len(f9), (c9.active_13_16 == 1).sum(), len(c9),
        "customers active at night in weeks 9-12 (not randomised)", randomised=False)
    summary = pd.DataFrame(rows)

    w = con.execute(WEEKLY).df()
    w["assigned"] = w.experiment_group.map({"free_delivery": len(F), "control": len(C)})
    for col in ("active_night_customers", "returning_night_customers", "first_time_night_customers"):
        w[col.replace("_customers", "_share")] = w[col] / w["assigned"]
    return summary, w


def main():
    con = duckdb.connect(str(DB), read_only=True)
    s, w = build(con)
    con.close()
    OUT.mkdir(parents=True, exist_ok=True)
    s.to_csv(OUT / "retention_itt.csv", index=False)
    w.to_csv(OUT / "retention_itt_weekly.csv", index=False)
    pd.set_option("display.width", 200)
    print(s[["metric", "free_delivery", "control", "difference", "ci_low", "ci_high", "p_value"]].to_string(index=False))
    print(w.to_string(index=False))


if __name__ == "__main__":
    main()
