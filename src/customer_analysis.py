"""
Zippto Night Owl - Stage 7: customer habit, daytime spillover and segments.

Run from the project root, after src/build_model.py:
    python src/customer_analysis.py

Three questions:
  A. Habit     - once someone orders at night, do they keep coming back?
  B. Spillover - do night customers order MORE during the day because of night delivery?
  C. Segments  - which night customers exist, and what is each group worth?

Method: every table is built twice - once in SQL (sql/stage7_customers.sql) and once
independently in pandas from data/model/fact_orders.csv - and the two must match.

Writes reports/stage7/*.csv and reports/stage7/charts/*.png.
"""
import re
from pathlib import Path

import duckdb
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data" / "model"
SQL_FILE = ROOT / "sql" / "stage7_customers.sql"
OUT = ROOT / "reports" / "stage7"
CHARTS = OUT / "charts"

LAST_NIGHT = pd.Timestamp("2026-11-22")  # last night date in the data (asserted below)
PRE_WEEKS = POST_WEEKS = 8
EDGE_HOURS = [22, 23, 4, 5]               # day-slot hours right next to the night window
SEGMENTS = ["0 never-night", "1 one-time", "2 occasional", "3 regular"]
SEG_LABEL = {"0 never-night": "Never-night", "1 one-time": "One-time (1)",
             "2 occasional": "Occasional (2-3)", "3 regular": "Regular (4+)"}
T, C = "free_delivery", "control"

INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, GREY = "#257de0", "#f47230", "#9c9c9c"


def segment_of(n):
    """Same rule as the SQL CASE: 0 / 1 / 2-3 / 4+ night orders since launch."""
    return np.select([n == 0, n == 1, n <= 3], SEGMENTS[:3], SEGMENTS[3])


# --------------------------------------------------------------------------
# 1. SQL
# --------------------------------------------------------------------------
def run_sql():
    print("\nStep 1 - run SQL queries")
    text = SQL_FILE.read_text(encoding="utf-8")
    blocks = re.split(r"^-- name: (\w+)\s*$", text, flags=re.M)[1:]
    queries = dict(zip(blocks[::2], blocks[1::2]))
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    res = {}
    for name, sql in queries.items():
        try:
            res[name] = con.execute(sql).df()
        except duckdb.Error as err:
            raise RuntimeError(f"SQL query '{name}' failed: {err}") from err
    con.close()
    for name, df in res.items():
        print(f"  {name}: {len(df)} rows")
    return res


