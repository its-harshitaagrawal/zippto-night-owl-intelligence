"""
Ask the Data - fixed store cost vs its per-order allocation (never confused).

Fixed: ₹2,300 per night-enabled store per night (cost sheet). Allocated: that ₹2,300 ÷ the store-night's delivered
orders. Average allocation over a period: total store-night cost ÷ delivered night orders (order-weighted).
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
QUESTIONS = ["What is the fixed store cost?", "How much does one night-enabled store cost per night?",
             "How much fixed cost does Zippto incur across all night stores?", "How much store cost is allocated to each night order?",
             "What is the average store cost per order?", "Does store cost change with order volume?",
             "What happens to fixed cost per order when order volume increases?"]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


@pytest.mark.parametrize("text", QUESTIONS)
def test_routes_to_store_cost_and_states_the_fixed_cost(text):
    a = E.ask(text)
    assert a.query.intent == "store_cost" and a.kind == "observed"
    assert "₹2,300" in head(a)                                   # the fixed cost is in every lead sentence
    assert "Fixed cost and allocated cost are different things" in " ".join(a.notes)


def test_fixed_cost_question_answers_2300_first():
    h = head(E.ask("What is the fixed store cost?"))
    assert h.startswith("The fixed store cost is ₹2,300 per night-enabled store per night")
    assert h.index("₹2,300") < h.index("₹70.23")


def test_numbers_recalculated_from_published_store_nights():
    r = E.ask("What is the fixed store cost?").audit["result"]
    assert r["fixed"] == 2300.0
    assert np.isclose(r["total"], len(SN) * 2300) and len(SN) == 896
    assert np.isclose(r["avg_alloc"], SN.store_night_cost.sum() / SN.orders.sum()) and round(r["avg_alloc"], 2) == 70.23
    alloc = SN.store_night_cost / SN.orders
    t = head(E.ask("How much store cost is allocated to each night order?"))
    assert E.inr(alloc.min(), 2) in t and E.inr(alloc.max(), 2) in t


def test_total_and_volume_answers():
    assert "₹20,60,800" in head(E.ask("How much fixed cost does Zippto incur across all night stores?"))
    h = head(E.ask("Does store cost change with order volume?"))
    assert h.startswith("The fixed cost does not change with volume") and "per order" in h


def test_split_questions_still_use_the_planner():
    a = E.ask("Store cost per order by city")
    assert a.query.intent == "generic_query" and "Allocated store cost per order" in head(a)
    assert E.ask("Is the fixed store cost responsible for the loss?").query.intent == "why_night_loses"


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_private_model_agrees():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    n, total = con.execute("select count(*), sum(store_night_cost) from fact_store_nights").fetchall()[0]
    per_order = con.execute("select sum(store_night_cost) / count(*) from fact_orders where is_night and week between 9 and 16").fetchall()[0][0]
    con.close()
    r = E.ask("What is the average store cost per order?").audit["result"]
    assert n == 896 and np.isclose(total, 896 * 2300) and np.isclose(per_order, r["avg_alloc"])
