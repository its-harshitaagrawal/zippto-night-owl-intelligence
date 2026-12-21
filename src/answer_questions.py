"""
Zippto Night Owl - Stage 5: answer the 12 official business questions.

Run from the project root, after src/build_model.py:
    python src/answer_questions.py

For every question:
  - the SQL answer comes from sql/stage5_business_questions.sql (DuckDB, on the model);
  - a Python answer is recomputed independently from Stage 2 files
    (data/processed) and the RAW cost/assignment files, without using the model;
  - both must agree, or the script stops.
Writes reports/stage5/answer_table.csv, reports/stage5/qNN.csv and
reports/stage5/master_answer_table.md (answers + definitions + SQL).
"""
import json
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
MODEL = ROOT / "data" / "model"
OUT = ROOT / "reports" / "stage5"
SQL_FILE = ROOT / "sql" / "stage5_business_questions.sql"

QUESTIONS = {
    "q01": "How many delivered orders are there after cleaning (all 16 weeks)?",
    "q02": "What is the net GMV (GMV minus refunds) by city since launch? Rank the cities.",
    "q03": "What share of orders since launch are night orders (%)?",
    "q04": "What is the average order value (GMV) of night orders and of day orders since launch?",
    "q05": "What is the on-time % (delivered within the promised minutes) for night and for day orders since launch?",
    "q06": "What is the contribution margin per order for night and for day orders since launch?",
    "q07": "Which city has the most negative contribution margin per night order?",
    "q08": "What is the night repeat rate: of customers with at least one night order since launch, what % placed 2 or more?",
    "q09": "What is the refund rate (refunded GMV as % of GMV) for night and for day orders since launch?",
    "q10": "How many duplicate order rows did you remove?",
    "q11": "How many raw rows have timestamps stamped in UTC?",
    "q12": "Experiment: night orders per assigned user since launch, free-delivery vs control, and % lift?",
}


def md_table(df):
    """Small Markdown table writer (avoids needing the optional 'tabulate' package)."""
    def cell(x):
        if isinstance(x, (float, np.floating)):
            return f"{x:,.4f}"
        if isinstance(x, (int, np.integer)):
            return f"{x:,}"
        return str(x)
    head = "| " + " | ".join(df.columns) + " |"
    sep = "|" + "---|" * len(df.columns)
    rows = ["| " + " | ".join(cell(x) for x in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep] + rows)


def inr(v, d=0):
    """Indian-style rupees: 32123772 -> '₹3,21,23,772'; negatives get a real minus sign."""
    whole, _, frac = f"{abs(v):.{d}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(i - 2, 0):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    s = "₹" + whole + (f".{frac}" if frac else "")
    return ("−" + s) if round(v, d) < 0 else s


# --------------------------------------------------------------------------
# SQL answers
# --------------------------------------------------------------------------
def load_sql():
    text = SQL_FILE.read_text(encoding="utf-8").replace("{ROOT}", ROOT.as_posix())
    parts = re.split(r"^-- name: (q\d\d)\s*$", text, flags=re.M)[1:]
    return dict(zip(parts[::2], [p.strip() for p in parts[1::2]]))


def run_sql(queries):
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    out = {}
    for q, sql in queries.items():
        try:
            out[q] = con.execute(sql).df()
        except duckdb.Error as err:
            raise RuntimeError(f"SQL for {q} failed: {err}") from err
    con.close()
    return out


def sql_values(r):
    """Reduce each SQL result to the numbers the answer needs, keyed by name."""
    by = lambda df, k: df.set_index(k)
    v = {}
    v["q01"] = {"delivered_orders": r["q01"].iloc[0, 0]}
    v["q02"] = {f"net_gmv_{c}": x for c, x in by(r["q02"], "city")["net_gmv"].items()}
    v["q03"] = {"night_share_pct": r["q03"]["night_share_pct"].iloc[0]}
    v["q04"] = {f"aov_{s}": x for s, x in by(r["q04"], "slot")["aov"].items()}
    v["q05"] = {f"on_time_pct_{s}": x for s, x in by(r["q05"], "slot")["on_time_pct"].items()}
    q6 = by(r["q06"], "slot")
    v["q06"] = {**{f"cm_official_{s}": x for s, x in q6["cm_per_order_official"].items()},
                **{f"cm_refund_adjusted_{s}": x for s, x in q6["cm_per_order_refund_adjusted"].items()}}
    q7 = by(r["q07"], "city")
    v["q07"] = {**{f"cm_official_{c}": x for c, x in q7["cm_per_night_order_official"].items()},
                **{f"cm_refund_adjusted_{c}": x for c, x in q7["cm_per_night_order_refund_adjusted"].items()}}
    v["q08"] = {"night_customers": r["q08"]["night_customers"].iloc[0],
                "repeat_customers": r["q08"]["repeat_customers"].iloc[0],
                "repeat_rate_pct": r["q08"]["repeat_rate_pct"].iloc[0]}
    v["q09"] = {f"refund_rate_pct_{s}": x for s, x in by(r["q09"], "slot")["refund_rate_pct"].items()}
    v["q10"] = {"duplicate_rows_removed": r["q10"].iloc[0, 0]}
    v["q11"] = {"utc_rows": r["q11"]["utc_rows"].iloc[0]}
    q12 = by(r["q12"], "experiment_group")
    v["q12"] = {**{f"per_user_{g}": x for g, x in q12["night_orders_per_user"].items()},
                "lift_pct": q12.loc["free_delivery", "lift_vs_control_pct"]}
    return v


