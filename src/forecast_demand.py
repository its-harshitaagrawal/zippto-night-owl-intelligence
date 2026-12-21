"""
Zippto Night Owl - Stage 8: 4-week night demand forecast (weeks 17-20).

Run from the project root, after src/build_model.py:
    python src/forecast_demand.py

What it does:
  1. Builds the daily night-order series per city (56 nights since launch) in SQL,
     and rebuilds it independently in pandas from the order table. They must match.
  2. Checks whether day of week matters for night demand.
  3. Backtests six simple forecasting methods: each method only sees the early weeks
     and has to predict weeks it has not seen. The method with the lowest error wins.
  4. Refits the winner on all 8 weeks and forecasts weeks 17-20 (23 Nov - 20 Dec 2026)
     per city, with a 95% range, and compares it with the break-even orders per store-night.

No forecasting library is needed: every method is a few lines of numpy, so each
one can be explained line by line.

Writes reports/stage8/*.csv and reports/stage8/charts/*.png.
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
SQL_FILE = ROOT / "sql" / "stage8_forecast.sql"
OUT = ROOT / "reports" / "stage8"
CHARTS = OUT / "charts"

HORIZON_WEEKS = 4
FIRST_FORECAST_NIGHT = pd.Timestamp("2026-11-23")    # Monday of week 17
STORE_NIGHT_COST = 2300
Z95 = 1.96
# Backtest folds: (name, training nights, test nights). Both start at launch night.
FOLDS = [("A: learn weeks 9-12, predict 13-16", 28, 28),
         ("B: learn weeks 9-14, predict 15-16", 42, 14)]
TIE_MARGIN = 0.005   # methods within 0.5 percentage points of WAPE count as tied

INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, RED, GREY = "#257de0", "#f47230", "#dc3c3d", "#9c9c9c"
CITY_ORDER = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]


# --------------------------------------------------------------------------
# 1. Data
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
    res["daily_city"]["night_date"] = pd.to_datetime(res["daily_city"]["night_date"])
    for name, df in res.items():
        print(f"  {name}: {len(df)} rows")
    return res


def crosscheck(res):
    """Rebuild the daily series from fact_orders.csv (orders, not store-nights) and compare."""
    print("\nStep 2 - cross-check the SQL series against an independent pandas rebuild")
    fo = pd.read_csv(MODEL / "fact_orders.csv", parse_dates=["ist_date"])
    night = fo[fo["is_night"] & fo["is_since_launch"]]
    p = night.groupby(["city", "ist_date"]).size().rename("night_orders").reset_index()
    s = res["daily_city"][["city", "night_date", "night_orders"]].rename(columns={"night_date": "ist_date"})
    m = s.merge(p, on=["city", "ist_date"], how="outer", suffixes=("_sql", "_pandas"), indicator=True)
    assert (m["_merge"] == "both").all(), "a city-night exists in one source only"
    assert (m["night_orders_sql"] == m["night_orders_pandas"]).all(), "daily night orders disagree"
    print(f"  OK   {len(m)} city-nights identical (4 cities x 56 nights)")
    fd = night.groupby("city").apply(lambda d: (d["experiment_group"] == "free_delivery")[d["week"] >= 13].mean(),
                                     include_groups=False)
    assert np.allclose(fd.sort_index().values,
                       res["free_delivery_share"].set_index("city")["free_delivery_share"].sort_index().values)
    print("  OK   free-delivery share of night orders (weeks 13-16) identical")
    assert len(m) == 4 * 56 and (res["daily_city"]["store_nights"] == 4).all()


# --------------------------------------------------------------------------
# 2. Forecasting methods. Each takes the training history y (one value per night)
#    and returns (forecast for the next h nights, effective number of nights the
#    level is estimated from - used for the uncertainty range).
# --------------------------------------------------------------------------
def m_full_mean(y, h, dow_train, dow_future):
    """Average of every night so far."""
    return np.repeat(y.mean(), h), len(y)


def m_recent_14(y, h, dow_train, dow_future):
    """Average of the last 14 nights."""
    return np.repeat(y[-14:].mean(), h), 14


def m_recent_7(y, h, dow_train, dow_future):
    """Average of the last 7 nights ("next weeks look like last week")."""
    return np.repeat(y[-7:].mean(), h), 7


def m_linear_trend(y, h, dow_train, dow_future):
    """Straight line through all nights so far, extended forward."""
    t = np.arange(len(y))
    slope, intercept = np.polyfit(t, y, 1)
    return intercept + slope * np.arange(len(y), len(y) + h), len(y)


def ses_fit(y):
    """Simple exponential smoothing: level = alpha*today + (1-alpha)*previous level.
    alpha is the value (0.01-1.00) with the smallest one-night-ahead squared error."""
    best = None
    for alpha in np.round(np.arange(0.01, 1.0001, 0.01), 2):
        level, sse = y[0], 0.0
        for v in y[1:]:
            sse += (v - level) ** 2
            level = alpha * v + (1 - alpha) * level
        if best is None or sse < best[0]:
            best = (sse, alpha, level)
    return best[1], best[2]


def m_exp_smoothing(y, h, dow_train, dow_future):
    alpha, level = ses_fit(y)
    return np.repeat(level, h), (2 - alpha) / alpha   # effective sample size of an EWMA


def m_recent_14_dow(y, h, dow_train, dow_future):
    """Last-14-night average, scaled by each weekday's ratio to the overall average."""
    factor = pd.Series(y).groupby(dow_train).mean() / y.mean()
    return y[-14:].mean() * factor.reindex(dow_future).to_numpy(), 14


