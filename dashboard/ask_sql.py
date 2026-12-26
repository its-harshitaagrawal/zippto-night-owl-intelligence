"""
Ask the Data - semantic layer and read-only SQL query planner.

CATALOGUE  every metric (formula over additive columns, synonyms, the tables that carry it, its definition)
DIMENSIONS every way to slice (city, store, week, date, weekday, hour, hour band, night/day, experiment group)
plan()     reads a question: metrics, a "by what", filters, ranking, top N  ->  a Plan
to_sql()   writes ONE read-only SELECT from the plan, using only catalogue expressions and whitelisted literals
run()      validates the SQL against the registered schema and executes it in DuckDB

In the public app the tables are the published, privacy-checked aggregates (data/public/ and
reports/ontime/), registered in an in-memory DuckDB. Locally, tests/test_ask_sql.py recomputes every
metric with independent SQL on the private star-schema model, which the dashboard never opens.
"""
import re
from dataclasses import dataclass, field

import duckdb
import pandas as pd

import data as D

STORE_COST = 2300.0
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|copy|pragma|install|load|export|"
                       r"import|call|set|grant|truncate|replace|vacuum|checkpoint)\b", re.I)
MAX_ROWS = 200


# ============================================================================ tables (published aggregates)
def _tables():
    daily = D.public("orders_daily").copy()
    daily["date"] = pd.to_datetime(daily["date"])
    hourly = D.public("orders_hourly").copy()
    sn = D.public("store_nights").copy()
    sn["date"] = pd.to_datetime(sn["date"])
    bench = pd.read_csv(D.REPORTS / "ontime" / "on_time_benchmark.csv")
    groups = D.public("experiment_groups")[["experiment_group", "assigned_customers"]].copy()
    return {"orders_daily": daily, "orders_hourly": hourly, "store_nights": sn, "delivery_times": bench, "experiment_groups": groups}


_CON = None


def connection():
    """One in-memory DuckDB holding only the published aggregates (no private data can be reached)."""
    global _CON
    if _CON is None:
        _CON = duckdb.connect(":memory:")
        for name, df in _tables().items():
            _CON.register(name, df)
    return _CON


def schema():
    con = connection()
    return {t: [r[0] for r in con.execute(f"describe {t}").fetchall()] for t in _tables()}


# ============================================================================ the catalogue
@dataclass
class Metric:
    key: str
    label: str
    expr: str                      # SQL over additive columns; never contains user text
    tables: tuple
    fmt: str                       # money / money0 / pct / count / num1 / min
    words: tuple                   # synonyms (regex)
    definition: str
    better: str = "high"           # "high" or "low": which direction is good


