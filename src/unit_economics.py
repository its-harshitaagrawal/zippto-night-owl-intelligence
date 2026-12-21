"""
Zippto Night Owl - Stage 4: unit economics and financial analysis.

Run from the project root, after src/build_model.py:
    python src/unit_economics.py

1. Runs every query in sql/stage4_unit_economics.sql against data/model/night_owl.duckdb.
2. Recomputes the same tables independently in pandas from data/model/fact_orders.csv
   and checks that both agree.
3. Saves result tables to reports/stage4/*.csv and charts to reports/stage4/charts/*.png.
"""
import re
from pathlib import Path

import duckdb
import matplotlib
matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data" / "model"
OUT = ROOT / "reports" / "stage4"
CHARTS = OUT / "charts"
SQL_FILE = ROOT / "sql" / "stage4_unit_economics.sql"

# Chart palette (validated reference palette: blue/red diverging, grey midpoint).
INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, RED, GREY = "#257de0", "#dc3c3d", "#9c9c9c"
SERIES = {"day": "#257de0", "night": "#f47230"}  # categorical slots 1 and 2
DIVERGING = LinearSegmentedColormap.from_list(
    "red_grey_blue", ["#a32a2b", "#ec4647", "#f4b4b4", "#efefef", "#9dc8f7", "#338ced", "#1757ac"])
CITY_ORDER = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]


def rupees(v, decimals=0, sign=False):
    """Format money as Rs with a proper minus sign: -24.4 -> '−₹24', +12 -> '+₹12'."""
    v = round(v, decimals) + 0.0  # + 0.0 turns -0.0 into 0.0
    body = f"₹{abs(v):,.{decimals}f}"
    if v < 0:
        return "−" + body
    return ("+" + body) if sign and v > 0 else body


# --------------------------------------------------------------------------
# 1. SQL
# --------------------------------------------------------------------------
def run_sql():
    print("\nStep 1 - run SQL queries")
    text = SQL_FILE.read_text(encoding="utf-8")
    blocks = re.split(r"^-- name: (\w+)\s*$", text, flags=re.M)[1:]
    queries = dict(zip(blocks[::2], blocks[1::2]))
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    results = {}
    for name, sql in queries.items():
        try:
            results[name] = con.execute(sql).df()
        except duckdb.Error as err:
            raise RuntimeError(f"SQL query '{name}' failed: {err}") from err
    con.close()
    for name, df in results.items():
        print(f"  {name}: {len(df)} rows")
    return results


# --------------------------------------------------------------------------
# 2. Independent pandas recomputation
# --------------------------------------------------------------------------
def pandas_tables():
    fo = pd.read_csv(MODEL / "fact_orders.csv")
    fsn = pd.read_csv(MODEL / "fact_store_nights.csv")
    sl = fo[fo["is_since_launch"]].copy()
    sl["before_store"] = sl["cm_before_refunds"] + sl["store_night_cost"] - sl["refund_margin_loss"]

    slot = sl.groupby("slot").agg(
        orders=("order_id", "size"), gmv=("gmv", "sum"),
        contribution_margin=("contribution_margin", "sum"),
        cm_before_refunds=("cm_before_refunds", "sum"),
        cm_per_order=("contribution_margin", "mean"),
        cm_before_refunds_per_order=("cm_before_refunds", "mean")).reset_index()

    city_slot = sl.groupby(["city", "slot"]).agg(
        orders=("order_id", "size"), cm_per_order=("contribution_margin", "mean"),
        contribution_margin=("contribution_margin", "sum")).reset_index()

    hour = sl.groupby("ist_hour").agg(
        orders=("order_id", "size"), cm_per_order=("contribution_margin", "mean"),
        cm_before_store_cost_per_order=("before_store", "mean")).reset_index()

    city_hour = sl[sl["is_night"]].groupby(["city", "ist_hour"]).agg(
        orders=("order_id", "size"), cm_per_order=("contribution_margin", "mean")).reset_index()

    weekly = fo.groupby(["week", "slot"]).agg(
        orders=("order_id", "size"), cm_per_order=("contribution_margin", "mean")).reset_index()

    night = fo[fo["is_night"]]
    per_sn = night.assign(m=night["net_revenue"] - night["rider_cost"] - night["packaging_cost"]
                          - night["refund_margin_loss"]).groupby(["store_id", "ist_date"])["m"].sum()
    sn = fsn.set_index(["store_id", "night_date"])
    sn_cm = per_sn.reindex(sn.index, fill_value=0.0) - sn["store_night_cost"]
    store_nights = sn_cm.rename("contribution_margin").reset_index()
    return {"slot_economics": slot, "city_slot": city_slot, "hour_economics": hour,
            "city_hour_night": city_hour, "weekly_all_weeks": weekly, "store_night_pnl": store_nights}


