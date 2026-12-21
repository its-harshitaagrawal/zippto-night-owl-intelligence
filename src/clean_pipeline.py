"""
Zippto Night Owl - Stage 2 cleaning pipeline.

Run from the project root (with the .venv activated):
    python src/clean_pipeline.py

Reads only data/raw (never writes there). Writes:
    data/processed/orders_delivered.csv      one row per delivered, non-test order
    data/processed/refunds_ledger.csv        one row per refund, linked to its order
    data/processed/orders_cancelled.csv      one row per cancelled, non-test order
    data/processed/orders_test_excluded.csv  one row per test order (after dedup)
    data/processed/duplicates_removed.csv    every raw row dropped as a duplicate
    data/processed/store_night_calendar.csv  16 night stores x every night since launch
    data/processed/city_mapping.csv          raw city spelling -> canonical city
    data/processed/cleaning_audit.csv        machine-readable audit
    reports/stage2_cleaning_audit.md         human-readable audit

Approved rules (Stage 1 sign-off):
  1. Deduplicate on order_id across ALL raw rows, before any other filter.
  2. Refunds inherit timestamp, city, week, store and experiment group from
     their original order.
  3. Canonical city comes from stores.csv via store_id.
  4. Test orders are excluded from business datasets.
  5. Cancelled orders are excluded from delivered metrics and the store-night
     denominator.
  6. Store-night calendar = every night-enabled store x every night since launch.
"""
from pathlib import Path

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# Configuration: every business constant lives here, nowhere else.
# --------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[1]       # project root folder
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
REPORTS = ROOT / "reports"

IST = "Asia/Kolkata"
STUDY_START = pd.Timestamp("2026-08-03 00:00:00", tz=IST)  # week 1 starts (Monday)
LAUNCH = pd.Timestamp("2026-09-28 00:00:00", tz=IST)       # night service starts
STUDY_END = pd.Timestamp("2026-11-23 00:00:00", tz=IST)    # end of week 16 (exclusive)
NIGHT_HOURS = {0, 1, 2, 3}                                 # 00:00-03:59 IST
NIGHT_STORE_COST = 2300.0                                  # INR per store per night

RAW_ORDER_COLUMNS = [
    "order_id", "customer_id", "store_id", "rider_id", "city", "created_at",
    "source_system", "status", "gmv", "discount", "delivery_fee", "promo_code",
    "promised_minutes", "delivered_minutes", "is_test",
]
# Fields that must be identical in both copies of a duplicated order.
BUSINESS_FIELDS = [
    "customer_id", "store_id", "rider_id", "status", "gmv", "discount",
    "delivery_fee", "promo_code", "promised_minutes", "delivered_minutes",
    "is_test", "created_ist",
]

audit_rows = []  # filled by log(); becomes cleaning_audit.csv


def log(step, metric, value, note=""):
    """Print a pipeline count and keep it for the audit file."""
    audit_rows.append({"step": step, "metric": metric, "value": value, "note": note})
    shown = f"{value:,}" if isinstance(value, (int, np.integer)) else value
    print(f"  [{step}] {metric}: {shown}" + (f"  ({note})" if note else ""))


# --------------------------------------------------------------------------
# Step 1: load raw files as text
# --------------------------------------------------------------------------
def load_raw():
    print("\nStep 1 - load raw files")
    read = dict(dtype=str, keep_default_na=False)  # keep values exactly as stored
    orders = pd.read_csv(RAW / "orders.csv", **read)
    customers = pd.read_csv(RAW / "customers.csv", **read)
    stores = pd.read_csv(RAW / "stores.csv", **read)
    assignment = pd.read_csv(RAW / "experiment_assignment.csv", **read)

    assert list(orders.columns) == RAW_ORDER_COLUMNS, "orders.csv columns changed"
    # raw_row_id = line number in orders.csv (header = line 1, first data row = 2)
    orders.insert(0, "raw_row_id", np.arange(2, len(orders) + 2))
    log("load", "raw order rows", len(orders))
    log("load", "customers", len(customers))
    log("load", "stores", len(stores))
    log("load", "experiment assignments", len(assignment))
    return orders, customers, stores, assignment