M = [
    Metric("orders", "Delivered orders", "sum(orders)", ("orders_daily", "orders_hourly", "store_nights", "delivery_times"), "count",
           ("orders?", "order volume", "volume", "deliveries", "how many orders", "number of orders", "demand"),
           "Delivered orders after cleaning (duplicates, test, refund and cancelled rows removed)."),
    Metric("gmv", "GMV", "sum(gmv)", ("orders_daily", "orders_hourly"), "money0", ("gmv", "gross merchandise( value)?", "sales", "gross sales"),
           "Gross merchandise value of delivered orders, before discounts and refunds."),
    Metric("net_gmv", "Net GMV", "sum(net_gmv)", ("orders_daily", "orders_hourly"), "money0", ("net gmv", "net sales"),
           "GMV minus refunded amounts."),
    Metric("net_revenue", "Net revenue", "sum(net_revenue)", ("orders_daily", "orders_hourly", "store_nights"), "money0",
           ("net revenue", "revenue", "income", "earnings"), "Goods margin (22% of GMV − discount) plus delivery fee."),
    Metric("discount", "Discounts", "sum(discount)", ("orders_daily", "orders_hourly"), "money0", ("discounts?", "coupons?", "promo\\w*"),
           "Discounts given on delivered orders."),
    Metric("delivery_fee", "Delivery fees", "sum(delivery_fee)", ("orders_daily", "orders_hourly"), "money0",
           ("delivery fees?", "fee revenue", "fees? collected", "fees?"), "Delivery fees charged (₹25 unless free)."),
    Metric("refund_amount", "Refunded amount", "sum(refund_amount)", ("orders_daily", "orders_hourly"), "money0",
           ("refund(ed)? amount", "money (was |is )?(lost|refunded) (through|to|from|in) refunds", "lost (through|to) refunds", "refunds? (total|value|cost)",
            "how much .*refund\\w*", "refunded in total", "total refunds?"), "Total refunded amount, linked to the original order."),
    Metric("refund_loss", "Margin lost to refunds (22%)", "sum(refund_margin_loss)", ("orders_daily", "orders_hourly", "store_nights"), "money0",
           ("refund (margin )?loss", "margin lost (to|through) refunds"), "22% of refunded amounts: the margin given back (Option A)."),
    Metric("refund_loss_per_order", "Refund impact per order (22% of refunds)", "sum(refund_margin_loss) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly", "store_nights"), "money",
           ("refund (adjustment|impact|loss|deduction) per (\\w+ )?order", "refund (adjustment|impact|deduction)"),
           "22% of refunded amounts divided by delivered orders: how much refunds lower CM per order.", "low"),
    Metric("refund_rate", "Refund rate (refunded ÷ GMV)", "sum(refund_amount) / nullif(sum(gmv), 0)", ("orders_daily", "orders_hourly"), "pct",
           ("refund rate", "refunds?", "refund %", "refund percentage"), "Refunded amount as a share of GMV.", "low"),
    Metric("refunded_orders", "Orders with a refund (count)", "sum(refunded_orders)", ("orders_daily", "orders_hourly"), "count",
           ("how many (orders|deliveries) (are |were |got |had )?(been )?refunded", "how many refunds", "number of refunds",
            "number of refunded orders", "refunded order count",
            "count of refunded orders"), "Delivered orders that had any refund.", "low"),
    Metric("discount_per_order", "Discount per order", "sum(discount) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly"), "money",
           ("(average )?discount per order", "average discount", "discount per delivery"), "Average discount on a delivered order."),
    Metric("fee_per_order", "Delivery fee per order", "sum(delivery_fee) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly"), "money",
           ("(average )?(delivery )?fee per order", "average (delivery )?fee"), "Average delivery fee charged per delivered order."),
    Metric("cm_per_store_night", "CM per store-night", "sum(contribution_margin) / nullif(count(*), 0)", ("store_nights",), "money",
           ("(cm|contribution margin|loss|lose|profit|margin|make|earn|losing|lost) per store.?night", "per store.?night (loss|profit|cm)",
            "average store.?night (loss|profit|cm|result)"), "Average contribution margin of one store-night (after its ₹2,300 cost)."),
    Metric("goods_margin", "Goods margin", "sum(goods_margin)", ("orders_daily", "orders_hourly"), "money0",
           ("gross margin", "goods margin", "product margin", "merchandise margin"), "22% of (GMV − discount): the margin on the goods sold."),
    Metric("store_cost_total", "Total store-night cost", "sum(store_night_cost)", ("orders_daily", "orders_hourly", "store_nights"), "money0",
           ("total store(.?night)? costs?", "store(.?night)? costs? (in total|since launch|overall|total)", "spent on stores",
            "how much (do|did) (the )?stores cost"), "₹2,300 per night-enabled store per night.", "low"),
    Metric("late_orders", "Orders delivered late", "sum(orders - on_time_orders)", ("orders_daily", "orders_hourly"), "count",
           ("how many (orders )?(were |are )?(delivered )?late", "late (orders|deliveries)", "number of late"),
           "Delivered after the promise (15 minutes at night, 10 by day).", "low"),
    Metric("night_revenue_share", "Night share of net revenue",
           "sum(case when slot = 'night' then net_revenue else 0 end) / nullif(sum(net_revenue), 0)", ("orders_daily", "orders_hourly"), "pct",
           ("(share|percent\\w*|proportion|part) of (net )?revenue", "(share|percent\\w*|proportion|part|how much) of .{0,20}revenue (comes? )?from (the )?night", "night share of revenue"),
           "Net revenue from night orders as a share of all net revenue."),
    Metric("orders_per_night", "Orders per day (all stores together)", "sum(orders) / nullif(count(distinct date), 0)", ("orders_daily",), "num1",
           ("orders per (night|day)", "orders (a|each|every) (night|day)", "daily orders", "nightly orders", "orders on an average (night|day)"),
           "Delivered orders divided by the number of days (night: 56 nights since launch)."),
    Metric("nr_per_order", "Net revenue per order", "sum(net_revenue) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly", "store_nights"),
           "money", ("(net )?revenue (per|a|each|for (a|each|one)) (\\w+ )?order", "revenue (does|do) (a|each|one) (\\w+ )?orders? bring",
                     "(net )?revenue per delivery", "earn(s)? (per|from) (a|each) order"), "Net revenue (goods margin + delivery fee) per delivered order."),
    Metric("growth", "Change in orders, week 9 → week 16",
           "sum(case when week = 16 then orders else 0 end) / nullif(sum(case when week = 9 then orders else 0 end), 0) - 1",
           ("orders_daily", "store_nights"), "pct", ("grew", "grow(th|ing|s)?", "fastest growing", "declin\\w*", "shr[ai]nk\\w*", "fell (most|fastest)"),
           "Orders in week 16 compared with week 9 (the first night week)."),
    Metric("refunded_share", "Orders with a refund", "sum(refunded_orders) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly"), "pct",
           ("refunded orders", "orders (with|that had|having) (a )?refunds?", "share of orders (are |were |got )?refunded",
            "(share|percent\\w*|proportion|rate) .{0,20}orders? (are |were |got |get )refunded"), "Share of delivered orders that had any refund.", "low"),
    Metric("aov", "Average order value", "sum(gmv) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly"), "money",
           ("aov", "average order value", "order value", "basket( size)?", "average basket", "average order", "ticket size"),
           "GMV per delivered order."),
    Metric("cm_per_order", "CM per order (after 22% refund loss)", "sum(contribution_margin) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly", "store_nights"), "money",
           ("contribution margin per order", "contribution (margin )?per (\\w+ )?order", "contribution", "cm per order", "margin per order", "profit per order", "loss per order", "lose per order",
            "profitab\\w*", "contribution margin", "\\bcm\\b", "margin", "unit economics", "profit", "lose money", "losing money",
            "loses money", "make money", "earn per order"),
           "Headline CM: net revenue − rider − ₹7 packaging − store-night share − 22% of refunds (Option A)."),
    Metric("cm_official_per_order", "CM per order, official formula", "sum(cm_before_refunds) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly"), "money", ("official (cm|contribution margin|formula)", "before refunds", "literal formula"),
           "Official formula: net revenue − rider − ₹7 packaging − store-night share (no refund deduction)."),
    Metric("cm_total", "Total contribution margin", "sum(contribution_margin)", ("orders_daily", "orders_hourly", "store_nights"), "money0",
           ("total (cm|contribution margin|contribution|profit|loss|losses)", "total night contribution( margin)?", "how much (money )?(do|does|did) .* (lose|make|earn)", "overall (profit|loss)",
            "loses? the most money", "loses? most money", "(the|night|total|overall) loss(es)?", "loses? (the )?most", "losing (the )?most", "biggest loss(es)?", "largest loss(es)?", "total night loss", "money lost"),
           "Sum of headline contribution margin (after 22% refund loss)."),
    Metric("margin_before_store", "Margin per order before store cost", "sum(contribution_margin + store_night_cost) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly", "store_nights"), "money",
           ("margin before (the )?store cost", "before (the )?fixed cost", "variable margin"),
           "CM before the ₹2,300 store-night share: net revenue − rider − packaging − refund loss."),
    Metric("rider_per_order", "Rider cost per order", "sum(rider_cost) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly", "store_nights"),
           "money", ("rider costs?", "delivery costs?", "rider pay", "rider expense", "cost of delivery", "pay (the )?riders", "paid (to )?(the )?riders"),
           "Rider cost by IST hour: ₹34 (06–22), ₹42 (22–24), ₹58 (00–04).", "low"),
    Metric("rider_total", "Total rider cost", "sum(rider_cost)", ("orders_daily", "orders_hourly", "store_nights"), "money0",
           ("total rider costs?", "rider costs? in total", "(spend|spent|spending|paid|pay) (on|to) riders"), "Sum of rider cost by IST hour.", "low"),
    Metric("store_cost_per_order", "Allocated store cost per order", "sum(store_night_cost) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly", "store_nights"), "money",
           ("store(-| )?(night )?cost per order", "fixed(-| )cost burden", "fixed cost per order", "store cost burden", "fixed costs?", "store.?night costs?",
            "store costs?", "overhead"),
           "An allocation, not a fixed cost: each store-night's fixed ₹2,300 shared equally by that night's delivered orders "
           "(night only; day orders carry none).", "low"),
    Metric("packaging_per_order", "Packaging per order", "sum(packaging_cost) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly", "store_nights"),
           "money", ("packaging",), "₹7 per order.", "low"),
    Metric("on_time_rate", "On time (own promise)", "sum(on_time_orders) / nullif(sum(orders), 0)", ("orders_daily", "orders_hourly"), "pct",
           ("on.?time", "punctual\\w*", "sla", "late deliveries", "delays?", "delayed", "promise kept"),
           "Delivered within the promise: 15 minutes at night, 10 minutes by day (different promises)."),
    Metric("within_10", "Delivered within 10 minutes", "sum(within_10_orders) / nullif(sum(orders), 0)", ("delivery_times",), "pct",
           ("within 10 minutes", "10.minute benchmark", "common benchmark", "same (threshold|benchmark)"),
           "Share delivered within a common 10 minutes, night and day alike (separate benchmark)."),
    Metric("delivery_minutes", "Average delivery time (minutes)", "sum(delivered_minutes_sum) / nullif(sum(orders), 0)", ("delivery_times",), "min",
           ("delivery time", "delivery speed", "how (fast|quick|slow)", "how long", "take to deliver", "minutes (does|do|to)", "faster", "slower", "slowest", "fastest", "minutes to deliver",
            "average delivery", "speed"), "Average minutes from order to delivery, since launch.", "low"),
    Metric("orders_per_store_night", "Orders per store-night", "sum(orders) / nullif(count(*), 0)", ("store_nights",), "num1",
           ("orders per store.?night", "order density", "density", "orders per store", "busy"),
           "Delivered night orders per open store per night."),
    Metric("break_even", "Break-even orders per store-night", f"{STORE_COST} / nullif(sum(contribution_margin + store_night_cost) / nullif(sum(orders), 0), 0)",
           ("store_nights",), "num1", ("break.?even", "breakeven", "orders needed", "needed to break"),
           "₹2,300 ÷ margin per order before the store cost.", "low"),
    Metric("losing_share", "Store-nights losing money", "avg(case when contribution_margin < 0 then 1.0 else 0.0 end)", ("store_nights",), "pct",
           ("losing store.?nights?", "loss.?making store.?nights?", "store.?nights? (that )?(lose|lost|losing)", "unprofitable nights"),
           "Share of store-nights with negative CM.", "low"),
    Metric("store_nights", "Store-nights", "count(*)", ("store_nights",), "count", ("store.?nights", "nights open", "number of nights"),
           "Night-enabled store × night combinations (₹2,300 each)."),
    Metric("night_share", "Night share of orders", "sum(case when slot = 'night' then orders else 0 end) / nullif(sum(orders), 0)",
           ("orders_daily", "orders_hourly"), "pct", ("night share", "share of (orders|deliveries) (at|happen at|placed at) night",
                                                    "percentage of orders (happen )?at night", "proportion of orders .*night"),
           "Night orders (00:00–03:59 IST) as a share of all delivered orders."),
]
CATALOGUE = {m.key: m for m in M}


