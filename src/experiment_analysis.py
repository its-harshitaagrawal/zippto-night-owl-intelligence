"""
Zippto Night Owl - Stage 6: the night free-delivery experiment.

Run from the project root, after src/build_model.py:
    python src/experiment_analysis.py

Design facts (verified in Stages 1-2): every one of the 42,000 customers was
randomly assigned on 28 Sep 2026 to free_delivery (night fee Rs 0) or control
(night fee Rs 25). We analyse by ASSIGNED group (intention-to-treat): every
assigned user counts, including those who never ordered.

Writes reports/stage6/*.csv and reports/stage6/charts/*.png.
"""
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
OUT = ROOT / "reports" / "stage6"
CHARTS = OUT / "charts"
T, C = "free_delivery", "control"
N_BOOT = 2000
RNG_SEED = 2026  # fixed seed: bootstrap results are reproducible run to run

INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
COLOR = {T: "#257de0", C: "#f47230"}  # categorical slots 1 and 2
LABEL = {T: "Free delivery", C: "Control (₹25 fee)"}


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
def load_users():
    print("\nStep 1 - user-level table (one row per assigned user)")
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    users = con.execute((ROOT / "sql" / "stage6_experiment_users.sql").read_text(encoding="utf-8")).df()
    weekly = con.execute("""
        SELECT customer_id, week, count(*) AS night_orders
        FROM fact_orders WHERE is_since_launch AND is_night
        GROUP BY customer_id, week""").df()
    con.close()
    assert len(users) == 42_000 and users["customer_id"].is_unique
    users["night_converted"] = (users["post_night_orders"] > 0).astype(int)
    users["pre_active"] = (users["pre_orders"] > 0).astype(int)
    users["total_margin"] = users["post_night_var_margin"] + users["post_day_cm"]
    for g, n in users["experiment_group"].value_counts().items():
        print(f"  {g}: {n:,} assigned users")
    return users, weekly


def crosscheck_users(users):
    """Rebuild the group sums in pandas from fact_orders.csv (no SQL) and compare."""
    print("\nStep 2 - cross-check the SQL user table with pandas")
    fo = pd.read_csv(MODEL / "fact_orders.csv")
    a = pd.read_csv(MODEL / "dim_experiment_assignment.csv")
    post = fo[fo["is_since_launch"]]
    n = post[post["is_night"]].merge(a[["customer_id", "experiment_group"]], on="customer_id",
                                     suffixes=("_order", ""))
    checks = {
        "night orders": (n.groupby("experiment_group").size(),
                         users.groupby("experiment_group")["post_night_orders"].sum()),
        "night CM": (n.groupby("experiment_group")["contribution_margin"].sum(),
                     users.groupby("experiment_group")["post_night_cm"].sum()),
        "pre-launch orders": (fo[~fo["is_since_launch"]].merge(a, on="customer_id", suffixes=("_order", ""))
                              .groupby("experiment_group").size(),
                              users.groupby("experiment_group")["pre_orders"].sum()),
    }
    for name, (p, s) in checks.items():
        ok = np.allclose(p.sort_index().values, s.sort_index().values)
        print(f"  {'OK  ' if ok else 'FAIL'} {name}")
        assert ok, name
    # the order table's own group column must equal the assignment table's group
    assert (n["experiment_group_order"] == n["experiment_group"]).all()


# --------------------------------------------------------------------------
# Statistics helpers
# --------------------------------------------------------------------------
def welch(t, c):
    """Difference in means with a Welch 95% CI and p-value (unequal variances)."""
    diff = t.mean() - c.mean()
    se = np.sqrt(t.var(ddof=1) / len(t) + c.var(ddof=1) / len(c))
    df = se**4 / ((t.var(ddof=1) / len(t))**2 / (len(t) - 1) + (c.var(ddof=1) / len(c))**2 / (len(c) - 1))
    q = stats.t.ppf(0.975, df)
    p = stats.ttest_ind(t, c, equal_var=False).pvalue
    return diff, diff - q * se, diff + q * se, p


def two_proportions(t, c):
    """Conversion: difference in proportions, unpooled 95% CI, pooled z-test p-value."""
    p1, p2, n1, n2 = t.mean(), c.mean(), len(t), len(c)
    se = np.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    pooled = (t.sum() + c.sum()) / (n1 + n2)
    z = (p1 - p2) / np.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    return p1 - p2, p1 - p2 - 1.96 * se, p1 - p2 + 1.96 * se, 2 * stats.norm.sf(abs(z))


