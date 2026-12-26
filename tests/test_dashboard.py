"""
Zippto Night Owl - checks on the public dashboard (dashboard/).

Run from the project root:
    python -m pytest tests -v

1. Every figure the dashboard shows must equal the verified results (Stage 4-10 files).
2. The simulator must reproduce all ten Stage 10 engine scenarios exactly.
3. Every section must render without an error, and the filters must change the numbers.
4. The dashboard must read only public, aggregated files (never the private database).
These tests need only data/public/ and reports/, so they also run on a fresh public clone.
"""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path[:0] = [str(DASH), str(ROOT / "src")]
import data as D  # noqa: E402
import simulator as S  # noqa: E402
import theme as T  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

OFFICIAL = pd.read_csv(ROOT / "reports" / "stage5" / "sql_vs_python.csv").set_index("value")["sql"]
PRESETS = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")


def off(name):
    return float(OFFICIAL[name])


# ------------------------------------------------------------------ 1. figures = verified results
def test_headline_figures_equal_the_official_answers():
    s = D.slot_totals()                                        # all cities, since launch
    n, d = s.loc["night"], s.loc["day"]
    assert D.daily(d0=D.FIRST)["orders"].sum() == off("delivered_orders") == 316981
    assert n["orders"] / s["orders"].sum() * 100 == pytest.approx(off("night_share_pct"), abs=1e-9)
    assert n["aov"] == pytest.approx(off("aov_night"), abs=1e-6)
    assert d["aov"] == pytest.approx(off("aov_day"), abs=1e-6)
    assert n["on_time_rate"] * 100 == pytest.approx(off("on_time_pct_night"), abs=1e-9)
    assert d["on_time_rate"] * 100 == pytest.approx(off("on_time_pct_day"), abs=1e-9)
    assert n["cm_per_order"] == pytest.approx(off("cm_refund_adjusted_night"), abs=1e-6)
    assert d["cm_per_order"] == pytest.approx(off("cm_refund_adjusted_day"), abs=1e-6)
    assert n["cm_official_per_order"] == pytest.approx(off("cm_official_night"), abs=1e-6)
    assert d["cm_official_per_order"] == pytest.approx(off("cm_official_day"), abs=1e-6)
    assert n["refund_rate"] * 100 == pytest.approx(off("refund_rate_pct_night"), abs=1e-6)
    assert d["refund_rate"] * 100 == pytest.approx(off("refund_rate_pct_day"), abs=1e-6)


def test_city_figures_equal_question_2_and_7():
    t = D.totals(D.daily(), "city")
    nt = D.totals(D.daily(slots=("night",)), "city")
    for c in D.CITIES:
        assert t.loc[c, "net_gmv"] == pytest.approx(off(f"net_gmv_{c}"), abs=0.01)
        assert nt.loc[c, "cm_per_order"] == pytest.approx(off(f"cm_refund_adjusted_{c}"), abs=1e-6)
        assert nt.loc[c, "cm_official_per_order"] == pytest.approx(off(f"cm_official_{c}"), abs=1e-6)


def test_store_night_figures_equal_stage_4():
    sn = D.store_nights()
    assert len(sn) == 896 and (sn["contribution_margin"] < 0).sum() == 795
    be = pd.read_csv(ROOT / "reports" / "stage4" / "break_even.csv").set_index("city")
    nt = D.totals(D.daily(slots=("night",)), "city")
    for c in D.CITIES:
        assert D.STORE_NIGHT_COST / nt.loc[c, "margin_before_store_per_order"] == pytest.approx(
            be.loc[c, "break_even_orders_per_store_night"], abs=1e-6)
        assert sn[sn.city == c]["orders"].mean() == pytest.approx(be.loc[c, "avg_orders_per_store_night"], abs=1e-9)


def test_filters_split_and_add_up():
    whole = D.totals(D.daily(slots=("night",)))["orders"].iloc[0]
    by_city = sum(D.totals(D.daily(cities=[c], slots=("night",)))["orders"].iloc[0] for c in D.CITIES)
    by_group = sum(D.totals(D.daily(slots=("night",), groups=[g]))["orders"].iloc[0] for g in D.GROUPS)
    assert whole == by_city == by_group == 29343
    before = D.daily(d0=D.FIRST, d1=D.LAUNCH - pd.Timedelta(days=1).to_pytimedelta(), slots=("night",))
    assert before["orders"].sum() == 0


def test_experiment_group_figures_equal_question_12():
    a = D.assigned()
    assert (a["free_delivery"], a["control"]) == (21098, 20902)
    e = D.effect("Night orders per assigned user")
    assert e["free_delivery"] == pytest.approx(off("per_user_free_delivery"), abs=1e-12)
    assert e["relative_lift"] * 100 == pytest.approx(off("lift_pct"), abs=1e-9)


def test_recommendations_equal_stage_10():
    rec = D.recommendations().set_index("city")
    ref = pd.read_csv(ROOT / "reports" / "stage10" / "city_recommendations.csv").set_index("city")
    assert (rec.loc[D.CITIES, "recommendation"] == ref.loc[D.CITIES, "recommendation"]).all()
    assert rec.loc[D.CITIES, "forecast_night_cm_4wk"].values == pytest.approx(
        ref.loc[D.CITIES, "forecast_night_cm_4wk"].values)


def test_simulator_inputs_equal_the_engine_inputs():
    inp = D.engine_inputs()
    c = D.components().set_index(["city", "experiment_group"])
    for city in D.CITIES:
        assert c.loc[(city, "control"), "margin_before_store_per_order"] == pytest.approx(
            inp.loc[city, "margin_control"], abs=1e-6)
        assert c.loc[(city, "free_delivery"), "margin_before_store_per_order"] == pytest.approx(
            inp.loc[city, "margin_free"], abs=1e-6)