@dataclass
class Dim:
    key: str
    label: str
    cols: dict                     # table -> SQL expression
    words: tuple                   # phrases that ask to slice by it


DIMS = {
    "city": Dim("city", "City", {t: "city" for t in ("orders_daily", "orders_hourly", "store_nights", "delivery_times")},
                ("which cit(y|ies)", "by city", "per city", "each city", "every city", "city.?wise", "across cities", "compare (the )?cities",
                 "cities", "city ranking", "rank (the )?cities", "in which city", "what city")),
    "store": Dim("store", "Store", {"store_nights": "store_id"},
                 tuple(w + "(?!.?nights?)" for w in ("which stores?", "by store", "per store", "each store", "every store", "store.?wise",
                                                     "stores", "store ranking", "what store"))
                 + ("(which|what|lowest|highest|best|worst|top|bottom|most|least|biggest|weakest|strongest|busiest|quietest)\\b[\\w ]{0,25}?"
                    "\\bstore(?!.?(nights?|costs?|level|cost per))",)),
    "week": Dim("week", "Week", {"orders_daily": "week", "orders_hourly": "week", "store_nights": "week"},
                ("week by week", "weekly", "by week", "per week", "each week", "over time", "trend\\w*", "week.over.week", "wow",
                 "changed? (over|across) (the )?weeks", "over the weeks", "which week", "what week",
                 "(best|worst|highest|lowest|busiest|quietest|strongest|weakest|top|bottom) (\\w+ )?weeks?\\b(?! \\d)")),
    "weekday": Dim("weekday", "Day of week", {"orders_daily": "dayname(date)", "store_nights": "dayname(date)"},
                   ("day of (the )?week", "weekdays?", "by weekday", "which day", "weekends?")),
    "date": Dim("date", "Date", {"orders_daily": "strftime(date, '%Y-%m-%d')", "store_nights": "strftime(date, '%Y-%m-%d')"},
                ("by date", "daily", "each day", "per day", "which date", "day by day")),
    "hour": Dim("hour", "Hour (IST)", {"orders_hourly": "hour"},
                ("which hours?", "by hour", "per hour", "each hour", "hourly", "hour of (the )?day", "time of day", "what hours?", "what time",
                 "which time", "when do (most )?", "at what time", "(most|least|highest|lowest|best|worst|busiest|quietest) [\\w ]{0,15}hours?",
                 "operating hours", "hours")),
    "band": Dim("band", "Hour band (IST)", {"orders_hourly": "case when hour < 2 then '00:00–02:00' when hour < 4 then '02:00–04:00' "
                                                               "when hour < 11 then '04:00–11:00' when hour < 17 then '11:00–17:00' "
                                                               "else '17:00–24:00' end"},
                ("hour bands?", "time bands?", "bands?", "time slots?", "dayparts?")),
    "slot": Dim("slot", "Night / day", {"orders_daily": "slot", "orders_hourly": "slot", "delivery_times": "slot"},
                ("night (vs|versus|or|and|compared (to|with)) day", "day (vs|versus|or|and|compared (to|with)) night", "than (at )?night",
                 "than (by )?day", "than daytime", "night or day", "day or night", "night and day", "day and night")),
    "group": Dim("group", "Experiment group", {"orders_daily": "experiment_group", "delivery_times": "experiment_group"},
                 ("(between )?(the )?(free delivery|treatment|free) (group )?(and|vs|versus|or|with|against) (the )?control",
                  "control (group )?(and|vs|versus|or) (the )?(free delivery|treatment)", "free (delivery )?(vs|versus) control", "control (vs|versus) free", "by (experiment )?group", "treatment (vs|versus) control",
                  "each group", "both groups")),
}
FILTER_COL = {  # filter -> table -> column
    "city": {t: "city" for t in ("orders_daily", "orders_hourly", "store_nights", "delivery_times")},
    "week": {"orders_daily": "week", "orders_hourly": "week", "store_nights": "week"},
    "slot": {"orders_daily": "slot", "orders_hourly": "slot", "delivery_times": "slot", "store_nights": None},
    "group": {"orders_daily": "experiment_group", "delivery_times": "experiment_group"},
    "band": {"orders_hourly": "hour"},
    "store": {"store_nights": "store_id"},
}
BAND_HOURS = {"00-02": (0, 2), "02-04": (2, 4), "04-11": (4, 11), "11-17": (11, 17), "17-24": (17, 24)}
TABLE_SOURCE = {"experiment_groups": "data/public/experiment_groups.csv", "orders_daily": "data/public/orders_daily.csv", "orders_hourly": "data/public/orders_hourly.csv",
                "store_nights": "data/public/store_nights.csv", "delivery_times": "reports/ontime/on_time_benchmark.csv"}