def bootstrap(t_cols, c_cols, stat, rng):
    """Resample USERS with replacement inside each group; return the bootstrap
    distribution of stat(treatment) - stat(control) and of the relative lift."""
    nt, nc = len(t_cols[0]), len(c_cols[0])
    diffs, lifts = np.empty(N_BOOT), np.empty(N_BOOT)
    for b in range(N_BOOT):
        it, ic = rng.integers(0, nt, nt), rng.integers(0, nc, nc)
        st = stat(*(x[it] for x in t_cols))
        sc = stat(*(x[ic] for x in c_cols))
        diffs[b], lifts[b] = st - sc, st / sc - 1
    return diffs, lifts


def fmt_p(p):
    return "p < 0.0001" if p < 1e-4 else f"p = {p:.4f}"


def pct_ci(x):
    return np.percentile(x, 2.5), np.percentile(x, 97.5)


def boot_p(diffs):
    """Two-sided bootstrap p-value: how often the resampled difference crosses 0."""
    return min(1.0, 2 * min((diffs <= 0).mean(), (diffs >= 0).mean()))


# --------------------------------------------------------------------------
# Randomisation balance
# --------------------------------------------------------------------------
def balance(users):
    print("\nStep 3 - randomisation balance")
    t, c = users[users["experiment_group"] == T], users[users["experiment_group"] == C]
    rows = []
    n = users["experiment_group"].value_counts()
    srm = stats.chisquare([n[T], n[C]])
    rows.append({"check": "Group sizes vs a 50/50 split (sample-ratio mismatch)",
                 "free_delivery": n[T], "control": n[C], "smd": np.nan, "p_value": srm.pvalue,
                 "test": "chi-square goodness of fit"})
    city = pd.crosstab(users["city"], users["experiment_group"])
    chi = stats.chi2_contingency(city)
    rows.append({"check": "City mix", "free_delivery": "; ".join(f"{k} {v / n[T]:.1%}" for k, v in city[T].items()),
                 "control": "; ".join(f"{k} {v / n[C]:.1%}" for k, v in city[C].items()),
                 "smd": np.nan, "p_value": chi.pvalue, "test": "chi-square independence"})
    for col, label in [("pre_orders", "Pre-launch orders per user (weeks 1-8)"),
                       ("pre_gmv", "Pre-launch GMV per user (Rs)"),
                       ("pre_active", "Share ordering before launch"),
                       ("tenure_days_at_launch", "Days since signup at launch")]:
        a, b = t[col].astype(float), c[col].astype(float)
        smd = (a.mean() - b.mean()) / np.sqrt((a.var() + b.var()) / 2)
        p = stats.ttest_ind(a, b, equal_var=False).pvalue
        rows.append({"check": label, "free_delivery": round(a.mean(), 4), "control": round(b.mean(), 4),
                     "smd": smd, "p_value": p, "test": "Welch t-test; |SMD| < 0.1 = balanced"})
    bal = pd.DataFrame(rows)
    for r in bal.itertuples():
        smd = "" if pd.isna(r.smd) else f" | SMD {r.smd:+.3f}"
        print(f"  {r.check}: {fmt_p(r.p_value)}{smd}")
    return bal


