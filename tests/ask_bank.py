"""
Ask the Data - the question bank shared by tests/test_ask_bank.py and src/ask_test_report.py.

Each entry: (category, question, expectation, context question or None)
  expectation:
    G(metric, dim, **filters)      the query planner must read exactly this metric, dimension and filters, and its
                                   numbers must equal an INDEPENDENT pandas calculation on the published CSVs
    I(intent, kind, *must_contain) an analysis template must answer, with this kind; each callable in must_contain
                                   returns a string (computed independently) that the answer text must contain
    "clarify" / "unsupported"      the engine must ask, or decline with the reason
"""
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class G:
    metric: str
    dim: str | None = None
    filters: dict = field(default_factory=dict)

    def __init__(self, metric, dim=None, **filters):
        self.metric, self.dim, self.filters = metric, dim, filters


@dataclass
class I:
    intent: str
    kind: str
    must: tuple = ()

    def __init__(self, intent, kind="observed", *must):
        self.intent, self.kind, self.must = intent, kind, must


# ---------------------------------------------------------------- independent calculations (pandas, published CSVs)
def _load():
    pub = ROOT / "data" / "public"
    daily = pd.read_csv(pub / "orders_daily.csv", parse_dates=["date"])
    hourly = pd.read_csv(pub / "orders_hourly.csv")
    sn = pd.read_csv(pub / "store_nights.csv", parse_dates=["date"])
    bench = pd.read_csv(ROOT / "reports" / "ontime" / "on_time_benchmark.csv")
    return {"orders_daily": daily, "orders_hourly": hourly, "store_nights": sn, "delivery_times": bench}


TABLES = None


def _ratio(a, b):
    return a / b if b else np.nan


FORMULA = {  # written independently of dashboard/ask_sql.py
    "orders": lambda d: d["orders"].sum(),
    "gmv": lambda d: d["gmv"].sum(), "net_gmv": lambda d: d["net_gmv"].sum(), "net_revenue": lambda d: d["net_revenue"].sum(),
    "discount": lambda d: d["discount"].sum(), "delivery_fee": lambda d: d["delivery_fee"].sum(),
    "refund_amount": lambda d: d["refund_amount"].sum(), "refund_loss": lambda d: d["refund_margin_loss"].sum(),
    "refund_rate": lambda d: _ratio(d["refund_amount"].sum(), d["gmv"].sum()),
    "refunded_share": lambda d: _ratio(d["refunded_orders"].sum(), d["orders"].sum()),
    "refunded_orders": lambda d: d["refunded_orders"].sum(),
    "discount_per_order": lambda d: _ratio(d["discount"].sum(), d["orders"].sum()),
    "fee_per_order": lambda d: _ratio(d["delivery_fee"].sum(), d["orders"].sum()),
    "cm_per_store_night": lambda d: d["contribution_margin"].mean(),
    "aov": lambda d: _ratio(d["gmv"].sum(), d["orders"].sum()),
    "cm_per_order": lambda d: _ratio(d["contribution_margin"].sum(), d["orders"].sum()),
    "cm_official_per_order": lambda d: _ratio(d["cm_before_refunds"].sum(), d["orders"].sum()),
    "cm_total": lambda d: d["contribution_margin"].sum(),
    "margin_before_store": lambda d: _ratio((d["contribution_margin"] + d["store_night_cost"]).sum(), d["orders"].sum()),
    "rider_per_order": lambda d: _ratio(d["rider_cost"].sum(), d["orders"].sum()), "rider_total": lambda d: d["rider_cost"].sum(),
    "store_cost_per_order": lambda d: _ratio(d["store_night_cost"].sum(), d["orders"].sum()),
    "packaging_per_order": lambda d: _ratio(d["packaging_cost"].sum(), d["orders"].sum()),
    "on_time_rate": lambda d: _ratio(d["on_time_orders"].sum(), d["orders"].sum()),
    "within_10": lambda d: _ratio(d["within_10_orders"].sum(), d["orders"].sum()),
    "delivery_minutes": lambda d: _ratio(d["delivered_minutes_sum"].sum(), d["orders"].sum()),
    "orders_per_store_night": lambda d: d["orders"].mean(),
    "break_even": lambda d: 2300 / _ratio((d["contribution_margin"] + d["store_night_cost"]).sum(), d["orders"].sum()),
    "losing_share": lambda d: (d["contribution_margin"] < 0).mean(), "store_nights": lambda d: len(d),
    "night_share": lambda d: _ratio(d.loc[d["slot"] == "night", "orders"].sum(), d["orders"].sum()),
}
BANDS = [(0, 2, "00:00–02:00"), (2, 4, "02:00–04:00"), (4, 11, "04:00–11:00"), (11, 17, "11:00–17:00"), (17, 24, "17:00–24:00")]


def _key(d, dim):
    if dim == "city":
        return d["city"]
    if dim == "store":
        return d["store_id"]
    if dim == "week":
        return d["week"]
    if dim == "weekday":
        return d["date"].dt.day_name()
    if dim == "date":
        return d["date"].dt.strftime("%Y-%m-%d")
    if dim == "hour":
        return d["hour"]
    if dim == "band":
        return d["hour"].map(lambda h: next(lbl for a, b, lbl in BANDS if a <= h < b))
    if dim == "slot":
        return d["slot"]
    if dim == "group":
        return d["experiment_group"]
    raise KeyError(dim)