# ============================================================================ planning
@dataclass
class Plan:
    metrics: list
    dim: str | None = None
    order: str | None = None       # "desc" / "asc" / None
    top: int | None = None
    table: str | None = None
    filters: dict = field(default_factory=dict)
    dropped: list = field(default_factory=list)   # (filter, reason)
    positive_only: bool = False    # "which stores are profitable?"
    notes: list = field(default_factory=list)
    share_of: list | None = None   # "what share of night orders come from Bengaluru?"


def _has(t, *ws):
    return any(re.search(r"\b" + w + r"\b", t) for w in ws)


def _metric_hits(t):
    """Metrics named in the text, longest match first, so 'refund rate' beats 'refunds' and 'cm per order' beats 'cm'."""
    hits = []
    for m in M:
        for w in m.words:
            for mt in re.finditer(r"\b" + w + r"\b", t):
                hits.append((mt.start(), -(mt.end() - mt.start()), m.key, mt.end()))
    hits.sort()
    chosen, covered = [], []
    for start, neg_len, key, end in sorted(hits, key=lambda h: (h[1], h[2] == "orders", h[0])):     # longest first, specific before "orders"
        if any(start < e and end > s for s, e in covered):
            continue
        covered.append((start, end))
        chosen.append((start, key))
    out = []
    for _, k in sorted(chosen):
        if k not in out:
            out.append(k)
    return out


