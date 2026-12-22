"""
Zippto Night Owl - automated validation of the Stage 3 analytical model.

Run from the project root, after src/build_model.py:
    python -m pytest tests -v
"""
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
MODEL = ROOT / "data" / "model"


@pytest.fixture(scope="session")
def fo():
    return pd.read_csv(MODEL / "fact_orders.csv", keep_default_na=False, na_values=[""])


@pytest.fixture(scope="session")
def fsn():
    return pd.read_csv(MODEL / "fact_store_nights.csv")


@pytest.fixture(scope="session")
def cost():
    return json.loads((RAW / "cost_sheet.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def rider():
    return pd.read_csv(RAW / "cost_rider_by_hour.csv").set_index("hour")["rider_cost_per_order"]


# ----------------------------------------------------------------- grain & joins
def test_fact_orders_has_one_row_per_delivered_order(fo):
    delivered = pd.read_csv(PROC / "orders_delivered.csv", usecols=["order_id"])
    assert len(fo) == len(delivered) == 316_981
    assert fo["order_id"].is_unique
    assert set(fo["order_id"]) == set(delivered["order_id"])


def test_money_inputs_unchanged_from_stage2(fo):
    d = pd.read_csv(PROC / "orders_delivered.csv").set_index("order_id")
    f = fo.set_index("order_id").loc[d.index]
    for col in ["gmv", "discount", "delivery_fee", "refund_amount", "net_gmv"]:
        assert np.allclose(f[col], d[col]), col


def test_no_missing_cost_or_margin(fo):
    cols = ["net_revenue", "rider_cost", "packaging_cost", "store_night_cost",
            "cm_before_refunds", "refund_margin_loss", "contribution_margin"]
    assert fo[cols].notna().all().all()


# ------------------------------------------------------- formula, from first principles
def test_net_revenue_formula(fo, cost):
    expected = cost["gross_margin_on_goods"] * (fo["gmv"] - fo["discount"]) + fo["delivery_fee"]
    assert np.allclose(fo["net_revenue"], expected)


def test_rider_cost_uses_ist_hour(fo, rider):
    assert np.allclose(fo["rider_cost"], fo["ist_hour"].map(rider))


def test_packaging_cost(fo, cost):
    assert (fo["packaging_cost"] == cost["packaging_cost_per_order"]).all()


def test_contribution_margin_both_versions(fo, cost):
    literal = fo["net_revenue"] - fo["rider_cost"] - fo["packaging_cost"] - fo["store_night_cost"]
    assert np.allclose(fo["cm_before_refunds"], literal)                       # Option B
    loss = cost["gross_margin_on_goods"] * fo["refund_amount"]
    assert np.allclose(fo["refund_margin_loss"], loss)
    assert np.allclose(fo["contribution_margin"], literal - loss)              # Option A
    no_refund = fo["refund_amount"] == 0
    assert np.allclose(fo.loc[no_refund, "contribution_margin"], fo.loc[no_refund, "cm_before_refunds"])


def test_worked_example_by_hand(fo):
    """A Mumbai night order (store SMUM01, GMV 346.14) at 00:xx on 28 Sep, control group, later 90% refunded.
    0.22 x (346.14 - 0) + 25            = 101.1508  net revenue
    rider (hour 0)                      =  58
    packaging                           =   7
    store-night share 2,300 / 50 orders =  46
    CM before refunds                   =  -9.8492
    refund margin loss 0.22 x 311.53    =  68.5366
    contribution margin                 = -78.3858
    """
    # Selected by its attributes so no order ID is published in the repository.
    pick = (fo["store_id"] == "SMUM01") & (fo["gmv"] == 346.14) & (fo["ist_date"].astype(str).str[:10] == "2026-09-28")
    assert pick.sum() == 1
    r = fo[pick].iloc[0]
    assert r["net_revenue"] == pytest.approx(101.1508)
    assert r["rider_cost"] == 58 and r["packaging_cost"] == 7
    assert r["store_night_cost"] == pytest.approx(46.0)
    assert r["cm_before_refunds"] == pytest.approx(-9.8492)
    assert r["refund_margin_loss"] == pytest.approx(68.5366)
    assert r["contribution_margin"] == pytest.approx(-78.3858)


# -------------------------------------------------------- store-night allocation
def test_only_night_orders_carry_store_night_cost(fo):
    assert (fo.loc[~fo["is_night"], "store_night_cost"] == 0).all()
    assert (fo.loc[fo["is_night"], "store_night_cost"] > 0).all()


def test_each_store_night_cost_sums_to_2300(fo, fsn):
    night = fo[fo["is_night"]]
    per = night.groupby(["store_id", "ist_date"])["store_night_cost"].sum()
    with_orders = fsn[fsn["delivered_night_orders"] > 0].set_index(["store_id", "night_date"])
    assert np.allclose(per.reindex(with_orders.index), 2300.0)


def test_total_store_night_cost_includes_zero_order_nights(fo, fsn):
    assert len(fsn) == 896
    assert fsn["store_night_cost"].sum() == pytest.approx(896 * 2300)
    allocated = fo["store_night_cost"].sum()
    unallocated = fsn["unallocated_cost"].sum()
    assert allocated + unallocated == pytest.approx(fsn["store_night_cost"].sum())


# ----------------------------------------------------------------- dimensions
def test_dimensions(fo):
    dc = pd.read_csv(MODEL / "dim_customers.csv")
    dh = pd.read_csv(MODEL / "dim_hour.csv")
    dd = pd.read_csv(MODEL / "dim_date.csv")
    assert len(dc) == 42_000 and dc["customer_id"].is_unique and dc["experiment_group"].notna().all()
    assert list(dh["hour"]) == list(range(24))
    assert (dh.loc[dh["hour"] <= 3, "slot"] == "night").all() and (dh.loc[dh["hour"] >= 4, "slot"] == "day").all()
    assert len(dd) == 112 and dd["week"].min() == 1 and dd["week"].max() == 16
    assert set(fo["customer_id"]) <= set(dc["customer_id"])        # every FK resolves
    assert set(fo["ist_date"]) <= set(dd["date"])


def test_refund_fact_matches_orders(fo):
    fr = pd.read_csv(MODEL / "fact_refunds.csv")
    assert len(fr) == 10_005
    assert fr["refund_margin_loss"].sum() == pytest.approx(fo["refund_margin_loss"].sum())


# ------------------------------------------------------------ DuckDB database
def test_duckdb_database_matches_csv(fo):
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    n, cm, bad_hours = con.execute(
        "SELECT count(*), sum(contribution_margin), "
        "count(*) FILTER (WHERE hour(created_ist) <> ist_hour) FROM fact_orders").fetchone()
    tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
    con.close()
    assert n == len(fo)
    assert cm == pytest.approx(fo["contribution_margin"].sum())
    assert bad_hours == 0, "created_ist in DuckDB is not IST wall-clock time"
    assert {"fact_orders", "fact_refunds", "fact_store_nights", "dim_customers", "dim_stores",
            "dim_riders", "dim_experiment_assignment", "dim_date", "dim_hour"} <= tables