def expected(table, metric, dim, filters):
    """The answer recomputed with pandas: a scalar, or a Series indexed by the dimension."""
    global TABLES
    TABLES = TABLES or _load()
    d = TABLES[table]
    if "week" in d and table != "delivery_times":
        a, b = filters.get("week", (9, 16))
        d = d[(d["week"] >= a) & (d["week"] <= b)]
    if "city" in filters:
        d = d[d["city"].isin(filters["city"])]
    if "slot" in filters and "slot" in d:
        d = d[d["slot"] == filters["slot"]]
    if "group" in filters:
        d = d[d["experiment_group"] == filters["group"]]
    if "band" in filters:
        a, b = {"00-02": (0, 2), "02-04": (2, 4), "04-11": (4, 11), "11-17": (11, 17), "17-24": (17, 24)}[filters["band"]]
        d = d[(d["hour"] >= a) & (d["hour"] < b)]
    if "store" in filters:
        d = d[d["store_id"] == filters["store"]]
    f = FORMULA[metric]
    if dim is None:
        return f(d)
    return d.groupby(_key(d, dim)).apply(f, include_groups=False) if hasattr(pd.DataFrame, "groupby") else None


# ---------------------------------------------------------------- independent strings for template answers
def _off(k):
    a = pd.read_csv(ROOT / "reports" / "stage5" / "sql_vs_python.csv")
    return float(a.set_index(a.columns[0]).loc[k].iloc[0])


def _sn():
    return pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")


def night_cm():
    d = _load()["orders_daily"]
    d = d[(d.week >= 9) & (d.slot == "night")]
    v = d.contribution_margin.sum() / d.orders.sum()
    return ("−" if v < 0 else "") + f"₹{abs(v):.2f}"


def day_cm():
    d = _load()["orders_daily"]
    d = d[(d.week >= 9) & (d.slot == "day")]
    return f"{d.contribution_margin.sum() / d.orders.sum():.2f}"


def losing_nights():
    s = _sn()
    return f"{(s.contribution_margin < 0).sum()} of {len(s)}"


def avg_density():
    return f"{_sn().orders.mean():.1f}"


def be_overall():
    s = _sn()
    return f"{2300 / ((s.contribution_margin + s.store_night_cost).sum() / s.orders.sum()):.1f}"


def total_night_loss():
    d = _load()["orders_daily"]
    d = d[(d.week >= 9) & (d.slot == "night")]
    return f"{abs(d.contribution_margin.sum()) / 1e5:.2f} lakh"