# --------------------------------------------------------------------------
# Step 2: timestamps -> IST
# --------------------------------------------------------------------------
def add_ist_timestamp(orders):
    print("\nStep 2 - convert timestamps to IST")
    raw = orders["created_at"]
    is_utc = raw.str.endswith("Z")

    # The zone is decided by the format, and the format must agree with the
    # source system. If that ever stops being true, stop rather than guess.
    mismatch = is_utc != (orders["source_system"] == "legacy_pos")
    assert not mismatch.any(), f"{mismatch.sum()} rows: timestamp format != source_system"

    created = pd.Series(pd.NaT, index=orders.index, dtype=f"datetime64[ns, {IST}]")
    # UTC rows: parse as UTC, then convert the instant to India time (+05:30).
    created[is_utc] = pd.to_datetime(
        raw[is_utc], format="%Y-%m-%dT%H:%M:%SZ", utc=True
    ).dt.tz_convert(IST)
    # App rows: already India wall-clock time; attach the IST label (no shift).
    created[~is_utc] = pd.to_datetime(
        raw[~is_utc], format="%Y-%m-%d %H:%M:%S"
    ).dt.tz_localize(IST)
    assert created.notna().all(), "unparseable timestamps"

    orders = orders.rename(columns={"created_at": "created_at_raw"})
    orders["timestamp_zone_raw"] = np.where(is_utc, "UTC", "IST")
    orders["created_ist"] = created
    log("timestamps", "rows stamped in UTC (legacy_pos)", int(is_utc.sum()))
    log("timestamps", "rows stamped in IST (app)", int((~is_utc).sum()))
    return orders


# --------------------------------------------------------------------------
# Step 3: deduplicate on order_id (all raw rows, before other filters)
# --------------------------------------------------------------------------
def deduplicate(orders, stores):
    print("\nStep 3 - deduplicate on order_id")
    # Canonical city is needed to show that "different" city spellings in a
    # pair are really the same store/city.
    city_of_store = stores.set_index("store_id")["city"]
    orders["city_canonical"] = orders["store_id"].map(city_of_store)

    # Sort so the row we keep comes first: app copy preferred, then earliest row.
    orders["_prefer"] = (orders["source_system"] != "app").astype(int)
    orders = orders.sort_values(["order_id", "_prefer", "raw_row_id"])
    is_extra = orders.duplicated("order_id", keep="first")

    # Safety check: both copies must agree on every business field.
    in_pair = orders["order_id"].duplicated(keep=False)
    pairs = orders[in_pair]
    conflicts = {c: int((pairs.groupby("order_id")[c].nunique() > 1).sum())
                 for c in BUSINESS_FIELDS + ["city_canonical"]}
    assert sum(conflicts.values()) == 0, f"conflicting duplicate pairs: {conflicts}"
    copies = pairs["order_id"].value_counts()
    assert copies.max() == 2, "an order_id appears more than twice"

    kept_row = orders[~is_extra].set_index("order_id")["raw_row_id"]
    removed = orders[is_extra].copy()
    removed["kept_raw_row_id"] = removed["order_id"].map(kept_row).values
    kept = orders.loc[~is_extra, orders.columns]
    keep_source = kept.set_index("order_id")["source_system"]
    keep_city = kept.set_index("order_id")["city"]
    removed["kept_source_system"] = removed["order_id"].map(keep_source).values
    removed["city_spelling_differs"] = removed["city"].values != removed["order_id"].map(keep_city).values
    removed["pair_type"] = np.where(
        removed["source_system"] != removed["kept_source_system"], "cross_system",
        np.where(removed["city_spelling_differs"], "same_system_city_spelling", "exact_copy"))
    removed["reason"] = "duplicate order_id; identical business fields; kept_raw_row_id retained"

    log("dedup", "order_ids appearing twice", int(len(copies)))
    log("dedup", "duplicate rows removed", int(is_extra.sum()))
    for t, n in removed["pair_type"].value_counts().items():
        log("dedup", f"removed rows - {t}", int(n))
    for t, n in removed["status"].where(removed["is_test"] == "False", "TEST").value_counts().items():
        log("dedup", f"removed rows that were {t}", int(n))
    log("dedup", "unique orders after dedup", int(len(kept)))

    kept = kept.drop(columns="_prefer").sort_values("raw_row_id").reset_index(drop=True)
    removed = removed.drop(columns="_prefer").sort_values("raw_row_id")
    return kept, removed


# --------------------------------------------------------------------------
# Step 4: types, city, flags
# --------------------------------------------------------------------------
def to_bool(s, name):
    mapped = s.map({"True": True, "False": False})
    assert mapped.notna().all(), f"{name}: values other than True/False"
    return mapped.astype(bool)