# --------------------------------------------------------------------------
# Treatment effects
# --------------------------------------------------------------------------
def effects(users, rng):
    print("\nStep 4 - treatment effects (95% CI; bootstrap = 2,000 user resamples)")
    t, c = users[users["experiment_group"] == T], users[users["experiment_group"] == C]
    rows = []

    def add(metric, kind, unit, tv, cv, diff, lo, hi, p, lift, lift_lo, lift_hi, method, note=""):
        rows.append({"metric": metric, "kind": kind, "unit": unit, "free_delivery": tv, "control": cv,
                     "difference": diff, "diff_ci_low": lo, "diff_ci_high": hi, "p_value": p,
                     "relative_lift": lift, "lift_ci_low": lift_lo, "lift_ci_high": lift_hi,
                     "method": method, "note": note})

    def mean_metric(metric, col, unit, kind="primary", note=""):
        a, b = t[col].to_numpy(float), c[col].to_numpy(float)
        d, lo, hi, p = welch(a, b)
        _, lifts = bootstrap([a], [b], np.mean, rng)
        lift, llo, lhi = (a.mean() / b.mean() - 1, *pct_ci(lifts)) if b.mean() > 0 else (np.nan, np.nan, np.nan)
        add(metric, kind, unit, a.mean(), b.mean(), d, lo, hi, p, lift, llo, lhi,
            "Welch t-test; lift CI by bootstrap", note or ("" if b.mean() > 0 else
            "no % lift: control value is negative, so a percentage would mislead"))

    def ratio_metric(metric, num, den, unit, kind="secondary", note=""):
        tn, td = t[num].to_numpy(float), t[den].to_numpy(float)
        cn, cd = c[num].to_numpy(float), c[den].to_numpy(float)
        stat = lambda n_, d_: n_.sum() / d_.sum()
        diffs, lifts = bootstrap([tn, td], [cn, cd], stat, rng)
        tv, cv = stat(tn, td), stat(cn, cd)
        lift, llo, lhi = (tv / cv - 1, *pct_ci(lifts)) if cv > 0 else (np.nan, np.nan, np.nan)
        add(metric, kind, unit, tv, cv, tv - cv, *pct_ci(diffs), boot_p(diffs), lift, llo, lhi,
            "ratio of sums; bootstrap over users", note or ("" if cv > 0 else
            "no % lift: control value is negative, so a percentage would mislead"))

    a, b = t["night_converted"].to_numpy(float), c["night_converted"].to_numpy(float)
    d, lo, hi, p = two_proportions(a, b)
    _, lifts = bootstrap([a], [b], np.mean, rng)
    add("Night conversion (>= 1 night order)", "primary", "share of assigned users", a.mean(), b.mean(),
        d, lo, hi, p, a.mean() / b.mean() - 1, *pct_ci(lifts), "two-proportion z-test")

    mean_metric("Night orders per assigned user", "post_night_orders", "orders per user (8 weeks)")
    mw = stats.mannwhitneyu(t["post_night_orders"], c["post_night_orders"]).pvalue
    rows[-1]["note"] = f"Mann-Whitney robustness p = {mw:.2g}"

    conv_t, conv_c = t[t["night_converted"] == 1], c[c["night_converted"] == 1]
    d, lo, hi, p = welch(conv_t["post_night_orders"].to_numpy(float), conv_c["post_night_orders"].to_numpy(float))
    add("Night orders per night customer (frequency)", "secondary", "orders per converted user",
        conv_t["post_night_orders"].mean(), conv_c["post_night_orders"].mean(), d, lo, hi, p,
        conv_t["post_night_orders"].mean() / conv_c["post_night_orders"].mean() - 1, np.nan, np.nan,
        "Welch t-test", "conditional on converting: groups no longer randomised, read with care")

    ratio_metric("Night average order value", "post_night_gmv", "post_night_orders", "Rs per night order")
    mean_metric("Night GMV per assigned user", "post_night_gmv", "Rs per user", "secondary")
    ratio_metric("Night refund rate", "post_night_refunds", "post_night_gmv", "refunded GMV / GMV")
    mean_metric("Night variable margin per assigned user", "post_night_var_margin", "Rs per user",
                "primary", "before the fixed store-night cost: the money that changes because of the offer")
    mean_metric("Night CM per assigned user (store cost allocated)", "post_night_cm", "Rs per user", "secondary",
                "allocated store cost is shared by both groups' orders, so this mixes in a cost the offer cannot change")
    ratio_metric("Night CM per night order (store cost allocated)", "post_night_cm", "post_night_orders",
                 "Rs per night order")
    mean_metric("Day orders per assigned user (spillover)", "post_day_orders", "orders per user", "secondary")
    mean_metric("Total margin per assigned user (night variable + day CM)", "total_margin", "Rs per user",
                "primary", "the offer's full effect on money earned per customer")

    eff = pd.DataFrame(rows)
    for r in eff.itertuples():
        lift = "n/a" if pd.isna(r.relative_lift) else f"{r.relative_lift:+.1%}"
        print(f"  {r.metric}: {r.free_delivery:,.4f} vs {r.control:,.4f} | lift {lift} "
              f"| diff 95% CI [{r.diff_ci_low:,.4f}, {r.diff_ci_high:,.4f}] | {fmt_p(r.p_value)}")
    return eff