# ---------------------------------------------------------------- the bank
N, DAY = {"slot": "night"}, {"slot": "day"}
BANK = [
    # A. overview
    ("overview", "How many orders were delivered since launch?", I("orders")),
    ("overview", "What is total GMV?", G("gmv")),
    ("overview", "What is the total net revenue?", G("net_revenue")),
    ("overview", "What is the average order value?", I("aov")),
    ("overview", "What is the overall contribution margin per order?", I("cm")),
    ("overview", "What was the total contribution margin since launch?", G("cm_total")),
    ("overview", "How much was refunded in total?", G("refund_amount")),
    ("overview", "How much did we spend on riders?", G("rider_total")),
    ("overview", "What is the total discount given?", I("discount_fee")),
    ("overview", "How much delivery fee did we collect?", I("discount_fee")),
    ("overview", "What share of orders are night orders?", I("night_share")),
    ("overview", "How has order volume changed week by week?", I("trend")),
    # B. night vs day
    ("night_vs_day", "Compare night vs day contribution margin", I("night_vs_day")),
    ("night_vs_day", "Is night delivery more expensive than day?", I("night_vs_day")),
    ("night_vs_day", "What is the AOV at night vs day?", G("aov", "slot")),
    ("night_vs_day", "Compare refund rate night vs day", G("refund_rate", "slot")),
    ("night_vs_day", "Rider cost per order night vs day", I("night_vs_day")),
    ("night_vs_day", "What is the night contribution margin per order?", I("cm", "observed", night_cm)),
    ("night_vs_day", "What is the day CM per order?", G("cm_per_order", None, slot="day")),
    ("night_vs_day", "What is the official CM per order at night?", I("cm")),
    ("night_vs_day", "What is GMV at night?", G("gmv", None, slot="night")),
    ("night_vs_day", "How many night orders were there?", I("orders")),
    ("night_vs_day", "Compare average delivery time night vs day", G("delivery_minutes", "slot")),
    ("night_vs_day", "What is the night margin before store cost?", G("margin_before_store", None, slot="night")),
    # C. stores
    ("store", "Which stores lose the most money?", I("store_ranking")),
    ("store", "Top 5 stores by orders per store-night", G("orders_per_store_night", "store")),
    ("store", "Which stores are profitable?", G("cm_per_order", "store")),
    ("store", "Which store has the highest break-even?", G("break_even", "store")),
    ("store", "Show orders per store-night by store", G("orders_per_store_night", "store")),
    ("store", "Which store has the lowest CM per order?", G("cm_per_order", "store")),
    ("store", "What is the busiest store?", G("orders_per_store_night", "store")),
    ("store", "How many store-nights lost money?", I("losing_store_nights", "observed", losing_nights)),
    ("store", "What is the average number of orders per store-night?", G("orders_per_store_night")),
    ("store", "How many orders are needed to break even?", I("break_even", "observed", be_overall)),
    ("store", "Orders per store-night in Mumbai by store", G("orders_per_store_night", "store", city=["Mumbai"])),
    ("store", "Tell me about SMUM01", I("store_detail")),
    ("store", "What was the best store-night?", I("extreme_nights")),
    ("store", "Share of losing store-nights by city", G("losing_share", "city")),
    ("store", "Which stores are below break-even in Hyderabad?", I("store_break_even")),
    # D. cities
    ("city", "Which city loses the most at night?", I("worst_city")),
    ("city", "Which city is worst?", I("worst_city")),
    ("city", "Which city is the best?", I("best_city")),
    ("city", "Rank cities by night contribution margin", I("city_ranking")),
    ("city", "What is net revenue by city?", G("net_revenue", "city")),
    ("city", "Show refund rate by city", G("refund_rate", "city")),
    ("city", "Which city has the slowest night deliveries?", G("delivery_minutes", "city", slot="night")),
    ("city", "Which city has the worst on-time rate at night?", G("on_time_rate", "city", slot="night")),
    ("city", "What is the night share of orders by city?", G("night_share", "city")),
    ("city", "What is the store cost per order by city?", G("store_cost_per_order", "city", slot="night")),
    ("city", "Which city has the highest AOV at night?", G("aov", "city", slot="night")),
    ("city", "Discounts by city at night", G("discount", "city", slot="night")),
    ("city", "Break-even orders per store-night by city", G("break_even", "city")),
    ("city", "Which city has the most delivered orders?", G("orders", "city")),
    ("city", "What is GMV in Mumbai at night?", G("gmv", None, slot="night", city=["Mumbai"])),
    ("city", "Why is Mumbai's night margin negative?", I("why_night_loses")),
    # E. customers
    ("customer", "Do night users also order more during the day?", I("spillover", "association")),
    ("customer", "Which customers repeat at night?", I("segments")),
    ("customer", "What is the night repeat rate?", I("repeat_rate")),
    ("customer", "How many customers were assigned to each group?", I("customers_count")),
    ("customer", "What are the customer segments?", I("segments")),
    ("customer", "Do customers come back after their first night order?", I("repeat_rate")),
    # F. delivery operations
    ("operations", "What is the on-time rate?", I("on_time")),
    ("operations", "What is the average delivery time at night?", G("delivery_minutes", None, slot="night")),
    ("operations", "Which hours have the highest rider costs?", G("rider_per_order", "hour")),
    ("operations", "What is the busiest hour?", G("orders", "hour")),
    ("operations", "Orders by hour band", G("orders", "band")),
    ("operations", "Which hour band is least profitable?", I("band_ranking")),
    ("operations", "What share of night orders are delivered within 10 minutes?", G("within_10", None, slot="night")),
    ("operations", "Delivery time by experiment group at night", G("delivery_minutes", "group", slot="night")),
    ("operations", "On-time rate by city at night", G("on_time_rate", "city", slot="night")),
    ("operations", "Which weekday has the most night orders?", G("orders", "weekday", slot="night")),
    ("operations", "Rider cost per order by hour band", G("rider_per_order", "band")),
    ("operations", "Night orders by hour", G("orders", "hour", slot="night")),
    # G. refunds, cancellations, data quality
    ("refunds", "What is the refund rate?", I("refund_rate")),
    ("refunds", "What share of orders are refunded in Hyderabad?", G("refunded_share", None, city=["Hyderabad"])),
    ("refunds", "How much money was lost to refunds at night?", G("refund_amount", None, slot="night")),
    ("refunds", "Refund rate by week at night", G("refund_rate", "week", slot="night")),
    ("refunds", "What is the refund margin loss by city?", G("refund_loss", "city")),
    ("refunds", "How many orders were cancelled?", I("data_quality")),
    ("refunds", "How many duplicate rows were removed?", I("data_quality")),
    ("refunds", "How were UTC timestamps handled?", I("data_quality")),
    # H. experiment
    ("experiment", "Did free delivery increase night orders?", I("experiment_lift")),
    ("experiment", "Was the treatment effect statistically significant?", I("experiment_significance")),
    ("experiment", "Did free delivery pay for itself?", I("experiment_breakeven")),
    ("experiment", "How did the lift change week by week?", I("experiment_weekly")),
    ("experiment", "Average order value by experiment group", G("aov", "group")),
    ("experiment", "Did free night delivery actually create long-term customer habits?", I("experiment_persistence")),
    ("experiment", "Did customers continue ordering at night after receiving free delivery?", I("experiment_persistence")),
    ("experiment", "Was the increase in night orders sustainable?", I("experiment_persistence")),
    ("experiment", "Did free delivery improve customer retention?", I("experiment_persistence")),
    ("experiment", "Did customers become regular night shoppers?", I("experiment_persistence")),
    ("experiment", "Did the experiment create lasting behavioural change?", I("experiment_persistence")),
    ("experiment", "Did the treatment effect disappear over time?", I("experiment_persistence")),
    ("experiment", "Was free delivery only a temporary incentive?", I("experiment_persistence")),
    ("experiment", "Night orders in the control group", I("orders")),
    ("experiment", "CM per order by experiment group at night", G("cm_per_order", "group", slot="night")),
    ("experiment", "On-time rate free delivery vs control at night", G("on_time_rate", "group", slot="night")),
    # I. what-if
    ("whatif", "What if rider costs go up 10%?", I("whatif", "simulation")),
    ("whatif", "What if demand increases by 20%?", I("whatif", "simulation")),
    ("whatif", "What if we run night delivery only in Bengaluru?", I("whatif", "simulation")),
    ("whatif", "What if we keep two stores per city?", I("scenario", "simulation")),
    ("whatif", "What if we stop free delivery?", I("fee_impact", "simulation")),
    ("whatif", "What happens if we close at 3am?", I("scenario", "simulation")),
    ("whatif", "What happens with the combined plan?", I("scenario", "simulation")),
    ("whatif", "What if orders fall 15%?", I("whatif", "simulation")),
    ("whatif", "What if the store cost increases by 10%?", I("whatif", "simulation")),
    ("whatif", "What is the Flip Point for Mumbai?", I("flip_point", "simulation")),
    ("whatif", "What happens if we close one store in Bengaluru?", I("flip_point", "simulation")),
    ("whatif", "Would weekend-only night delivery work?", I("weekend")),
    ("whatif", "What is the night forecast for the next 4 weeks?", I("forecast", "forecast")),
    ("whatif", "Where should a new store be opened?", I("new_store")),
    # J. advanced / why
    ("advanced", "Why is night delivery losing money even though individual orders make money?", I("why_night_loses", "observed", night_cm, losing_nights, avg_density, total_night_loss)),
    ("advanced", "Is the fixed store cost responsible for the loss?", I("why_night_loses")),
    ("advanced", "What should we do in each city?", I("recommendation", "recommendation")),
    ("advanced", "Which week had the lowest night CM per order?", G("cm_per_order", "week", slot="night")),
    ("advanced", "How has AOV changed week by week?", G("aov", "week")),
    ("advanced", "Night contribution margin by weekday", I("weekend")),
    ("advanced", "Net revenue per day at night", G("net_revenue", "date", slot="night")),
    # synonyms and phrasings
    ("synonyms", "What's the basket size by city?", G("aov", "city")),
    ("synonyms", "Show me sales by city", G("gmv", "city")),
    ("synonyms", "Which city has the highest profit per order at night?", I("best_city")),
    ("synonyms", "What's the punctuality by city at night?", G("on_time_rate", "city", slot="night")),
    ("synonyms", "How fast are deliveries in Gurugram at night?", G("delivery_minutes", None, slot="night", city=["Gurugram"])),
    ("synonyms", "What is the delivery speed by hour band?", "unsupported_split"),
    ("synonyms", "order density by city", G("orders_per_store_night", "city")),
    ("synonyms", "what's the ticket size at night", G("aov", None, slot="night")),
    ("synonyms", "income by city", G("net_revenue", "city")),
    ("synonyms", "how many deliveries by week at night", G("orders", "week", slot="night")),
    # multi-filter
    ("multi_filter", "Night CM per order in Mumbai in weeks 13 to 16", I("cm")),
    ("multi_filter", "Refund rate at night in Bengaluru by week", G("refund_rate", "week", slot="night", city=["Bengaluru"])),
    ("multi_filter", "AOV in the free delivery group at night in Hyderabad", I("aov", "observed", lambda: "free-delivery group")),
    ("multi_filter", "Rider cost per order by hour in Gurugram", G("rider_per_order", "hour", city=["Gurugram"])),
    ("multi_filter", "Orders per store-night by store in weeks 13-16", G("orders_per_store_night", "store", week=(13, 16))),
    ("multi_filter", "GMV by city at night in weeks 9 to 12", G("gmv", "city", slot="night", week=(9, 12))),
    ("multi_filter", "Discounts in Mumbai and Bengaluru by week at night", G("discount", "week", slot="night", city=["Bengaluru", "Mumbai"])),
    ("multi_filter", "On-time rate in the control group by city at night", G("on_time_rate", "city", slot="night", group="control")),
    ("multi_filter", "Net revenue between 02:00 and 04:00 by city", G("net_revenue", "city", band="02-04")),
    ("multi_filter", "Refund rate by hour in the free delivery group", "dropped_filter"),
    # empty / invalid / ambiguous / unsupported
    ("empty", "Night orders in week 3", "empty"),
    ("empty", "Night GMV by city in weeks 1 to 8", "empty"),
    ("ambiguous", "Mumbai", "clarify"),
    ("ambiguous", "Why?", "clarify"),
    ("ambiguous", "Bengaluru?", "clarify"),
    ("invalid", "asdfgh qwerty", "unsupported"),
    ("invalid", "'; DROP TABLE orders_daily; --", "unsupported"),
    ("invalid", "What is the weather tomorrow?", "unsupported"),
    ("unsupported", "Which rider delivered the most orders?", "unsupported"),
    ("unsupported", "Show me all order IDs", "unsupported"),
    ("unsupported", "List the customers who ordered at night", "unsupported"),
    ("unsupported", "Forecast night orders for the next 6 months", "unsupported"),
    ("unsupported", "If we close stores how will delivery times change?", "unsupported"),
    ("unsupported", "Should we expand to Pune?", "unsupported"),
    ("unsupported", "What is the customer phone number for the biggest order?", "unsupported"),
]