def cast_and_flag(orders):
    print("\nStep 4 - cast types and add flags")
    o = orders.copy()
    o["is_test"] = to_bool(o["is_test"], "is_test")
    for col in ["gmv", "discount", "delivery_fee"]:
        o[col] = pd.to_numeric(o[col], errors="raise").round(2)
    o["promised_minutes"] = pd.to_numeric(o["promised_minutes"], errors="raise").astype("Int64")
    # Empty -> missing (<NA>), never 0. "9.0" -> 9.
    dm = pd.to_numeric(o["delivered_minutes"].replace("", np.nan), errors="raise")
    assert (dm.dropna() % 1 == 0).all(), "fractional delivered_minutes"
    o["delivered_minutes"] = dm.astype("Int64")
    o["promo_code"] = o["promo_code"].replace("", pd.NA)

    o = o.rename(columns={"city": "city_raw"})
    o["ist_date"] = o["created_ist"].dt.date
    o["ist_hour"] = o["created_ist"].dt.hour.astype(int)
    o["week"] = ((o["created_ist"] - STUDY_START).dt.days // 7 + 1).astype(int)
    o["is_night"] = o["ist_hour"].isin(NIGHT_HOURS)
    o["slot"] = np.where(o["is_night"], "night", "day")
    o["is_since_launch"] = o["created_ist"] >= LAUNCH
    log("types", "rows cast and flagged", len(o))
    return o


# --------------------------------------------------------------------------
# Step 5: split row types
# --------------------------------------------------------------------------
def split_rows(o):
    print("\nStep 5 - split test / refund / cancelled / delivered")
    test_mask = o["is_test"]
    # All test signals must agree, otherwise a test row could slip through.
    signals = pd.DataFrame({
        "flag": o["is_test"],
        "customer": o["customer_id"] == "C_TEST_QA",
        "t_prefix": o["order_id"].str.startswith("T"),
    })
    assert (signals.nunique(axis=1) == 1).all(), "test-order signals disagree"

    test = o[test_mask].copy()
    real = o[~test_mask]
    assert set(real["status"]) <= {"DELIVERED", "CANCELLED", "REFUNDED"}, "unknown status"
    refunds = real[real["status"] == "REFUNDED"].copy()
    cancelled = real[real["status"] == "CANCELLED"].copy()
    delivered = real[real["status"] == "DELIVERED"].copy()

    assert refunds["order_id"].str.endswith("-R").all(), "refund id without -R"
    assert not delivered["order_id"].str.endswith("-R").any(), "delivered id with -R"
    assert delivered["delivered_minutes"].notna().all(), "delivered order without minutes"
    assert cancelled["delivered_minutes"].isna().all(), "cancelled order with minutes"

    log("split", "test rows excluded (unique)", len(test))
    log("split", "refund rows -> ledger (unique)", len(refunds))
    log("split", "cancelled orders (unique)", len(cancelled))
    log("split", "delivered orders (unique)", len(delivered))
    return test, refunds, cancelled, delivered


# --------------------------------------------------------------------------
# Step 6: dimensions (city, experiment group, night-enabled store)
# --------------------------------------------------------------------------
def attach_dimensions(df, customers, stores, assignment, label):
    n = len(df)
    st = stores.assign(night_enabled_store=to_bool(stores["night_enabled"], "night_enabled"))
    df = df.merge(st[["store_id", "night_enabled_store"]], on="store_id",
                  how="left", validate="many_to_one")
    df = df.merge(assignment[["customer_id", "experiment_group"]], on="customer_id",
                  how="left", validate="many_to_one")
    df = df.merge(customers[["customer_id", "city"]].rename(columns={"city": "customer_city"}),
                  on="customer_id", how="left", validate="many_to_one")
    assert len(df) == n, f"{label}: join changed row count"
    assert df["experiment_group"].notna().all(), f"{label}: customer without assignment"
    assert df["night_enabled_store"].notna().all(), f"{label}: unknown store"
    assert (df["customer_city"] == df["city_canonical"]).all(), f"{label}: customer city != store city"
    return df.drop(columns="customer_city")


# --------------------------------------------------------------------------
# Step 7: refund ledger
# --------------------------------------------------------------------------
def build_refund_ledger(refunds, delivered):
    print("\nStep 7 - build refund ledger")
    r = refunds.copy()
    r["original_order_id"] = r["order_id"].str.removesuffix("-R")
    inherit = ["order_id", "customer_id", "store_id", "rider_id", "city_canonical",
               "created_ist", "ist_date", "ist_hour", "week", "is_night", "slot",
               "is_since_launch", "experiment_group", "night_enabled_store",
               "gmv", "discount", "delivery_fee"]
    orig = delivered[inherit].rename(columns=lambda c: f"orig_{c}")
    led = r.merge(orig, left_on="original_order_id", right_on="orig_order_id",
                  how="left", validate="one_to_one", indicator=True)
    assert (led["_merge"] == "both").all(), "refund without a delivered original order"
    assert (led["customer_id"] == led["orig_customer_id"]).all()
    assert (led["store_id"] == led["orig_store_id"]).all()
    assert (led["gmv"] < 0).all(), "refund row with non-negative GMV"

    led = pd.DataFrame({
        "refund_id": led["order_id"],
        "raw_row_id": led["raw_row_id"],
        "original_order_id": led["original_order_id"],
        "refund_amount": (-led["gmv"]).round(2),              # positive INR
        "original_gmv": led["orig_gmv"],
        "refund_share_of_gmv": (-led["gmv"] / led["orig_gmv"]).round(4),
        # timing and attributes inherited from the ORIGINAL order (approved rule)
        "customer_id": led["orig_customer_id"],
        "store_id": led["orig_store_id"],
        "rider_id": led["orig_rider_id"],
        "city": led["orig_city_canonical"],
        "order_created_ist": led["orig_created_ist"],
        "ist_date": led["orig_ist_date"],
        "ist_hour": led["orig_ist_hour"],
        "week": led["orig_week"],
        "is_night": led["orig_is_night"],
        "slot": led["orig_slot"],
        "is_since_launch": led["orig_is_since_launch"],
        "experiment_group": led["orig_experiment_group"],
        # the refund row's own values, kept for audit
        "refund_created_at_raw": led["created_at_raw"],
        "refund_source_system": led["source_system"],
        "refund_created_ist": led["created_ist"],
        "refund_slot_if_misused": led["slot"],
    })
    lag = led["refund_created_ist"] - led["order_created_ist"]
    assert (led["refund_amount"] <= led["original_gmv"] + 0.005).all(), "refund larger than order"

    log("refunds", "refunds linked to a delivered original order", len(led))
    log("refunds", "originals with more than one refund",
        int(led["original_order_id"].duplicated().sum()))
    log("refunds", "refund time minus order time",
        ", ".join(f"{k} ({v:,})" for k, v in lag.value_counts().items()))
    flips = int((led["slot"] != led["refund_slot_if_misused"]).sum())
    log("refunds", "refunds whose night/day label would be wrong if taken from refund row", flips)
    return led


# --------------------------------------------------------------------------
# Step 8: store-night calendar
# --------------------------------------------------------------------------
def build_store_night_calendar(stores, delivered):
    print("\nStep 8 - build store-night calendar")
    night_stores = stores[to_bool(stores["night_enabled"], "night_enabled")][["store_id", "city"]]
    nights = pd.date_range(LAUNCH.date(), (STUDY_END - pd.Timedelta(days=1)).date(), freq="D").date
    cal = night_stores.merge(pd.DataFrame({"night_date": nights}), how="cross")

    # Night orders must only happen at night-enabled stores, inside the window.
    dn = delivered[delivered["is_night"] & delivered["is_since_launch"]]
    assert dn["night_enabled_store"].all(), "night order at a store that is not night-enabled"
    assert not delivered["is_night"][~delivered["is_since_launch"]].any(), "night order before launch"
    assert (delivered["created_ist"] < STUDY_END).all(), "delivered order after study window"

    counts = (dn.groupby(["store_id", "ist_date"]).size()
                .rename("delivered_night_orders").reset_index()
                .rename(columns={"ist_date": "night_date"}))
    cal = cal.merge(counts, on=["store_id", "night_date"], how="left", validate="one_to_one")
    assert cal["delivered_night_orders"].notna().sum() == len(counts), "orders outside calendar"
    cal["delivered_night_orders"] = cal["delivered_night_orders"].fillna(0).astype(int)
    cal["store_night_cost"] = NIGHT_STORE_COST
    cal["cost_per_delivered_order"] = np.where(
        cal["delivered_night_orders"] > 0,
        (cal["store_night_cost"] / cal["delivered_night_orders"].replace(0, np.nan)).round(4),
        np.nan)  # zero-order night: cost stays in total, no order to carry it
    cal["week"] = ((pd.to_datetime(cal["night_date"]).dt.tz_localize(IST) - STUDY_START).dt.days // 7 + 1)
    cal = cal.sort_values(["night_date", "store_id"]).reset_index(drop=True)

    log("calendar", "night-enabled stores", len(night_stores))
    log("calendar", "nights since launch", len(nights))
    log("calendar", "store-nights in calendar", len(cal))
    log("calendar", "store-nights with zero delivered night orders",
        int((cal["delivered_night_orders"] == 0).sum()))
    log("calendar", "delivered night orders covered by calendar",
        int(cal["delivered_night_orders"].sum()))
    return cal


# --------------------------------------------------------------------------
# Step 9: final tables, reconciliation, audit, save
# --------------------------------------------------------------------------
def finalise_orders(df, refund_ledger=None):
    df = df.copy()
    df["is_on_time"] = (df["delivered_minutes"] <= df["promised_minutes"]).astype("boolean")
    if refund_ledger is not None:
        ref = refund_ledger.set_index("original_order_id")["refund_amount"]
        df["refund_amount"] = df["order_id"].map(ref).fillna(0.0).round(2)
        df["has_refund"] = df["refund_amount"] > 0
        df["net_gmv"] = (df["gmv"] - df["refund_amount"]).round(2)
    cols = ["order_id", "raw_row_id", "customer_id", "store_id", "rider_id",
            "city_canonical", "city_raw", "source_system", "timestamp_zone_raw",
            "created_at_raw", "created_ist", "ist_date", "ist_hour", "week", "slot",
            "is_night", "is_since_launch", "status", "gmv", "discount", "delivery_fee",
            "promo_code", "promised_minutes", "delivered_minutes", "is_on_time",
            "experiment_group", "night_enabled_store"]
    if refund_ledger is not None:
        cols += ["refund_amount", "has_refund", "net_gmv"]
    return df[cols].rename(columns={"city_canonical": "city"}).sort_values("created_ist").reset_index(drop=True)


def reconcile(raw_n, removed, test, refunds, cancelled, delivered):
    print("\nStep 9 - reconcile")
    parts = len(removed) + len(test) + len(refunds) + len(cancelled) + len(delivered)
    log("reconcile", "duplicates + test + refunds + cancelled + delivered", parts)
    assert parts == raw_n, f"rows do not reconcile: {parts:,} vs {raw_n:,}"
    log("reconcile", "matches raw row count", "yes")


def write_audit_md(raw_orders, removed, test, ledger, cancelled, delivered, cal, city_map):
    a = pd.DataFrame(audit_rows)
    raw = raw_orders
    issue = [
        ("Duplicate order_id rows (extra copies)", len(removed), "removed; listed in duplicates_removed.csv"),
        ("Timestamps stamped in UTC (legacy_pos)", int((raw["created_at"].str.endswith("Z")).sum()), "converted to IST; raw kept"),
        ("Non-canonical city spellings", int((raw["city"] != raw["store_id"].map(city_map)).sum()), "replaced by stores.csv city; raw kept"),
        ("Test rows (raw, incl. 17 that were also duplicates)", int((raw["is_test"] == "True").sum()), "excluded"),
        ("Refund rows (raw, incl. 123 duplicates)", int((raw["status"] == "REFUNDED").sum()), "moved to refund ledger"),
        ("Cancelled rows (raw, incl. duplicates and test)", int((raw["status"] == "CANCELLED").sum()), "separate dataset"),
        ("Empty delivered_minutes (all cancelled/refund rows)", int((raw["delivered_minutes"] == "").sum()), "kept as missing, never 0"),
    ]
    raw_n = len(raw)
    lines = [
        "# Stage 2 cleaning audit",
        "",
        "Generated by `src/clean_pipeline.py` from `data/raw` (unchanged).",
        "",
        "## Reconciliation (each raw row lands in exactly one bucket)",
        "",
        "| Bucket | Rows | Running total left |",
        "|---|---:|---:|",
        f"| Raw rows in orders.csv | {raw_n:,} | {raw_n:,} |",
    ]
    left = raw_n
    for name, n in [("Duplicate rows removed", len(removed)),
                    ("Test orders excluded (unique)", len(test)),
                    ("Refund rows moved to ledger (unique)", len(ledger)),
                    ("Cancelled orders set aside (unique)", len(cancelled))]:
        left -= n
        lines.append(f"| minus {name} | {n:,} | {left:,} |")
    lines += [f"| **Delivered orders in clean dataset** | **{len(delivered):,}** | |", "",
              f"Check: {left:,} remaining = {len(delivered):,} delivered -> "
              f"{'OK' if left == len(delivered) else 'MISMATCH'}", "",
              "## Issue-level counts (raw rows affected; issues overlap)", "",
              "| Issue | Raw rows affected | Treatment |", "|---|---:|---|"]
    lines += [f"| {i} | {n:,} | {t} |" for i, n, t in issue]
    lines += ["", "## Duplicates removed, by type", "",
              "| Pair type | Rows |", "|---|---:|"]
    lines += [f"| {k} | {v:,} |" for k, v in removed["pair_type"].value_counts().items()]
    lines += ["", "## City mapping", "", "| Raw spelling | Canonical | Raw rows |", "|---|---|---:|"]
    cm = raw.assign(canon=raw["store_id"].map(city_map)).groupby(["city", "canon"]).size()
    lines += [f"| `{c!r}` | {k} | {n:,} |" for (c, k), n in cm.items()]
    lines += ["", "## Store-night calendar", "",
              f"- {cal['store_id'].nunique()} night-enabled stores x {cal['night_date'].nunique()} nights = {len(cal):,} store-nights",
              f"- Store-nights with zero delivered night orders: {(cal['delivered_night_orders'] == 0).sum():,}",
              f"- Fewest delivered night orders on a store-night: {cal['delivered_night_orders'].min():,}",
              "", "## Full step log", "", "| Step | Metric | Value | Note |", "|---|---|---|---|"]
    lines += [f"| {r.step} | {r.metric} | {r.value:,} | {r.note} |" if isinstance(r.value, (int, np.integer))
              else f"| {r.step} | {r.metric} | {r.value} | {r.note} |" for r in a.itertuples()]
    (REPORTS / "stage2_cleaning_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)

    raw_orders, customers, stores, assignment = load_raw()
    orders = add_ist_timestamp(raw_orders.copy())
    unique, removed = deduplicate(orders, stores)
    typed = cast_and_flag(unique)
    test, refunds, cancelled, delivered = split_rows(typed)

    delivered = attach_dimensions(delivered, customers, stores, assignment, "delivered")
    cancelled = attach_dimensions(cancelled, customers, stores, assignment, "cancelled")
    refunds = attach_dimensions(refunds, customers, stores, assignment, "refunds")

    ledger = build_refund_ledger(refunds, delivered)
    calendar = build_store_night_calendar(stores, delivered)
    reconcile(len(raw_orders), removed, test, refunds, cancelled, delivered)

    city_map = stores.set_index("store_id")["city"]
    city_mapping = (raw_orders.assign(city_canonical=raw_orders["store_id"].map(city_map))
                    .groupby(["city", "city_canonical"]).size().rename("raw_rows").reset_index()
                    .rename(columns={"city": "city_raw"}))
    assert city_mapping["city_raw"].is_unique, "a raw spelling maps to two cities"

    outputs = {
        "orders_delivered.csv": finalise_orders(delivered, ledger),
        "refunds_ledger.csv": ledger.sort_values("order_created_ist"),
        "orders_cancelled.csv": finalise_orders(cancelled),
        "orders_test_excluded.csv": test.sort_values("raw_row_id"),
        "duplicates_removed.csv": removed,
        "store_night_calendar.csv": calendar,
        "city_mapping.csv": city_mapping,
    }
    print("\nSaving outputs")
    for name, df in outputs.items():
        df.to_csv(OUT / name, index=False)
        print(f"  data/processed/{name}: {len(df):,} rows")
    pd.DataFrame(audit_rows).to_csv(OUT / "cleaning_audit.csv", index=False)
    write_audit_md(raw_orders, removed, test, ledger, cancelled, delivered, calendar, city_map)
    print("  data/processed/cleaning_audit.csv")
    print("  reports/stage2_cleaning_audit.md")
    print("\nDone. All assertions passed.")


if __name__ == "__main__":
    main()