# --------------------------------------------------------------------------
# Robustness: regression adjustment for the small pre-launch differences
# --------------------------------------------------------------------------
def adjusted_effects(users):
    """OLS of each outcome on treatment + pre-launch covariates, with HC1
    (heteroskedasticity-robust) standard errors. If randomisation worked, the
    treatment coefficient should barely move from the simple difference."""
    print("\nStep 4b - regression-adjusted effects (robustness to the small imbalances)")
    X = pd.get_dummies(users["city"], drop_first=True, dtype=float)
    X.insert(0, "treatment", (users["experiment_group"] == T).astype(float))
    X["pre_orders"] = users["pre_orders"].astype(float)
    X["pre_gmv_100"] = users["pre_gmv"] / 100
    X["pre_active"] = users["pre_active"].astype(float)
    X["tenure_months"] = users["tenure_days_at_launch"] / 30
    X.insert(0, "const", 1.0)
    Xv = X.to_numpy()
    n, k = Xv.shape
    xtx_inv = np.linalg.inv(Xv.T @ Xv)
    rows = []
    for col, label in [("post_night_orders", "Night orders per assigned user"),
                       ("night_converted", "Night conversion"),
                       ("post_night_var_margin", "Night variable margin per assigned user"),
                       ("total_margin", "Total margin per assigned user")]:
        y = users[col].to_numpy(float)
        beta = xtx_inv @ Xv.T @ y
        e = y - Xv @ beta
        meat = (Xv * e[:, None]).T @ (Xv * e[:, None])
        se = np.sqrt(np.diag(xtx_inv @ meat @ xtx_inv) * n / (n - k))[1]
        b = beta[1]
        raw = users.loc[users["experiment_group"] == T, col].mean() - users.loc[users["experiment_group"] == C, col].mean()
        rows.append({"metric": label, "simple_difference": raw, "adjusted_difference": b,
                     "ci_low": b - 1.96 * se, "ci_high": b + 1.96 * se,
                     "p_value": 2 * stats.norm.sf(abs(b / se))})
        print(f"  {label}: simple {raw:+.4f} -> adjusted {b:+.4f} [{b - 1.96 * se:+.4f}, {b + 1.96 * se:+.4f}]")
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# Weekly effect (novelty check)
# --------------------------------------------------------------------------
def weekly_effect(users, weekly):
    print("\nStep 5 - weekly effect (does the lift fade?)")
    grid = (weekly.pivot(index="customer_id", columns="week", values="night_orders")
            .reindex(users["customer_id"]).reindex(columns=range(9, 17)).fillna(0))
    grid.index = users.index
    g = users["experiment_group"]
    rows = []
    for w in range(9, 17):
        a, b = grid.loc[g == T, w].to_numpy(), grid.loc[g == C, w].to_numpy()
        d, lo, hi, p = welch(a, b)
        rows.append({"week": w, "free_delivery_per_user": a.mean(), "control_per_user": b.mean(),
                     "difference": d, "diff_ci_low": lo, "diff_ci_high": hi, "p_value": p,
                     "relative_lift": a.mean() / b.mean() - 1,
                     "lift_ci_low": lo / b.mean(), "lift_ci_high": hi / b.mean()})
    wk = pd.DataFrame(rows)
    # Early (weeks 9-12) vs late (13-16): per user, late minus early night orders;
    # compare that change between groups (a difference-in-differences on users).
    early, late = grid[range(9, 13)].sum(axis=1), grid[range(13, 17)].sum(axis=1)
    change = late - early
    d, lo, hi, p = welch(change[g == T].to_numpy(), change[g == C].to_numpy())
    lift_e = early[g == T].mean() / early[g == C].mean() - 1
    lift_l = late[g == T].mean() / late[g == C].mean() - 1
    fade = {"lift_weeks_9_12": lift_e, "lift_weeks_13_16": lift_l,
            "effect_change_orders_per_user": d, "ci_low": lo, "ci_high": hi, "p_value": p}
    for r in wk.itertuples():
        print(f"  week {r.week}: {r.free_delivery_per_user:.4f} vs {r.control_per_user:.4f} | "
              f"lift {r.relative_lift:+.1%} [{r.lift_ci_low:+.1%}, {r.lift_ci_high:+.1%}]")
    print(f"  lift weeks 9-12 {lift_e:+.1%} vs weeks 13-16 {lift_l:+.1%}; change in effect "
          f"{d:+.4f} orders/user, 95% CI [{lo:+.4f}, {hi:+.4f}], {fmt_p(p)}")
    return wk, pd.DataFrame([fade])


