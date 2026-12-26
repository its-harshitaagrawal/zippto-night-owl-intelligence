"""
Zippto Night Owl - checks on the Flip Point (dashboard/simulator.py: flip_point, flip_cm).

Run from the project root:
    python -m pytest tests/test_flip_point.py -v

1. Reconciliation: the dashboard's Flip Point (public files) equals an independent SQL
   recalculation from the private order-level model, for all four cities. Skipped on a public
   clone, where the private model is absent; the saved result in reports/flip_point/ is then
   compared instead. No reference value is typed into this file.
2. The formula: at r* the city's night CM is exactly zero; the store-night cost is counted once.
3. Edge cases on small made-up tables: already profitable, not possible (over 100%), nothing
   closed, zero margin.
"""
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard"), str(ROOT / "src")]
logging.getLogger("streamlit").setLevel(logging.ERROR)
import data as D  # noqa: E402
import simulator as S  # noqa: E402
import flip_point_check as F  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
SAVED = ROOT / "reports" / "flip_point" / "flip_point_weeks13_16.csv"
KEY = ["city", "stores_kept"]


@pytest.fixture(scope="module")
def fp():
    f = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=(13, 16))
    return f[f.stores_closed > 0].set_index(KEY).sort_index()


def _compare(dash, other):
    other = other.set_index(KEY).sort_index()
    assert list(dash.index) == list(other.index)
    assert sorted(dash.index.get_level_values(0).unique()) == sorted(D.CITIES)
    for c in ["orders_kept", "orders_closed", "nights", "margin_per_order", "required_transfer"]:
        assert np.allclose(dash[c], other[c], rtol=0, atol=1e-9), c


# ------------------------------------------------------------------ 1. reconciliation
@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_flip_point_equals_independent_sql_on_the_private_model(fp):
    _compare(fp, F.model_flip_point((13, 16)))


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_since_launch_period_also_reconciles():
    f = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=(9, 16))
    _compare(f[f.stores_closed > 0].set_index(KEY).sort_index(), F.model_flip_point((9, 16)))


def test_flip_point_equals_the_saved_model_result(fp):
    _compare(fp, pd.read_csv(SAVED))


def test_status_labels_follow_the_threshold(fp):
    for r, s in zip(fp.required_transfer, fp.status):
        assert s == ("Already profitable" if r <= 0 else "Possible" if r <= 1 else "Not possible")


# ------------------------------------------------------------------ 2. the formula
def test_cm_is_zero_at_the_flip_point(fp):
    for _, r in fp.reset_index().iterrows():
        assert abs(S.flip_cm(r, r.required_transfer)) < 1e-6


def test_store_cost_is_counted_once(fp):
    """CM with no closure must equal the city's actual night CM from the public files."""
    full = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=(13, 16))
    full = full[full.stores_closed == 0].set_index("city")
    d = D.public("orders_daily")
    d = d[d.week.between(13, 16) & (d.slot == "night")].groupby("city").contribution_margin.sum()
    for c in D.CITIES:
        r = full.loc[c]
        assert abs(S.flip_cm(r, 0.0) - d[c]) < 1e-6


def test_margin_excludes_store_cost_and_keeps_refund_loss():
    d = D.public("orders_daily")
    d = d[d.week.between(13, 16) & (d.slot == "night")]
    f = S.flip_point(D.public("store_nights"), d, weeks=(13, 16)).groupby("city").margin_per_order.first()
    g = d.groupby("city")[["net_revenue", "rider_cost", "packaging_cost", "refund_margin_loss", "orders"]].sum()
    m = (g.net_revenue - g.rider_cost - g.packaging_cost - g.refund_margin_loss) / g.orders
    assert np.allclose(f.sort_index(), m.sort_index())


def test_uniform_fee_uses_control_margin_and_removes_lift():
    lift = 0.0746
    f = S.flip_point(D.public("store_nights"), D.public("orders_daily"), fee="uniform25", lift=lift)
    d = D.public("orders_daily")
    d = d[d.week.between(13, 16) & (d.slot == "night")]
    ctl = d[d.experiment_group == "control"].groupby("city")
    m = (ctl.contribution_margin.sum() + ctl.store_night_cost.sum()) / ctl.orders.sum()
    assert np.allclose(f.groupby("city").margin_per_order.first().sort_index(), m.sort_index())
    tot = f[f.stores_closed == 0].set_index("city")
    vol = d.groupby(["city", "experiment_group"]).orders.sum().unstack()
    exp = vol.control + vol.free_delivery / (1 + lift)
    assert np.allclose(tot.orders_kept.sort_index(), exp.sort_index())