# --------------------------------------------------------------------------
# 2. Independent pandas rebuild of every SQL table
# --------------------------------------------------------------------------
def pandas_tables():
    fo = pd.read_csv(MODEL / "fact_orders.csv", parse_dates=["ist_date"])
    cust = pd.read_csv(MODEL / "dim_customers.csv")
    night = fo[fo["is_night"] & fo["is_since_launch"]]
    assert night["ist_date"].max() == LAST_NIGHT, "data now ends on a different night - update LAST_NIGHT"
    day = fo[~fo["is_night"]]

    def per_cust(df, how="size", col=None):
        g = df.groupby("customer_id")
        return g.size() if how == "size" else g[col].sum()

    u = cust[["customer_id", "city", "experiment_group"]].set_index("customer_id")
    u["night_orders"] = per_cust(night)
    u["first_night_date"] = night.groupby("customer_id")["ist_date"].min()
    u["first_night_week"] = night.groupby("customer_id")["week"].min()
    u["pre_day_orders"] = per_cust(day[~day["is_since_launch"]])
    u["post_day_orders"] = per_cust(day[day["is_since_launch"]])
    edge = fo[fo["ist_hour"].isin(EDGE_HOURS)]
    u["pre_edge_orders"] = per_cust(edge[~edge["is_since_launch"]])
    u["post_edge_orders"] = per_cust(edge[edge["is_since_launch"]])
    u["pre_day_cm"] = per_cust(day[~day["is_since_launch"]], "sum", "contribution_margin")
    u["post_day_cm"] = per_cust(day[day["is_since_launch"]], "sum", "contribution_margin")
    u["night_cm"] = per_cust(night, "sum", "contribution_margin")
    u["night_var_margin"] = night.assign(v=night["contribution_margin"] + night["store_night_cost"]) \
                                 .groupby("customer_id")["v"].sum()
    fill = [c for c in u.columns if c not in ("city", "experiment_group", "first_night_date", "first_night_week")]
    u[fill] = u[fill].fillna(0)
    u["segment"] = segment_of(u["night_orders"].to_numpy())
    u = u.reset_index()

    # cohort retention
    act = night[["customer_id", "week"]].drop_duplicates()
    act = act.merge(u[["customer_id", "first_night_week"]], on="customer_id")
    act["weeks_since_first"] = act["week"] - act["first_night_week"]
    coh = act.groupby(["first_night_week", "weeks_since_first"]).size().rename("active_customers").reset_index()
    sizes = u.groupby("first_night_week").size().rename("cohort_size")
    coh = coh.merge(sizes, left_on="first_night_week", right_index=True)
    coh["active_share"] = coh["active_customers"] / coh["cohort_size"]
    coh = coh.rename(columns={"first_night_week": "cohort_week"})

    # fixed-window repeat
    n = night[["customer_id", "ist_date"]].merge(u[["customer_id", "first_night_date", "experiment_group"]],
                                                 on="customer_id")
    gap = (n["ist_date"] - n["first_night_date"]).dt.days
    n["r14"], n["r28"] = gap.between(1, 14), gap.between(1, 28)
    flags = n.groupby(["customer_id", "experiment_group", "first_night_date"])[["r14", "r28"]].max().reset_index()
    rows = []
    for g, d in flags.groupby("experiment_group"):
        e14 = d[d["first_night_date"] <= LAST_NIGHT - pd.Timedelta(days=14)]
        e28 = d[d["first_night_date"] <= LAST_NIGHT - pd.Timedelta(days=28)]
        rows.append({"experiment_group": g, "eligible_14d": len(e14), "repeated_14d": int(e14["r14"].sum()),
                     "eligible_28d": len(e28), "repeated_28d": int(e28["r28"].sum())})
    rep = pd.DataFrame(rows)

    # weekly day orders
    typ = np.where(u["night_orders"] > 0, "night customer", "never-night")
    wk = day.merge(pd.DataFrame({"customer_id": u["customer_id"], "customer_type": typ}), on="customer_id") \
            .groupby(["week", "customer_type"]).size().rename("day_orders").reset_index()
    return {"customer_table": u, "cohort_retention": coh, "repeat_windows": rep, "weekly_day_orders": wk}


def crosscheck(sql, pdf):
    print("\nStep 2 - cross-check every SQL table against an independent pandas rebuild")
    keys = {"customer_table": ["customer_id"], "cohort_retention": ["cohort_week", "weeks_since_first"],
            "repeat_windows": ["experiment_group"], "weekly_day_orders": ["week", "customer_type"]}
    checks = 0
    for name, k in keys.items():
        a = sql[name].copy()
        b = pdf[name].copy()
        if "first_night_date" in a:
            a["first_night_date"] = pd.to_datetime(a["first_night_date"])
        a = a.sort_values(k).reset_index(drop=True)
        b = b[a.columns].sort_values(k).reset_index(drop=True)
        assert len(a) == len(b), f"{name}: row counts differ ({len(a)} vs {len(b)})"
        for col in a.columns:
            x, y = a[col], b[col]
            if pd.api.types.is_datetime64_any_dtype(x):
                ok = (x.dt.strftime("%Y-%m-%d").fillna("none") == y.dt.strftime("%Y-%m-%d").fillna("none")).all()
            elif pd.api.types.is_numeric_dtype(x) and pd.api.types.is_numeric_dtype(y):
                ok = np.allclose(x.astype(float).fillna(-1), y.astype(float).fillna(-1), atol=1e-6)
            else:
                ok = (x.astype(str) == y.astype(str)).all()
            checks += 1
            assert ok, f"{name}.{col}: SQL and pandas disagree"
        print(f"  OK   {name}: {len(a):,} rows x {len(a.columns)} columns identical")
    print(f"  {checks} column checks passed")