# --------------------------------------------------------------------------
# Economics of the offer
# --------------------------------------------------------------------------
def economics(users):
    print("\nStep 6 - is the extra demand profitable?")
    t, c = users[users["experiment_group"] == T], users[users["experiment_group"] == C]
    n_t, n_c = t["post_night_orders"].mean(), c["post_night_orders"].mean()
    m_t = t["post_night_var_margin"].sum() / t["post_night_orders"].sum()
    m_c = c["post_night_var_margin"].sum() / c["post_night_orders"].sum()
    volume = (n_t - n_c) * m_c          # extra orders, each earning what a control order earns
    price = n_t * (m_t - m_c)           # every treatment order earns less (no Rs 25 fee, etc.)
    total = t["post_night_var_margin"].mean() - c["post_night_var_margin"].mean()
    assert abs(volume + price - total) < 1e-6
    users_t = len(t)
    eco = pd.DataFrame([
        {"item": "Night orders per assigned user - control", "value": n_c},
        {"item": "Night orders per assigned user - free delivery", "value": n_t},
        {"item": "Extra night orders per assigned user", "value": n_t - n_c},
        {"item": "Extra night orders, whole free-delivery group (8 weeks)", "value": (n_t - n_c) * users_t},
        {"item": "Variable margin per night order - control (Rs)", "value": m_c},
        {"item": "Variable margin per night order - free delivery (Rs)", "value": m_t},
        {"item": "Volume effect per assigned user (Rs)", "value": volume},
        {"item": "Price effect per assigned user (Rs)", "value": price},
        {"item": "Net change in night variable margin per assigned user (Rs)", "value": total},
        {"item": "Net change, whole free-delivery group, 8 weeks (Rs)", "value": total * users_t},
        {"item": "Fees given up on free-delivery night orders, 8 weeks (Rs)",
         "value": 25 * t["post_night_orders"].sum()},
        # Free delivery breaks even when (n_c x lift_factor) x m_t = n_c x m_c, i.e. lift = m_c / m_t - 1
        {"item": "Break-even lift in night orders needed to keep margin flat (%)", "value": 100 * (m_c / m_t - 1)},
        {"item": "Observed lift in night orders (%)", "value": 100 * (n_t / n_c - 1)},
    ])
    for r in eco.itertuples():
        print(f"  {r.item}: {r.value:,.4f}")
    return eco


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
    print(f"  reports/stage6/charts/{name}")


def chart_forest(eff):
    keep = ["Night conversion (>= 1 night order)", "Night orders per assigned user", "Night average order value",
            "Night GMV per assigned user", "Night refund rate", "Night variable margin per assigned user",
            "Day orders per assigned user (spillover)", "Total margin per assigned user (night variable + day CM)"]
    d = eff.set_index("metric").loc[keep[::-1]]
    fig, ax = plt.subplots(figsize=(10, 5.2))
    y = np.arange(len(d))
    for i, r in enumerate(d.itertuples()):
        sig = not (r.lift_ci_low <= 0 <= r.lift_ci_high)
        col = ("#257de0" if r.relative_lift > 0 else "#dc3c3d") if sig else "#9c9c9c"
        ax.plot([r.lift_ci_low * 100, r.lift_ci_high * 100], [i, i], color=col, linewidth=2)
        ax.plot(r.relative_lift * 100, i, "o", color=col, markersize=8, markeredgecolor="white", markeredgewidth=1.5)
        ax.text(max(r.lift_ci_high * 100, r.relative_lift * 100) + 1.5, i,
                f"{r.relative_lift:+.1%}" + ("" if sig else "  (not significant)"), va="center", fontsize=9, color=INK)
    ax.axvline(0, color=INK_2, linewidth=1)
    ax.set_yticks(y, [m.replace(" (night variable + day CM)", "\n(night variable + day CM)") for m in d.index], fontsize=9)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    lo = min(d["lift_ci_low"].min() * 100, 0) - 5
    hi = max(d["lift_ci_high"].max() * 100, 0) + 18
    ax.set_xlim(lo, hi)
    style(ax, "Free delivery vs control: relative effect with 95% confidence interval",
          "Intention-to-treat, all 42,000 assigned users, since launch. Grey = interval crosses zero.",
          xlabel="Relative difference vs control (%)")
    save(fig, "01_effects_forest.png")