METHODS = {
    "Average of all nights": m_full_mean,
    "Average of last 14 nights": m_recent_14,
    "Average of last 7 nights": m_recent_7,
    "Straight-line trend": m_linear_trend,
    "Exponential smoothing": m_exp_smoothing,
    "Last 14 nights x weekday pattern": m_recent_14_dow,
}


def noise_sd(y):
    """Night-to-night noise: spread of the last 28 nights around their own straight line."""
    tail = y[-28:]
    t = np.arange(len(tail))
    resid = tail - np.polyval(np.polyfit(t, tail, 1), t)
    return np.sqrt((resid ** 2).sum() / (len(tail) - 2))


def week_interval(point_week, sd, k_eff, nights=7):
    """95% range for a weekly total: nightly noise over 7 nights plus the uncertainty
    in the level itself (sd / sqrt(k_eff) per night, which does not average out)."""
    half = Z95 * np.sqrt(nights * sd ** 2 + (nights * sd / np.sqrt(k_eff)) ** 2)
    return point_week - half, point_week + half


# --------------------------------------------------------------------------
# 3. Day-of-week check
# --------------------------------------------------------------------------
def weekday_check(daily):
    print("\nStep 3 - does the day of the week change night demand?")
    rows = []
    for city, g in daily.groupby("city"):
        x = g["night_orders"] - g.groupby("week")["night_orders"].transform("mean")  # remove week level
        groups = [x[g["day_of_week"] == d] for d in g["day_of_week"].unique()]
        p = stats.f_oneway(*groups).pvalue
        idx = (g.groupby("day_of_week")["night_orders"].mean() / g["night_orders"].mean())
        rows.append({"city": city, "anova_p_value": p, "lowest_day": idx.idxmin(), "lowest_index": idx.min(),
                     "highest_day": idx.idxmax(), "highest_index": idx.max(),
                     "significant_after_bonferroni": p < 0.05 / 4})
        print(f"  {city}: p {p:.4f}; weekday index {idx.min():.3f} ({idx.idxmin()}) to "
              f"{idx.max():.3f} ({idx.idxmax()})")
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# 4. Backtest
# --------------------------------------------------------------------------
def backtest(daily):
    print("\nStep 4 - backtest: hide the later weeks, forecast them, measure the error")
    rows, cover = [], []
    for city, g in daily.groupby("city"):
        y = g["night_orders"].to_numpy(dtype=float)
        dow = g["day_of_week"].to_numpy()
        for fold, n_train, n_test in FOLDS:
            actual = y[n_train:n_train + n_test]
            for name, fn in METHODS.items():
                fc, k = fn(y[:n_train], n_test, dow[:n_train], dow[n_train:n_train + n_test])
                err = fc - actual
                wk_a = actual.reshape(-1, 7).sum(axis=1)
                wk_f = fc.reshape(-1, 7).sum(axis=1)
                rows.append({"city": city, "fold": fold, "method": name,
                             "wape": np.abs(err).sum() / actual.sum(),
                             "bias": err.sum() / actual.sum(),
                             "weekly_abs_pct_error": np.mean(np.abs(wk_f - wk_a) / wk_a)})
                lo, hi = week_interval(wk_f, noise_sd(y[:n_train]), k)
                for w in range(len(wk_a)):
                    cover.append({"city": city, "fold": fold, "method": name, "test_week": w + 1,
                                  "actual": wk_a[w], "forecast": wk_f[w], "low": lo[w], "high": hi[w],
                                  "inside": lo[w] <= wk_a[w] <= hi[w]})
    bt = pd.DataFrame(rows)
    cov = pd.DataFrame(cover)
    summ = bt.groupby("method").agg(mean_wape=("wape", "mean"), mean_bias=("bias", "mean"),
                                    mean_weekly_abs_pct_error=("weekly_abs_pct_error", "mean"))
    summ["interval_coverage"] = cov.groupby("method")["inside"].mean()
    summ = summ.sort_values("mean_wape").reset_index()
    for r in summ.itertuples():
        print(f"  {r.method:<34} daily WAPE {r.mean_wape:.2%}  bias {r.mean_bias:+.2%}  "
              f"weekly error {r.mean_weekly_abs_pct_error:.2%}  95% range caught {r.interval_coverage:.0%}")
    best = summ.iloc[0]
    tied = summ[summ["mean_wape"] <= best["mean_wape"] + TIE_MARGIN]["method"].tolist()
    print(f"  Lowest error: {best['method']}. Within 0.5 points of it: {', '.join(tied)}")
    return bt, cov, summ, best["method"], tied