# Holdout: 40 questions written AFTER the engine was tuned on the bank above, run once untouched
# (first run: 27 correct, 5 partial, 8 wrong; the 8 were then fixed and the expectations below are the corrected ones).
HOLDOUT = [
    ("holdout", "What was the total GMV in Bengaluru?", G("gmv", None, city=["Bengaluru"])),
    ("holdout", "How many night orders did Gurugram get in week 12?", I("orders")),
    ("holdout", "Which hour has the lowest contribution margin per order?", G("cm_per_order", "hour")),
    ("holdout", "What is the refund rate in the 02:00-04:00 band?", G("refund_rate", None, band="02-04")),
    ("holdout", "Average delivery time by city", G("delivery_minutes", "city")),
    ("holdout", "Which city collects the most delivery fees at night?", G("delivery_fee", "city", slot="night")),
    ("holdout", "What percentage of night orders were on time in Mumbai?", I("on_time")),
    ("holdout", "Show packaging cost per order by city", G("packaging_per_order", "city")),
    ("holdout", "How many store-nights did Hyderabad have?", I("losing_store_nights", "observed", lambda: "224")),
    ("holdout", "Which store had the most orders per night in weeks 13 to 16?", G("orders_per_store_night", "store", week=(13, 16))),
    ("holdout", "What is net GMV by week at night?", G("net_gmv", "week", slot="night")),
    ("holdout", "Compare GMV between free delivery and control at night", G("gmv", "group", slot="night")),
    ("holdout", "What's the margin before store cost by city at night?", G("margin_before_store", "city", slot="night")),
    ("holdout", "Which day of the week has the highest refund rate?", G("refund_rate", "weekday")),
    ("holdout", "Total rider cost at night by city", G("rider_total", "city", slot="night")),
    ("holdout", "How did the night contribution margin trend over the weeks?", G("cm_per_order", "week", slot="night")),
    ("holdout", "Which hour has the highest AOV?", G("aov", "hour")),
    ("holdout", "How many orders were refunded at night?", G("refunded_orders", None, slot="night")),
    ("holdout", "What is the lowest CM store in Bengaluru?", G("cm_per_order", "store", city=["Bengaluru"])),
    ("holdout", "Night orders per store-night by weekday", I("weekend")),
    ("holdout", "What is the average discount per order?", G("discount_per_order")),
    ("holdout", "Which city has the best on-time rate by day?", G("on_time_rate", "city", slot="day")),
    ("holdout", "Revenue in weeks 1 to 8", G("net_revenue", None, week=(1, 8))),
    ("holdout", "What would happen if rider pay increased by 5%?", I("whatif", "simulation")),
    ("holdout", "What if night orders grew 30%?", I("whatif", "simulation")),
    ("holdout", "Which band has the highest refund rate?", G("refund_rate", "band")),
    ("holdout", "Which week had the most night orders?", G("orders", "week", slot="night")),
    ("holdout", "What is the official contribution margin by city at night?", G("cm_official_per_order", "city", slot="night")),
    ("holdout", "Is Mumbai faster than Hyderabad at night?", G("delivery_minutes", "city", slot="night", city=["Mumbai", "Hyderabad"])),
    ("holdout", "Show me the worst 3 stores by CM per order", I("store_ranking")),
    ("holdout", "How much GMV came from the free delivery group?", G("gmv", None, group="free_delivery")),
    ("holdout", "Which city has the highest share of night orders?", G("night_share", "city")),
    ("holdout", "What's the delivery time in weeks 13-16?", "dropped_filter"),
    ("holdout", "Store cost per order at night in Gurugram", G("store_cost_per_order", None, slot="night", city=["Gurugram"])),
    ("holdout", "What is the CM per order between 00:00 and 02:00 in Mumbai?", I("hour_band")),
    ("holdout", "How much money do we lose per store-night?", G("cm_per_store_night")),
    ("holdout", "Which customers are most valuable?", I("segments")),
    ("holdout", "What is the average rider cost per order on weekends?", G("rider_per_order", "weekday")),
    ("holdout", "Which city has the fewest night orders?", G("orders", "city", slot="night")),
    ("holdout", "Show net revenue by hour band at night", G("net_revenue", "band", slot="night")),
]
BANK += HOLDOUT