# --------------------------------------------------------------------------
# Statistics helpers
# --------------------------------------------------------------------------
def welch(a, b):
    """Difference in means a - b with Welch 95% CI and two-sided p-value."""
    r = stats.ttest_ind(a, b, equal_var=False)
    ci = r.confidence_interval(0.95)
    return a.mean() - b.mean(), ci.low, ci.high, r.pvalue


def fmt_p(p):
    return "< 0.0001" if p < 0.0001 else f"{p:.4f}"


# --------------------------------------------------------------------------
# A. Habit
# --------------------------------------------------------------------------
def habit(res):
    print("\nStep 3 - habit: do night customers come back?")
    coh = res["cohort_retention"]
    mat = coh.pivot(index="cohort_week", columns="weeks_since_first", values="active_share")
    for wk in mat.index:          # weeks after week 16 are unobserved -> NaN, never 0
        mat.loc[wk, [k for k in mat.columns if wk + k > 16]] = np.nan
    later = coh[coh["weeks_since_first"] >= 1]
    pooled = later.groupby("weeks_since_first").apply(
        lambda d: d["active_customers"].sum() / d["cohort_size"].sum(), include_groups=False)
    print("  Share of each cohort ordering at night again, by weeks since first night order (pooled):")
    for k, v in pooled.items():
        print(f"    week +{k}: {v:.1%}")
    print(f"  Range across all observed cohort-weeks (+1 to +7): {later['active_share'].min():.1%} to "
          f"{later['active_share'].max():.1%}")

    rep = res["repeat_windows"].set_index("experiment_group")
    rows = []
    for h in (14, 28):
        e, r = rep[f"eligible_{h}d"], rep[f"repeated_{h}d"]
        p_all = r.sum() / e.sum()
        pt, pc = r[T] / e[T], r[C] / e[C]
        pool = r.sum() / e.sum()
        z = (pt - pc) / np.sqrt(pool * (1 - pool) * (1 / e[T] + 1 / e[C]))
        p = 2 * stats.norm.sf(abs(z))
        rows.append({"window_days": h, "eligible": int(e.sum()), "repeated": int(r.sum()), "repeat_rate": p_all,
                     "repeat_rate_free_delivery": pt, "repeat_rate_control": pc, "difference": pt - pc, "p_value": p})
        print(f"  Repeat within {h} days: {p_all:.1%} of {int(e.sum()):,} eligible first-time night customers "
              f"(free delivery {pt:.1%} vs control {pc:.1%}, p {fmt_p(p)})")
    return mat, pooled.rename("pooled_active_share").reset_index(), pd.DataFrame(rows)