def detect_dim(t):
    for key in ("band", "slot", "group", "weekday", "week", "date", "hour", "store", "city"):   # most specific first
        if _has(t, *DIMS[key].words):
            return key
    return None


def detect_order(t, metric):
    m = CATALOGUE[metric]
    if _has(t, "slowest") and metric == "delivery_minutes":
        return "desc"
    if _has(t, "fastest", "quickest") and metric == "delivery_minutes":
        return "asc"
    if _has(t, "los(e|es|ing|t) (the )?most", "loss(es)? (are )?(the )?(highest|biggest|largest)", "biggest loss(es)?", "largest loss(es)?",
            "most (negative|unprofitable|loss)", "loses? more"):
        return "asc" if m.better == "high" else "desc"
    if _has(t, "highest", "most", "largest", "biggest", "top", "maximum", "greatest", "busiest", "strongest", "more expensive", "costliest"):
        return "desc"
    if _has(t, "lowest", "least", "smallest", "minimum", "fewest", "weakest", "quietest", "cheapest"):
        return "asc"
    if _has(t, "best", "better", "outperform\\w*", "leading"):
        return "desc" if m.better == "high" else "asc"
    if _has(t, "worst", "poorest", "weakest", "underperform\\w*", "lagging", "loses? (the )?most", "losing (the )?most"):
        return "asc" if m.better == "high" else "desc"
    return None