# --------------------------------------------------------------------------
# 5. Forecast weeks 17-20
# --------------------------------------------------------------------------
def forecast(daily, method, res):
    print(f"\nStep 5 - forecast weeks 17-20 with: {method}")
    fn = METHODS[method]
    be = res["break_even"].set_index("city")
    fd = res["free_delivery_share"].set_index("city")["free_delivery_share"]
    late_lift = pd.read_csv(ROOT / "reports" / "stage6" / "early_vs_late.csv")["lift_weeks_13_16"].iloc[0]
    h = 7 * HORIZON_WEEKS
    dates = pd.date_range(FIRST_FORECAST_NIGHT, periods=h, freq="D")
    dow_future = dates.day_name().to_numpy()
    rows, totals = [], []
    for city, g in daily.groupby("city"):
        y = g["night_orders"].to_numpy(dtype=float)
        fc, k = fn(y, h, g["day_of_week"].to_numpy(), dow_future)
        sd = noise_sd(y)
        stores = int(g["store_nights"].iloc[0])
        margin = be.loc[city, "margin_before_store_cost"]
        # scenario: free delivery switched off -> free-delivery customers lose the recent lift
        stop_factor = 1 - fd[city] * late_lift / (1 + late_lift)
        wk = fc.reshape(-1, 7).sum(axis=1)
        lo, hi = week_interval(wk, sd, k)
        for i in range(HORIZON_WEEKS):
            sn = 7 * stores
            rows.append({"city": city, "week": 17 + i, "week_start": dates[7 * i].date(),
                         "forecast_orders": wk[i], "low_95": lo[i], "high_95": hi[i],
                         "orders_per_store_night": wk[i] / sn,
                         "low_per_store_night": lo[i] / sn, "high_per_store_night": hi[i] / sn,
                         "break_even_per_store_night": be.loc[city, "break_even_orders_per_store_night"],
                         "forecast_orders_if_free_delivery_stopped": wk[i] * stop_factor,
                         "expected_night_cm": wk[i] * margin - STORE_NIGHT_COST * sn})
        tot = wk.sum()
        tlo, thi = week_interval(tot, sd, k, nights=h)
        totals.append({"city": city, "forecast_orders_4wk": tot, "low_95": tlo, "high_95": thi,
                       "last_4wk_actual": y[-28:].sum(), "nightly_noise_sd": sd,
                       "orders_per_store_night": tot / (h * stores),
                       "break_even_per_store_night": be.loc[city, "break_even_orders_per_store_night"],
                       "share_of_break_even": tot / (h * stores) / be.loc[city, "break_even_orders_per_store_night"],
                       "forecast_if_free_delivery_stopped": tot * stop_factor,
                       "expected_night_cm_4wk": tot * margin - STORE_NIGHT_COST * h * stores,
                       "margin_per_order_before_store_cost": margin})
    weekly = pd.DataFrame(rows)
    tot = pd.DataFrame(totals).set_index("city").loc[CITY_ORDER].reset_index()
    for r in tot.itertuples():
        print(f"  {r.city}: {r.forecast_orders_4wk:,.0f} night orders in 4 weeks (95% range {r.low_95:,.0f} to "
              f"{r.high_95:,.0f}; last 4 weeks actual {r.last_4wk_actual:,.0f}) = {r.orders_per_store_night:.1f} per "
              f"store-night vs break-even {r.break_even_per_store_night:.1f} ({r.share_of_break_even:.0%})")
    all_tot = tot["forecast_orders_4wk"].sum()
    all_cm = tot["expected_night_cm_4wk"].sum()
    print(f"  All cities: {all_tot:,.0f} night orders; expected night CM {all_cm:,.0f} Rs over 4 weeks")
    print(f"  If free delivery stopped (recent lift {late_lift:.2%} removed): "
          f"{tot['forecast_if_free_delivery_stopped'].sum():,.0f} night orders")
    return weekly, tot


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------
def style(ax, title, subtitle=None, xlabel=None, ylabel=None, size=13):
    ax.set_title(title, loc="left", fontsize=size, color=INK, fontweight="bold", pad=22 if subtitle else 8)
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
    print(f"  reports/stage8/charts/{name}")