# --------------------------------------------------------------------------
# B. Daytime spillover
# --------------------------------------------------------------------------
def spillover(u):
    print("\nStep 4 - spillover: do night customers order more during the day?")
    nc = u[u["night_orders"] > 0]
    nn = u[u["night_orders"] == 0]
    rows = []

    def add(test, a, b, unit):
        d, lo, hi, p = welch(a, b)
        rows.append({"test": test, "night_customers": a.mean(), "never_night": b.mean(), "difference": d,
                     "ci_low": lo, "ci_high": hi, "p_value": p, "unit": unit})
        print(f"  {test}: night {a.mean():.4f} vs never-night {b.mean():.4f}, diff {d:+.4f} "
              f"[{lo:+.4f}, {hi:+.4f}], p {fmt_p(p)}")

    # 1. selection check: were they different BEFORE night delivery existed?
    add("Pre-launch day orders per week (selection check)",
        nc["pre_day_orders"] / PRE_WEEKS, nn["pre_day_orders"] / PRE_WEEKS, "orders/week")
    add("Pre-launch day CM per customer (selection check)", nc["pre_day_cm"], nn["pre_day_cm"], "Rs (8 weeks)")
    # 2. difference-in-differences: change after launch, night customers minus never-night customers
    add("Change in day orders per week, post minus pre (DiD)",
        (nc["post_day_orders"] - nc["pre_day_orders"]) / POST_WEEKS,
        (nn["post_day_orders"] - nn["pre_day_orders"]) / POST_WEEKS, "orders/week")
    add("Change in day CM per customer, post minus pre (DiD)",
        nc["post_day_cm"] - nc["pre_day_cm"], nn["post_day_cm"] - nn["pre_day_cm"], "Rs (8 weeks)")
    # 3. cannibalisation of the hours next to the night window (22-23 h and 04-05 h)
    add("Change in edge-hour orders (22-23 h, 04-05 h), post minus pre (DiD)",
        nc["post_edge_orders"] - nc["pre_edge_orders"], nn["post_edge_orders"] - nn["pre_edge_orders"],
        "orders (8 weeks)")

    seg_rows = []
    for s in SEGMENTS[1:]:
        a = u[u["segment"] == s]
        d, lo, hi, p = welch((a["post_day_orders"] - a["pre_day_orders"]) / POST_WEEKS,
                             (nn["post_day_orders"] - nn["pre_day_orders"]) / POST_WEEKS)
        seg_rows.append({"segment": s, "customers": len(a), "did_day_orders_per_week": d, "ci_low": lo,
                         "ci_high": hi, "p_value": p})
        print(f"  DiD day orders/week, {SEG_LABEL[s]}: {d:+.4f} [{lo:+.4f}, {hi:+.4f}], p {fmt_p(p)}")
    return pd.DataFrame(rows), pd.DataFrame(seg_rows)


# --------------------------------------------------------------------------
# C. Segments and customer value
# --------------------------------------------------------------------------
def segments(u):
    print("\nStep 5 - segments: who are the night customers and what are they worth?")
    total_night = u["night_orders"].sum()
    g = u.groupby("segment")
    seg = pd.DataFrame({
        "customers": g.size(),
        "night_orders": g["night_orders"].sum(),
        "night_orders_per_customer": g["night_orders"].mean(),
        "pre_day_cm_per_customer": g["pre_day_cm"].mean(),
        "post_day_cm_per_customer": g["post_day_cm"].mean(),
        "night_var_margin_per_customer": g["night_var_margin"].mean(),
        "night_cm_per_customer": g["night_cm"].mean(),
        "night_cm_total": g["night_cm"].sum(),
        "share_free_delivery": g["experiment_group"].apply(lambda s: (s == T).mean()),
    }).reindex(SEGMENTS)
    nc_total = seg.loc[SEGMENTS[1:], "customers"].sum()
    seg["share_of_night_customers"] = np.where(seg.index == SEGMENTS[0], np.nan, seg["customers"] / nc_total)
    seg["share_of_night_orders"] = seg["night_orders"] / total_night
    seg["night_cm_per_night_order"] = seg["night_cm_total"] / seg["night_orders"].replace(0, np.nan)
    seg["post_total_cm_per_customer"] = seg["post_day_cm_per_customer"] + seg["night_cm_per_customer"]
    seg = seg.reset_index()
    for r in seg.itertuples():
        extra = "" if r.segment == SEGMENTS[0] else (
            f", {r.share_of_night_customers:.1%} of night customers, {r.share_of_night_orders:.1%} of night orders, "
            f"night CM/customer {r.night_cm_per_customer:,.2f}")
        print(f"  {SEG_LABEL[r.segment]}: {r.customers:,} customers{extra}, day CM/customer "
              f"pre {r.pre_day_cm_per_customer:,.2f} -> post {r.post_day_cm_per_customer:,.2f}")

    # Does the experiment group change the segment mix? (all 42,000 assigned customers)
    ct = pd.crosstab(u["experiment_group"], u["segment"]).reindex(columns=SEGMENTS)
    chi2, p, dof, _ = stats.chi2_contingency(ct)
    mix = (ct.div(ct.sum(axis=1), axis=0)).T.reset_index()
    mix.columns.name = None
    mix["chi2_p_value"] = p
    print(f"  Segment mix by experiment group (share of assigned customers), chi-square p {fmt_p(p)}:")
    for r in mix.itertuples():
        print(f"    {SEG_LABEL[r.segment]}: free delivery {getattr(r, T):.2%} vs control {getattr(r, C):.2%}")

    # City view of night customers
    nc = u[u["night_orders"] > 0]
    city = nc.groupby("city").agg(night_customers=("customer_id", "size"),
                                  night_orders_per_customer=("night_orders", "mean"),
                                  night_cm_per_customer=("night_cm", "mean"),
                                  post_day_cm_per_customer=("post_day_cm", "mean"))
    city["regular_share"] = nc.groupby("city")["segment"].apply(lambda s: (s == SEGMENTS[3]).mean())
    city["customers_in_city"] = u.groupby("city").size()
    city["night_adoption_rate"] = city["night_customers"] / city["customers_in_city"]
    city = city.reset_index().sort_values("night_cm_per_customer")
    print("  Night customers by city:")
    for r in city.itertuples():
        print(f"    {r.city}: adoption {r.night_adoption_rate:.1%}, regular share {r.regular_share:.1%}, "
              f"night CM/customer {r.night_cm_per_customer:,.2f}")
    return seg, mix, city


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------
def style(ax, title, subtitle=None, xlabel=None, ylabel=None):
    ax.set_title(title, loc="left", fontsize=13, color=INK, fontweight="bold", pad=22 if subtitle else 10)
    if subtitle:
        ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=9.5, color=INK_2)
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    for s in ["left", "bottom"]:
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK_2, labelsize=9)
    ax.set_axisbelow(True)
    if xlabel:
        ax.set_xlabel(xlabel, color=INK_2, fontsize=9.5)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK_2, fontsize=9.5)


