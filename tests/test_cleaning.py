"""
Zippto Night Owl - automated validation of the Stage 2 cleaning outputs.

Run from the project root, after src/clean_pipeline.py:
    python -m pytest tests -v
"""
import hashlib
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
sys.path.insert(0, str(ROOT / "src"))  # lets us import duckdb_crosscheck.py

CANONICAL_CITIES = {"Bengaluru", "Mumbai", "Gurugram", "Hyderabad"}
# First 12 characters of each raw file's SHA-256 fingerprint (from Stage 1).
RAW_FINGERPRINTS = {
    "README.md": "A26302AF0458", "cost_rider_by_hour.csv": "4F8BA6517B8B",
    "cost_sheet.json": "FC6EDD8559A5", "customers.csv": "27F8A912C857",
    "experiment_assignment.csv": "93F293DE82D9", "orders.csv": "EDC4F4FE3445",
    "questions.md": "182127572EDA", "riders.csv": "08F1467AD0AE",
    "stores.csv": "1CB786716E2D",
}


# ---------------------------------------------------------------- fixtures
# A fixture loads a file once and hands it to every test that asks for it.
def _read(name, parse_ist=()):
    df = pd.read_csv(OUT / name, keep_default_na=False, na_values=[""])
    for col in parse_ist:
        df[col] = pd.to_datetime(df[col], format="ISO8601")
    return df


@pytest.fixture(scope="session")
def raw_orders():
    return pd.read_csv(RAW / "orders.csv", dtype=str, keep_default_na=False)


@pytest.fixture(scope="session")
def stores():
    return pd.read_csv(RAW / "stores.csv", dtype=str)


@pytest.fixture(scope="session")
def delivered():
    return _read("orders_delivered.csv", parse_ist=["created_ist"])


@pytest.fixture(scope="session")
def refunds():
    return _read("refunds_ledger.csv", parse_ist=["order_created_ist", "refund_created_ist"])


@pytest.fixture(scope="session")
def cancelled():
    return _read("orders_cancelled.csv", parse_ist=["created_ist"])


@pytest.fixture(scope="session")
def test_orders():
    return _read("orders_test_excluded.csv")


@pytest.fixture(scope="session")
def removed():
    return _read("duplicates_removed.csv")


@pytest.fixture(scope="session")
def calendar():
    return _read("store_night_calendar.csv")


# ---------------------------------------------------------- 1. raw is untouched
@pytest.mark.parametrize("name, expected", RAW_FINGERPRINTS.items())
def test_raw_file_unchanged(name, expected):
    digest = hashlib.sha256((RAW / name).read_bytes()).hexdigest().upper()
    assert digest[:12] == expected, f"{name} has changed since Stage 1"


# ------------------------------------------------------------- 2. reconciliation
def test_every_raw_row_lands_in_exactly_one_bucket(raw_orders, removed, test_orders,
                                                   refunds, cancelled, delivered):
    total = len(removed) + len(test_orders) + len(refunds) + len(cancelled) + len(delivered)
    assert total == len(raw_orders) == 340_249


def test_raw_row_ids_are_not_reused(removed, test_orders, refunds, cancelled, delivered):
    ids = pd.concat([d["raw_row_id"] for d in (removed, test_orders, refunds, cancelled, delivered)])
    assert ids.is_unique
    assert ids.min() == 2 and ids.max() == 340_250  # line numbers in orders.csv


# ----------------------------------------------------------------- 3. duplicates
def test_duplicate_rows_removed_is_3702(removed):
    assert len(removed) == 3_702


def test_each_removed_row_has_a_kept_twin(removed, test_orders, refunds, cancelled, delivered):
    kept_ids = pd.concat([delivered["order_id"], cancelled["order_id"],
                          refunds["refund_id"], test_orders["order_id"]])
    assert kept_ids.is_unique, "an order survived dedup twice"
    assert removed["order_id"].isin(kept_ids).all()
    assert removed["order_id"].is_unique  # every id appeared at most twice


# ----------------------------------------------------------------- 4. test orders
def test_no_test_orders_in_business_datasets(delivered, cancelled, refunds):
    for df in (delivered, cancelled, refunds):
        assert not (df["customer_id"] == "C_TEST_QA").any()
    for df in (delivered, cancelled):
        assert not df["order_id"].str.startswith("T").any()


def test_test_dataset_is_only_test_orders(test_orders):
    assert test_orders["is_test"].all()
    assert (test_orders["customer_id"] == "C_TEST_QA").all()


# ------------------------------------------------------------------- 5. refunds
def test_every_refund_links_to_a_delivered_order(refunds, delivered):
    assert refunds["original_order_id"].isin(delivered["order_id"]).all()
    assert refunds["original_order_id"].is_unique


def test_refund_amounts_are_positive_and_not_above_order_gmv(refunds):
    assert (refunds["refund_amount"] > 0).all()
    assert (refunds["refund_amount"] <= refunds["original_gmv"] + 0.005).all()


def test_refunds_inherit_original_order_attributes(refunds, delivered):
    m = refunds.merge(delivered, left_on="original_order_id", right_on="order_id",
                      suffixes=("_ref", "_ord"))
    for col in ["customer_id", "store_id", "city", "week", "slot", "experiment_group"]:
        assert (m[f"{col}_ref"] == m[f"{col}_ord"]).all(), col
    assert (m["order_created_ist"] == m["created_ist"]).all()


def test_refund_totals_agree_between_ledger_and_orders(refunds, delivered):
    assert round(refunds["refund_amount"].sum(), 2) == round(delivered["refund_amount"].sum(), 2)
    assert (delivered["net_gmv"].round(2) == (delivered["gmv"] - delivered["refund_amount"]).round(2)).all()