def chart_history_forecast(daily, weekly, method):
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.2), sharex=True)
    hist = daily.groupby(["city", "week"])["night_orders"].sum().reset_index()
    for ax, city in zip(axes.flat, CITY_ORDER):
        h = hist[hist["city"] == city]
        f = weekly[weekly["city"] == city]
        ax.fill_between(f["week"], f["low_95"], f["high_95"], color="#9dc8f7", alpha=0.6, linewidth=0,
                        label="95% range")
        ax.plot(h["week"], h["night_orders"], color=INK, linewidth=2, marker="o", markersize=5, label="Actual")
        ax.plot([h["week"].iloc[-1]] + f["week"].tolist(), [h["night_orders"].iloc[-1]] + f["forecast_orders"].tolist(),
                color=BLUE, linewidth=2, linestyle="--", marker="o", markersize=5, label="Forecast")
        ax.axvline(16.5, color=AXIS, linewidth=1)
        ax.set_ylim(0, max(h["night_orders"].max(), f["high_95"].max()) * 1.15)
        ax.yaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_xticks(range(9, 21))
        style(ax, city, size=11, ylabel="Night orders per week")
    axes[0, 0].legend(frameon=False, fontsize=8.5, loc="lower left")
    for ax in axes[1]:
        ax.set_xlabel("Week (17-20 = 23 Nov - 20 Dec 2026, forecast)", color=INK_2, fontsize=9.5)
    fig.suptitle(f"Night orders: 8 weeks of history and a 4-week forecast ({method.lower()})",
                 x=0.01, ha="left", fontsize=13, fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    save(fig, "01_history_and_forecast.png")


def chart_backtest(summ, best):
    d = summ.sort_values("mean_wape", ascending=False)
    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    cols = [BLUE if m == best else GREY for m in d["method"]]
    ax.barh(d["method"], d["mean_wape"] * 100, color=cols, height=0.6)
    for i, v in enumerate(d["mean_wape"] * 100):
        ax.text(v + 0.1, i, f"{v:.2f}%", va="center", fontsize=9, color=INK)
    ax.set_xlim(0, d["mean_wape"].max() * 100 * 1.15)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    style(ax, "Backtest error by method (lower is better)",
          "Average daily WAPE over 4 cities and 2 hidden-weeks tests. Blue = chosen method.",
          xlabel="Average absolute error as % of actual night orders")
    save(fig, "02_backtest_error.png")


def chart_break_even(tot):
    d = tot.set_index("city").loc[CITY_ORDER]
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    x = np.arange(len(d))
    stores_nights = 28 * 4
    lo = d["low_95"] / stores_nights
    hi = d["high_95"] / stores_nights
    ax.bar(x, d["orders_per_store_night"], 0.5, color=BLUE, label="Forecast orders per store-night")
    ax.errorbar(x, d["orders_per_store_night"], yerr=[d["orders_per_store_night"] - lo, hi - d["orders_per_store_night"]],
                fmt="none", ecolor=INK, capsize=5, linewidth=1.2, label="95% range")
    for i, r in enumerate(d.itertuples()):
        ax.plot([i - 0.32, i + 0.32], [r.break_even_per_store_night] * 2, color=RED, linewidth=2.5,
                label="Break-even" if i == 0 else None)
        ax.text(i, r.break_even_per_store_night + 1.2, f"break-even {r.break_even_per_store_night:.1f}",
                ha="center", fontsize=8.5, color=INK)
        ax.text(i, r.orders_per_store_night / 2, f"{r.orders_per_store_night:.1f}\n({r.share_of_break_even:.0%})",
                ha="center", va="center", fontsize=9.5, color="white", fontweight="bold")
    ax.set_xticks(x, CITY_ORDER)
    ax.set_ylim(0, d["break_even_per_store_night"].max() * 1.25)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.legend(frameon=False, fontsize=9, loc="upper right", ncol=3)
    style(ax, "No city is forecast to reach break-even in weeks 17-20",
          "Average night orders per store-night (4 stores per city) vs orders needed to cover ₹2,300.",
          ylabel="Orders per store-night")
    save(fig, "03_forecast_vs_break_even.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    res = run_sql()
    crosscheck(res)
    daily = res["daily_city"].sort_values(["city", "night_date"]).reset_index(drop=True)
    wd = weekday_check(daily)
    bt, cov, summ, best, tied = backtest(daily)
    weekly, tot = forecast(daily, best, res)

    print("\nStep 6 - save tables and charts")
    summ["chosen"] = summ["method"] == best
    summ["tied_with_best"] = summ["method"].isin(tied)
    for name, df in [("daily_city_history", daily), ("weekday_check", wd), ("backtest_detail", bt),
                     ("backtest_interval_check", cov), ("backtest_summary", summ),
                     ("forecast_weekly", weekly), ("forecast_4wk_totals", tot)]:
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"  reports/stage8/{name}.csv")
    chart_history_forecast(daily, weekly, best)
    chart_backtest(summ, best)
    chart_break_even(tot)
    print("\nStage 8 forecast complete.")


if __name__ == "__main__":
    main()