def save(fig, name):
    fig.savefig(CHARTS / name, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"  reports/stage7/charts/{name}")


def chart_cohorts(mat, sizes):
    m = mat.drop(columns=0) * 100           # week +0 is 100% by definition
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    cmap = matplotlib.colors.LinearSegmentedColormap.from_list("blue", ["#eaf3fd", "#9dc8f7", "#257de0", "#0d4a91"])
    cmap.set_bad("#f3f3f3")
    ax.imshow(np.ma.masked_invalid(m.values), cmap=cmap, vmin=0, vmax=50, aspect="auto")
    for i in range(m.shape[0]):
        for j in range(m.shape[1]):
            v = m.values[i, j]
            ax.text(j, i, "not yet\nobserved" if np.isnan(v) else f"{v:.0f}%", ha="center", va="center",
                    fontsize=7 if np.isnan(v) else 9, color=INK_2 if np.isnan(v) else INK)
    ax.set_xticks(range(m.shape[1]), [f"+{k}" for k in m.columns])
    ax.set_yticks(range(m.shape[0]), [f"Week {w}  (n={sizes[w]:,})" for w in m.index])
    for s in ax.spines.values():
        s.set_visible(False)
    style(ax, "About 1 in 3 night customers order at night again in any later week",
          "Share of each first-night-order cohort that ordered at night again, by weeks since that first order.",
          xlabel="Weeks since first night order", ylabel="Cohort (week of first night order)")
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_visible(False)
    save(fig, "01_cohort_retention.png")