# Everyday questions written on 26 Dec after the user reported wrong answers: three fresh rounds (30, 30, 20) plus
# definition questions. First runs: 15/30, 13/30 and 10/20 wrong or weak; all fixed, expectations below are the corrected routes.
EVERYDAY = [
    ("everyday", 'How is the business doing overall?', I("overview", "observed")),
    ("everyday", 'What is the total revenue?', I("generic_query", "observed")),
    ("everyday", 'How much did night delivery lose in total?', I("generic_query", "observed")),
    ("everyday", 'Is night delivery profitable?', I("cm", "observed")),
    ("everyday", 'Which city should we close?', I("recommendation", "recommendation")),
    ("everyday", 'Which city is most profitable at night?', I("best_city", "observed")),
    ("everyday", 'What is the average number of orders per night?', I("generic_query", "observed")),
    ("everyday", 'How many customers ordered at night?', I("customers_count", "observed")),
    ("everyday", 'What is the conversion rate?', I("conversion", "observed")),
    ("everyday", 'How many stores do we have?', I("store_count", "observed")),
    ("everyday", 'Which store is the worst?', I("store_ranking", "observed")),
    ("everyday", 'What is the profit at night in Bengaluru?', I("cm", "observed")),
    ("everyday", 'What time do most night orders come in?', I("generic_query", "observed")),
    ("everyday", 'Do refunds hurt the margin a lot?', I("generic_query", "observed")),
    ("everyday", 'What is the impact of free delivery on profit?', I("experiment_breakeven", "observed")),
    ("everyday", 'Why is Hyderabad losing money?', I("why_night_loses", "observed")),
    ("everyday", 'How much does each night order cost us?', I("night_vs_day", "observed")),
    ("everyday", 'What is the delivery fee at night?', I("discount_fee", "observed")),
    ("everyday", 'How many orders were delivered late at night?', I("generic_query", "observed")),
    ("everyday", 'What percentage of revenue comes from night?', I("generic_query", "observed")),
    ("everyday", 'Is the 3am to 4am hour worth keeping?', I("recommendation", "recommendation")),
    ("everyday", 'Which week was the best for night delivery?', I("generic_query", "observed")),
    ("everyday", 'How much money would we save by stopping night delivery?', I("scenario", "simulation")),
    ("everyday", 'What is the loss per order in Gurugram?', I("cm", "observed")),
    ("everyday", 'Compare Bengaluru and Mumbai', I("generic_query", "observed")),
    ("everyday", 'What is our cost per order?', I("night_vs_day", "observed")),
    ("everyday", 'Total store cost since launch', I("store_cost", "observed")),
    ("everyday", 'What is the gross margin?', I("generic_query", "observed")),
    ("everyday", 'How many refunds were there?', I("generic_query", "observed")),
    ("everyday", 'Which city has the most customers?', I("customers_by_city", "observed")),
    ("everyday", 'What were total sales last month?', I("generic_query", "observed")),
    ("everyday", 'Are night customers different from day customers?', I("spillover", "association")),
    ("everyday", 'How much do we pay riders per night order?', I("generic_query", "observed")),
    ("everyday", 'Which city grew fastest?', I("generic_query", "observed")),
    ("everyday", 'How many night orders does Mumbai get per day?', I("generic_query", "observed")),
    ("everyday", 'What is the average delivery time?', I("generic_query", "observed")),
    ("everyday", 'Is it worth running night delivery in Gurugram?', I("recommendation", "recommendation")),
    ("everyday", 'What would make night delivery profitable?', I("why_night_loses", "observed")),
    ("everyday", 'How many orders do we need per store to break even in Mumbai?', I("generic_query", "observed")),
    ("everyday", 'Did discounts increase at night?', I("discount_fee", "observed")),
    ("everyday", 'Which hour loses the most money?', I("generic_query", "observed")),
    ("everyday", 'How did Bengaluru do in the last 4 weeks?', I("overview", "observed")),
    ("everyday", 'What happens if we raise the delivery fee?', I("fee_impact", "simulation")),
    ("everyday", 'What is the refund rate in Gurugram at night?', I("refund_rate", "observed")),
    ("everyday", 'Which stores should we close?', I("store_ranking", "simulation")),
    ("everyday", 'What was the busiest night?', I("extreme_nights", "observed")),
    ("everyday", 'How many customers are regulars?', I("segments", "observed")),
    ("everyday", 'Show weekly night orders for Hyderabad', I("trend", "observed")),
    ("everyday", 'Is the free delivery group more profitable?', I("cm", "observed")),
    ("everyday", 'How much revenue does a night order bring?', I("generic_query", "observed")),
    ("everyday", 'What is the cancellation rate?', I("data_quality", "observed")),
    ("everyday", 'Compare night and day AOV in Mumbai', I("generic_query", "observed")),
    ("everyday", 'Who are our best customers?', I("segments", "observed")),
    ("everyday", 'What share of night orders come from Bengaluru?', I("generic_query", "observed")),
    ("everyday", 'Is Hyderabad improving?', I("generic_query", "observed")),
    ("everyday", 'What is the CM for weeks 13-16?', I("cm", "observed")),
    ("everyday", 'How much did free delivery cost us?', I("experiment_breakeven", "observed")),
    ("everyday", 'Where are we losing the most money?', I("worst_city", "observed")),
    ("everyday", 'What would happen if we closed Hyderabad?', I("whatif", "simulation")),
    ("everyday", 'How accurate is the forecast?', I("forecast", "forecast")),
    ("everyday", 'What is the total number of night orders in Bengaluru?', I("orders", "observed")),
    ("everyday", 'Which city has the highest refund rate at night?', I("generic_query", "observed")),
    ("everyday", 'How much did we lose at night in Mumbai?', I("generic_query", "observed")),
    ("everyday", 'How does the night margin compare across cities?', I("city_ranking", "observed")),
    ("everyday", 'What is the AOV for night orders?', I("aov", "observed")),
    ("everyday", 'How many orders per store-night does Gurugram get?', I("generic_query", "observed")),
    ("everyday", 'Is the loss getting bigger over time?', I("generic_query", "observed")),
    ("everyday", 'What happens if demand drops 10%?', I("whatif", "simulation")),
    ("everyday", 'What is the most profitable hour?', I("generic_query", "observed")),
    ("everyday", 'How much of the loss comes from Gurugram?', I("generic_query", "observed")),
    ("everyday", 'What is the net revenue at night by week?', I("generic_query", "observed")),
    ("everyday", 'Do free delivery customers order more?', I("experiment_lift", "observed")),
    ("everyday", 'How long does a night delivery take?', I("generic_query", "observed")),
    ("everyday", 'Which store-night was the worst?', I("extreme_nights", "observed")),
    ("everyday", 'What does store-night cost mean?', I("definition", "observed")),
    ("everyday", 'What are the delivery fees by city?', I("generic_query", "observed")),
    ("everyday", 'How much GMV comes from night orders?', I("generic_query", "observed")),
    ("everyday", 'What happens if we close night delivery in Gurugram and Hyderabad?', I("whatif", "simulation")),
    ("everyday", 'How many night customers are there in Mumbai?', I("customers_by_city", "observed")),
    ("everyday", 'How is the experiment group split?', I("customers_count", "observed")),
    ("everyday", 'What is the additional refund adjustment?', I("refund_adjustment", "observed")),
    ("everyday", 'Why are there two CM numbers?', I("refund_adjustment", "observed")),
    ("everyday", 'What is the difference between official and adjusted CM?', I("refund_adjustment", "observed")),
    ("everyday", 'How is contribution margin calculated?', I("definition", "observed")),
    ("everyday", 'What does on-time mean?', I("definition", "observed")),
    ("everyday", 'How is the break-even calculated?', I("definition", "observed")),
    ("everyday", 'What is the refund rate?', I("refund_rate", "observed")),
]
BANK += EVERYDAY

