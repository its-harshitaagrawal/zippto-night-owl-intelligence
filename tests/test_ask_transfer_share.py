"""
Ask the Data - an explicit transfer share in a closure question is a hard instruction (27 Dec).

Zero transfers must use the zero-transfer calculation, never the capacity-capped default; the capped result is the main
answer only when no share is given (or when capped transfers are asked for). Every expected figure is recomputed with
combined_scenario; nothing is typed in.
"""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402

CLOSE = E.closure_candidates()[0]
ZERO = E.combined_scenario(CLOSE, 0.0).sum(numeric_only=True)
CAPPED = E.combined_scenario(CLOSE, 1.0, cap=True).sum(numeric_only=True)
FULL = E.combined_scenario(CLOSE, 1.0).sum(numeric_only=True)
FIXED = len(CLOSE) * 28 * E.D.STORE_NIGHT_COST

ZERO_QS = [
    "What happens if we charge ₹25 to previously free night-delivery customers and close the six least viable night stores, but transfer zero orders to other stores?",
    "Close six least viable stores with zero transfers and charge ₹25.",
    "What if we charge ₹25 and close the six least viable stores with no orders transferred?",
    "What if we charge ₹25, close the least viable stores and transfer none of their orders?",
    "What if we charge ₹25, close the least viable stores, 0% transfer?",
    "What if we charge ₹25 and close the least viable stores without any transfers?",
    "What if we charge ₹25 and close the least viable stores but don't transfer their orders?",
]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def net(a):
    return [re.sub(r"<[^>]+>", "", str(x)) for x in a.table[-1]]


@pytest.mark.parametrize("q", ZERO_QS)
def test_zero_transfer_is_a_hard_instruction(q):
    a = E.ask(q)
    r = a.audit["result"]
    assert a.audit["query id"] == "combined_scenario"
    assert r["transfer_share_requested"] == 0.0 and r["moved"] == 0
    assert abs(r["lost"] - round(ZERO.lost, 1)) < 0.11 and abs(r["cm_c"] - ZERO.cm_c) < 0.01
    assert abs(r["fixed_saved"] - FIXED) < 0.01
    assert a.audit["filters"]["transfer"].startswith("0%") and "capacity allows" not in str(a.audit["filters"])
    n = net(a)
    assert n[4] == E.inr(ZERO.cm_c) and n[5] == "0%" and n[6] == "0" and n[7] == E.num(ZERO.lost) and n[8] == E.inr(FIXED)
    h = head(a)
    assert "0%, as you asked" in h and E.inr(ZERO.cm_c) in h and "default" not in h
    assert not any("Capacity limit used" in x for x in a.notes)


def test_capped_transfers_requested():
    a = E.ask("What if we charge ₹25 and close the six least viable stores using capped transfers?")
    r = a.audit["result"]
    assert r["transfer_share_requested"] is None and abs(r["cm_c"] - CAPPED.cm_c) < 0.01
    assert abs(r["moved"] - round(CAPPED.moved, 1)) < 0.11 and abs(r["lost"] - round(CAPPED.lost, 1)) < 0.11
    assert "capped at capacity, as you asked" in head(a) and "(requested)" in a.audit["filters"]["transfer"]


def test_full_transfer_labelled_unverified():
    a = E.ask("What if we charge ₹25 and close the six least viable stores with 100% transfers?")
    r = a.audit["result"]
    assert r["transfer_share_requested"] == 1.0 and abs(r["cm_c"] - FULL.cm_c) < 0.01 and r["lost"] == 0
    h = head(a)
    assert "UNCONSTRAINED and NOT VERIFIED" in h and E.inr(CAPPED.cm_c) in h


def test_unspecified_transfer_states_the_default():
    a = E.ask("What if we charge ₹25 and close the six least viable stores?")
    r = a.audit["result"]
    assert r["transfer_share_requested"] is None and abs(r["cm_c"] - CAPPED.cm_c) < 0.01
    assert "not specified, so the default is used" in head(a) and a.audit["filters"]["transfer"].startswith("not specified")


def test_sensitivity_table_unchanged_and_supplementary():
    for q in (ZERO_QS[0], "What if we charge ₹25 and close the six least viable stores?"):
        a = E.ask(q)
        shares = [re.sub(r"<[^>]+>|UNVERIFIED", "", r[0]).strip() for r in a.table2]  # the share, without the UNVERIFIED badge
        assert shares[:1] == ["0%"] and "100%" in shares
        assert a.table2[0][1] == E.inr(ZERO.cm_c) and a.table2[-1][1] == E.inr(FULL.cm_c)


def test_summary_table_and_audit_agree():
    for q in (ZERO_QS[0], "What if we charge ₹25 and close the six least viable stores?",
              "What if we charge ₹25 and close the six least viable stores with 100% transfers?"):
        a = E.ask(q)
        cm = E.inr(a.audit["result"]["cm_c"])
        assert net(a)[4] == cm and cm in head(a)