# --------------------------------------------------------------------------
# Independent Python answers (no model tables used)
# --------------------------------------------------------------------------
def python_values():
    d = pd.read_csv(PROC / "orders_delivered.csv")
    led = pd.read_csv(PROC / "refunds_ledger.csv")
    raw = pd.read_csv(RAW / "orders.csv", dtype=str, keep_default_na=False)
    assign = pd.read_csv(RAW / "experiment_assignment.csv", dtype=str)
    stores = pd.read_csv(RAW / "stores.csv", dtype=str)
    cost = json.loads((RAW / "cost_sheet.json").read_text(encoding="utf-8"))
    rider = pd.read_csv(RAW / "cost_rider_by_hour.csv").set_index("hour")["rider_cost_per_order"]

    sl = d[d["is_since_launch"]].copy()
    v = {"q01": {"delivered_orders": len(d)}}

    # Q2 - refunds taken from the LEDGER (not the order table), by original order's city.
    led_sl = led[led["is_since_launch"]]
    v["q02"] = {f"net_gmv_{c}": sl.loc[sl["city"] == c, "gmv"].sum() - led_sl.loc[led_sl["city"] == c, "refund_amount"].sum()
                for c in sl["city"].unique()}

    v["q03"] = {"night_share_pct": 100 * sl["is_night"].mean()}
    v["q04"] = {f"aov_{s}": g["gmv"].mean() for s, g in sl.groupby("slot")}
    on_time = sl["delivered_minutes"] <= sl["promised_minutes"]
    v["q05"] = {f"on_time_pct_{s}": 100 * on_time[g.index].mean() for s, g in sl.groupby("slot")}

    # Q6/Q7 - rebuild every cost from the raw cost files.
    gm = cost["gross_margin_on_goods"]
    sl["net_revenue"] = gm * (sl["gmv"] - sl["discount"]) + sl["delivery_fee"]
    sl["rider"] = sl["ist_hour"].map(rider)
    night = sl["is_night"]
    per_store_night = sl[night].groupby(["store_id", "ist_date"])["order_id"].transform("size")
    sl["store_cost"] = 0.0
    sl.loc[night, "store_cost"] = cost["night_store_cost_per_store_per_night_inr"] / per_store_night
    # Store-nights with zero orders still cost money: check none are missing.
    night_stores = stores.loc[stores["night_enabled"] == "True", "store_id"]
    calendar = len(night_stores) * len(pd.date_range("2026-09-28", "2026-11-22"))
    with_orders = sl[night].groupby(["store_id", "ist_date"]).ngroups
    unallocated = (calendar - with_orders) * cost["night_store_cost_per_store_per_night_inr"]
    sl["cm_official"] = sl["net_revenue"] - sl["rider"] - cost["packaging_cost_per_order"] - sl["store_cost"]
    sl["cm_refund_adjusted"] = sl["cm_official"] - gm * sl["refund_amount"]
    v["q06"] = {}
    for s, g in sl.groupby("slot"):
        extra = unallocated if s == "night" else 0.0  # zero-order nights would lower night CM
        v["q06"][f"cm_official_{s}"] = (g["cm_official"].sum() - extra) / len(g)
        v["q06"][f"cm_refund_adjusted_{s}"] = (g["cm_refund_adjusted"].sum() - extra) / len(g)
    nt = sl[night]
    v["q07"] = {**{f"cm_official_{c}": x for c, x in nt.groupby("city")["cm_official"].mean().items()},
                **{f"cm_refund_adjusted_{c}": x for c, x in nt.groupby("city")["cm_refund_adjusted"].mean().items()}}

    counts = nt.groupby("customer_id").size()
    v["q08"] = {"night_customers": len(counts), "repeat_customers": int((counts >= 2).sum()),
                "repeat_rate_pct": 100 * (counts >= 2).mean()}

    # Q9 - refunded GMV from the ledger, by the ORIGINAL order's slot.
    v["q09"] = {f"refund_rate_pct_{s}": 100 * led_sl.loc[led_sl["slot"] == s, "refund_amount"].sum()
                / sl.loc[sl["slot"] == s, "gmv"].sum() for s in ["night", "day"]}

    v["q10"] = {"duplicate_rows_removed": len(raw) - raw["order_id"].nunique()}
    v["q11"] = {"utc_rows": int(raw["created_at"].str.endswith("Z").sum())}

    # Q12 - group from the RAW assignment file; denominator = all assigned users.
    n = nt[["customer_id"]].merge(assign, on="customer_id", how="left", validate="many_to_one")
    assert n["experiment_group"].notna().all()
    per_user = n["experiment_group"].value_counts() / assign["experiment_group"].value_counts()
    v["q12"] = {"per_user_free_delivery": per_user["free_delivery"], "per_user_control": per_user["control"],
                "lift_pct": 100 * (per_user["free_delivery"] / per_user["control"] - 1)}
    return v