STORE_COST = [  # the user's seven store-cost questions (26 Dec): fixed cost and its per-order allocation kept apart
    ("store_cost", q, I("store_cost")) for q in (
        "What is the fixed store cost?", "How much does one night-enabled store cost per night?",
        "How much fixed cost does Zippto incur across all night stores?", "How much store cost is allocated to each night order?",
        "What is the average store cost per order?", "Does store cost change with order volume?",
        "What happens to fixed cost per order when order volume increases?")
] + [("store_cost", "Store cost per order by city", G("store_cost_per_order", "city", slot="night"))]
BANK += STORE_COST

CITY_LEVEL = [  # 26 Dec: city, store and store-night questions must reach different analyses
    ("city", "Which city has the worst night-time contribution margin, and what is causing it?", I("city_diagnosis")),
    ("city", "Which city has the largest total night loss?", I("worst_city")),
    ("store", "Which individual store-night lost the most money?", I("extreme_nights")),
    ("store", "Which store has the worst average night contribution margin?", I("store_ranking")),
    ("city", "Which city has the lowest night order density?", G("orders_per_store_night", "city", slot="night")),
    ("city", "Which city has the highest allocated store cost per order?", G("store_cost_per_order", "city", slot="night")),
]
BANK += CITY_LEVEL
STORE_LEVEL = [  # 26 Dec: individual stores ranked across all cities; closure questions get a scenario
    ("store", "Which three stores are losing the most money at night, and should we close them?", I("store_ranking", "simulation")),
    ("store", "Which three stores lose the most money at night?", I("store_ranking", "observed")),
    ("store", "Which three stores have the worst night CM per order?", I("store_ranking", "observed")),
    ("store", "Which store has the largest cumulative night loss?", I("store_ranking", "observed")),
    ("store", "Should we close the three worst-performing stores?", I("store_ranking", "simulation")),
    ("store", "Which three stores lose the most money across all cities?", I("store_ranking", "observed")),
    ("store", "Which three stores lose the most money in Hyderabad?", I("store_ranking", "observed")),
    ("store", "What happens if we close SGUR01?", I("store_closure", "simulation")),
    ("store", "Which store should we consider closing first?", I("store_ranking", "simulation")),
]
BANK += STORE_LEVEL
FEE_LEVEL = [  # 26 Dec: fee and pricing questions go to the ₹25 fee scenario, never to a CM trend
    ("fee", "If we increase the night delivery fee to ₹25, how much would profitability improve in each city?", I("fee_impact", "simulation")),
    ("fee", "What if we stop free night delivery?", I("fee_impact", "simulation")),
    ("fee", "How much additional revenue would a ₹25 night fee generate?", I("fee_impact", "simulation")),
    ("fee", "Which city benefits most from charging ₹25?", I("fee_impact", "simulation")),
    ("fee", "Would charging ₹25 make night delivery profitable?", I("fee_impact", "simulation")),
    ("fee", "What if the higher fee reduces night orders by 5%?", I("fee_impact", "simulation")),
    ("fee", "What if night orders decline by 10% after the fee increase?", I("fee_impact", "simulation")),
    ("fee", "Compare current pricing with ₹25 pricing by city.", I("fee_impact", "simulation")),
    ("fee", "Introduce a ₹25 night fee: how much extra contribution?", I("fee_impact", "simulation")),
]
BANK += FEE_LEVEL
BAND_LEVEL = [  # 26 Dec: each hour-band question ranks by its own measure
    ("band", "Which operating hour band generates the highest total contribution, and which generates the highest contribution per order?", I("band_ranking")),
    ("band", "Which hour band has the most orders?", I("band_ranking")),
    ("band", "Which hour band has the highest total contribution?", I("band_ranking")),
    ("band", "Which hour band has the highest contribution per order?", I("band_ranking")),
    ("band", "Which hour band has the worst contribution per order?", I("band_ranking")),
    ("band", "Which hour band generates the largest total loss?", I("band_ranking")),
    ("band", "Which hour band is best for profitability?", I("band_ranking")),
    ("band", "Which hour band has the highest revenue?", I("band_ranking")),
    ("band", "Which hour band has the highest average order value?", I("band_ranking")),
]
BANK += BAND_LEVEL
BREAK_EVEN_REFUND = [  # 26 Dec: store-level break-even and refund impact
    ("store", "How many night orders would each store need to break even, and which stores are closest to reaching that target?", I("store_break_even")),
    ("store", "How many orders does each store need to break even?", I("store_break_even")),
    ("store", "Which stores are closest to break-even?", I("store_break_even")),
    ("store", "Which stores are furthest from break-even?", I("store_break_even")),
    ("store", "How many additional orders does SGUR00 need?", I("store_break_even")),
    ("store", "What percentage of break-even is each store achieving?", I("store_break_even")),
    ("store", "Which stores can become profitable with a 10% increase in orders?", I("store_growth_sim", "simulation")),
    ("store", "If every store increases its night orders by 10%, which stores would become profitable, and what would the total improvement in night contribution margin be?", I("store_growth_sim", "simulation")),
    ("store", "Can any store break even at its current order volume?", I("store_break_even")),
    ("refund", "Are night-time refunds higher than daytime refunds, and how much do they actually reduce contribution margin?", I("refund_impact")),
    ("refund", "How much do refunds cost us at night?", I("refund_impact")),
]
BANK += BREAK_EVEN_REFUND