def plan(text, q):
    """q: the Query from ask_engine.parse (city, weeks, band, slot, group, store already extracted)."""
    t = text.lower()
    metrics = _metric_hits(t)
    dim = detect_dim(t)
    if not metrics:
        if dim in ("store",) and _has(t, "profitable", "unprofitable", "making money", "losing money"):
            metrics = ["cm_total"]
        elif dim and _has(t, "busiest", "quietest", "most", "least", "fewest", "come in", "peak"):
            metrics = ["orders"]
        elif dim and _has(t, "best", "worst", "good", "bad", "perform\\w*", "profit\\w*", "strongest", "weakest"):
            metrics = ["cm_per_order"]
        elif len(q.cities) >= 2 and _has(t, "compare", "comparison", "vs", "versus", "differ\\w*", "against"):
            metrics = ["cm_per_order", "orders", "aov"]             # a side-by-side profile of the named cities
            if not q.slot:
                q.slot = "night"
        else:
            return None
    # interpret a few metric pairings
    if re.search(r"\bper (\w+ )?order\b|\ban order\b|\beach order\b|\b(an |the )?average (\w+ )?order\b(?! value)|\btypical (\w+ )?order\b", t):
        metrics = [{"cm_total": "cm_per_order", "rider_total": "rider_per_order", "net_revenue": "nr_per_order",
                    "discount": "discount_per_order", "delivery_fee": "fee_per_order"}.get(m, m) for m in metrics]
    if re.search(r"\b(cm|margin|contribution|profit|loss|lose|money)\w*( \w+){0,2} (per|a|each) store.?night\b", t):
        metrics = [{"cm_total": "cm_per_store_night", "cm_per_order": "cm_per_store_night"}.get(m, m) for m in metrics]
        metrics = list(dict.fromkeys(metrics))
    if "cm_total" in metrics and "cm_per_order" in metrics:
        metrics.remove("cm_per_order")
    if dim == "store" or "store" in t and _has(t, "per store", "a store", "each store"):
        metrics = ["orders_per_store_night" if m == "orders_per_night" else m for m in metrics]
    if dim == "date" and metrics == ["orders"] and _has(t, "how many", "average", "on average", "typical", "usually") \
            and _has(t, "per (day|night)", "a (day|night)", "each (day|night)", "every (day|night)"):
        metrics, dim = ["orders_per_night"], None
    if dim == "store" and metrics == ["orders"]:
        metrics = ["orders_per_store_night"]
    if metrics == ["orders"] and _has(t, "share", "percent\\w*", "proportion") and _has(t, "night") and not _has(t, "refund\\w*"):
        metrics = ["night_share"]
    if len(metrics) > 1 and "orders" in metrics and not _has(t, "orders and", "and orders", "orders,"):
        metrics.remove("orders")                     # "share of orders refunded" asks about refunds, not order counts
    if metrics[0] == "delivery_minutes" and _has(t, "on.?time"):
        metrics = ["on_time_rate"]
    p = Plan(metrics=metrics[:3], dim=dim)
    p.order = detect_order(t, p.metrics[0])
    words = {"two": "2", "three": "3", "four": "4", "five": "5", "ten": "10"}
    tn = re.sub(r"\b(two|three|four|five|ten)\b", lambda x: words[x.group(1)], t)
    m = re.search(r"\b(?:top|bottom|best|worst|highest|lowest|biggest|largest) (\d{1,2})\b|\b(\d{1,2}) (?:best|worst|highest|lowest|biggest|largest|most|least|top) ", tn)
    if m:
        p.top = int(m.group(1) or m.group(2))
        if p.order is None:
            p.order = "asc" if re.search(r"\b(bottom|worst|lowest|least)\b", tn) and CATALOGUE[p.metrics[0]].better == "high" else "desc"
    elif p.order and dim and _has(t, "which", "what", "who") and not _has(t, "cities", "stores", "hours", "weeks", "bands", "rank\\w*", "compare"):
        p.top = 1
    if _has(t, "profitable", "make money", "making money") and not _has(t, "unprofitable", "least", "most", "lowest", "highest") and dim:
        p.positive_only = True
    # filters from the parsed question
    if q.cities:
        p.filters["city"] = list(q.cities)
    if q.weeks:
        p.filters["week"] = q.weeks
    if q.slot and metrics[0] not in ("night_share", "night_revenue_share"):
        p.filters["slot"] = q.slot
    if q.group:
        p.filters["group"] = q.group
    if q.band:
        p.filters["band"] = q.band
    if metrics[0] == "growth" and "week" in p.filters:
        p.filters.pop("week")
        p.notes.append("Growth is measured from week 9 to week 16; the week filter does not apply.")
    if metrics[0] in ("store_cost_per_order", "margin_before_store") and "slot" not in p.filters and dim != "slot":
        p.filters["slot"] = "night"
        p.notes.append("Shown for night orders: day orders carry no store-night cost, so mixing them in would dilute it.")
    if q.store:
        p.filters["store"] = q.store
    # a ranking by city/store/etc. about night economics: store tables are night-only anyway
    if re.search(r"(share|percent\w*|proportion|part|how much) of .{0,40}\b(come|comes|coming|came|is|are) from\b|\bcontribut\w* (to|most)", t) \
            and (q.cities or _has(t, "which cit(y|ies)", "each city", "by city")):
        p.dim, p.share_of = "city", list(q.cities)
        if p.metrics[0] == "cm_total" and _has(t, "loss\\w*", "los(e|es|ing|t)") and "slot" not in p.filters:
            p.filters["slot"] = "night"                    # the loss is the night loss; the day is profitable
        p.filters.pop("city", None)
        if p.metrics[0] in ("night_share", "night_revenue_share"):
            p.metrics = ["orders" if p.metrics[0] == "night_share" else "net_revenue"]
            p.filters["slot"] = "night"
    if p.dim == "band" and "band" in p.filters:
        p.dim = None
    if p.dim is None and len(p.filters.get("city", [])) >= 2:
        p.dim = "city"                               # "Is Mumbai faster than Hyderabad?" compares them
    _choose_table(p)
    return p