# --------------------------------------------------------------------------
# Answer text
# --------------------------------------------------------------------------
def answer_text(r):
    q2 = r["q02"]
    q4, q5, q6, q9 = (r[k].set_index("slot") for k in ["q04", "q05", "q06", "q09"])
    q7 = r["q07"]
    q8, q12 = r["q08"].iloc[0], r["q12"].set_index("experiment_group")
    worst = q7.iloc[0]
    worst_adj = q7.sort_values("cm_per_night_order_refund_adjusted").iloc[0]
    return {
        "q01": f"{r['q01'].iloc[0, 0]:,} delivered orders",
        "q02": "; ".join(f"{int(x.rank)}. {x.city} {inr(x.net_gmv)}" for x in q2.itertuples()),
        "q03": f"{r['q03']['night_share_pct'].iloc[0]:.2f}% ({r['q03']['night_orders'].iloc[0]:,} of {r['q03']['all_orders'].iloc[0]:,})",
        "q04": f"Night {inr(q4.loc['night','aov'], 2)}; day {inr(q4.loc['day','aov'], 2)}",
        "q05": f"Night {q5.loc['night','on_time_pct']:.2f}%; day {q5.loc['day','on_time_pct']:.2f}%",
        "q06": (f"Night {inr(q6.loc['night','cm_per_order_official'], 2)}, day {inr(q6.loc['day','cm_per_order_official'], 2)} "
                f"(official definition). With 22% refund loss: night {inr(q6.loc['night','cm_per_order_refund_adjusted'], 2)}, "
                f"day {inr(q6.loc['day','cm_per_order_refund_adjusted'], 2)}"),
        "q07": (f"{worst.city} ({inr(worst.cm_per_night_order_official, 2)} per night order; "
                f"{inr(worst.cm_per_night_order_refund_adjusted, 2)} with refund loss)"
                + ("" if worst_adj.city == worst.city else f" - refund-adjusted ranking puts {worst_adj.city} last")),
        "q08": f"{q8.repeat_rate_pct:.2f}% ({int(q8.repeat_customers):,} of {int(q8.night_customers):,} night customers)",
        "q09": f"Night {q9.loc['night','refund_rate_pct']:.2f}%; day {q9.loc['day','refund_rate_pct']:.2f}%",
        "q10": f"{r['q10'].iloc[0, 0]:,} duplicate rows",
        "q11": f"{r['q11']['utc_rows'].iloc[0]:,} of {r['q11']['raw_rows'].iloc[0]:,} raw rows",
        "q12": (f"Free delivery {q12.loc['free_delivery','night_orders_per_user']:.4f} vs control "
                f"{q12.loc['control','night_orders_per_user']:.4f} night orders per assigned user; "
                f"lift {q12.loc['free_delivery','lift_vs_control_pct']:+.2f}%"),
    }