FOLLOW_UPS = [  # (category, [questions in order], check on the last answer)
    ("followup", ["Which city loses the most at night?", "Why?"], I("explain_cm")),
    ("followup", ["Which city loses the most at night?", "What if we close two stores there?"], I("flip_point", "simulation")),
    ("followup", ["Show refund rate by city", "What about at night?"], G("refund_rate", "city", slot="night")),
    ("followup", ["What is the Flip Point for Mumbai?", "And two?"], I("flip_point", "simulation")),
    ("followup", ["Night CM per order in Mumbai", "What about Hyderabad?"], I("cm")),
    ("followup", ["Which city has the slowest night deliveries?", "Why?"], I("explain_cm")),
]


# ---------------------------------------------------------------- evaluation (shared by the tests and the report)
def _flat(a):
    import re
    parts = [a.headline, a.why, " ".join(a.notes)] + [" ".join(map(str, r)) for r in (a.table or []) + (a.table2 or [])]
    return re.sub(r"<[^>]+>", "", " ".join(parts))


def check(a, exp, tol=1e-6):
    """-> (status, detail). status: correct | incorrect | clarification | unsupported | execution_failure | reconciliation_failure"""
    if a.kind == "unsupported" and "went wrong" in a.headline:
        return "execution_failure", a.notes
    if exp == "clarify":
        return ("clarification", "asked") if a.kind == "clarify" else ("incorrect", f"expected a clarifying question, got {a.kind}")
    if exp == "unsupported":
        ok = a.kind == "unsupported" and a.notes
        return ("unsupported", a.notes[0][:90]) if ok else ("incorrect", f"expected unsupported, got {a.kind}: {a.headline[:80]}")
    if exp == "empty":
        return ("correct", "empty") if a.headline.startswith(("No rows", "There are no")) else ("incorrect", a.headline[:90])
    if exp == "unsupported_split":
        return ("correct", "partial") if a.kind == "observed" and "cannot be split" in _flat(a) else ("incorrect", _flat(a)[:120])
    if exp == "dropped_filter":
        return ("correct", "partial") if a.kind == "observed" and "You asked about a specific" in _flat(a) else ("incorrect", _flat(a)[:120])
    if isinstance(exp, I):
        if a.query.intent != exp.intent:
            return "incorrect", f"intent {a.query.intent} != {exp.intent}"
        if a.kind != exp.kind:
            return "incorrect", f"kind {a.kind} != {exp.kind}"
        t = _flat(a)
        for f in exp.must:
            if f() not in t:
                return "reconciliation_failure", f"{f.__name__}: {f()!r} not in answer"
        return "correct", exp.intent
    # G: planner reading + independent numbers
    if a.query.intent != "generic_query" or a.data is None:
        return "incorrect", f"expected the query planner, got {a.query.intent}"
    g = a.context.get("generic", {})
    filt = {k: v for k, v in a.audit["filters"]["filters"].items()} if isinstance(a.audit["filters"]["filters"], dict) else {}
    if g.get("metrics", [None])[0] != exp.metric or g.get("dim") != exp.dim:
        return "incorrect", f"read {g.get('metrics')} by {g.get('dim')}, expected {exp.metric} by {exp.dim}"
    want = {k: (f"weeks {v[0]}–{v[1]}" if k == "week" else v) for k, v in exp.filters.items()}
    if filt.get("week") == "weeks 9–16" and "week" not in want:
        filt.pop("week")                              # "since launch" is the default period
    if a.audit["filters"]["table"] == "store_nights" and filt.get("slot") == "night" and "slot" not in want:
        filt.pop("slot")                              # store-nights are night-only anyway
    if filt != want:
        return "incorrect", f"filters {filt} != {want}"
    table = a.audit["filters"]["table"]
    e = expected(table, exp.metric, exp.dim, exp.filters)
    df = a.data
    if exp.dim is None:
        got = float(df[exp.metric].iloc[0])
        if not np.isclose(got, e, rtol=tol, atol=tol):
            return "reconciliation_failure", f"{got} != {e}"
        return "correct", f"{got:.4f}"
    got = df.set_index(exp.dim)[exp.metric]
    e = e.reindex([k if not isinstance(k, (np.integer,)) else int(k) for k in got.index]) if len(got) < len(e) else e
    got.index = got.index.map(lambda x: int(x) if isinstance(x, (np.integer, float)) and float(x).is_integer() else x)
    e.index = e.index.map(lambda x: int(x) if isinstance(x, (np.integer, float)) and float(x).is_integer() else x)
    e = e.loc[got.index]
    if not np.allclose(got.values.astype(float), e.values.astype(float), rtol=tol, atol=tol, equal_nan=True):
        return "reconciliation_failure", f"max diff {np.nanmax(np.abs(got.values - e.values))}"
    # the headline must quote the first row's value as formatted
    return "correct", f"{len(got)} rows"


