"""
Ask the Data - individual store ranking, keep/close scenarios, and conversation scope (26 Dec).

Rankings come from STORE_RANKING_SQL on the published store-night table. Here they are recomputed independently in pandas,
reconciled with the query planner and with the private model, and the closure arithmetic is checked by hand. Nothing is
hardcoded: expected stores are always derived from the data inside the test.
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
import ask_sql as SQ  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
SN = SN[SN.week.between(9, 16)]
MAIN = "Which three stores are losing the most money at night, and should we close them?"


def by_store(sn=SN):
    g = sn.groupby(["store_id", "city"]).agg(orders=("orders", "sum"), cm=("contribution_margin", "sum"),
                                             refund=("refund_margin_loss", "sum"), cost=("store_night_cost", "sum"),
                                             nights=("orders", "size"), losing=("contribution_margin", lambda v: int((v < 0).sum())),
                                             busiest=("orders", "max")).reset_index()
    g["cm_po"] = g.cm / g.orders
    return g


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def ranked(a):
    return a.audit["result"]["ranking"]


# ---------------------------------------------------------------- the eight questions
def test_main_question_ranks_three_stores_across_all_cities():
    a = E.ask(MAIN)
    g = by_store().sort_values(["cm", "store_id"])
    assert a.query.intent == "store_ranking" and a.kind == "simulation"
    assert ranked(a)[:3] == list(g.store_id[:3])
    assert head(a).startswith("These are the three stores with the largest total night contribution losses across all cities.")
    assert a.audit["filters"]["cities"].startswith("all") and a.audit["filters"]["rank by"] == "cm_total"
    assert len(a.table) == 16 and a.header[:10] == ["Rank (total loss)", "Rank (loss per order)", "Store", "City", "Night orders", "Total CM",
                                                    "CM/order", "Orders/store-night", "Loss-making nights", "Official CM (total)"]
    assert a.header2 == ["Store", "Actual night CM (historical)", "Keep/close scenario (simulated)", "Required order transfer",
                         "Financial implication", "Recommendation"]
    assert [r[0] for r in a.table2[:3]] == [f"<b>{s}</b> ({c})" for s, c in zip(g.store_id[:3], g.city[:3])]
    assert "does not automatically mean" in " ".join(a.notes) and "never measured" in " ".join(a.notes)
    assert "EXIT CANDIDATE" not in head(a)                      # not the Stage 10 city answer


def test_worst_per_order_is_a_separate_ranking():
    a = E.ask("Which three stores have the worst night CM per order?")
    g = by_store().sort_values(["cm_po", "store_id"])
    assert a.audit["result"]["by"] == "cm_per_order" and ranked(a)[:3] == list(g.store_id[:3])
    b = E.ask("Which three stores lose the most money at night?")
    assert b.audit["result"]["by"] == "cm_total" and b.kind == "observed"
    assert ranked(a)[0] != ranked(b)[0]                            # the two measures pick different leaders in this data
    assert ranked(a)[0] in head(b)                                 # and the total-loss answer says so


def test_largest_cumulative_loss_names_one_store():
    a = E.ask("Which store has the largest cumulative night loss?")
    g = by_store().sort_values(["cm", "store_id"])
    assert ranked(a)[0] == g.store_id.iloc[0] and head(a).startswith(f"The store with the largest total night contribution loss across all cities is {g.store_id.iloc[0]}")


def test_should_we_close_three_gets_scenarios_and_a_combined_row():
    a = E.ask("Should we close the three worst-performing stores?")
    assert a.query.intent == "store_ranking" and a.kind == "simulation" and len(a.table2) == 4
    assert a.table2[-1][0] == "<b>All 3 together</b>"


def test_across_all_cities_and_city_filter():
    a = E.ask("Which three stores lose the most money across all cities?")
    assert ranked(a)[:3] == list(by_store().sort_values(["cm", "store_id"]).store_id[:3])
    h = E.ask("Which three stores lose the most money in Hyderabad?")
    gh = by_store(SN[SN.city == "Hyderabad"]).sort_values(["cm", "store_id"])
    assert h.query.cities == ["Hyderabad"] and ranked(h)[:3] == list(gh.store_id[:3]) and "in Hyderabad" in head(h)
    assert all(r[3] == "Hyderabad" for r in h.table)


def test_close_one_named_store_arithmetic():
    a = E.ask("What happens if we close SGUR01?")
    assert a.query.intent == "store_closure" and a.kind == "simulation"
    g = by_store()
    city = g[g.city == "Gurugram"]
    s, k = city[city.store_id == "SGUR01"].iloc[0], city[city.store_id != "SGUR01"]
    m = (k.cm.sum() + k.cost.sum()) / k.orders.sum()                       # remaining stores' margin before store cost
    r = a.audit["result"]
    assert np.isclose(r["cm_keep"], city.cm.sum(), atol=0.01)
    for share in (0, 25, 50, 75, 100):
        assert np.isclose(r[f"cm_close_{share}"], k.cm.sum() + share / 100 * s.orders * m, atol=0.01)
    # no transfer: gain = fixed cost avoided - margin before store cost given up (= the store's own loss reversed)
    assert np.isclose(r["fixed_cost_avoided"], s.cost) and np.isclose(r["pre_store_margin_lost"], s.cm + s.cost, atol=0.01)
    assert np.isclose(r["cm_close_0"] - r["cm_keep"], r["fixed_cost_avoided"] - r["pre_store_margin_lost"], atol=0.02)
    assert [row[0] for row in a.table][1:] == [f"Close, {x}% of its orders move (simulated)" for x in (0, 25, 50, 75, 100)]
    assert a.table[0][0] == "Keep (actual, historical)"
    assert np.isclose(r["r_city"], -k.cm.sum() / (s.orders * m), atol=1e-4)
    assert "assumptions" in " ".join(a.notes)


def test_close_first_names_the_largest_loss():
    a = E.ask("Which store should we consider closing first?")
    g = by_store().sort_values(["cm", "store_id"])
    assert head(a).startswith(f"If one store is considered first, it is {g.store_id.iloc[0]}") and a.kind == "simulation"


def test_closure_scenarios_add_up():
    st = SQ.run(E.STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc"))
    for sid in st.store_id:
        sc = E.closure_scenarios(st, [sid]).iloc[0]
        assert np.isclose(sc.cm_city_close_0 - sc.cm_city_keep, -sc.cm_closed_stores)
        if sc.r_city_break_even == sc.r_city_break_even and 0 < sc.r_city_break_even:
            row = st[st.city == sc.city]
            k = row[row.store_id != sid]
            assert np.isclose(k.cm_total.sum() + sc.r_city_break_even * sc.orders_closed * sc.m_remaining, 0, atol=1e-6)


# ---------------------------------------------------------------- reconciliation
def test_matches_planner():
    st = SQ.run(E.STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc")).set_index("store_id")
    for metric, col in [("cm_per_order", "cm_per_order"), ("cm_total", "cm_total"), ("orders_per_store_night", "orders_per_store_night"),
                        ("orders", "night_orders")]:
        p = SQ.Plan(metrics=[metric], dim="store", filters={"slot": "night"})
        SQ._choose_table(p)
        pl = SQ.run(SQ.to_sql(p)).set_index("store")[metric]
        assert np.allclose(pl.loc[st.index], st[col]), metric


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_private_model_agrees():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select store_id, count(*) n, sum(contribution_margin) cm, sum(cm_before_refunds) off
                       from fact_orders where is_night and week between 9 and 16 group by 1""").df().set_index("store_id")
    sn = con.execute("""select store_id, sum(case when cm < 0 then 1 else 0 end) losing from (
                          select store_id, ist_date, sum(contribution_margin) cm from fact_orders where is_night and week between 9 and 16
                          group by 1, 2) group by 1""").df().set_index("store_id")
    con.close()
    st = SQ.run(E.STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc")).set_index("store_id")
    assert np.allclose(st.night_orders, o.n.loc[st.index]) and np.allclose(st.cm_total, o.cm.loc[st.index])
    assert np.allclose(st.cm_official_total, o.off.loc[st.index])
    assert np.allclose(st.losing_nights, sn.losing.loc[st.index])
    assert list(o.sort_values("cm").index[:3]) == list(st.index[:3])


# ---------------------------------------------------------------- conversation scope
@pytest.mark.parametrize("first", ["Which city has the worst night-time contribution margin?",
                                   "Which city has the worst night-time contribution margin, and what is causing it?"])
@pytest.mark.parametrize("second", [MAIN, "Which three stores are losing the most money at night?"])
def test_new_scope_overrides_previous_city(first, second):
    a1 = E.ask(first)
    assert a1.context.get("cities") or a1.context.get("intent")
    a2 = E.ask(second, a1.context)
    assert a2.query.intent == "store_ranking" and a2.query.cities == [] and "city" not in a2.query.from_context
    assert ranked(a2)[:3] == list(by_store().sort_values(["cm", "store_id"]).store_id[:3])


def test_across_all_cities_clears_an_inherited_city():
    a1 = E.ask("How is Hyderabad doing at night?")
    a2 = E.ask("And which three stores lose the most across all cities?", a1.context)
    assert a2.query.cities == [] and "city" not in a2.query.from_context


def test_genuine_follow_up_still_keeps_the_city():
    a1 = E.ask("Which city has the worst night-time contribution margin, and what is causing it?")
    a2 = E.ask("Which stores lose the most there?", a1.context)
    assert a2.query.cities == [a1.audit["result"]["worst_per_order"]] and "city" in a2.query.from_context
    assert all(r[3] == a2.query.cities[0] for r in a2.table)


# ---------------------------------------------------------------- 26 Dec: closure analysis upgrades
def test_close_race_is_explained_from_the_data():
    a = E.ask(MAIN)
    g = by_store().sort_values(["cm", "store_id"]).reset_index(drop=True)
    spread = g.cm.iloc[3] - g.cm.iloc[0]
    assert np.isclose(a.audit["result"]["spread_to_next"], round(spread, 2))
    if spread / abs(g.cm.iloc[0]) < 0.02:
        assert "These losses are very similar" in head(a) and E.inr(spread, 0) in head(a)


def test_both_rankings_shown():
    a = E.ask("Which three stores lose the most money at night?")
    g = by_store()
    po = list(g.sort_values(["cm_po", "store_id"]).store_id[:3])
    assert a.audit["result"]["ranking_per_order"] == po and all(s in head(a) for s in po)
    ranks = {r[2]: (r[0], r[1]) for r in a.table}
    assert ranks[po[0]][1] == 1 and ranks[a.audit["result"]["ranking_total"][0]][0] == 1


def test_transfer_grid_identity_and_capacity():
    st = SQ.run(E.STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc"))
    nd = E._nights(9, 16)
    for sid in st.store_id:
        sc = E.closure_scenarios(st, [sid], nd).iloc[0]
        assert np.isclose(sc.cm_close_0 - sc.cm_city_keep, sc.fixed_cost_avoided - sc.pre_store_margin_lost)
        grid = [sc[f"cm_close_{x}"] for x in (0, 25, 50, 75, 100)]
        assert np.allclose(np.diff(grid), grid[1] - grid[0])              # linear in the transfer share
        over = [sc[f"over_busiest_{x}"] for x in (0, 25, 50, 75, 100)]
        assert over[0] == 0 and all(b >= a for a, b in zip(over, over[1:]))  # never beyond the busiest night with no transfer


def test_capacity_counted_by_hand_for_one_store():
    nd = E._nights(9, 16)
    st = SQ.run(E.STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc"))
    sid = st.store_id.iloc[0]
    city = st.set_index("store_id").loc[sid, "city"]
    sc = E.closure_scenarios(st, [sid], nd).iloc[0]
    c = nd[nd.city == city]
    closed = c[c.store_id == sid].set_index("date").orders
    kept = c[c.store_id != sid].copy()
    busiest = kept.orders.max()
    kept["after"] = kept.orders + kept.date.map(closed).fillna(0) / 3
    assert np.isclose(sc.over_busiest_100, (kept.after > busiest).mean())


def test_no_automatic_permanent_closure():
    for text in (MAIN, "Should we close the three worst-performing stores?", "Which store should we consider closing first?"):
        a = E.ask(text)
        calls = [r[-1] for r in a.table2]
        assert all(c.startswith("Pilot, not a permanent closure") or c.startswith("City-level") for c in calls), text
        assert "pilot" in " ".join(a.notes).lower() and "Historical vs simulated" in " ".join(a.notes)
    b = E.ask("What happens if we close SGUR01?")
    assert b.table2[-1][1].startswith("Pilot, not a permanent closure")
    assert "Not measurable" in b.table2[4][1]