# ---------------------------------------------------------------- 6. timestamps
def test_all_clean_timestamps_are_ist(delivered, cancelled):
    for df in (delivered, cancelled):
        # One fixed offset for the whole column means every row is +05:30.
        assert df["created_ist"].dt.tz.utcoffset(None) == pd.Timedelta(hours=5, minutes=30)


def test_utc_rows_were_shifted_by_5h30(delivered):
    utc = delivered[delivered["timestamp_zone_raw"] == "UTC"]
    raw_utc = pd.to_datetime(utc["created_at_raw"], format="%Y-%m-%dT%H:%M:%SZ", utc=True)
    assert (utc["created_ist"] == raw_utc).all()  # same instant
    naive_ist = utc["created_ist"].dt.tz_localize(None)
    assert ((naive_ist - raw_utc.dt.tz_localize(None)) == pd.Timedelta(minutes=330)).all()


def test_ist_rows_were_not_shifted(delivered):
    ist = delivered[delivered["timestamp_zone_raw"] == "IST"]
    assert (ist["created_ist"].dt.strftime("%Y-%m-%d %H:%M:%S") == ist["created_at_raw"]).all()


def test_known_example_order(delivered):
    # Selected by its raw timestamp and store, so no order ID is published in the repository.
    pick = (delivered["created_at_raw"] == "2026-08-24T13:17:47Z") & (delivered["store_id"] == "SGUR06")
    assert pick.sum() == 1
    row = delivered[pick].iloc[0]
    assert row["created_at_raw"] == "2026-08-24T13:17:47Z"
    assert str(row["created_ist"]) == "2026-08-24 18:47:47+05:30"


# ------------------------------------------------------- 7. night/day boundaries
def test_night_means_hours_0_to_3_ist(delivered):
    hour = delivered["created_ist"].dt.hour
    assert (delivered["is_night"] == hour.between(0, 3)).all()
    assert (delivered.loc[hour == 4, "slot"] == "day").all()        # 04:00 is day
    assert (delivered.loc[hour == 23, "slot"] == "day").all()       # 23:59 is day
    assert (delivered["slot"] == delivered["is_night"].map({True: "night", False: "day"})).all()


def test_since_launch_flag(delivered):
    launch = pd.Timestamp("2026-09-28 00:00:00", tz="Asia/Kolkata")
    assert (delivered["is_since_launch"] == (delivered["created_ist"] >= launch)).all()


def test_no_night_orders_before_launch_or_at_day_only_stores(delivered):
    night = delivered[delivered["is_night"]]
    assert night["is_since_launch"].all()
    assert night["night_enabled_store"].all()


def test_weeks_are_1_to_16(delivered):
    assert delivered["week"].between(1, 16).all()
    assert delivered["week"].nunique() == 16


# ---------------------------------------------------------------- 8. city & types
def test_city_is_canonical_and_matches_store(delivered, stores):
    assert set(delivered["city"]) == CANONICAL_CITIES
    store_city = delivered["store_id"].map(stores.set_index("store_id")["city"])
    assert (delivered["city"] == store_city).all()


def test_delivered_orders_have_minutes_and_correct_on_time(delivered):
    assert delivered["delivered_minutes"].notna().all()
    expected = delivered["delivered_minutes"] <= delivered["promised_minutes"]
    assert (delivered["is_on_time"] == expected).all()


def test_cancelled_orders_have_no_delivery_minutes(cancelled):
    assert cancelled["delivered_minutes"].isna().all()


def test_every_order_has_an_experiment_group(delivered, cancelled):
    for df in (delivered, cancelled):
        assert set(df["experiment_group"]) == {"control", "free_delivery"}


def test_night_fee_matches_experiment_design(delivered):
    night = delivered[delivered["is_night"]]
    assert (night.loc[night["experiment_group"] == "free_delivery", "delivery_fee"] == 0).all()
    assert (night.loc[night["experiment_group"] == "control", "delivery_fee"] == 25).all()


# ------------------------------------------------------- 9. store-night calendar
def test_calendar_is_16_stores_by_56_nights(calendar, stores):
    night_stores = set(stores.loc[stores["night_enabled"] == "True", "store_id"])
    assert len(calendar) == 896
    assert set(calendar["store_id"]) == night_stores
    assert calendar["night_date"].nunique() == 56
    assert not calendar.duplicated(["store_id", "night_date"]).any()
    assert calendar["night_date"].min() == "2026-09-28"
    assert calendar["night_date"].max() == "2026-11-22"
    assert (calendar["store_night_cost"] == 2300).all()


def test_calendar_counts_every_delivered_night_order(calendar, delivered):
    night = delivered[delivered["is_night"] & delivered["is_since_launch"]]
    assert calendar["delivered_night_orders"].sum() == len(night)
    per_store_night = night.groupby(["store_id", "ist_date"]).size()
    cal = calendar.set_index(["store_id", "night_date"])["delivered_night_orders"]
    assert (per_store_night.reindex(cal.index, fill_value=0) == cal).all()


def test_store_night_cost_is_fully_allocated(calendar):
    has_orders = calendar[calendar["delivered_night_orders"] > 0]
    allocated = (has_orders["cost_per_delivered_order"] * has_orders["delivered_night_orders"]).sum()
    zero_nights_cost = calendar.loc[calendar["delivered_night_orders"] == 0, "store_night_cost"].sum()
    assert abs(allocated + zero_nights_cost - calendar["store_night_cost"].sum()) < 1.0


# -------------------------------------------------------- 10. SQL vs Python
def test_duckdb_and_pandas_agree():
    from duckdb_crosscheck import compare
    table = compare()
    assert table["match"].all(), table[~table["match"]].to_string()