def reconcile(sql, py):
    print("\nStep 2 - compare SQL with independent pandas")
    keys = {"slot_economics": ["slot"], "city_slot": ["city", "slot"], "hour_economics": ["ist_hour"],
            "city_hour_night": ["city", "ist_hour"], "weekly_all_weeks": ["week", "slot"],
            "store_night_pnl": ["store_id", "night_date"]}
    rows = []
    for name, k in keys.items():
        a = sql[name].copy()
        b = py[name].copy()
        if "night_date" in k:
            a["night_date"] = pd.to_datetime(a["night_date"]).dt.strftime("%Y-%m-%d")
        a, b = a.set_index(k).sort_index(), b.set_index(k).sort_index()
        same_keys = a.index.equals(b.index)
        for col in b.columns:
            ok = same_keys and np.allclose(a[col].astype(float), b[col].astype(float), atol=0.005)
            rows.append({"table": name, "column": col, "match": ok})
    t = pd.DataFrame(rows)
    print(t.groupby("table")["match"].agg(["size", "sum"]).rename(
        columns={"size": "columns_checked", "sum": "columns_matching"}).to_string())
    assert t["match"].all(), t[~t["match"]].to_string()
    print(f"  All {len(t)} column checks match.")


# --------------------------------------------------------------------------
# 3. Charts
# --------------------------------------------------------------------------
def style(ax, title, subtitle=None, ylabel=None, xlabel=None):
    ax.set_title(title, loc="left", fontsize=13, color=INK, pad=22 if subtitle else 10, fontweight="bold")
    if subtitle:
        ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=9.5, color=INK_2)
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    for s in ["left", "bottom"]:
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK_2, labelsize=9)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK_2, fontsize=9.5)
    if xlabel:
        ax.set_xlabel(xlabel, color=INK_2, fontsize=9.5)


def save(fig, name):
    fig.savefig(CHARTS / name, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"  reports/stage4/charts/{name}")


def chart_heatmap(city_hour):
    grid = city_hour.pivot(index="city", columns="ist_hour", values="cm_per_order").loc[CITY_ORDER]
    orders = city_hour.pivot(index="city", columns="ist_hour", values="orders").loc[CITY_ORDER]
    lim = max(abs(grid.values.min()), abs(grid.values.max()), 1)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    im = ax.imshow(grid.values, cmap=DIVERGING, norm=TwoSlopeNorm(0, -lim, lim), aspect="auto")
    labels = ["12-1 AM", "1-2 AM", "2-3 AM", "3-4 AM"]
    ax.set_xticks(range(4), labels)
    ax.set_yticks(range(len(CITY_ORDER)), CITY_ORDER)
    for i in range(grid.shape[0]):
        for j in range(grid.shape[1]):
            v = grid.values[i, j]
            ax.text(j, i - 0.08, rupees(v), ha="center", va="center", fontsize=11,
                    color="white" if abs(v) > lim * 0.55 else INK, fontweight="bold")
            ax.text(j, i + 0.25, f"{orders.values[i, j]:,} orders", ha="center", va="center",
                    fontsize=7.5, color="white" if abs(v) > lim * 0.55 else INK_2)
    ax.tick_params(length=0, colors=INK_2)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("Contribution margin per night order, by city and hour", loc="left",
                 fontsize=13, color=INK, fontweight="bold", pad=22)
    ax.text(0, 1.03, "Since launch (28 Sep - 22 Nov 2026). Red = loss per order. Includes store-night cost "
            "and 22% refund loss.", transform=ax.transAxes, fontsize=9, color=INK_2)
    cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
    cb.set_label("₹ per order", color=INK_2, fontsize=9)
    cb.ax.tick_params(colors=INK_2, labelsize=8)
    cb.outline.set_visible(False)
    save(fig, "01_city_hour_heatmap.png")