def chart_day_orders(res, u):
    wk = res["weekly_day_orders"].copy()
    n = {"night customer": int((u["night_orders"] > 0).sum()), "never-night": int((u["night_orders"] == 0).sum())}
    wk["per_customer"] = wk["day_orders"] / wk["customer_type"].map(n)
    fig, ax = plt.subplots(figsize=(10, 4.6))
    for t, col, lab in [("night customer", BLUE, f"Night customers (n={n['night customer']:,})"),
                        ("never-night", ORANGE, f"Never-night customers (n={n['never-night']:,})")]:
        d = wk[wk["customer_type"] == t]
        ax.plot(d["week"], d["per_customer"], color=col, linewidth=2, marker="o", markersize=5, label=lab)
    ax.axvline(8.5, color=INK_2, linewidth=1, linestyle="--")
    top = wk["per_customer"].max() * 1.35
    ax.text(8.6, top * 0.95, "Night delivery launches", fontsize=9, color=INK_2, va="top")
    ax.set_ylim(0, top)
    ax.set_xlim(0.5, 16.5)
    ax.set_xticks(range(1, 17))
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.legend(frameon=False, fontsize=9, loc="lower right")
    style(ax, "Night customers did not start ordering more during the day",
          "Day-slot orders (04:00-23:59 IST) per customer per week, before and after night delivery launched.",
          xlabel="Week", ylabel="Day orders per customer per week")
    save(fig, "02_day_orders_weekly.png")


def chart_segment_value(seg):
    s = seg.set_index("segment").loc[SEGMENTS]
    store = s["night_cm_per_customer"] - s["night_var_margin_per_customer"]   # negative: store-night cost share
    bars = [("Day CM", s["post_day_cm_per_customer"], BLUE),
            ("Night margin before store cost", s["night_var_margin_per_customer"], ORANGE),
            ("Share of ₹2,300 store-night cost", store, GREY)]
    fig, ax = plt.subplots(figsize=(11, 5.2))
    x = np.arange(len(s))
    w = 0.26
    for j, (lab, vals, col) in enumerate(bars):
        pos = x + (j - 1) * (w + 0.02)
        ax.bar(pos, vals, w, color=col, label=lab)
        for i, v in enumerate(vals):
            if v == 0:
                continue
            txt = f"₹{v:,.0f}" if v > 0 else f"−₹{abs(v):,.0f}"
            ax.text(pos[i], v + (6 if v > 0 else -6), txt, ha="center", va="bottom" if v > 0 else "top",
                    fontsize=8.5, color=INK)
    lo = store.min() - 120
    for i, r in enumerate(s.itertuples()):
        t = r.post_total_cm_per_customer
        ax.text(i, lo + 15, f"Total CM ₹{t:,.0f}", ha="center", fontsize=9.5, color=INK, fontweight="bold")
    ax.axhline(0, color=INK_2, linewidth=1)
    ax.set_xticks(x, [f"{SEG_LABEL[k]}\n{n:,} customers" for k, n in s["customers"].items()], fontsize=9)
    ax.set_ylim(lo, s["post_day_cm_per_customer"].max() * 1.45)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.legend(frameon=False, fontsize=9, loc="upper right", ncol=3)
    style(ax, "Night orders earn money before the fixed store cost; the store cost turns them negative",
          "Margin per customer, 8 weeks since launch. Total CM = day CM + night margin − store-night cost share.",
          ylabel="₹ per customer")
    save(fig, "03_segment_value.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    res = run_sql()
    crosscheck(res, pandas_tables())
    u = res["customer_table"]
    assert len(u) == 42_000 and u["customer_id"].is_unique
    mat, pooled, rep = habit(res)
    spill, spill_seg = spillover(u)
    seg, mix, city = segments(u)

    print("\nStep 6 - save tables and charts")
    outputs = [("customer_table", u), ("cohort_retention", res["cohort_retention"]),
               ("cohort_matrix", mat.reset_index()), ("pooled_return_rate", pooled), ("repeat_windows", rep),
               ("weekly_day_orders", res["weekly_day_orders"]), ("spillover_tests", spill),
               ("spillover_by_segment", spill_seg), ("segments", seg), ("segment_mix_by_group", mix),
               ("night_customers_by_city", city)]
    for name, df in outputs:
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"  reports/stage7/{name}.csv")
    chart_cohorts(mat, res["cohort_retention"].groupby("cohort_week")["cohort_size"].first())
    chart_day_orders(res, u)
    chart_segment_value(seg)
    print("\nStage 7 analysis complete.")


if __name__ == "__main__":
    main()