# ------------------------------------------------------------------ 2. simulator = Stage 10 engine
@pytest.mark.parametrize("name", list(S.PRESETS))
def test_simulator_reproduces_every_engine_scenario(name):
    r = S.simulate(D.engine_inputs(), D.components(), S.preset(name))
    ref = PRESETS.loc[name]
    assert r["contribution_margin"].sum() == pytest.approx(ref["night_cm_4wk"], abs=0.01)
    assert r["orders"].sum() == pytest.approx(ref["night_orders_4wk"], abs=1e-6)
    assert bool(r["beyond_observed"].any()) == bool(ref["any_store_busier_than_observed"])
    for c in D.CITIES:
        assert r.set_index("city").loc[c, "contribution_margin"] == pytest.approx(ref[f"cm_{c}"], abs=0.01)


def test_simulator_refuses_untested_ranges():
    inp, comps = D.engine_inputs(), D.components()
    for bad in (S.Scenario(offer="uniform", fee=30), S.Scenario(offer="uniform", fee=-1), S.Scenario(close_hour=5)):
        with pytest.raises(ValueError):
            S.simulate(inp, comps, bad)


def test_simulator_fee_between_tested_points_is_a_straight_line():
    inp, comps = D.engine_inputs(), D.components()
    cm = {f: S.simulate(inp, comps, S.Scenario(offer="uniform", fee=f))["contribution_margin"].sum()
          for f in (0, 10, 25)}
    assert cm[0] == pytest.approx(PRESETS.iloc[2]["night_cm_4wk"], abs=0.01)
    assert cm[25] == pytest.approx(PRESETS.iloc[1]["night_cm_4wk"], abs=0.01)
    assert min(cm[0], cm[25]) < cm[10] < max(cm[0], cm[25])


def test_number_formats():
    assert T.indian(31698100) == "3,16,98,100" and T.inr(-24.363, 2) == "−₹24.36"
    assert T.lakh(-268664.3) == "−₹2.69 lakh" and T.pct(0.16890, 2) == "16.89%"


# ------------------------------------------------------------------ 3. every section renders
SECTIONS = {"overview": "views_a_d", "night_vs_day": "views_a_d", "cities": "views_a_d", "store_nights": "views_a_d",
            "customers": "views_e_h", "experiment": "views_e_h", "methods": "views_e_h", "simulator": "views_sim",
            "ask": "views_ask"}


def section(fn, state=None):
    src = (f"import sys; sys.path[:0] = [{str(DASH)!r}]\nimport theme, {SECTIONS[fn]} as v\n"
           f"theme.inject_css()\nv.{fn}()\n")
    at = AppTest.from_string(src, default_timeout=120)
    for k, val in (state or {}).items():
        at.session_state[k] = val
    at.run()
    return at


def html(at):
    return " ".join(h.proto.body for h in at.get("html"))


@pytest.mark.parametrize("fn", list(SECTIONS))
def test_every_section_renders(fn):
    at = section(fn)
    assert not at.exception, [e.value for e in at.exception]
    assert at.markdown[0].value.startswith("# ")


def test_whole_app_starts():
    at = AppTest.from_file(str(DASH / "app.py"), default_timeout=120).run()
    assert not at.exception


def test_city_filter_changes_the_numbers():
    every = html(section("cities"))
    mumbai = html(section("cities", {"f_cities": ["Mumbai"]}))
    assert "<b>Hyderabad</b>" in every and "<b>Hyderabad</b>" not in mumbai
    assert T.inr(off("cm_refund_adjusted_Mumbai"), 2) in mumbai


def test_group_and_period_filters_change_the_numbers():
    free = html(section("night_vs_day", {"f_groups": ["free_delivery"]}))
    pre = html(section("night_vs_day", {"f_period": "Weeks", "f_weeks": (1, 8)}))
    base = html(section("night_vs_day"))
    n_free = D.totals(D.daily(slots=("night",), groups=["free_delivery"]))["orders"].iloc[0]
    assert T.num(n_free) in free and T.num(n_free) not in base
    assert "No night orders in this period" in pre
    assert not re.search(r"\bnan\b|\bNone\b", pre)          # empty night column shows n/a, never nan


def test_empty_filter_asks_for_a_choice():
    at = section("store_nights", {"f_cities": []})
    assert not at.exception and "Pick at least one city" in at.info[0].value


def test_simulator_page_runs_a_preset():
    name = list(S.PRESETS)[9]
    at = section("simulator")
    at.selectbox(key="sim_preset").select(name).run()
    assert not at.exception
    assert T.lakh(PRESETS.loc[name, "night_cm_4wk"], sign=True) in html(at)
    at.radio(key="sim_offer").set_value("uniform").run()
    at.slider(key="sim_fee").set_value(10).run()
    assert not at.exception and "was never tested" in html(at)


# ------------------------------------------------------------------ 4. public data only
def test_dashboard_reads_only_public_files():
    code = "\n".join(p.read_text(encoding="utf-8") for p in DASH.glob("*.py") if not p.stem.endswith("_old"))
    # Ask the Data's query planner opens ONE in-memory DuckDB holding only the published aggregates; no file database
    assert code.count("duckdb.connect(") == code.count('duckdb.connect(":memory:")') <= 1
    for private in ("night_owl.duckdb", "data/model", "data/processed", "data/raw", "customer_table",
                    "experiment_users", ".duckdb"):
        assert private not in code, private
    assert not re.search(r"\b[OT]\d{7}\b|\bC\d{6}\b", code)