# ------------------------------------------------------------------ 3. edge cases
def _toy(orders_by_store, margin_per_order, nights=2):
    sn, daily = [], []
    for sid, o in orders_by_store.items():
        for n in range(nights):
            sn.append({"store_id": sid, "city": "Toy", "date": f"2026-01-0{n + 1}", "week": 13, "orders": o})
    tot = sum(orders_by_store.values()) * nights
    daily.append({"city": "Toy", "week": 13, "slot": "night", "experiment_group": "control", "orders": tot,
                  "contribution_margin": margin_per_order * tot - 2300.0 * len(orders_by_store) * nights,
                  "store_night_cost": 2300.0 * len(orders_by_store) * nights,
                  "rider_cost": 58.0 * tot, "packaging_cost": 7.0 * tot})
    return S.flip_point(pd.DataFrame(sn), pd.DataFrame(daily)).set_index("stores_kept")


def test_already_profitable_when_kept_stores_cover_cost():
    f = _toy({"A": 100, "B": 10}, margin_per_order=50)      # A alone needs 46/night, has 100
    assert f.loc[1, "required_transfer"] < 0 and f.loc[1, "status"] == "Already profitable"


def test_not_possible_when_even_full_transfer_falls_short():
    f = _toy({"A": 30, "B": 10}, margin_per_order=50)       # A needs 46, A + all of B = 40
    assert f.loc[1, "required_transfer"] > 1 and f.loc[1, "status"] == "Not possible"


def test_no_closure_has_no_transfer():
    f = _toy({"A": 30, "B": 10}, margin_per_order=50)
    assert np.isnan(f.loc[2, "required_transfer"]) and f.loc[2, "status"].startswith("No closure")


def test_zero_margin_never_breaks_even():
    f = _toy({"A": 30, "B": 10}, margin_per_order=0)
    assert np.isinf(f.loc[1, "required_transfer"]) and f.loc[1, "status"] == "Not possible"


# ------------------------------------------------------------------ 4. on the simulator page
def test_flip_point_block_renders_with_warnings_and_limits():
    from streamlit.testing.v1 import AppTest
    import theme as T
    src = (f"import sys; sys.path[:0] = [{str(ROOT / 'dashboard')!r}]\nimport theme, views_sim as v\n"
           "theme.inject_css()\nv.simulator()\n")
    at = AppTest.from_string(src, default_timeout=120).run()
    at.selectbox(key="sim_preset").select(list(S.PRESETS)[3]).run()        # 3 stores per city
    assert not at.exception, [e.value for e in at.exception]
    warn = " ".join(w.value for w in at.warning)
    assert "Demand transfer is unknown." in warn and "does not predict how many customers" in warn
    assert "Delivery-time effects, service coverage and rider-capacity effects" in warn
    assert "Beyond anything observed" in warn and "Gurugram, 3 stores" in warn
    assert "Bengaluru, 3 stores" not in warn           # 49.8 needed, 66 already observed
    body = " ".join(h.proto.body for h in at.get("html"))
    assert "not a proven capacity limit" in body
    for city in D.CITIES:
        assert f"<b>{city}</b>" in body
    at.radio(key="sim_fp_fee").set_value("uniform25").run()
    at.radio(key="sim_fp_period").set_value("since_launch").run()
    assert not at.exception


def test_cfo_memo_one_store_flip_point_matches_the_calculation():
    """The memo's Gurugram/Hyderabad one-store figures must be the Flip Point's own output, rounded."""
    memo = (ROOT / "docs" / "cfo_memo.md").read_text(encoding="utf-8")
    fp = S.flip_point(D.public("store_nights"), D.public("orders_daily"))
    for city in ("Gurugram", "Hyderabad"):
        r = fp[(fp.city == city) & (fp.stores_kept == 1)].iloc[0]
        need_per_night = (r.orders_kept + r.required_transfer * r.orders_closed) / r.nights
        assert r.kept_store_ids in memo
        assert f"{100 * r.required_transfer:.1f}%" in memo
        assert f"{need_per_night:.0f}" in memo and f"{int(r.max_orders_per_store_night)}" in memo
        assert need_per_night > r.max_orders_per_store_night          # why the memo says "not demonstrated"