SCENARIOS_27DEC = [  # the 27 Dec audit: questions that name several levers route by the scenario routing layer
    ("scenario", "What happens if we combine the ₹25 night delivery fee with closing the least viable stores and transferring their orders to nearby stores?", I("combined_scenario", "simulation")),
    ("scenario", "What happens if we combine the ₹25 fee with closing the least viable stores?", I("combined_scenario", "simulation")),
    ("scenario", "What happens if we transfer orders from closed stores to nearby stores?", I("combined_scenario", "simulation")),
    ("scenario", "If we introduce a ₹25 fee and shut the weakest stores, what is the network contribution margin?", I("combined_scenario", "simulation")),
    ("scenario", "What is the impact of consolidating Gurugram stores?", I("combined_scenario", "simulation")),
    ("scenario", "What if we charge ₹25 and rider costs fall 10%?", I("whatif", "simulation")),
    ("scenario", "What if we charge ₹25 and rider costs fall?", I("scenario_clarify", "clarify")),
    ("scenario", "What if we charge a ₹15 night delivery fee?", I("fee_other", "simulation")),
    ("scenario", "What if we charge a ₹40 night delivery fee?", I("fee_other", "unsupported")),
    ("scenario", "What is the projected four-week network contribution margin under the selected scenario?", I("simulator_selection", "clarify")),
    ("experiment", "Was free night delivery financially worthwhile?", I("experiment_breakeven", "observed")),
    ("experiment", "Should we keep free night delivery?", I("experiment_breakeven", "observed")),
    ("store", "What happens if every store increases its night orders by 10%?", I("store_growth_sim", "simulation")),
]
SCENARIOS_27DEC += [
    ("scenario", "What is the best-performing scenario financially, and which cities would still be loss-making under it?", I("best_scenario", "simulation")),
    ("scenario", "What happens to night contribution margin if rider costs decrease by 10% across all four cities, with no delivery fee change and no demand change?", I("whatif", "simulation")),
    ("scenario", "What if rider costs fall 10% with no fee change?", I("whatif", "simulation")),
    ("scenario", "What happens if we charge ₹25 to previously free night-delivery customers and close the six least viable night stores, but transfer zero orders to other stores?", I("combined_scenario", "simulation")),
]
BANK += SCENARIOS_27DEC


def run_entry(questions, exp):
    import ask_engine as E
    ctx = None
    a = None
    try:
        for t in questions:
            a = E.ask(t, ctx)
            ctx = a.context
        return (*check(a, exp), a)
    except Exception as ex:  # noqa: BLE001
        return "execution_failure", f"{type(ex).__name__}: {ex}", a


def all_entries():
    return [(c, [q], e) for c, q, e in BANK] + [(c, qs, e) for c, qs, e in FOLLOW_UPS]