def _choose_table(p):
    dims_needed = [p.dim] if p.dim else []
    best, best_drop = None, None
    order = ["orders_daily", "orders_hourly", "store_nights", "delivery_times"]
    if p.dim in ("store",) or any(CATALOGUE[m].tables == ("store_nights",) for m in p.metrics):
        order = ["store_nights"] + order
    if p.dim in ("hour", "band") or "band" in p.filters:
        order = ["orders_hourly"] + order
    for tname in order:
        if not all(tname in CATALOGUE[m].tables for m in p.metrics):
            continue
        if not all(tname in DIMS[d].cols for d in dims_needed):
            continue
        drop = [f for f in p.filters if not FILTER_COL.get(f, {}).get(tname) and not (f == "slot" and tname == "store_nights")]
        if best is None or len(drop) < len(best_drop):
            best, best_drop = tname, drop
        if not drop:
            break
    if best is None:
        # metrics live in different tables: keep the first metric's table and drop the rest
        m0 = CATALOGUE[p.metrics[0]]
        p.metrics = [m for m in p.metrics if any(t in CATALOGUE[m].tables for t in m0.tables)][:1] or p.metrics[:1]
        for tname in m0.tables:
            if not dims_needed or tname in DIMS[dims_needed[0]].cols:
                best = tname
                break
        if best is None:
            p.notes.append(f"{CATALOGUE[p.metrics[0]].label} cannot be split by {DIMS[p.dim].label.lower()} in the approved data; "
                           f"shown without that split.")
            p.dim, best = None, m0.tables[0]
        best_drop = [f for f in p.filters if not FILTER_COL.get(f, {}).get(best) and not (f == "slot" and best == "store_nights")]
    p.table = best
    reasons = {"group": "this table has no experiment-group split (a store serves both groups; the hourly file would have cells under 10 orders)",
               "band": "this table has no hour detail", "week": "this table covers since launch only, with no week split",
               "store": "store detail exists only for night store-nights", "slot": "this table has no night/day split",
               "city": "this table has no city split"}
    for f in best_drop:
        p.dropped.append((f, reasons.get(f, "not available in this table")))
        p.filters.pop(f)
    if p.table == "store_nights" and p.filters.get("slot") == "day":
        p.notes.append("Store-nights exist only at night: day orders carry no store cost.")


# ============================================================================ SQL
def _lit(v):
    """Literal for a whitelisted value: only known city / store / slot / group strings and integers reach here."""
    if isinstance(v, (int, float)):
        return str(int(v))
    if not re.fullmatch(r"[A-Za-z_ ]{2,30}|S[A-Z]{3}\d\d", str(v)):
        raise ValueError(f"unsafe literal {v!r}")
    return "'" + str(v) + "'"