def chart_waterfall(wf):
    steps = [("GMV", "gmv", "total"), ("Discount", "discount", "step"),
             ("Cost of goods (78%)", "cost_of_goods", "step"), ("Delivery fee", "delivery_fee", "step"),
             ("Net revenue", "net_revenue", "total"), ("Rider", "rider_cost", "step"),
             ("Packaging", "packaging_cost", "step"), ("Store-night", "store_night_cost", "step"),
             ("Refund loss", "refund_margin_loss", "step"), ("Contribution\nmargin", "contribution_margin", "total")]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5), sharey=True)
    for ax, slot in zip(axes, ["night", "day"]):
        row = wf.set_index("slot").loc[slot]
        level = 0.0
        for i, (label, col, kind) in enumerate(steps):
            v = float(row[col])
            if kind == "total":
                bottom, height, color = 0, v, (GREY if v >= 0 else RED)
                level = v
            else:
                bottom, height = level, v
                color = BLUE if v >= 0 else RED
                level += v
            ax.bar(i, height, bottom=bottom, color=color, width=0.7, edgecolor="white", linewidth=1)
            top, low = max(bottom, bottom + height), min(bottom, bottom + height)
            text = rupees(v) if kind == "total" else rupees(v, sign=True)
            if v >= 0:
                ax.text(i, top + 6, text, ha="center", va="bottom", fontsize=8.5, color=INK)
            else:
                ax.text(i, low - 6, text, ha="center", va="top", fontsize=8.5, color=INK)
        ax.axhline(0, color=AXIS, linewidth=1)
        ax.set_xticks(range(len(steps)), [s[0] for s in steps], rotation=35, ha="right", fontsize=8.5)
        style(ax, f"{slot.capitalize()} order", ylabel="₹ per average order" if slot == "night" else None)
        ax.title.set_position((0, 1.06))
    axes[0].set_ylim(top=wf["gmv"].max() * 1.12)
    fig.suptitle("From GMV to contribution margin: the average order since launch", x=0.06, ha="left",
                 fontsize=14, fontweight="bold", color=INK, y=1.12)
    fig.text(0.06, 1.015, "Grey = totals, blue = adds money, red = costs. Same ₹ scale on both panels.",
             fontsize=9.5, color=INK_2)
    save(fig, "02_waterfall_per_order.png")


def chart_weekly(weekly):
    fig, ax = plt.subplots(figsize=(10, 4.6))
    for slot in ["day", "night"]:
        d = weekly[weekly["slot"] == slot]
        ax.plot(d["week"], d["cm_per_order"], color=SERIES[slot], linewidth=2, marker="o", markersize=5)
        last = d.iloc[-1]
        ax.text(last["week"] + 0.25, last["cm_per_order"], f"{slot.capitalize()}  {rupees(last['cm_per_order'])}",
                va="center", fontsize=9.5, color=INK)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.axvline(8.5, color=GREY, linewidth=1, linestyle="--")
    ax.text(8.65, 45, "Night launch\n(week 9)", fontsize=8.5, color=INK_2, va="center")
    ax.set_xticks(range(1, 17))
    ax.set_xlim(0.5, 18.2)
    style(ax, "Contribution margin per order, by week",
          "Day orders stay steady; night orders lose money every week since launch.",
          ylabel="₹ per order", xlabel="Week (week 1 starts 3 Aug 2026)")
    save(fig, "03_weekly_cm_per_order.png")