DEFINITIONS = {
    "q01": "Rows in the cleaned delivered-orders table: deduplicated on order_id, test, refund and cancelled rows removed. Weeks 1-16.",
    "q02": "Delivered orders placed on/after 28 Sep 2026 00:00 IST. Net GMV = GMV - refunded amount, refunds linked to the original order (and its city).",
    "q03": "Night orders / all delivered orders since launch. Night = placed 00:00-03:59 IST.",
    "q04": "Mean GMV per delivered order since launch, by night/day.",
    "q05": "Share of delivered orders since launch with delivered_minutes <= promised_minutes (10 min day, 15 min night).",
    "q06": "Per order: 0.22 x (GMV - discount) + delivery fee - rider cost (by IST hour) - Rs 7 packaging - store-night cost (Rs 2,300 per night-enabled store-night, shared by that store-night's delivered night orders; all 896 calendar store-nights included). Refund-adjusted version also subtracts 0.22 x refunded GMV.",
    "q07": "Mean contribution margin per delivered night order since launch, by city (official definition; refund-adjusted shown too).",
    "q08": "Customers with >= 1 delivered night order since launch; % of them with >= 2 such orders.",
    "q09": "Sum of refunded amounts / sum of GMV, delivered orders since launch, night/day taken from the original order.",
    "q10": "Raw rows minus distinct order_ids in orders.csv (every repeated order_id appears exactly twice).",
    "q11": "Raw rows of orders.csv whose created_at ends in 'Z' (UTC; all from legacy_pos).",
    "q12": "Delivered night orders since launch / number of customers assigned to the group (all assigned, intention-to-treat). Lift = free_delivery / control - 1.",
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    queries = load_sql()
    print("\nStep 1 - run 12 SQL queries")
    res = run_sql(queries)
    for q, df in res.items():
        df.to_csv(OUT / f"{q}.csv", index=False)
        print(f"  {q}: {len(df)} row(s)")

    print("\nStep 2 - recompute every answer independently in Python and compare")
    sv, pv = sql_values(res), python_values()
    checks = []
    for q in QUESTIONS:
        assert sv[q].keys() == pv[q].keys(), f"{q}: different outputs {sv[q].keys()} vs {pv[q].keys()}"
        for k in sv[q]:
            a, b = float(sv[q][k]), float(pv[q][k])
            checks.append({"question": q, "value": k, "sql": a, "python": b,
                           "match": bool(np.isclose(a, b, rtol=1e-9, atol=1e-6))})
    chk = pd.DataFrame(checks)
    chk.to_csv(OUT / "sql_vs_python.csv", index=False)
    summary = chk.groupby("question")["match"].agg(["size", "sum"])
    for q, row in summary.iterrows():
        print(f"  {q}: {int(row['sum'])}/{int(row['size'])} values match")
    assert chk["match"].all(), chk[~chk["match"]].to_string()

    print("\nStep 3 - master answer table")
    ans = answer_text(res)
    table = pd.DataFrame({"question": list(QUESTIONS), "business_question": list(QUESTIONS.values()),
                          "definition": [DEFINITIONS[q] for q in QUESTIONS],
                          "answer": [ans[q] for q in QUESTIONS],
                          "sql_matches_python": [bool(summary.loc[q, "size"] == summary.loc[q, "sum"]) for q in QUESTIONS]})
    table.to_csv(OUT / "answer_table.csv", index=False, encoding="utf-8-sig")  # -sig: Excel shows the rupee sign
    lines = ["# Zippto Night Owl - master answer table (12 official questions)", "",
             "Generated by `src/answer_questions.py`. Every answer was computed in SQL (DuckDB) and "
             "independently in Python; all values match.", "",
             "| # | Question | Answer |", "|---|---|---|"]
    lines += [f"| {int(q[1:])} | {QUESTIONS[q]} | {ans[q]} |" for q in QUESTIONS]
    for q in QUESTIONS:
        lines += ["", f"## Q{int(q[1:])}. {QUESTIONS[q]}", "", f"**Answer:** {ans[q]}", "",
                  f"**Definition:** {DEFINITIONS[q]}", "", "```sql", queries[q].replace(ROOT.as_posix(), "."), "```", "",
                  "Result:", "", md_table(res[q])]
    (OUT / "master_answer_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for q in QUESTIONS:
        print(f"  Q{int(q[1:]):>2}: {ans[q]}")
    print("\n  reports/stage5/answer_table.csv")
    print("  reports/stage5/master_answer_table.md")
    print("  reports/stage5/sql_vs_python.csv")
    print("\nDone. All 12 answers agree between SQL and Python.")


if __name__ == "__main__":
    main()