def where(p, default_since_launch=True):
    t, w = p.table, []
    if "city" in p.filters:
        w.append(f"city in ({', '.join(_lit(c) for c in p.filters['city'])})")
    if "week" in p.filters:
        a, b = p.filters["week"]
        w.append(f"week between {int(a)} and {int(b)}")
    elif default_since_launch and t in ("orders_daily", "store_nights", "orders_hourly"):
        w.append("week between 9 and 16")
    if "slot" in p.filters and FILTER_COL["slot"].get(t):
        w.append(f"slot = {_lit(p.filters['slot'])}")
    if "group" in p.filters:
        w.append(f"experiment_group = {_lit(p.filters['group'])}")
    if "band" in p.filters:
        a, b = BAND_HOURS[p.filters["band"]]
        w.append(f"hour >= {a} and hour < {b}")
    if "store" in p.filters:
        w.append(f"store_id = {_lit(p.filters['store'])}")
    return w


def to_sql(p):
    sel, grp = [], ""
    if p.dim:
        expr = DIMS[p.dim].cols[p.table]
        sel.append(f"{expr} as {p.dim}")
        grp = f"\ngroup by 1"
    for k in p.metrics:
        sel.append(f"{CATALOGUE[k].expr} as {k}")
    if "orders" not in p.metrics:
        sel.append("sum(orders) as n_orders" if p.table != "store_nights" else "count(*) as n_rows")
    w = where(p)
    sql = f"select {', '.join(sel)}\nfrom {p.table}" + (f"\nwhere {' and '.join(w)}" if w else "") + grp
    if p.dim:
        if p.order:
            sql += f"\norder by {p.metrics[0]} {p.order} nulls last"
        elif p.dim in ("week", "hour", "date", "band"):
            sql += "\norder by 1"
        elif p.dim == "weekday":
            sql += ("\norder by case " + " ".join(f"when {DIMS['weekday'].cols[p.table]} = '{d}' then {i}" for i, d in enumerate(
                ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])) + " end")
        else:
            sql += f"\norder by {p.metrics[0]} desc nulls last"
        sql += f"\nlimit {min(p.top or MAX_ROWS, MAX_ROWS)}"
    return sql


def validate(sql):
    s = sql.strip().lower()
    if not s.startswith(("select", "with")) or ";" in s.rstrip().rstrip(";") or FORBIDDEN.search(re.sub(r"'[^']*'", "''", s)):
        raise ValueError("Only single read-only SELECT statements are allowed.")
    sch = schema()
    tables = re.findall(r"\b(?:from|join) (\w+)", s)
    ctes = set(re.findall(r"\b(\w+) as \(", s))
    for t in tables:
        if t not in sch and t not in ctes:
            raise ValueError(f"Unknown table {t}")
    return True


def run(sql):
    validate(sql)
    return connection().execute(sql).df()


# ============================================================================ experiment over time (intention-to-treat)
EXPERIMENT_WEEKLY_SQL = """
with assigned as (
    select experiment_group, assigned_customers from experiment_groups
), weekly as (
    select week, experiment_group,
           sum(case when slot = 'night' then orders else 0 end) as night_orders,
           sum(case when slot = 'day' then orders else 0 end) as day_orders
    from orders_daily
    where week between 9 and 16
    group by 1, 2
)
select w.week,
       sum(case when w.experiment_group = 'free_delivery' then w.night_orders / a.assigned_customers end) as free_per_user,
       sum(case when w.experiment_group = 'control' then w.night_orders / a.assigned_customers end) as control_per_user,
       sum(case when w.experiment_group = 'free_delivery' then w.night_orders / a.assigned_customers end)
         / nullif(sum(case when w.experiment_group = 'control' then w.night_orders / a.assigned_customers end), 0) - 1 as lift
from weekly w join assigned a on a.experiment_group = w.experiment_group
group by 1
order by 1
"""

EXPERIMENT_TOTAL_SQL = """
with assigned as (
    select experiment_group, assigned_customers from experiment_groups
), totals as (
    select experiment_group,
           sum(case when slot = 'night' then orders else 0 end) as night_orders,
           sum(case when slot = 'day' then orders else 0 end) as day_orders,
           sum(case when slot = 'night' then contribution_margin + store_night_cost else 0 end) as night_variable_margin
    from orders_daily
    where week between 9 and 16
    group by 1
)
select t.experiment_group,
       t.night_orders / a.assigned_customers as night_per_user,
       t.day_orders / a.assigned_customers as day_per_user,
       t.night_variable_margin / nullif(t.night_orders, 0) as variable_margin_per_night_order
from totals t join assigned a on a.experiment_group = t.experiment_group
order by 1
"""
