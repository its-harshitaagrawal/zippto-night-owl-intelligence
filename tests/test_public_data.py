"""Public summary dataset (data/public): privacy rules and reconciliation with the private model.

Privacy tests always run (they need only the public files).
Reconciliation tests run only where the private database exists (the analyst's PC);
they prove the public summaries reproduce the verified results exactly.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT / "data" / "public"
DB = ROOT / "data" / "model" / "night_owl.duckdb"
REP = ROOT / "reports"
EXPECTED_FILES = {"orders_daily.csv", "orders_hourly.csv", "store_nights.csv", "experiment_groups.csv", "manifest.json",
                  "repeat_rate.csv",  # 27 Dec: customer counts for the filterable repeat rate (src/build_repeat_rate.py)
                  "orders_band.csv"}  # 27 Dec: city x week x hour band x group (src/build_orders_band.py)
MIN_ORDERS = 10
private = pytest.mark.skipif(not DB.exists(), reason="private database not present (public clone)")


def load(name):
    return pd.read_csv(PUB / f"{name}.csv")


# ----------------------------------------------------------------- privacy
def test_only_expected_files_are_published():
    assert {p.name for p in PUB.iterdir()} == EXPECTED_FILES


def test_no_identifier_columns_or_values():
    for f in PUB.glob("*.csv"):
        df = pd.read_csv(f)
        id_cols = [c for c in df.columns if c.endswith("_id") and c != "store_id"]
        assert not id_cols, f"{f.name} has identifier columns {id_cols}"
        text = f.read_text()
        assert not re.search(r"\bC\d{6}\b|\bR[A-Z]{3}\d{3}\b|\b[OT]\d{7}\b|C_TEST_QA", text), f.name


def test_small_cells_are_suppressed():
    manifest = json.loads((PUB / "manifest.json").read_text())
    assert manifest["min_orders_per_row"] == MIN_ORDERS
    for name, count in [("orders_daily", "orders"), ("orders_hourly", "orders"), ("store_nights", "orders"),
                        ("experiment_groups", "assigned_customers")]:
        df = load(name)
        shown = ~df["suppressed"]
        assert (df.loc[shown, count] >= MIN_ORDERS).all(), name
        measures = [c for c in df.columns if c not in ("city", "date", "week", "slot", "hour", "experiment_group",
                                                       "is_since_launch", "store_id", "suppressed")]
        assert df.loc[~shown, measures].isna().all().all(), name
        assert manifest["tables"][name]["suppressed_rows"] == int((~shown).sum())


# ---------------------------------------------------------- reconciliation
@pytest.fixture(scope="module")
def private_tables():
    import duckdb
    sys.path.insert(0, str(ROOT / "src"))
    import build_public_data
    con = duckdb.connect(str(DB), read_only=True)
    return build_public_data.build(con), con


@private
def test_every_published_cell_matches_the_private_model(private_tables):
    fresh, _ = private_tables
    for name, df in fresh.items():
        pub = load(name)
        assert len(pub) == len(df), name
        for c in df.columns:
            if pd.api.types.is_numeric_dtype(df[c]) and df[c].dtype != bool:
                assert np.allclose(pub[c].astype(float), df[c].astype(float), atol=1e-5, equal_nan=True), f"{name}.{c}"
            else:
                assert (pub[c].astype(str).values == df[c].astype(str).values).all(), f"{name}.{c}"


@private
def test_totals_match_the_private_model(private_tables):
    _, con = private_tables
    d = load("orders_daily")
    for col in ["gmv", "refund_amount", "net_revenue", "rider_cost", "packaging_cost", "store_night_cost",
                "cm_before_refunds", "refund_margin_loss", "contribution_margin"]:
        assert d[col].sum() == pytest.approx(con.execute(f"SELECT sum({col}) FROM fact_orders").fetchone()[0], abs=0.01), col
    h = load("orders_hourly")
    assert d["orders"].sum() == h["orders"].sum() == con.execute("SELECT count(*) FROM fact_orders").fetchone()[0]


def verified(value):
    """The Stage 5 SQL result for one named value (reports/stage5/sql_vs_python.csv)."""
    t = pd.read_csv(REP / "stage5" / "sql_vs_python.csv").set_index("value")["sql"]
    return t[value]


@private
def test_public_data_reproduces_the_official_answers():
    d = load("orders_daily")
    post = d[d["is_since_launch"]]
    by = post.groupby("slot")[["orders", "gmv", "refund_amount", "on_time_orders", "contribution_margin",
                               "cm_before_refunds"]].sum()
    assert d["orders"].sum() == verified("delivered_orders")                                         # Q1
    for city, g in post.groupby("city"):
        assert g["net_gmv"].sum() == pytest.approx(verified(f"net_gmv_{city}"), abs=0.01)            # Q2
    assert 100 * by.loc["night", "orders"] / by["orders"].sum() == pytest.approx(verified("night_share_pct"))
    for s in ("night", "day"):
        assert by.loc[s, "gmv"] / by.loc[s, "orders"] == pytest.approx(verified(f"aov_{s}"))          # Q4
        assert 100 * by.loc[s, "on_time_orders"] / by.loc[s, "orders"] == pytest.approx(verified(f"on_time_pct_{s}"))
        assert by.loc[s, "cm_before_refunds"] / by.loc[s, "orders"] == pytest.approx(verified(f"cm_official_{s}"))
        assert by.loc[s, "contribution_margin"] / by.loc[s, "orders"] == pytest.approx(verified(f"cm_refund_adjusted_{s}"))
        assert 100 * by.loc[s, "refund_amount"] / by.loc[s, "gmv"] == pytest.approx(verified(f"refund_rate_pct_{s}"))
    night = post[post["slot"] == "night"].groupby("city")[["orders", "contribution_margin", "cm_before_refunds"]].sum()
    for city, r in night.iterrows():                                                                    # Q7
        assert r["cm_before_refunds"] / r["orders"] == pytest.approx(verified(f"cm_official_{city}"))
        assert r["contribution_margin"] / r["orders"] == pytest.approx(verified(f"cm_refund_adjusted_{city}"))
    groups = load("experiment_groups").set_index("experiment_group")["assigned_customers"]
    per_user = post[post["slot"] == "night"].groupby("experiment_group")["orders"].sum() / groups      # Q12
    assert per_user["free_delivery"] == pytest.approx(verified("per_user_free_delivery"))
    assert per_user["control"] == pytest.approx(verified("per_user_control"))


@private
def test_public_data_reproduces_stage4_store_night_results():
    sn = load("store_nights")
    pnl = pd.read_csv(REP / "stage4" / "store_night_pnl.csv")
    m = sn.merge(pnl, left_on=["store_id", "date"], right_on=["store_id", "night_date"], suffixes=("", "_v"))
    assert len(m) == len(sn) == 896
    assert (m["orders"] == m["orders_v"]).all()
    assert np.allclose(m["contribution_margin"], m["contribution_margin_v"], atol=1e-5)
    assert int((sn["contribution_margin"] < 0).sum()) == 795
    assert sn["store_night_cost"].sum() == pytest.approx(2_060_800)
    # Night CM since launch and city break-even match Stage 4.
    d = load("orders_daily")
    night = d[d["is_since_launch"] & (d["slot"] == "night")]
    assert round(night["contribution_margin"].sum()) == -714893
    be = pd.read_csv(REP / "stage4" / "break_even.csv").set_index("city")
    g = night.groupby("city")[["orders", "contribution_margin", "store_night_cost"]].sum()
    margin = (g["contribution_margin"] + g["store_night_cost"]) / g["orders"]
    for city in g.index:
        assert margin[city] == pytest.approx(be.loc[city, "margin_per_order_before_store_cost"])
        assert 2300 / margin[city] == pytest.approx(be.loc[city, "break_even_orders_per_store_night"])


@private
def test_experiment_group_sizes_match_stage6():
    groups = load("experiment_groups").set_index("experiment_group")["assigned_customers"]
    assert groups.to_dict() == {"control": 20902, "free_delivery": 21098}