def chart_weekly(wk):
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    ax = axes[0]
    for g, col in [(T, "free_delivery_per_user"), (C, "control_per_user")]:
        ax.plot(wk["week"], wk[col], color=COLOR[g], linewidth=2, marker="o", markersize=5, label=LABEL[g])
    ax.legend(frameon=False, fontsize=9, loc="lower left")
    ax.set_xlim(8.7, 16.3)
    ax.set_ylim(0, wk[["free_delivery_per_user", "control_per_user"]].max().max() * 1.2)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    style(ax, "Night orders per assigned user, by week", "Both groups, weeks 9-16 (since launch).",
          xlabel="Week", ylabel="Night orders per assigned user")
    ax = axes[1]
    ax.fill_between(wk["week"], wk["lift_ci_low"] * 100, wk["lift_ci_high"] * 100, color="#9dc8f7", alpha=0.6,
                    linewidth=0, label="95% CI")
    ax.plot(wk["week"], wk["relative_lift"] * 100, color=COLOR[T], linewidth=2, marker="o", markersize=5,
            label="Lift")
    ax.axhline(0, color=INK_2, linewidth=1)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    style(ax, "Weekly lift in night orders (free delivery vs control)", "Shaded band = 95% confidence interval.",
          xlabel="Week", ylabel="Lift vs control (%)")
    fig.tight_layout(w_pad=4)
    save(fig, "02_weekly_lift.png")


def chart_bridge(eco):
    v = eco.set_index("item")["value"]
    vc = v["Night orders per assigned user - control"] * v["Variable margin per night order - control (Rs)"]
    steps = [("Control:\nnight margin\nper user", vc, "total"),
             ("Extra orders\n(volume effect)", v["Volume effect per assigned user (Rs)"], "step"),
             ("Lower margin per order\n(no ₹25 fee etc.)", v["Price effect per assigned user (Rs)"], "step"),
             ("Free delivery:\nnight margin\nper user", vc + v["Net change in night variable margin per assigned user (Rs)"], "total")]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    level = 0
    for i, (lab, val, kind) in enumerate(steps):
        if kind == "total":
            bottom, h, col = 0, val, "#9c9c9c"
            level = val
        else:
            bottom, h, col = level, val, "#257de0" if val >= 0 else "#dc3c3d"
            level += val
        ax.bar(i, h, bottom=bottom, color=col, width=0.6)
        top = max(bottom, bottom + h)
        txt = f"₹{val:,.2f}" if kind == "total" else ("+" if val >= 0 else "−") + f"₹{abs(val):,.2f}"
        ax.text(i, top + 0.6, txt, ha="center", va="bottom", fontsize=10, color=INK)
    ax.set_xticks(range(4), [s[0] for s in steps], fontsize=9)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_ylim(0, vc * 1.25)
    style(ax, "Why free delivery lowers night margin per customer",
          "Night variable margin per assigned user over 8 weeks (before the fixed store-night cost, which the offer does not change).",
          ylabel="₹ per assigned user")
    save(fig, "03_margin_bridge.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(RNG_SEED)
    users, weekly = load_users()
    crosscheck_users(users)
    bal = balance(users)
    eff = effects(users, rng)
    adj = adjusted_effects(users)
    wk, fade = weekly_effect(users, weekly)
    eco = economics(users)

    print("\nStep 7 - save tables and charts")
    users.to_csv(OUT / "experiment_users.csv", index=False)
    for name, df in [("balance", bal), ("effects", eff), ("adjusted_effects", adj), ("weekly_effect", wk), ("early_vs_late", fade),
                     ("offer_economics", eco)]:
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"  reports/stage6/{name}.csv")
    chart_forest(eff)
    chart_weekly(wk)
    chart_bridge(eco)
    print("\nDone.")


if __name__ == "__main__":
    main()