def chart_city(city_slot):
    d = city_slot[city_slot["slot"] == "night"].set_index("city").loc[CITY_ORDER[::-1]]
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.barh(d.index, d["cm_per_order"], color=[RED if v < 0 else BLUE for v in d["cm_per_order"]], height=0.55)
    for i, (v, n) in enumerate(zip(d["cm_per_order"], d["orders"])):
        ax.text(v - 1.5 if v < 0 else v + 1.5, i, f"{rupees(v, 1)}  ({n:,} orders)", va="center",
                ha="right" if v < 0 else "left", fontsize=9, color=INK)
    ax.axvline(0, color=AXIS, linewidth=1)
    lo = min(d["cm_per_order"].min() * 1.6, -10)
    ax.set_xlim(lo, max(5, d["cm_per_order"].max() + 5))
    style(ax, "Contribution margin per night order, by city", "Since launch. Every city loses money at night.",
          xlabel="₹ per night order")
    ax.yaxis.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    save(fig, "04_city_night_cm.png")


def chart_store_nights(pnl, be):
    fig, ax = plt.subplots(figsize=(10, 4.4))
    v = pnl["contribution_margin"]
    bins = np.arange(np.floor(v.min() / 250) * 250, np.ceil(v.max() / 250) * 250 + 250, 250)
    neg, pos = v[v < 0], v[v >= 0]
    ax.hist(neg, bins=bins, color=RED, edgecolor="white", linewidth=1, label=f"Loss-making ({len(neg):,})")
    ax.hist(pos, bins=bins, color=BLUE, edgecolor="white", linewidth=1, label=f"Profitable ({len(pos):,})")
    ax.axvline(0, color=INK_2, linewidth=1)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK)
    style(ax, "Contribution margin of each store-night",
          f"All {len(v):,} store-nights since launch (16 stores x 56 nights), after the ₹2,300 store cost.",
          ylabel="Number of store-nights", xlabel="₹ contribution margin per store-night")
    save(fig, "05_store_night_distribution.png")


def chart_hourly(hour):
    fig, ax = plt.subplots(figsize=(11, 4.4))
    ax.bar(hour["ist_hour"], hour["cm_per_order"],
           color=[RED if v < 0 else BLUE for v in hour["cm_per_order"]], width=0.7)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.set_xticks(range(24), [f"{h:02d}" for h in range(24)])
    style(ax, "Contribution margin per order, by hour of day (IST)",
          "Since launch. Hours 00-03 are night; no delivered orders were placed at 04-05 after launch.",
          ylabel="₹ per order", xlabel="Hour the order was placed (IST)")
    save(fig, "06_hourly_cm_per_order.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    sql = run_sql()
    reconcile(sql, pandas_tables())

    print("\nStep 3 - save result tables")
    for name, df in sql.items():
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"  reports/stage4/{name}.csv")

    print("\nStep 4 - draw charts")
    chart_heatmap(sql["city_hour_night"])
    chart_waterfall(sql["per_order_waterfall"])
    chart_weekly(sql["weekly_all_weeks"])
    chart_city(sql["city_slot"])
    chart_store_nights(sql["store_night_pnl"], sql["break_even"])
    chart_hourly(sql["hour_economics"])

    print("\nStep 5 - headline numbers (since launch, headline CM = Option A)")
    s = sql["slot_economics"].set_index("slot")
    pnl = sql["store_night_pnl"]
    for slot in ["night", "day"]:
        r = s.loc[slot]
        print(f"  {slot:5s}: {int(r.orders):,} orders | CM/order Rs {r.cm_per_order:,.2f} "
              f"(literal formula Rs {r.cm_before_refunds_per_order:,.2f}) | total CM Rs {r.contribution_margin:,.0f}")
    print(f"  loss-making store-nights: {(pnl['contribution_margin'] < 0).sum():,} of {len(pnl):,}")
    print("\nDone. SQL and pandas agree; tables and charts saved.")


if __name__ == "__main__":
    main()
