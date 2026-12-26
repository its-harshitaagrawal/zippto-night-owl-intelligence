"""
Ask the Data: a rule-based question engine over the project's approved calculations.

    parse(text, context) -> Query      what is asked: intent + city, weeks, hour band, slot, group, store, stores kept
    answer(query)        -> Answer     runs ONE approved Python function on the public files / verified reports

No SQL is built from the user's text and no language model is used: a question either maps to a
calculation defined and tested in this project, or the engine says it cannot answer it reliably.
Every answer carries an audit record (query id, function, filters, source, validation status).
"""
import re
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

import data as D
import simulator as S
from filters import week_start
from theme import inr, num, pct, signed

UNSUPPORTED = "I cannot calculate this reliably from the currently approved data."
BANDS = {"00-02": (0, 2), "02-04": (2, 4), "04-11": (4, 11), "11-17": (11, 17), "17-24": (17, 24)}
BAND_LABEL = {k: f"{a:02d}:00–{b:02d}:00" for k, (a, b) in BANDS.items()}
CITY_WORDS = {"Bengaluru": ["bengaluru", "bangalore", "blr"], "Mumbai": ["mumbai", "bombay"],
              "Gurugram": ["gurugram", "gurgaon"], "Hyderabad": ["hyderabad", "hyd"]}
NUMBERS = {"one": 1, "1": 1, "two": 2, "2": 2, "three": 3, "3": 3, "four": 4, "4": 4, "a": 1, "single": 1}
VALIDATION = "Checked by the automated tests in tests/test_ask*.py against the published data and the verified stage outputs"


# ============================================================================ the parsed question
@dataclass
class Query:
    text: str
    intent: str | None = None
    cities: list = field(default_factory=list)
    weeks: tuple | None = None          # (w0, w1); None = the intent's default period
    band: str | None = None
    slot: str | None = None             # "night" / "day" / None (both)
    group: str | None = None            # "free_delivery" / "control" / None (both)
    store: str | None = None
    keep: int | None = None             # stores kept (for the Flip Point)
    from_context: list = field(default_factory=list)   # which fields came from the previous question
    sim: dict | None = None                             # the Decision simulator's current selection (set by the page)
    reason: str = ""                    # why it is unsupported / ambiguous
    prev: dict | None = None            # the previous planner reading, for follow-ups
    own_scope: bool = False             # the question sets its own scope, so nothing is carried over
    month: tuple | None = None          # (year, month) named in the question, e.g. "in October"


@dataclass
class Answer:
    query: Query
    kind: str                           # observed | simulation | forecast | association | clarify | unsupported
    headline: str
    table: list | None = None
    header: list | None = None
    chart: object = None
    table2: list | None = None                         # a second table, e.g. simulated results beside observed ones
    header2: list | None = None
    table2_kind: str = ""
    table2_label: str = ""                             # the band above the second table; says observed / simulated and on what
    extra: list = field(default_factory=list)          # more tables: (band kind, label, header, rows)
    why: str = ""
    notes: list = field(default_factory=list)
    next_questions: list = field(default_factory=list)
    audit: dict = field(default_factory=dict)
    context: dict = field(default_factory=dict)        # what a follow-up may reuse
    data: object = None                                # the query result (generic questions), for tests and inspection


# ============================================================================ parsing
def _norm(t):
    t = t.lower().replace("–", "-").replace("—", "-").replace("’", "'")
    return re.sub(r"\s+", " ", t).strip()


def _has(t, *words):
    return any(re.search(r"\b" + w + r"\b", t) for w in words)


def _cities(t):
    return [c for c, ws in CITY_WORDS.items() if _has(t, *ws)]


def _weeks(t):
    m = re.search(r"weeks? (\d{1,2})(?: ?(?:-|to|and|through|until|till) ?(?:weeks? )?(\d{1,2}))?", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        return (min(a, b), max(a, b))
    if _has(t, "last (4|four) weeks", "recent weeks", "last month"):
        return (13, 16)
    if _has(t, "all (16 )?weeks", "whole period", "all time", "overall period"):
        return (1, 16)
    if _has(t, "before (the )?launch", "pre-launch", "prelaunch"):
        return (1, 8)
    if _has(t, "since (the )?launch"):
        return (9, 16)
    return None


def _single_hour(t):
    """One clock hour named as an hour ("the 03:00 hour", "hour 3", "3 am hour", "at 2am") -> 0-23, or None."""
    m = re.search(r"\b(?:the )?(\d{1,2}):00 hour\b|\bhour (\d{1,2})\b|\b(\d{1,2}) ?(am|pm) hour\b|\bat (\d{1,2}) ?(am|pm)\b|\b(\d{1,2}):00\b(?! ?(?:-|–|to))", t)
    if not m:
        return None
    g = m.groups()
    if g[0] is not None:
        h = int(g[0])
    elif g[1] is not None:
        h = int(g[1])
    elif g[2] is not None:
        h = int(g[2]) % 12 + (12 if g[3] == "pm" else 0)
    elif g[4] is not None:
        h = int(g[4]) % 12 + (12 if g[5] == "pm" else 0)
    else:
        h = int(g[6])
    return h if 0 <= h <= 23 else None


def _bands_all(t):
    """Every hour band named in the text, in band order."""
    t2 = re.sub(r"(\d{1,2}):00", r"\1", t)
    t2 = re.sub(r"\b(\d{1,2}) ?(am|pm)\b", lambda m: str(int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)), t2)
    t2 = t2.replace("midnight", "0").replace("noon", "12")
    return [k for k, (a, b) in BANDS.items() if re.search(rf"\b0?{a} ?(?:-|–|to) ?0?{b}\b", t2)]


MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "aug": 8,
          "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}


def _month(t):
    """A calendar month named in the question -> (year, month), or None. "may"/"march" count only as "in may" or "may 2026"."""
    for name, m in MONTHS.items():
        if name in ("may", "march"):
            pat = rf"\b(in|during|of|for) {name}\b|\b{name} (20\d\d)\b"
        else:
            pat = rf"\b{name}\b"
        hit = re.search(pat, t)
        if hit:
            y = re.search(rf"\b{name} (20\d\d)\b", t)
            return (int(y.group(1)) if y else 2026, m)
    return None


def _band(t):
    t2 = re.sub(r"(\d{1,2}):00", r"\1", t)
    t2 = re.sub(r"\b(\d{1,2}) ?(am|pm)\b", lambda m: str(int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)), t2)
    t2 = t2.replace("midnight", "0").replace("noon", "12")
    for k, (a, b) in BANDS.items():
        if re.search(rf"\b0?{a} ?(?:-|to|and) ?0?{b}\b", t2):
            return k
    return None


def _keep(t):
    m = re.search(r"\b(?:keep|keeping|retain|leave|with) (?:only )?(?:just )?(one|two|three|four|1|2|3|4|a single|a) stores?", t)
    if m:
        return NUMBERS[m.group(1).replace("a single", "single")]
    m = re.search(r"\bclos(?:e|ing) (one|two|three|1|2|3|a) stores?", t)
    if m:
        return 4 - NUMBERS[m.group(1)]
    m = re.search(r"\b(one|two|three|1|2|3|a single) stores? (?:only|left|open)", t)
    if m:
        return NUMBERS[m.group(1).replace("a single", "single")]
    m = re.search(r"\bonly (one|two|three|1|2|3) stores?", t)
    if m:
        return NUMBERS[m.group(1)]
    return None


def _dehyphen(t):
    """'stop-free-delivery' -> 'stop free delivery' (hyphens between words only; used for scenario names)."""
    return re.sub(r"(?<=\w)-(?=\w)", " ", t)


def _scenario_all(t):
    """Every Stage 10 preset the wording names (indices into reports/stage10/preset_scenarios.csv)."""
    t = _dehyphen(t)
    found = []
    if _has(t, "combined plan", "recommended plan", "the plan", "memo plan", "cfo plan", "full plan"):
        found.append(9)
    if not _cities(t) and _has(t, "stop\\w* night( delivery| operations| service)?", "shut\\w* (down )?night", "no night delivery", "end\\w* night delivery",
                               "clos\\w* (down )?night delivery", "without night delivery", "exit night delivery", "drop night delivery",
                               "close all night", "stop night entirely"):
        found.append(8)
    if _has(t, "stop\\w* (offering |giving )?free (night )?delivery", "remov\\w* (the )?free (night )?delivery", "end\\w* (the )?free (night )?delivery",
            "scrap\\w* (the )?free (night )?delivery", "drop\\w* (the )?free (night )?delivery", "charge (everyone|all|every customer)",
            "everyone pays", "every customer pays", "all customers pay", "no (more )?free (night )?delivery", "25 for everyone"):
        found.append(7 if _has(t, "(three|3) stores") else 1)
    if 9 in found and 1 in found:
        found.remove(1)                                      # the combined plan already includes stopping free delivery
    return found


def _scenario(t):
    """Which Stage 10 preset a what-if question names (index into reports/stage10/preset_scenarios.csv)."""
    t = _dehyphen(t)
    if _has(t, "combined plan", "recommended plan", "the plan", "memo plan", "cfo plan", "full plan"):
        return 9
    if not _cities(t) and _has(t, "stop\\w* night( delivery| operations| service)?", "shut\\w* (down )?night", "no night delivery", "end\\w* night delivery",
            "clos\\w* (down )?night delivery", "without night delivery", "exit night delivery", "drop night delivery",
            "close all night", "stop night entirely"):
        return 8
    hits = _scenario_all(t)
    if 1 in hits or 7 in hits:
        return 7 if 7 in hits else 1
    if _has(t, "raise (the )?(delivery )?fee", "increase (the )?(delivery )?fee", "higher (delivery )?fee", "charge more", "fee (of|to) ₹?\\d+"):
        return 1
    if _has(t, "free delivery (for|to) (everyone|all)", "everyone (gets )?free", "make (night )?delivery free"):
        return 2
    if _has(t, "close at (3|03|3am|03:00)", "close earlier", "shorter hours", "cut (the )?hours", "close an hour early",
            "stop at (3|03|3am)", "3 ?am close"):
        return 5
    if _has(t, "(three|3) stores (per|in each|in every|each) city", "one store (less )?per city", "close one store (in )?(each|every|per) city"):
        return 3
    if _has(t, "(two|2) stores (per|in each|in every|each) city"):
        return 4
    return None


RULES = [  # (intent, test on normalised text) - checked in order, first match wins
    ("unsupported_rider", lambda t: _has(t, "riders?", "rider-level", "driver") and not _has(t, "rider (costs?|pay|wages?|expenses?)", "(spend|spent|spending|pay|paid|cost) (on|for|to) riders", "pay (the )?riders", "paid (the )?riders",
                                     "riders? (are )?paid", "riders? cost")),
    ("unsupported_rows", lambda t: _has(t, "order ids?", "customer ids?", "rider ids?", "raw (rows|data|records)",
                                        "list (of )?(all )?(the )?(orders|customers|riders)", "who ordered",
                                        "customer (names?|phone|address\\w*|details)",
                                        "(show|give|export|download)( me)? (each|every|all|the)? ?(individual )?(orders|customers|riders)( one by one| records| rows| level)?$",
                                        "(each|every|individual|single) (order|customer|rider)'?s? (record|row|detail)s?")),
    ("unsupported_closure_effects", lambda t: _has(t, "clos\\w*", "consolidat\\w*", "fewer stores")
        and _has(t, "delivery times?", "slower", "faster", "capacity", "coverage", "minutes", "late deliveries")),
    ("unsupported_long_forecast", lambda t: _has(t, "forecast\\w*", "predict\\w*", "next")
        and (_has(t, "next year", "(\\d+|six|three|two) months", "next quarter", "2027", "long term")
             or bool(re.search(r"(\d+) weeks", t)) and int(re.search(r"(\d+) weeks", t).group(1)) > 4
             and not _has(t, "weeks? \\d"))),
    ("refund_impact", lambda t: _has(t, "refunds?", "refunded")
        and _has(t, "reduc\\w*", "impact\\w*", "affect\\w*", "hurt\\w*", "cost\\w*", "eat\\w* into", "contribution", "margin", "cm", "profit\\w*", "financial")
        and (_has(t, "night", "day", "daytime") or _has(t, "how much"))
        and not _has(t, "what is the (additional )?refund adjustment", "define", "definition", "meaning")),
    ("city_break_even", lambda t: _has(t, "break.?even") and _has(t, "which city", "what city", "which cities", "each city", "by city",
                                                                  "per city", "cities", "city.?wise")
        and not _has(t, "stores?\\b")),
    ("store_break_even", lambda t: (_has(t, "break.?even", "breakeven", "become profitable", "turn profitable", "be profitable", "profitable with")
                                    or (bool(re.search(r"\bs(ben|mum|gur|hyd)\d\d\b", t)) and _has(t, "(additional|extra|more) orders", "orders (does|do|would) .{0,20}need",
                                                                                                    "how far", "short of")))
        and (_has(t, "stores", "each store", "every store", "which store", "any store", "by store", "store by store", "individual stores?")
             or bool(re.search(r"\bs(ben|mum|gur|hyd)\d\d\b", t)))
        and not _has(t, "store.?nights? (lost|were|are) ", "how many store.?nights", "cit(y|ies)", "new", "open\\w*",
                     "(highest|lowest|largest|smallest|biggest) break.?even")),
    ("band_ranking", lambda t: _has(t, "hour bands?", "time bands?", "bands?", "dayparts?", "time slots?", "operating hours?")
        and _has(t, "which", "what", "highest", "lowest", "most", "least", "best", "worst", "largest", "biggest", "top", "rank\\w*", "smallest")
        and not _has(t, "store.?nights?", "free delivery", "experiment", "refund\\w*", "deliver\\w*", "speed", "on.?time", "late", "minutes",
                     "riders?", "discounts?", "fees?", "packaging", "store cost", "share", "rate", "gmv", "customers?")),
    ("fee_impact", lambda t: not _has(t, "free delivery (for|to) (everyone|all)", "everyone (gets )?free", "make (night )?delivery free",
                                       "(three|3|two|2|one) stores? per city", "combined plan", "the plan")
        and (_has(t, "stop\\w* (offering |giving )?free delivery", "remove free delivery", "end\\w* free delivery", "no (more )?free delivery",
                  "scrap\\w* free delivery", "everyone pays", "charg\\w* (everyone|all|every customer)", "25 for everyone")
             or (_has(t, "fees?", "charg\\w*", "pric\\w*") and _has(t, "₹ ?25", "rs\\.? ?25", "25 (rupees?|rs)", "\\b25\\b", "rais\\w*", "increas\\w*",
                                                                   "introduc\\w*", "higher", "fee change", "new fee", "add\\w* (a )?fee"))
             )),
    ("experiment_significance", lambda t: _has(t, "free delivery", "experiment", "treatment", "free (night(time)? )?deliver(y|ies)", "lift", "result")
        and _has(t, "confident", "confidence", "reliab\\w*", "robust\\w*", "trust\\w*", "believe", "significan\\w*", "p.?value", "by chance")),
    ("experiment_day", lambda t: _has(t, "free delivery", "experiment", "treatment", "free (night(time)? )?deliver(y|ies)") and _has(t, "during the day", "daytime", "day orders?", "in the day", "by day", "day ordering")
        and not _has(t, "night (users|customers) .*(day|daytime)")),
    ("experiment_metric", lambda t: _has(t, "free delivery", "experiment", "treatment", "free (night(time)? )?deliver(y|ies)") and _has(t, "aov", "average order value", "order value", "basket( size)?", "refund\\w*",
                                                       "on.?time", "delivery times?", "late", "discounts?", "margin per order", "cm per order",
                                                       "contribution per order", "spend per order")
        and not (_has(t, "by (the )?(experiment )?groups?", "per (experiment )?group") and not _has(t, "free (night(time)? )?deliver(y|ies)"))),
    ("experiment_lift", lambda t: _has(t, "free delivery (customers|group|users)", "treatment (customers|group)", "free (customers|group)")
        and _has(t, "order (more|less)", "more orders", "fewer orders", "buy more", "spend more", "order (more )?often", "more often")),
    ("customers_count", lambda t: _has(t, "group split", "split (between|across|into) (the )?groups", "group sizes?", "how many (customers |users )?(are |were )?in each (experiment )?group", "customers (were |are )?in each (experiment )?group",
                                       "how (is|are|was|were) .{0,25}groups? split", "size of (each|the) groups?")),
    ("loss_trend", lambda t: _has(t, "loss(es)?", "losing", "margin", "cm", "profit\\w*") and _has(t, "over time", "getting (bigger|worse|better|smaller)",
                                                                                                "grow\\w*", "shrink\\w*", "trend\\w*", "week by week", "improv\\w*")
        and not _has(t, "free delivery", "experiment", "lift", "fees?", "pric\\w*", "charg\\w*", "what if", "if we", "would", "suppose", "scenario")),
    ("refund_adjustment", lambda t: _has(t, "refund adjustment", "adjust\\w* for refunds", "adjusted (cm|contribution margin|margin)",
                                         "(official|literal) (vs|versus|and|or) (refund.)?adjusted", "difference between (the )?official",
                                         "option a", "22 ?% (of )?(the )?refunds?", "refund (margin )?loss", "two (cm|contribution margin|margin) (numbers|figures|versions)",
                                         "why (are there )?two (cm|margins?)", "refund deduction", "deduct\\w* refunds")
        and not _has(t, "by (city|week|store|hour|weekday|group|band)", "(per|each|which) (city|week|store|hour)")),
    ("definition", lambda t: _has(t, "what does .{1,40} mean", "meaning of", "definition of", "define", "how (is|are|was|were|do you|did you) .{1,40}"
                                     "(calculated|computed|defined|measured|worked out|derived)", "what counts as", "formula (for|of)")),
    ("store_cost", lambda t: _has(t, "fixed (store )?costs?", "store(.?night)? costs?", "cost (does |of )?(a|one|each|per) (night.?enabled |night |dark )?store",
                                  "stores? cost", "allocated (store )?costs?", "costs? (is )?allocated", "cost per store", "fixed costs? per order",
                                  "store cost per order")
        and not _has(t, "by (city|week|store|hour|weekday|band|group)", "(per|each|which|every) (city|week|hour)", "in (bengaluru|mumbai|gurugram|hyderabad)",
                     "why", "responsible", "blame", "cause\\w*", "reason", "before (the )?(fixed |store )", "what if", "suppose",
                     "(increase|rise|fall|drop|cut)s? (by )?\\d+")),
    ("store_closure", lambda t: bool(re.search(r"\bs(ben|mum|gur|hyd)\d\d\b", t)) and _has(t, "clos\\w*", "shut\\w*", "remov\\w*", "without")),
    ("store_ranking", lambda t: (_has(t, "stores") or _has(t, "(which|what|one|single|individual|the|a) (\\w+ ){0,2}store\\b(?!.?night)", "store (should|to|has|had|is|was|lost|loses)"))
        and not _has(t, "store.?nights?", "how many (\\w+ )?stores", "new (\\w+ )?stores?", "open\\w*", "per store", "store cost", "stores? kept", "keep (only )?(one|two|three|1|2|3)", "stores? per city", "below break.?even")
        and not re.search(r"\bs(ben|mum|gur|hyd)\d\d\b", t)
        and not (_has(t, "(clos\\w*|shut\\w*) (one|two|three|a|1|2|3) stores?") and not _has(t, "worst", "los(e|es|ing|t)\\b", "loss"))
        and _has(t, "los(e|es|ing|t)\\b", "loss(es)?", "worst", "least profitable", "weakest", "most negative", "clos\\w*", "shut\\w*",
                 "underperform\\w*", "worst.?performing", "bleed\\w*")),
    ("city_diagnosis", lambda t: _has(t, "cit(y|ies)", "where") and _has(t, "worst", "lowest", "weakest", "poorest", "most negative", "loses? (the )?most",
                                                                         "underperform\\w*", "least profitable", "biggest loss", "largest loss")
        and _has(t, "why", "caus\\w*", "reasons?", "driv\\w*", "explain\\w*", "behind", "because", "root cause", "diagnos\\w*", "contribut\\w* to", "factors?")),
    ("city_diagnosis", lambda t: len(_cities(t)) >= 2 and _has(t, "(worse|better|weaker|stronger) than", "less profitable than", "more profitable than")),
    ("city_trend", lambda t: bool(_cities(t)) and _has(t, "improv\\w*", "getting (better|worse)", "deteriorat\\w*", "recover\\w*",
                                                        "worse(ning)?", "trending")),
    ("overview", lambda t: _has(t, "how (did|does|is|has) (\\w+ ){0,2}(do|doing|done|perform\\w*)", "performance of", "how('s| is) .* going") or _has(t, "how is the business", "how('s| is) (zippto|the company|night delivery) doing", "overview", "big picture",
                                "summar(y|ise|ize)", "key (numbers|metrics|figures)", "kpis?", "headline numbers", "overall performance",
                                "how are we doing", "business doing", "executive summary")),
    ("store_count", lambda t: _has(t, "how many (dark |night |night.enabled )?stores", "number of stores", "store count", "stores do we have")),
    ("customers_by_city", lambda t: _has(t, "customers?", "users?", "shoppers?") and (_has(t, "by city", "per city", "each city", "which city",
                                                                                     "what city", "city has") or bool(_cities(t)))
        and _has(t, "how many", "most", "least", "fewest", "number of", "count", "adoption")),
    ("conversion", lambda t: _has(t, "conversion", "convert\\w*", "adoption", "adopt\\w*", "try night", "tried night")),
    ("experiment_persistence", lambda t: _has(t, "free delivery", "experiment", "treatment", "offer", "incentive", "promotion", "a/b",
                                              "free (night(time)? )?deliver(y|ies)")
        and _has(t, "habits?", "habitual", "long.?term", "lasting", "last(ed)?", "sustain\\w*", "persist\\w*", "continu\\w*",
                 "keep ordering", "kept ordering", "stick\\w*", "retention", "retain\\w*", "regulars?", "loyal\\w*", "temporary",
                 "short.?lived", "one.?off", "fade\\w*", "disappear\\w*", "wear(s|ing)? off", "wore off", "over time", "behaviou?r\\w*",
                 "permanent\\w*", "durable", "repeat\\w*", "come back", "came back", "after (the )?(offer|free)", "decline\\w*",
                 "drop(ped)? off", "novelty", "still")
        and not _has(t, "week by week", "weekly table", "each week")
        or _has(t, "(increase|rise|growth|jump|uplift|boost|lift|extra orders) in night orders", "extra night orders", "night.?order (growth|increase|lift)")
        and _has(t, "sustain\\w*", "last(ing|ed)?", "persist\\w*", "temporary", "permanent\\w*", "long.?term", "fade\\w*", "continu\\w*")
        or _has(t, "(become|became|turn(ed)? into) (\\w+ )?(regular|habitual|loyal|repeat)", "night.?ordering habits?")),
    ("city_diagnosis", lambda t: len(_cities(t)) >= 2 and _has(t, "why", "reason\\w*", "explain", "what makes", "how come")
        and _has(t, "los\\w*", "loss\\w*", "profit\\w*", "better", "worse", "margin", "money")),
    ("city_change", lambda t: _has(t, "which cit(y|ies)", "what cit(y|ies)") and _has(t, "improv\\w*", "got better", "got worse", "worsen\\w*",
                                                                                     "deteriorat\\w*", "declin\\w*", "recover\\w*")),
    ("recommendation", lambda t: _has(t, "invest\\w*", "prioriti[sz]e", "focus on", "double down")
        and _has(t, "which cit(y|ies)", "where", "what cit(y|ies)", "which market")),
    ("unsupported_long_forecast", lambda t: _has(t, "will", "going to", "expect\\w*", "predict\\w*", "forecast\\w*", "project\\w*")
        and _has(t, "2027", "next year", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october")),
    ("why_night_loses", lambda t: _has(t, "ever be profitable", "(can|could) night( delivery)? (ever )?(be|become|turn) profitable", "make (night )?(delivery |night )?profitable", "turn (a )?profit", "fix (night|the loss)",
                                       "become profitable", "get to break.?even", "reach break.?even", "stop (the )?(losses|losing)") or (_has(t, "why", "reason\\w*", "cause\\w*", "responsible", "explain", "drives?", "driving", "behind")
                                   and _has(t, "los\\w*", "loss\\w*", "negative", "unprofitable", "not profitable", "money", "bleed\\w*")
                                   and not _has(t, "free delivery", "experiment", "hour", "band", "week"))
        or _has(t, "fixed (store )?costs?", "store.?night costs?", "fixed costs?", "order density", "too few orders")
        and _has(t, "los\\w*", "loss\\w*", "responsible", "cause\\w*", "reason", "why", "explain", "problem", "blame")),
    ("unsupported_expansion", lambda t: _has(t, "new (city|cities|market|markets)", "expand(ing)? (to|into)",
                                              "launch in", "other cities", "another city")
        or (_has(t, "expan\\w*") and not _cities(t))),
    ("new_store", lambda t: _has(t, "open(ing)? (a |one |more |another )?(new )?(dark )?stores?", "new (night |dark )?stores?",
                                              "expan\\w*", "new (city|cities|location|locations|area|areas)",
                                              "add (a |more |another )?stores?")
        and not _has(t, "keep", "clos\\w*")),
    ("data_quality", lambda t: _has(t, "duplicat\\w*", "utc", "test (orders|rows|accounts?)", "clean\\w*", "data quality",
                                    "timestamps?", "raw rows", "cancel\\w*")),
    ("recommendation", lambda t: _has(t, "recommend\\w*", "what should (we|zippto|the company) do", "should we (exit|pause|stop|keep|continue)",
                                      "action plan", "decision", "verdict", "exit candidate", "optimi[sz]e",
                                      "should we (close|shut|exit|pause|drop)", "which cit(y|ies) (should|to) (we )?(close|shut|exit|pause|keep|drop)",
                                      "(close|shut|exit|pause) which cit(y|ies)", "worth (it|running|keeping|continuing|doing)",
                                      "should (we|zippto) (keep|continue|run)")
        and not _has(t, "free delivery") or _has(t, "should we (exit|pause) ")),
    ("scenario", lambda t: _scenario(t) is not None),
    ("weekend", lambda t: _has(t, "weekends?", "saturday", "sunday", "day of (the )?week", "weekdays?")),
    ("flip_point", lambda t: _has(t, "flip point", "flip-point", "required transfer", "demand (transfer|retention)",
                                  "retention", "must move", "need to move", "have to move")
        or (_keep(t) is not None) or _has(t, "close (one|two|three|a|1|2|3) stores?", "closing stores?", "close stores?")),
    ("forecast", lambda t: _has(t, "forecast\\w*", "predict\\w*", "next (4|four) weeks", "next month", "expected orders")),
    ("experiment_weekly", lambda t: _has(t, "free delivery", "experiment", "treatment", "lift")
        and (_has(t, "week by week", "weekly", "over time", "fade\\w*", "trend", "novelty", "each week") or bool(re.search(r"\bweek \d{1,2}\b", t)))),
    ("experiment_breakeven", lambda t: _has(t, "free delivery", "experiment", "treatment", "lift")
        and (_has(t, "break.?even", "pay for itself", "money", "cost", "financial\\w*", "profit\\w*", "margin", "worth\\w*")
             or _has(t, "should (we|zippto|the company) (keep|continue|stop|end|drop)", "keep (offering )?free", "continue (offering )?free"))),
    ("experiment_significance", lambda t: _has(t, "free delivery", "experiment", "treatment", "lift", "effect")
        and _has(t, "significan\\w*", "p.?value", "confidence", "chance", "real effect", "statistic\\w*", "random")),
    ("experiment_lift", lambda t: _has(t, "free delivery", "experiment", "treatment", "lift", "a/b")),
    ("spillover", lambda t: _has(t, "spill\\w*", "cannibali\\w*", "night customers (different|similar)", "different from day customers",
                                 "night (users|customers) .*(day|daytime) (users|customers)")
        or (_has(t, "during the day", "daytime", "day orders", "in the day", "by day") and _has(t, "night (users?|customers?)",
                                                                                                 "order at night", "night orders?"))),
    ("segments", lambda t: _has(t, "segments?", "regulars?", "occasional", "which customers", "types? of customers",
                                "best customers", "most valuable customers", "top customers", "loyal customers", "heavy users",
                                "cohorts?")),
    ("repeat_rate", lambda t: _has(t, "repeat\\w*", "come back", "return\\w* customers?", "loyal\\w*", "retention rate",
                                   "order again", "one.?time")),
    ("trend", lambda t: _has(t, "trend\\w*", "week by week", "chang\\w* (from|between|over) (week|wk)", "from (week|wk) \\d+ to (week |wk )?\\d+", "over time", "growing", "grow(th)?", "declin\\w*", "weekly",
                             "each week", "per week", "falling", "rising")),
    ("customers_count", lambda t: _has(t, "how many customers", "number of customers", "customer count", "assigned (customers|users)",
                                       "how many users")),
    ("peak_hour", lambda t: _has(t, "busiest hours?", "peak hours?", "busiest time", "peak time", "most orders")
        and _has(t, "hours?", "time", "when")),
    ("hour_band", lambda t: not (_has(t, "(most|least|highest|lowest|best|worst) .{0,15}hour\\b", "which hour\\b", "what hour\\b") and not _has(t, "bands?")) and _has(t, "hour bands?", "time bands?", "bands?", "hours?", "time of day", "slots?") or _band(t) is not None),
    ("store_detail", lambda t: bool(re.search(r"\bs(ben|mum|gur|hyd)\d\d\b", t))),
    ("extreme_nights", lambda t: not _has(t, "deliver\\w*", "which cit(y|ies)", "what cit(y|ies)", "night.?time", "contribution", "margin")
        and (_has(t, "store.?nights? (was|were|is|had) the (worst|best|busiest|quietest|most|least)",
                  "(best|worst|busiest|quietest|slowest|most profitable|least profitable) store.?nights?",
                  "(best|worst|busiest|quietest|slowest|most profitable|least profitable) nights?(?!.?time)(?! (contribution|cm|margin|orders?|deliver\\w*|economics))",
                  "(individual|single|one) store.?night", "(best|worst|busiest|quietest) single night", "single (best|worst|busiest) night", "store.?nights? (that )?(lost|made|earned|had) the (most|least|biggest|largest)",
                  "record night"))),
    ("best_store", lambda t: _has(t, "(best|top|most profitable|strongest|busiest) stores?", "closest to break.?even")
        and _has(t, "stores?")),
    ("losing_store_nights", lambda t: _has(t, "store.?nights?") and _has(t, "los\\w*", "negative", "unprofitable", "how many")),
    ("break_even", lambda t: _has(t, "break.?even", "breakeven", "orders (are )?needed", "need to break")
        and not _has(t, "below break.?even", "furthest", "gap")),
    ("stores", lambda t: _has(t, "stores?", "dark stores?", "investigate", "below break.?even")),
    ("explain_cm", lambda t: _has(t, "why")),
    ("on_time", lambda t: _has(t, "on.?time", "late", "delivery times?", "promise", "punctual", "minutes")),
    ("discount_fee", lambda t: _has(t, "discounts?", "delivery fees?", "fee revenue", "fees? collected", "coupons?")),
    ("refund_rate", lambda t: _has(t, "refunds?", "refunded")),
    ("aov", lambda t: _has(t, "aov", "order value", "basket", "average order", "order size")),
    ("night_share", lambda t: _has(t, "share", "percent(age)?", "%", "proportion") and _has(t, "night")),
    ("net_gmv", lambda t: _has(t, "gmv", "sales", "revenue")),
    ("worst_city", lambda t: not _has(t, "weeks?", "days?", "hours?", "bands?", "stores?", "months?", "dates?") and _has(t, "worst", "most negative", "loses? the most", "losing the most", "most unprofitable",
                                  "biggest loss", "least profitable", "lowest", "worst-performing", "bleeding")
        or (_has(t, "where", "which city") and _has(t, "los\\w*", "unprofitable", "worst"))),
    ("best_city", lambda t: not _has(t, "weeks?", "days?", "hours?", "bands?", "stores?", "months?", "dates?")
        and _has(t, "best", "most profitable", "least loss", "highest", "closest to break")),
    ("city_ranking", lambda t: _has(t, "rank\\w*", "compare (the )?cities", "each city", "by city", "city.?wise", "all cities",
                                    "cities")),
    ("night_vs_day", lambda t: _has(t, "night vs day", "day vs night", "than night", "than day", "than daytime",
                                    "daytime (delivery|orders?) (more|less)", "night (delivery|orders?) (more|less)", "night versus day", "compare night", "night and day", "differ",
                                    "cost structure", "order costs?( us)?",
                                    "costs? us", "cost breakdown", "what does (a|each|one) (night )?order cost")
        or _has(t, "costs? per (night |day )?order") and not _has(t, "rider\\w*", "packag\\w*", "store\\w*", "delivery costs?", "fixed")
        if not (_has(t, "rider\\w*", "packag\\w*") and not _has(t, "vs", "versus", "compare\\w*", "day", "daytime", "than", "differ\\w*")) else False),
    ("cm", lambda t: _has(t, "contribution margin", "cm", "margin", "profit\\w*", "unit economics", "lose money", "losing money",
                          "lose per", "loss per", "lost per", "per (night |day )?order")),
    ("orders", lambda t: _has(t, "how many orders", "orders", "order volume", "volume")),
]

FOLLOW_UP = re.compile(r"^(and |what about |how about |what if |same for |now |ok,? |then )|\b(its|their|that city|there|them|it)\b")


# ---------------------------------------------------------------- scenario routing layer
# Scenario questions are classified by WHICH LEVERS they name, then routed with a fixed precedence, so a question that
# names two levers can never be answered by a one-lever simulation:
#   1. fee + closures/transfers            -> combined_scenario (fee on)
#   2. closures + transfers, no fee        -> combined_scenario (fee off)
#   3. "close the least viable/weakest stores", no fee -> combined_scenario (fee off)
#   4. fee + a lever the fee simulation does not model (rider, store cost, hours) -> scenario_clarify
#   5. fee at an amount other than ₹25     -> fee_other
#   6. fee (with or without an extra demand %) -> fee_impact (the keyword rule already handles it)
#   7. "projected four-week CM under the scenario" with no scenario named -> scenario_compare
FEE_WORDS = ("₹ ?\\d+ (night )?(delivery )?fee", "(night )?delivery fee", "fee of ₹ ?\\d+", "charg\\w* ₹ ?\\d+", "charg\\w* (a |the )?(₹ ?\\d+ )?(night )?(delivery )?fee",
             "stop\\w* (offering |giving )?free (night )?delivery", "end\\w* free (night )?delivery", "(the|a) fee", "₹ ?25", "rs\\.? ?25")
CLOSE_WORDS = ("clos\\w* (the |down )?(\\w+ ){0,4}stores?", "clos\\w* (s(ben|mum|gur|hyd)\\d\\d)", "shut\\w* (\\w+ ){0,4}stores?", "least viable", "weakest (\\w+ ){0,2}stores",
               "worst (\\w+ ){0,2}stores", "pause\\w* (\\w+ ){0,3}stores", "consolidat\\w*", "closed stores?", "store closures?", "closing (\\w+ ){0,4}stores?")
TRANSFER_WORDS = ("transfer\\w*", "mov\\w* (their |the |its )?orders", "redirect\\w*", "reroute\\w*", "nearby stores?", "other stores?", "receiving stores?",
                  "orders (go|move|shift) to")


# Explicit "no change" instructions. They are removed before levers are detected, so "with no delivery fee change" can never
# switch the fee on, and they are reported back in the answer.
NO_FEE = (r"\b(no|without|with no|zero|never|not|don'?t|do not)( (a|any|the))?( (changes?|changing|change|increases?|increasing|increase|raise|raising|add|adding|charge|charging|introduce|introducing))?( (to|in|of))?( (a|any|the))? (night )?(delivery )?(fees?|charges?)( (change|changes|increase|increases))?\b",
          r"\b(keep|keeping|leave|leaving|hold|holding) (the )?(night )?(delivery )?(fees?|charges?) (unchanged|the same|as (it is|is|today|now)|constant)\b",
          r"\b(delivery )?(fees?|charges?) (unchanged|stays? (the )?same|as (it is|today|now)|kept (the )?same|held constant|constant|do(es)? not change|don'?t change)\b",
          r"\bfree (night )?delivery (continues|stays|unchanged|as (it is|today|now))\b")
NO_DEMAND = (r"\b(no|without|with no|zero|never|not|don'?t|do not)( (a|any|the))?( (changes?|changing))?( (to|in|of))?( (the|night))? (demand|orders?|order volume|volume)( (change|changes|reduction|drop|fall|loss|response))?\b",
             r"\b(keep|keeping|hold|holding) (the )?(demand|orders?|order volume|volume) (unchanged|the same|constant)\b",
             r"\b(demand|orders?|order volume|volume) (unchanged|stays? (the )?same|held constant|constant|do(es)? not change|don'?t change)\b",
             r"\b(night )?(demand|orders?|order volume|volume) (do(es)? not|don'?t|won'?t|will not) (fall|drop|change|decline|decrease)\b")


def strip_negations(t):
    """-> (text without the negated phrases, set of levers the question explicitly excludes)."""
    excl = set()
    for key, pats in (("fee", NO_FEE), ("demand", NO_DEMAND)):
        for pat in pats:
            if re.search(pat, t):
                excl.add(key)
                t = re.sub(pat, " ", t)
    return re.sub(r"\s+", " ", t).strip(), excl


def scenario_levers(t):
    t, excl = strip_negations(t)
    fee = _has(t, *FEE_WORDS) or bool(re.search(r"(₹|rs\.? ?)\d+ (night )?(delivery )?(fee|charge)|fee of (₹|rs\.? ?)\d+|charg\w* (a |an )?(₹|rs\.? ?)\d+|\bpa(y|ys|ying|id) (a |an )?(₹|rs\.? ?)\d+|(₹|rs\.? ?)25\b", t))
    close = _has(t, *CLOSE_WORDS)
    transfer = _has(t, *TRANSFER_WORDS)
    other = _has(t, "rider (costs?|pay|wages?)", "store(.?night)? costs?", "close at \\d", "shorter hours", "hours?") and not close
    m = re.search(r"₹ ?(\d+)|rs\.? ?(\d+)|(\d+) rupees?", t)
    amount = float(next(g for g in m.groups() if g)) if m else None
    return {"fee": fee, "close": close, "transfer": transfer, "other": other, "amount": amount, "excluded": excl}


BEST_SCENARIO_WORDS = ("best(.| )?performing scenarios?", "best (financial |performing )?(scenario|option|plan)", "highest projected (contribution|cm|margin|profit)",
                       "(scenario|option|plan) (with|that gives|giving) the (highest|best|most) (projected )?(contribution|cm|margin|profit)",
                       "which scenario (is best|performs best|is the best|gives the (highest|most|best))", "rank\\w* (the |all )?scenarios",
                       "most profitable scenario", "best of the scenarios", "under the best scenario", "compare (all |the )?scenarios")


def scenario_route(t):
    t = _dehyphen(t)
    if _has(t, *BEST_SCENARIO_WORDS):
        return "best_scenario"                               # compare scenario results, never historical city profitability
    lv = scenario_levers(t)
    if lv["fee"] and (lv["close"] or lv["transfer"]):
        return "combined_scenario"
    if lv["transfer"] and (lv["close"] or _has(t, "clos\\w*")):
        return "combined_scenario"
    if _has(t, "consolidat\\w*") and _has(t, "stores?"):
        return "combined_scenario"
    if (lv["close"] or _has(t, "clos\\w*", "shut\\w*")) and _has(t, "least viable", "weakest", "worst (\\w+ ){0,2}stores", "worst.?performing", "(lowest|poorest|weakest).?performing", "(bottom|lowest|poorest) (\\w+ ){0,2}stores", "exit.?candidates?", "stage 10 (\\w+ ){0,2}stores") and _has(t, "what if", "what happens", "if we", "simulat\\w*", "impact", "effect"):
        return "combined_scenario"
    if lv["fee"] and lv["other"] and _has(t, "rider", "store(.?night)? costs?"):
        w = _whatif(t) or {}
        if (lv["amount"] in (None, S.MEASURED_FEE)) and ({"rider", "store_cost"} & set(w)):
            return "whatif"                                  # fee + a cost lever with a %: one simulator run with both levers
        return "scenario_clarify"
    if lv["fee"] and lv["amount"] is not None and lv["amount"] != S.MEASURED_FEE and _has(t, "fee", "charg\\w*", "pa(y|ys|ying|id)"):
        return "fee_other"
    if _has(t, "selected scenario", "chosen scenario", "current(ly selected)? scenario", "active scenario", "scenario (i|i'?ve|we|you) (have )?(selected|chose|chosen|picked)",
            "simulator'?s? (scenario|selection|settings)", "scenario (in|on|from) the (decision )?simulator", "my scenario") \
            and not (lv["fee"] or lv["close"] or lv["transfer"]) and not _scenario_all(t):
        return "simulator_selection"
    hits = sorted(set(_scenario_all(t)))
    asks_projection = _has(t, "projected", "projection", "four.?week", "4.?week", "next (4 weeks|month)", "scenario")
    if asks_projection and len(hits) > 1:
        return "scenario_compare"                            # wording names genuinely different scenarios: list them and ask
    if asks_projection and len(hits) == 1 and not (lv["transfer"] or (lv["close"] and hits[0] not in (3, 4, 7, 9))) \
            and lv["amount"] in (None, S.MEASURED_FEE) and not _whatif(t):
        return "scenario"                                    # one clearly matching approved scenario: answer it directly
    named_scenario = lv["fee"] or lv["close"] or lv["transfer"] or _has(t, "combined plan", "close at \\d", "free delivery for everyone",
                                                                         "pause\\w*", "(one|two|three|1|2|3) stores? per city", "stop night delivery")
    if not named_scenario and _has(t, "projected", "four.?week", "4.?week", "next (4 weeks|month)") and _has(t, "contribution", "cm", "margin", "profit\\w*") \
            and _has(t, "selected scenario", "the scenario", "under (the|each|a|every) scenario", "scenarios?"):
        return "scenario_compare"
    return None


def parse(text, context=None):
    """Turn a question into a Query. `context` is the previous answer's context dict (for follow-ups)."""
    context = context or {}
    t = _norm(text)
    q = Query(text=text, cities=_cities(t), weeks=_weeks(t), band=_band(t), keep=_keep(t), month=_month(t))
    m = re.search(r"\bs(ben|mum|gur|hyd)(\d\d)\b", t)
    if m:
        q.store = f"S{m.group(1).upper()}{m.group(2)}"
    if _has(t, "free.?delivery (group|customers|users)", "treatment (group|customers)", "free group"):
        q.group = "free_delivery"
    elif _has(t, "control group", "paying group", "control customers"):
        q.group = "control"
    ts = re.sub(r"\b(per day|each day|day by day|a day|every day|day of (the )?week|days? of the week)\b", " ", t)
    if _has(ts, "day", "daytime", "by day") and not _has(ts, "night"):
        q.slot = "day"
    elif _has(ts, "night") and not _has(ts, "day", "daytime"):
        q.slot = "night"
    ti = re.sub(r"\bfree (night(time)? |late.?night )?deliver(y|ies)\b", "free delivery", t)
    ti = re.sub(r"\b(for |in |of )?(the )?(free.?delivery|treatment|control|paying) (group|customers)\b", " ", ti)
    for intent, test in RULES:
        if test(ti):
            q.intent = intent
            break
    if q.group and q.intent in (None, "orders") and _has(t, "order (more|less)", "more orders", "fewer orders", "buy more", "spend more",
                                                          "more often", "order (more )?often", "per (assigned )?(customer|user)"):
        q.intent = "experiment_lift"
    if q.intent is None and q.group:
        q.intent = "experiment_lift"                         # "did the free delivery group order more?"
    if q.intent in ("cm", "orders", "losing_store_nights") and _has(_norm(q.text), "(which|what) (\\w+ )?week\\b", "(best|worst|highest|lowest|busiest|quietest) (\\w+ )?week\\b(?! \\d)"):
        q.intent = None                                      # "worst week for CM" ranks weeks
    if q.intent in ("spillover", "night_vs_day") and _has(_norm(q.text), "faster", "slower", "quicker", "delivery times?", "deliver(ed)? (faster|slower|quicker)", "minutes", "speed"):
        q.intent = "night_vs_day"                            # delivery speed night vs day, not the spillover test
    t9 = _norm(q.text)
    if q.intent not in ("whatif", "scenario", "fee_impact") and _has(t9, "volume (problem|issue)", "cost (problem|issue)", "volume or (a )?cost", "cost or (a )?volume",
                                         "demand (problem|issue)", "too few orders", "not enough orders"):
        q.intent = "why_night_loses"
    if _has(t9, "(cost|costs|expense) (to|of) (run|running|operat\\w*|open\\w*) (one |a |each )?(night )?store", "run (one |a )?store for (one |a )night"):
        q.intent = "store_cost"
    if q.intent in ("hour_band", "band_ranking", "cm", None) and _single_hour(t9) is not None and not q.band and len(_bands_all(t9)) < 2:
        q.intent = "hour_detail"
    if _has(t9, "stores?") and re.search(r"(more than|over|above|at least|>) ?(\d{1,3}) ?(%|percent) of (the |their )?nights", t9):
        q.intent = "store_losing_share"
    if _has(t9, "stores?") and re.search(r"\d+ ?(%|percent)", t9) and _has(t9, "orders?", "demand", "volume") \
            and _has(t9, "increase\\w*", "rise\\w*", "rose", "grow\\w*", "more", "up", "higher", "boost\\w*") \
            and (_has(t9, "profitab\\w*", "break.?even", "contribution", "cm", "margin", "improve\\w*", "make money")
                 or (_has(t9, "every store", "each store", "all (the )?stores", "stores'? (night )?orders") and _has(t9, "what (happens|if)", "if"))):
        q.intent = "store_growth_sim"
    if q.intent in ("hour_band", "band_ranking", None) and len(_bands_all(_norm(q.text))) >= 2:
        q.intent = "band_ranking"                            # two named bands: compare them
    sc = scenario_route(t9)
    if sc:
        q.intent = sc
    if q.intent in ("fee_impact", "fee_other", "combined_scenario") and "fee" in strip_negations(t9)[1] and not scenario_levers(t9)["fee"]:
        if q.intent != "combined_scenario":
            q.intent = "whatif" if _whatif(t9) else None    # "rider costs fall 10%, no fee change": only the named levers
    if q.slot == "day" and q.intent in NIGHT_ONLY:
        q.intent = None                                      # a night-only template must never answer a daytime question
    follow = bool(FOLLOW_UP.search(t)) or len(t.split()) <= 4
    # A question that sets its own scope is not a follow-up: "which three stores ... close them" ranks across all cities.
    refers_back = bool(re.search(r"\b(there|that city|those stores|that store|its|their)\b", t))
    q.own_scope = bool(_has(t, "across (all |the |every )?(cities|stores|the network|the company)", "all (the |four )?cities", "every city",
                            "each city", "all (the )?stores", "every store", "network.?wide", "company.?wide", "overall", "in total")
                       or (re.search(r"\b(which|what|top|rank\w*) (\w+ ){0,2}(stores?|cit(y|ies))\b", t) and not refers_back))
    if q.own_scope or (len(t.split()) > 10 and not re.search(r"^(and |what about |how about |same for |then )", t) and not refers_back):
        follow = False
    if context and follow and q.intent in (None, "flip_point") and q.keep is None and context.get("intent") == "flip_point" \
            and re.search(r"\b(one|two|three|1|2|3)\b", t):
        q.intent, q.keep = "flip_point", NUMBERS[re.search(r"\b(one|two|three|1|2|3)\b", t).group(1)]
        q.from_context.append("question")
    if context and follow:
        if not q.cities and context.get("cities") and (q.intent or len(t.split()) <= 6):
            q.cities = list(context["cities"])
            q.from_context.append("city")
        if q.intent is None and (q.cities or q.weeks or q.band or q.group) and context.get("intent"):
            q.intent = context["intent"]                     # "what about Mumbai?" -> same question, new city
            q.from_context.append("question")
        if q.intent in CITY_SCOPED and not q.cities and context.get("cities"):
            q.cities = list(context["cities"])
            q.from_context.append("city")
    if context.get("generic") and follow and q.intent is None:
        q.prev = context["generic"]                          # "what about at night?" after a planner answer
        q.intent = "generic_query"
        q.from_context.append("question")
    if q.intent == "flip_point" and q.keep is None and context.get("keep") and follow:
        q.keep = context["keep"]
    if q.intent is None and q.cities and (len(t.split()) <= 3 or _has(t, "tell me about", "about", "how is", "how's", "overview",
                                                                       "summary", "summari[sz]e", "status")):
        q.reason = "city_only"
    elif q.intent is None:
        q.reason = "no_match"
    return q


NIGHT_ONLY = {"best_city", "worst_city", "city_ranking", "city_diagnosis", "cm", "break_even", "why_night_loses", "stores", "best_store",
              "store_ranking", "store_break_even", "city_break_even", "losing_store_nights", "extreme_nights", "explain_cm"}
CITY_SCOPED = {"stores", "flip_point", "explain_cm", "break_even", "cm", "hour_band", "losing_store_nights", "weekend",
               "aov", "refund_rate", "on_time", "orders", "night_vs_day", "forecast"}


# ============================================================================ helpers
def _period(q, default=(9, 16)):
    w0, w1 = q.weeks or default
    w0, w1 = max(1, w0), min(16, w1)
    d0, d1 = week_start(w0), week_start(w1) + pd.Timedelta(days=6)
    where = f"in {', '.join(q.cities)}, " if q.cities else ""
    if q.group:
        where = {"free_delivery": "free-delivery group, ", "control": "control group, "}[q.group] + where
    label = where + ("since launch, 28 Sep – 22 Nov 2026" if (w0, w1) == (9, 16) else
                     "all 16 weeks, 3 Aug – 22 Nov 2026" if (w0, w1) == (1, 16) else
                     (f"week {w0}, " if w0 == w1 else f"weeks {w0}–{w1}, ") + f"{d0:%d %b} – {d1:%d %b %Y}")
    return w0, w1, d0, d1, label


def _cities_of(q):
    return q.cities or list(D.CITIES)


def _groups_of(q):
    return [q.group] if q.group else list(D.GROUPS)


def _filters(q, used, label=None, ignored=None):
    """Applied filters for the audit, plus a plain note for every requested filter this source cannot apply."""
    f = {"cities": ", ".join(_cities_of(q)) if "city" in used else "all (fixed)",
         "period": label or "n/a", "group": {"free_delivery": "free delivery", "control": "control"}.get(q.group, "both")
         if "group" in used else "both (fixed)", "slot": q.slot or "night and day" if "slot" in used else "n/a",
         "hour band": BAND_LABEL.get(q.band, "all") if "band" in used else "n/a"}
    notes = []
    names = {"city": "city", "weeks": "week or date range", "group": "experiment group", "band": "hour band",
             "slot": "night/day choice", "store": "store"}
    asked = {"city": bool(q.cities), "weeks": q.weeks is not None, "group": q.group is not None,
             "band": q.band is not None, "store": q.store is not None}
    for k, on in asked.items():
        if on and k not in used:
            why = (ignored or {}).get(k, "this calculation's data source has no such split")
            notes.append(f"You asked about a specific {names[k]}, but this answer cannot be split that way: {why}. "
                         f"It is shown for the whole scope instead.")
    return f, notes


def _audit(qid, fn, filters, source, result):
    return {"query id": qid, "function": fn, "filters": filters, "source": source, "result": result,
            "validation": VALIDATION}


def _empty(q, what, label):
    return Answer(q, "observed", f"There are no {what} ({label}).",
                  notes=["Night delivery started on 28 September 2026 (week 9), so weeks 1–8 have no night orders."],
                  audit=_audit(q.intent, "-", {"period": label}, "data/public/", "empty"))


def _money(v, d=2):
    return inr(v, d)


# ============================================================================ calculations (one per intent)
def a_orders(q):
    w0, w1, d0, d1, label = _period(q, ((9, 16) if q.slot == "night" else (1, 16)) if q.weeks is None else q.weeks)
    slots = (q.slot,) if q.slot else ("night", "day")
    t = D.totals(D.daily(cities=_cities_of(q), d0=d0, d1=d1, slots=slots, groups=_groups_of(q)), "slot")
    tot = t["orders"].sum()
    if tot == 0:
        return _empty(q, f"{q.slot + ' ' if q.slot else ''}orders", label)
    f, notes = _filters(q, {"city", "weeks", "group", "slot"}, label)
    rows = [[s.title(), num(t.loc[s, "orders"])] for s in ("night", "day") if s in t.index] + [["<b>Total</b>", f"<b>{num(tot)}</b>"]]
    return Answer(q, "observed", f"<b>{num(tot)}</b> delivered {q.slot + ' ' if q.slot else ''}orders, {label}.", rows, ["", "Delivered orders"],
                  notes=notes + ["Delivered orders after cleaning: duplicates, test, refund and cancelled rows removed."],
                  next_questions=["What share of orders are night orders?", "Which city loses the most at night?"],
                  audit=_audit("orders_total", "data.totals(data.daily(...))", f, "data/public/orders_daily.csv", int(tot)),
                  context={"intent": "orders", "cities": q.cities})


def a_net_gmv(q):
    w0, w1, d0, d1, label = _period(q)
    slots = (q.slot,) if q.slot else ("night", "day")
    g = D.totals(D.daily(cities=_cities_of(q), d0=d0, d1=d1, slots=slots, groups=_groups_of(q)), "city")
    g = g.sort_values("net_gmv", ascending=False)
    f, notes = _filters(q, {"city", "weeks", "group", "slot"}, label)
    rows = [[f"{i}. {c}", inr(v)] for i, (c, v) in enumerate(g["net_gmv"].items(), 1)]
    top = g.index[0]
    head = (f"Net GMV {label}: <b>{inr(g['net_gmv'].sum())}</b>" if len(g) == 1 else
            f"<b>{top}</b> has the highest net GMV {label}: {inr(g['net_gmv'].iloc[0])}.")
    return Answer(q, "observed", head, rows, ["City", "Net GMV (GMV − refunds)"], notes=notes,
                  next_questions=["Which city loses the most at night?"],
                  audit=_audit("net_gmv_by_city", "data.totals(..., 'city')", f, "data/public/orders_daily.csv",
                               round(float(g["net_gmv"].sum()), 2)), context={"intent": "net_gmv", "cities": q.cities})


class _Early(Exception):
    """Carries a finished answer (e.g. "no rows") out of a helper."""
    def __init__(self, answer):
        super().__init__("early answer")
        self.answer = answer


def _slot_answer(q, col, fmt, qid, title, unit_note=""):
    w0, w1, d0, d1, label = _period(q)
    s = D.slot_totals(cities=_cities_of(q), d0=d0, d1=d1, groups=_groups_of(q))
    if not s.loc["night", "orders"] > 0 and q.slot != "day":
        raise _Early(_empty(q, "night orders", label))
    f, notes = _filters(q, {"city", "weeks", "group", "slot"}, label)
    rows = [["Night", fmt(s.loc["night", col])], ["Day", fmt(s.loc["day", col])]]
    if q.slot:
        rows = [r for r in rows if r[0].lower() == q.slot]
    return s, label, f, notes, rows


def a_aov(q):
    s, label, f, notes, rows = _slot_answer(q, "aov", lambda v: inr(v, 2), "aov", "")
    if _has(_norm(q.text), "median"):
        notes = list(notes) + ["You asked for the median. The published data is aggregated, so only the average order value can be "
                               "calculated; the median is not available."]
    return Answer(q, "observed", f"Average order value {label}: night <b>{inr(s.loc['night', 'aov'], 2)}</b>, "
                                 f"day <b>{inr(s.loc['day', 'aov'], 2)}</b>.", rows, ["", "GMV per order"], notes=notes,
                  why="Smaller night baskets earn less goods margin to cover the higher night rider cost and the fixed store cost.",
                  next_questions=["Why is night contribution margin negative?"],
                  audit=_audit("aov", "data.slot_totals(...)['aov']", f, "data/public/orders_daily.csv",
                               {"night": round(float(s.loc["night", "aov"]), 2), "day": round(float(s.loc["day", "aov"]), 2)}),
                  context={"intent": "aov", "cities": q.cities})


def a_refund_rate(q):
    r = _slot_answer(q, "refund_rate", lambda v: pct(v, 2), "refund_rate", "")
    if isinstance(r, Answer):
        return r
    s, label, f, notes, rows = r
    return Answer(q, "observed", f"Refund rate (refunded amount ÷ GMV) {label}: night <b>{pct(s.loc['night', 'refund_rate'], 2)}</b>, "
                                 f"day <b>{pct(s.loc['day', 'refund_rate'], 2)}</b>.", rows, ["", "Refunded ÷ GMV"],
                  notes=notes + ["The headline CM deducts 22% of each refund; the official formula deducts none."],
                  audit=_audit("refund_rate", "data.slot_totals(...)['refund_rate']", f, "data/public/orders_daily.csv",
                               {"night": round(float(s.loc["night", "refund_rate"]), 6)}), context={"intent": "refund_rate", "cities": q.cities})


def a_on_time(q):
    r = _slot_answer(q, "on_time_rate", lambda v: pct(v, 2), "on_time", "")
    if isinstance(r, Answer):
        return r
    s, label, f, notes, rows = r
    for row in rows:
        row[0] += " (15-minute promise)" if row[0] == "Night" else " (10-minute promise)"
    b = D.on_time_benchmark(cities=_cities_of(q), groups=_groups_of(q))
    rows.append(["Night delivered within a common 10 minutes (separate benchmark)", pct(b.loc["night", "within_10_rate"], 2)])
    if q.weeks and q.weeks != (9, 16):
        notes.append("The 10-minute benchmark row is always since launch: its file has no week split.")
    return Answer(q, "observed", f"On time against each slot's own promise, {label}: night <b>{pct(s.loc['night', 'on_time_rate'], 2)}</b>, "
                                 f"day <b>{pct(s.loc['day', 'on_time_rate'], 2)}</b>.", rows, ["", "Share of orders"],
                  notes=notes + ["Night orders have a 15-minute delivery promise; day orders have a 10-minute delivery promise. "
                                 "The 10-minute benchmark is a separate measure, not the approved on-time rate."],
                  audit=_audit("on_time", "data.slot_totals(...)['on_time_rate'] + data.on_time_benchmark()", f,
                               "data/public/orders_daily.csv; reports/ontime/on_time_benchmark.csv",
                               {"night": round(float(s.loc["night", "on_time_rate"]), 6)}), context={"intent": "on_time", "cities": q.cities})


def a_night_share(q):
    w0, w1, d0, d1, label = _period(q)
    s = D.slot_totals(cities=_cities_of(q), d0=d0, d1=d1, groups=_groups_of(q))
    tot = s["orders"].sum()
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    share = s.loc["night", "orders"] / tot if tot else 0
    return Answer(q, "observed", f"Night orders are <b>{pct(share, 2)}</b> of delivered orders {label} "
                                 f"({num(s.loc['night', 'orders'])} of {num(tot)}).", notes=notes,
                  audit=_audit("night_share", "data.slot_totals(...)", f, "data/public/orders_daily.csv", round(float(share), 6)),
                  context={"intent": "night_share", "cities": q.cities})


def a_cm(q):
    r = _slot_answer(q, "cm_per_order", _money, "cm", "")
    if isinstance(r, Answer):
        return r
    s, label, f, notes, _ = r
    rows = [["Night", _money(s.loc["night", "cm_official_per_order"]), _money(s.loc["night", "cm_per_order"]),
             inr(s.loc["night", "contribution_margin"], 0)],
            ["Day", _money(s.loc["day", "cm_official_per_order"]), _money(s.loc["day", "cm_per_order"]),
             inr(s.loc["day", "contribution_margin"], 0)]]
    if q.slot:
        rows = [x for x in rows if x[0].lower() == q.slot]
    n = s.loc["night"]
    yn = ""
    if _has(_norm(q.text), "(is|are|was|does|do) .{0,40}(profitable|make money|making money|in profit)"):
        both = (n["cm_per_order"] > 0, n["cm_official_per_order"] > 0)
        yn = ("<b>Yes.</b> " if all(both) else "<b>No.</b> " if not any(both) else "<b>Only on one formula.</b> ")
    return Answer(q, "observed", yn + f"Contribution margin per night order {label}: <b>{_money(n['cm_per_order'])}</b> after the 22% refund "
                                 f"loss ({_money(n['cm_official_per_order'])} on the official formula); day "
                                 f"{_money(s.loc['day', 'cm_per_order'])}.", rows,
                  ["", "CM per order, official", "CM per order, after refund loss", "Total CM"], notes=notes,
                  why="Night orders lose money mainly because each one carries a share of the flat ₹2,300 store-night cost.",
                  next_questions=["Why is night contribution margin negative?", "How many orders does a store need to break even?"],
                  audit=_audit("cm_per_order", "data.slot_totals(...)", f, "data/public/orders_daily.csv",
                               {"night_adj": round(float(n["cm_per_order"]), 4), "night_official": round(float(n["cm_official_per_order"]), 4)}),
                  context={"intent": "cm", "cities": q.cities})


def a_night_vs_day(q):
    w0, w1, d0, d1, label = _period(q)
    s = D.slot_totals(cities=_cities_of(q), d0=d0, d1=d1, groups=_groups_of(q))
    if not s.loc["night", "orders"] > 0:
        return _empty(q, "night orders", label)
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    spec = [("Delivered orders", "orders", num), ("Average order value", "aov", lambda v: inr(v, 2)),
            ("Rider cost per order", "rider_per_order", lambda v: inr(v, 2)),
            ("Store-night cost per order", "store_per_order", lambda v: inr(v, 2)),
            ("Refund rate", "refund_rate", lambda v: pct(v, 2)), ("CM per order (after refund loss)", "cm_per_order", _money),
            ("On time (own promise)", "on_time_rate", lambda v: pct(v, 1))]
    if _has(_norm(q.text), "faster", "slower", "quicker", "delivery times?", "minutes", "speed"):
        ot = D.on_time_benchmark(cities=_cities_of(q), groups=_groups_of(q))
        s = s.copy()
        s["avg_minutes"] = ot["avg_minutes"].reindex(s.index)
        spec.append(("Average delivery time (since launch)", "avg_minutes", lambda v: f"{v:.2f} min"))
        notes = notes + ["Delivery times are published for the whole period since launch (by city and group), so a week filter does not "
                         "apply to them. Promises differ: 15 minutes at night, 10 by day."]
    rows = [[lab, fn(s.loc["night", c]), fn(s.loc["day", c])] for lab, c, fn in spec]
    nd, dd = s.loc["night", "cm_per_order"], s.loc["day", "cm_per_order"]
    better = "Day" if dd > nd else "Night"
    t_ = _norm(q.text)
    lead = ""
    for lab, c, fn in spec:
        w = {"orders": "how many orders|number of orders|order volume", "aov": "aov|order value|basket", "rider_per_order": "rider\\w*",
             "store_per_order": "store.?(night )?costs?", "refund_rate": "refund\\w*", "on_time_rate": "on.?time|late",
             "avg_minutes": "faster|slower|quicker|delivery times?|minutes|speed"}.get(c)
        if w and _has(t_, f"({w})"):
            lead += f"{lab}: night <b>{fn(s.loc['night', c])}</b> vs day <b>{fn(s.loc['day', c])}</b>. "
    if _has(t_, "gap", "difference", "how much (more|less|better|worse)"):
        lead += f"Gap in CM per order: <b>{inr(abs(round(dd, 2) - round(nd, 2)), 2)}</b> ({_money(dd)} day vs {_money(nd)} night). "
    return Answer(q, "observed", lead + f"{better} delivery is more profitable, {label}: day orders earn <b>{_money(dd)}</b> each and night "
                                 f"orders <b>{_money(nd)}</b> (CM per order after the refund adjustment). Smaller night baskets, a higher "
                                 f"night rider cost and the fixed ₹2,300 store-night cost explain the gap.", rows, ["", "Night", "Day"],
                  notes=notes + ["On time: 15-minute promise at night, 10-minute by day."],
                  audit=_audit("night_vs_day", "data.slot_totals(...)", f, "data/public/orders_daily.csv", "table"),
                  context={"intent": "night_vs_day", "cities": q.cities})


def _night_city(q):
    w0, w1, d0, d1, label = _period(q)
    g = D.totals(D.daily(cities=_cities_of(q), d0=d0, d1=d1, slots=("night",), groups=_groups_of(q)), "city")
    return g[g["orders"] > 0], label


def a_worst_city(q, best=False):
    g, label = _night_city(q)
    if g.empty:
        return _empty(q, "night orders", label)
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    per = g.sort_values("cm_per_order", ascending=not best)
    tot = g.sort_values("contribution_margin", ascending=not best)
    p, t = per.index[0], tot.index[0]
    rows = [[c, _money(r.cm_official_per_order), _money(r.cm_per_order), inr(r.contribution_margin, 0), num(r.orders)]
            for c, r in per.iterrows()]
    if best:
        head = (f"<b>{p}</b> is closest to break-even at night {label}: {_money(per.cm_per_order.iloc[0])} per night order "
                f"and {inr(per.contribution_margin.iloc[0], 0)} in total.")
    elif p != t and _has(_norm(q.text), "total", "largest (night )?loss", "biggest (night )?loss", "most money", "in rupees", "overall loss"):
        head = (f"<b>Largest total night loss: {t}</b> ({inr(tot.contribution_margin.iloc[0], 0)}) {label}, because it has more night orders. "
                f"Per order, {p} is worse ({_money(per.cm_per_order.iloc[0])} after refund loss vs {_money(g.loc[t, 'cm_per_order'])} for {t}).")
    elif p == t:
        head = f"<b>{p}</b> is worst at night {label} on both measures: {_money(per.cm_per_order.iloc[0])} per order and {inr(tot.contribution_margin.iloc[0], 0)} in total."
    else:
        head = (f"It depends on the measure. <b>Lowest CM per night order: {p}</b> ({_money(per.cm_per_order.iloc[0])} after "
                f"refund loss, {_money(per.cm_official_per_order.iloc[0])} official). <b>Largest total night loss: {t}</b> "
                f"({inr(tot.contribution_margin.iloc[0], 0)}, because it has more night orders).")
    fig = _bar_chart(per.index, per.cm_per_order, "CM per night order (after refund loss)")
    city = p if best else p
    return Answer(q, "observed", head, rows, ["City", "CM / order, official", "CM / order, after refund loss", "Total night CM", "Night orders"],
                  chart=fig, notes=notes + ([] if best else [f"Follow-up questions will use {p} (lowest CM per night order)."]),
                  why="Every city earns a positive margin before the store cost; the loss comes from the ₹2,300 each store "
                      "costs per night, spread over too few orders.",
                  next_questions=[f"Why is {city}'s night contribution margin negative?", f"Which {city} stores are furthest below break-even?",
                                  f"What is the Flip Point for {city}?"],
                  audit=_audit("best_city" if best else "worst_city", "data.totals(night, by city)", f, "data/public/orders_daily.csv",
                               {"per_order": p, "total": t}),
                  context={"intent": "best_city" if best else "worst_city", "cities": [p]})


def a_city_ranking(q):
    g, label = _night_city(q)
    if g.empty:
        return _empty(q, "night orders", label)
    w0, w1, d0, d1, _ = _period(q)
    sn = D.store_nights(cities=list(g.index), d0=d0, d1=d1)
    be = sn.groupby("city").apply(lambda x: D.STORE_NIGHT_COST / (x.margin_before_store_cost.sum() / x.orders.sum()), include_groups=False)
    avg = sn.groupby("city").orders.mean()
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    if q.group:
        notes.append("Break-even and orders per store-night use both groups: store-nights have no experiment split.")
    g = g.sort_values("cm_per_order", ascending=False)
    rows = [[f"{i}. {c}", num(r.orders), _money(r.cm_per_order), inr(r.contribution_margin, 0), f"{avg[c]:.1f}", f"{be[c]:.1f}"]
            for i, (c, r) in enumerate(g.iterrows(), 1)]
    losers = [c for c in g.index if g.loc[c, "contribution_margin"] < 0]
    lead = ""
    if _has(_norm(q.text), "los\\w*", "lose", "loss\\w*", "unprofitable", "negative", "in the red"):
        lead = ((f"<b>{'All ' + str(len(g)) if len(losers) == len(g) else str(len(losers)) + ' of ' + str(len(g))} cities lose money at night</b>: "
                 + "; ".join(f"{c} {inr(g.loc[c, 'contribution_margin'], 0)} ({_money(g.loc[c, 'cm_per_order'])}/order)" for c in losers) + ". ")
                if losers else "<b>No city loses money at night.</b> ")
    return Answer(q, "observed", lead + f"Night profitability by city, {label}, best first. "
                  + ("No city reaches break-even." if losers else ""),
                  rows, ["City", "Night orders", "CM / order", "Total night CM", "Orders per store-night", "Break-even"], notes=notes,
                  next_questions=["Which city loses the most at night?"],
                  audit=_audit("city_ranking", "data.totals(night, by city) + data.store_nights()", f,
                               "data/public/orders_daily.csv; data/public/store_nights.csv", list(g.index)),
                  context={"intent": "city_ranking", "cities": q.cities})


def a_break_even(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "a store serves both groups, so store-nights have no experiment split"})
    rows = []
    for c, x in sn.groupby("city"):
        m = x.margin_before_store_cost.sum() / x.orders.sum()
        rows.append([c, _money(m), f"{D.STORE_NIGHT_COST / m:.1f}", f"{x.orders.mean():.1f}", f"{x.orders.max():.0f}"])
    rows.sort(key=lambda r: D.CITIES.index(r[0]))
    m = sn.margin_before_store_cost.sum() / sn.orders.sum()
    be = D.STORE_NIGHT_COST / m
    return Answer(q, "observed", f"A night store needs about <b>{be:.1f} orders a night</b> to break even {label}; the average "
                                 f"store-night had <b>{sn.orders.mean():.1f}</b>.", rows,
                  ["City", "Margin per order before store cost", "Break-even orders per store-night", "Average orders", "Busiest night"],
                  notes=notes + [f"Break-even = ₹2,300 store-night cost ÷ margin per order before that cost ({_money(m)})."],
                  why="The store cost is fixed per night, so only more orders per open store can close the gap.",
                  next_questions=["Which stores are furthest below break-even?", "What is the Flip Point for Mumbai?"],
                  audit=_audit("break_even", "data.store_nights(): 2300 / margin_before_store_cost per order", f,
                               "data/public/store_nights.csv", round(be, 2)), context={"intent": "break_even", "cities": q.cities})


def a_explain_cm(q):
    w0, w1, d0, d1, label = _period(q)
    cities = _cities_of(q)
    s = D.totals(D.daily(cities=cities, d0=d0, d1=d1, slots=("night",), groups=_groups_of(q)))
    if not s["orders"].iloc[0] > 0:
        return _empty(q, "night orders", label)
    r = s.iloc[0]
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    who = cities[0] if len(cities) == 1 else "Across all cities, the"
    rows = [["Net revenue (goods margin + fee)", _money(r.net_revenue_per_order)], ["Rider", _money(-r.rider_per_order)],
            ["Packaging", _money(-r.packaging_per_order)], ["Refund loss (22%)", _money(-r.refund_loss_per_order)],
            ["<b>Margin before store cost</b>", f"<b>{_money(r.margin_before_store_per_order)}</b>"],
            ["Store-night cost share", _money(-r.store_per_order)], ["<b>Contribution margin</b>", f"<b>{_money(r.cm_per_order)}</b>"]]
    sign = "negative" if r.cm_per_order < 0 else "positive"
    head = (f"{who}'s night CM per order is {sign} ({_money(r.cm_per_order)}, {label}). Each night order earns "
            f"<b>{_money(r.margin_before_store_per_order)}</b> before the store cost, but carries <b>{_money(r.store_per_order)}</b> "
            f"of it.")
    return Answer(q, "observed", head, rows, ["Per night order", "₹"], notes=notes,
                  why="The fix is density (more orders per open store) or fewer store-nights, not cheaper orders: "
                      "the margin before store cost is already positive.",
                  next_questions=[f"Which {who if who != 'All cities' else ''} stores are furthest below break-even?".replace("  ", " "),
                                  f"What is the Flip Point for {cities[0] if len(cities) == 1 else 'Mumbai'}?"],
                  audit=_audit("explain_cm", "data.totals(night) per-order bridge", f, "data/public/orders_daily.csv",
                               round(float(r.cm_per_order), 4)), context={"intent": "explain_cm", "cities": q.cities})


def a_why_night_loses(q):
    """Why night loses money although each order earns a margin before the store cost: the store-night density story,
    every figure read from the public order and store-night tables with the approved definitions."""
    w0, w1, d0, d1, label = _period(q)
    cities = _cities_of(q)
    s = D.slot_totals(cities=cities, d0=d0, d1=d1, groups=_groups_of(q))
    sn = D.store_nights(cities=cities, d0=d0, d1=d1)
    if not s.loc["night", "orders"] > 0 or sn.empty:
        return _empty(q, "night orders", label)
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    if q.group:
        notes.append("Store-night figures (losing nights, orders per store-night, break-even) use both groups: a store serves both.")
    n, d = s.loc["night"], s.loc["day"]
    m = sn.margin_before_store_cost.sum() / sn.orders.sum()
    be = D.STORE_NIGHT_COST / m
    per_city = [D.STORE_NIGHT_COST / (x.margin_before_store_cost.sum() / x.orders.sum()) for _, x in sn.groupby("city")]
    lose, total = int((sn.contribution_margin < 0).sum()), len(sn)
    avg = sn.orders.mean()
    rng = f"{min(per_city):.0f}–{max(per_city):.0f}" if len(per_city) > 1 else f"{be:.0f}"
    where = f"in {cities[0]} " if len(cities) == 1 else ""
    head = (f"Night delivery {where}loses money mainly because there are too few orders per store to cover the fixed store cost. "
            f"Each night-enabled store costs <b>{inr(D.STORE_NIGHT_COST)} per night</b>. A night order earns "
            f"<b>{_money(n.margin_before_store_per_order)}</b> before that cost, but the average store-night handled only "
            f"<b>{avg:.1f} orders</b>, against about <b>{rng}</b> needed to break even ({be:.1f} overall). Result, {label}: "
            f"night CM <b>{_money(n.cm_per_order)}</b> per order after the refund adjustment, versus day "
            f"<b>{_money(d.cm_per_order)}</b>; total night loss <b>{lakh_text(n.contribution_margin)}</b>; "
            f"<b>{lose} of {total}</b> store-nights lost money. The issue is order density per store, not a lack of demand "
            f"or a loss on each order.")
    rows = [["Night CM per order, after 22% refund loss (headline)", _money(n.cm_per_order)],
            ["Night CM per order, official formula", _money(n.cm_official_per_order)],
            ["Day CM per order, after refund loss", _money(d.cm_per_order)],
            ["Night margin per order before the store cost", _money(n.margin_before_store_per_order)],
            ["Store-night cost carried by each night order", _money(-n.store_per_order)],
            ["Total night CM", inr(n.contribution_margin, 0)],
            ["Fixed cost per store-night (cost sheet)", inr(D.STORE_NIGHT_COST)],
            ["Average orders per store-night", f"{avg:.1f}"],
            ["Break-even orders per store-night", f"{be:.1f} (cities {rng})"],
            ["Loss-making store-nights", f"{lose} of {total} ({pct(lose / total, 1)})"]]
    return Answer(q, "observed", head, rows, ["Metric", "Value"],
                  chart=_bar_chart(["Margin before<br>store cost", "Store cost<br>per order", "Night CM<br>per order", "Day CM<br>per order"],
                                   [n.margin_before_store_per_order, -n.store_per_order, n.cm_per_order, d.cm_per_order], "₹ per order"),
                  notes=notes + ["Every figure is calculated from data/public/orders_daily.csv and store_nights.csv with the approved "
                                 "definitions (CM = net revenue − rider − ₹7 packaging − store-night share − 22% of refunds). "
                                 "Since launch these equal the verified Stage 4 and Stage 5 results."],
                  why="Fixing night economics means more orders per open store (or fewer store-nights), not cheaper individual orders.",
                  next_questions=["Which city loses the most at night?", "What is the Flip Point for Mumbai?",
                                  "What if we stop free delivery?"],
                  audit=_audit("why_night_loses", "data.slot_totals() + data.store_nights(): density decomposition", f,
                               "data/public/orders_daily.csv; data/public/store_nights.csv",
                               {"night_cm": round(float(n.cm_per_order), 4), "day_cm": round(float(d.cm_per_order), 4),
                                "night_total": round(float(n.contribution_margin), 2), "losing": lose, "store_nights": total,
                                "avg_orders": round(float(avg), 2), "break_even": round(float(be), 2)}),
                  context={"intent": "why_night_loses", "cities": q.cities})


def lakh_text(v):
    from theme import lakh
    return lakh(v)


def a_hour_band(q):
    w0, w1, d0, d1, label = _period(q)
    h = D.hourly(cities=_cities_of(q), w0=w0, w1=w1)
    f, notes = _filters(q, {"city", "weeks", "band"}, label,
                        {"group": "the public hourly file has no experiment-group split (it would create cells under 10 orders)"})
    rows, data = [], []
    for k, (a, b) in BANDS.items():
        x = h[(h.hour >= a) & (h.hour < b)]
        o = x.orders.sum()
        if o == 0:
            rows.append([BAND_LABEL[k], "0", "–", "–", "–"])
            continue
        cm = x.contribution_margin.sum()
        rows.append([BAND_LABEL[k], num(o), _money((x.contribution_margin + x.store_night_cost).sum() / o),
                     _money(cm / o), inr(cm, 0)])
        data.append((k, o, cm / o, cm))
    if not data:
        return _empty(q, "orders", label)
    worst = min(data, key=lambda d: d[2])
    if q.band:
        sel = next((d for d in data if d[0] == q.band), None)
        head = (f"{BAND_LABEL[q.band]} IST, {label}: " + (f"<b>{num(sel[1])}</b> orders, CM <b>{_money(sel[2])}</b> per order, "
                f"{inr(sel[3], 0)} in total." if sel else "no orders."))
    else:
        head = (f"The least profitable hour band {label} is <b>{BAND_LABEL[worst[0]]} IST</b> at {_money(worst[2])} per order "
                f"({inr(worst[3], 0)} in total).")
    fig = _bar_chart([BAND_LABEL[d[0]] for d in data], [d[2] for d in data], "CM per order")
    return Answer(q, "observed", head, rows, ["Hour band (IST)", "Orders", "Margin / order before store cost", "CM / order", "Total CM"],
                  chart=fig, notes=notes + ["Bands use the hour the order was placed (IST). There are no orders between 04:00 and 06:00. "
                                            "The store-night cost falls only on night hours (00–04)."],
                  why="Under the approved method every order in a store-night carries the same share of the ₹2,300, so "
                      "differences between night bands come from basket size, fees and refunds. Closing earlier does not "
                      "remove the fixed cost (cost sheet), which is why shorter hours made the loss worse in the simulator.",
                  next_questions=["What is the Flip Point for Mumbai?", "Which city loses the most at night?"],
                  audit=_audit("hour_band", "data.hourly(): sum by band", f, "data/public/orders_hourly.csv", worst[0]),
                  context={"intent": "hour_band", "cities": q.cities})


def _store_table(sn):
    g = sn.groupby(["store_id", "city"]).agg(nights=("orders", "size"), orders=("orders", "sum"),
                                              cm=("contribution_margin", "sum"), margin=("margin_before_store_cost", "sum"),
                                              losing=("contribution_margin", lambda v: int((v < 0).sum()))).reset_index()
    g["avg"] = g.orders / g.nights
    g["be"] = D.STORE_NIGHT_COST / (g.margin / g.orders)
    g["gap"] = g.be - g.avg
    return g


def a_stores(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "a store serves both groups, so store-nights have no experiment split"})
    g = _store_table(sn).sort_values("gap", ascending=False)
    rows = [[r.store_id, r.city, f"{r.avg:.1f}", f"{r.be:.1f}", f"{r.gap:.1f}", f"{r.losing} of {r.nights}", _money(r.cm, 0)]
            for r in g.itertuples()]
    top = g.iloc[0]
    return Answer(q, "observed", f"Furthest below break-even, {label}: <b>{top.store_id}</b> ({top.city}), "
                                 f"{top.avg:.1f} orders a night against {top.be:.1f} needed, {top.gap:.1f} short.", rows,
                  ["Store", "City", "Orders per night", "Break-even", "Gap", "Losing nights", "Night CM"],
                  chart=_bar_chart(list(g.store_id[::-1]), list(g.gap[::-1]), "Orders short of break-even per night", horizontal=True),
                  notes=notes + ["Stores are sorted by the gap between their break-even and their actual orders per night."],
                  why="These are the stores where a closure or a demand push changes the most.",
                  next_questions=[f"What if we keep only one store in {top.city}?", f"How did {top.store_id} do night by night?"],
                  audit=_audit("stores_gap", "data.store_nights(): per-store gap to break-even", f, "data/public/store_nights.csv",
                               top.store_id), context={"intent": "stores", "cities": q.cities or [top.city], "store": top.store_id})


def a_store_detail(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(d0=d0, d1=d1)
    x = sn[sn.store_id == q.store]
    if x.empty:
        return Answer(q, "unsupported", f"There is no night store called {q.store}.", notes=["Stores are SBEN00–03, SMUM00–03, SGUR00–03 and SHYD00–03."],
                      audit=_audit("store_detail", "-", {"store": q.store}, "data/public/store_nights.csv", "not found"))
    f, notes = _filters(q, {"weeks", "store"}, label, {"group": "a store serves both groups", "city": "the store fixes the city"})
    r = _store_table(x).iloc[0]
    t_ = _norm(q.text)
    if _has(t_, "refund\\w*"):
        notes = list(notes) + [f"Refund rate (refunded ÷ GMV) is not published per store (the store-night file has no GMV). What it does have: "
                               f"refunds cost {q.store} {inr(x.refund_margin_loss.sum() / x.orders.sum(), 2)} of CM per night order (22% of refunds), "
                               f"{inr(x.refund_margin_loss.sum(), 0)} in total."]
    elif _has(t_, "on.?time", "late", "delivery times?", "minutes", "aov", "order value", "basket", "gmv", "discount\\w*", "fees?"):
        notes = list(notes) + ["That measure is not published per store (only orders, revenue, costs and CM per store-night are), so it is "
                               "shown for the store's whole city in the city answers instead."]
    rows = [["Nights", num(r.nights)], ["Orders per night", f"{r.avg:.1f} (busiest {x.orders.max()})"],
            ["Break-even orders per night", f"{r.be:.1f}"], ["Losing nights", f"{r.losing} of {r.nights}"],
            ["Night CM", _money(r.cm, 0)]]
    import plotly.graph_objects as go
    fig = go.Figure(go.Bar(x=x.date, y=x.contribution_margin, marker_color=["#B4473A" if v < 0 else "#1F5C4F" for v in x.contribution_margin],
                           hovertemplate="%{x}<br>CM ₹%{y:,.0f}<extra></extra>"))
    fig.update_layout(yaxis=dict(title="CM per night", tickprefix="₹"))
    lead = ""
    if _has(t_, "refund\\w*"):
        lead = (f"The refund rate is not published per store. Refunds cost {q.store} <b>{inr(x.refund_margin_loss.sum() / x.orders.sum(), 2)}</b> "
                f"of CM per night order ({inr(x.refund_margin_loss.sum(), 0)} in total, 22% of refunds). ")
    return Answer(q, "observed", lead + f"<b>{q.store}</b> ({r.city}), {label}: {r.avg:.1f} orders a night against {r.be:.1f} needed; "
                                 f"it lost money on {r.losing} of {r.nights} nights.", rows, ["", ""], chart=fig, notes=notes,
                  next_questions=[f"What is the Flip Point for {r.city}?"],
                  audit=_audit("store_detail", "data.store_nights() for one store", f, "data/public/store_nights.csv", q.store),
                  context={"intent": "store_detail", "cities": [r.city], "store": q.store})


def a_losing_store_nights(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "a store serves both groups, so store-nights have no experiment split"})
    lose = int((sn.contribution_margin < 0).sum())
    rows = [[c, f"{int((x.contribution_margin < 0).sum())} of {len(x)}", pct((x.contribution_margin < 0).mean(), 1)]
            for c, x in sn.groupby("city")]
    rows.sort(key=lambda r: D.CITIES.index(r[0]))
    _prof = _has(_norm(q.text), "profit\\w*", "made money", "make money", "positive", "in the black", "broke even")
    _count = _has(_norm(q.text), "how many store.?nights (did|does|do|were|are|have|has)") and not _prof and not _has(_norm(q.text), "los\\w*", "negative", "unprofitable")
    if _count:
        stores = sn.store_id.nunique()
        return Answer(q, "observed", f"<b>{len(sn)}</b> store-nights {label} ({stores} stores × {sn.date.nunique()} nights); "
                                     f"{lose} of them lost money ({pct(lose / len(sn), 1)}).", rows, ["City", "Losing store-nights", "Share"],
                      notes=notes, audit=_audit("losing_store_nights", "data.store_nights(): count", f, "data/public/store_nights.csv",
                                                {"store_nights": len(sn), "losing": lose}), context={"intent": "losing_store_nights", "cities": q.cities})
    return Answer(q, "observed", (f"<b>{len(sn) - lose} of {len(sn)}</b> store-nights made a profit {label} ({pct(1 - lose / len(sn), 1)}); "
                                  f"{lose} lost money." if _prof else
                                  f"<b>{lose} of {len(sn)}</b> store-nights lost money {label} ({pct(lose / len(sn), 1)})."),
                  rows, ["City", "Losing store-nights", "Share"], notes=notes,
                  next_questions=["How many orders does a store need to break even?"],
                  audit=_audit("losing_store_nights", "data.store_nights(): count CM < 0", f, "data/public/store_nights.csv",
                               {"losing": lose, "total": len(sn)}), context={"intent": "losing_store_nights", "cities": q.cities})


def _whole_dataset_notes(q, what):
    t = _norm(q.text)
    asked = [n for n, on in (("city", q.cities or _has(t, "by city", "per city", "each city", "city.?wise", "across cities")),
                             ("week range", q.weeks or _has(t, "by week", "per week", "each week", "weekly")),
                             ("experiment group", q.group or _has(t, "by group", "each group", "by experiment group"))) if on]
    if not asked:
        return []
    return [f"You asked about a specific {' and '.join(asked)}. {what} is only available for the whole dataset: "
            "breakdowns need customer-level data, which is not public, and their definitions are not yet approved. "
            "The answer below is for all cities, since launch."]


def a_repeat_rate(q):
    a = D.report(5, "answer_table").set_index("question").loc["q08"]
    rw = D.report(7, "repeat_windows")
    off = D.report(5, "sql_vs_python").set_index("value")["sql"]
    rows = [["Night customers since launch", num(off["night_customers"])],
            ["Placed 2 or more night orders", num(off["repeat_customers"])],
            ["<b>Night repeat rate</b>", f"<b>{pct(off['repeat_rate_pct'] / 100, 2)}</b>"]]
    rows += [[f"Repeated within {int(r.window_days)} days of first night order", pct(r.repeat_rate, 1)] for r in rw.itertuples()]
    return Answer(q, "observed", f"<b>{pct(off['repeat_rate_pct'] / 100, 2)}</b> of night customers placed two or more night orders "
                                 f"since launch ({num(off['repeat_customers'])} of {num(off['night_customers'])}).", rows, ["", "Value"],
                  notes=_whole_dataset_notes(q, "The repeat rate") +
                  [f"Definition (unchanged): {a.definition}", "Later first-timers had less time to repeat (right-censored)."],
                  next_questions=["Which customers repeat at night?", "Do night users also order more during the day?"],
                  audit=_audit("repeat_rate", "verified Stage 5 answer q08 + Stage 7 repeat windows", {"scope": "whole dataset"},
                               "reports/stage5/sql_vs_python.csv; reports/stage7/repeat_windows.csv", round(float(off["repeat_rate_pct"]), 4)),
                  context={"intent": "repeat_rate"})


def a_segments(q):
    s = D.report(7, "segments")
    s = s[s.segment != "0 never-night"]
    pr = D.report(7, "pooled_return_rate")
    rows = [[r.segment[2:].title(), num(r.customers), pct(r.share_of_night_customers, 1), pct(r.share_of_night_orders, 1),
             f"{r.night_orders_per_customer:.1f}"] for r in s.itertuples()]
    return Answer(q, "observed", f"Regulars (4+ night orders) are {pct(s.iloc[-1].share_of_night_customers, 0)} of night customers but place "
                                 f"{pct(s.iloc[-1].share_of_night_orders, 0)} of night orders. About {pct(pr.pooled_active_share.mean(), 0)} "
                                 "of night customers are active again in any later week.", rows,
                  ["Segment", "Customers", "Share of night customers", "Share of night orders", "Night orders each"],
                  notes=_whole_dataset_notes(q, "Customer segmentation") +
                  ["Segments: one-time = 1 night order, occasional = 2–3, regular = 4+ (Stage 7, since launch)."],
                  next_questions=["Do night users also order more during the day?"],
                  audit=_audit("segments", "verified Stage 7 segments", {"scope": "whole dataset"},
                               "reports/stage7/segments.csv; reports/stage7/pooled_return_rate.csv", list(s.customers)),
                  context={"intent": "segments"})


def a_spillover(q):
    sp = D.report(7, "spillover_tests").set_index("test")
    r = sp.loc["Change in day orders per week, post minus pre (DiD)"]
    pre = sp.loc["Pre-launch day orders per week (selection check)"]
    rows = [["Change in day orders per week after launch, night vs never-night customers",
             f"{signed(r.difference, 4)} (95% CI {signed(r.ci_low, 4)} to {signed(r.ci_high, 4)})", f"{r.p_value:.3f}"],
            ["Day orders per week before launch (night vs never-night)", f"{pre.night_customers:.3f} vs {pre.never_night:.3f}",
             f"{pre.p_value:.2f}"]]
    return Answer(q, "association", "No. Night customers' day ordering did not measurably change after night delivery launched, "
                                    f"compared with customers who never ordered at night ({signed(r.difference, 4)} orders a week, p = {r.p_value:.2f}).",
                  rows, ["Test", "Result", "p-value"],
                  notes=_whole_dataset_notes(q, "The spillover test") +
                  ["This is an observed association (difference-in-differences on customers who chose to order at night), not an "
                   "experiment: it cannot prove cause and effect. The two groups ordered the same by day before launch, which supports "
                   "the comparison."],
                  next_questions=["Did free delivery increase night orders?"],
                  audit=_audit("spillover", "verified Stage 7 DiD test", {"scope": "whole dataset"}, "reports/stage7/spillover_tests.csv",
                               round(float(r.difference), 6)), context={"intent": "spillover"})


def _exp_notes(q):
    return _whole_dataset_notes(q, "The experiment analysis") if (q.cities or q.weeks) else []


def a_experiment_lift(q):
    e = D.effect("Night orders per assigned user")
    c = D.effect("Night conversion (>= 1 night order)")
    rows = [["Night orders per assigned user", f"{e['free_delivery']:.4f}", f"{e['control']:.4f}",
             f"{pct(e['relative_lift'], 1, sign=True)} ({pct(e['lift_ci_low'], 1)} to {pct(e['lift_ci_high'], 1)})"],
            ["Share who ordered at night at least once", pct(c["free_delivery"], 2), pct(c["control"], 2),
             f"{pct(c['relative_lift'], 1, sign=True)} (not significant, p = {c['p_value']:.2f})"]]
    t_ = _norm(q.text)
    head = (("Yes, free" if re.match(r"(did|does|do|was|is|has|have|were|can)\b", t_) else "Free") + f" delivery raised night orders per assigned customer by <b>{pct(e['relative_lift'], 1)}</b> "
            f"(95% CI {pct(e['lift_ci_low'], 1)} to {pct(e['lift_ci_high'], 1)}), but it did not bring in more night customers.")
    if _has(t_, "new (night )?customers?", "acquir\\w*", "acquisition", "bring in", "brought in", "attract\\w*", "more customers"):
        head = (f"<b>No.</b> The share of assigned customers who ordered at night at least once was {pct(c['free_delivery'], 2)} with free "
                f"delivery vs {pct(c['control'], 2)} in control (not significant, p = {c['p_value']:.2f}). What it did raise was frequency: "
                f"night orders per assigned customer +{pct(e['relative_lift'], 1)} (95% CI {pct(e['lift_ci_low'], 1)} to {pct(e['lift_ci_high'], 1)}).")
    elif _has(t_, "per (assigned )?customer", "per user", "each customer"):
        head = (f"Night orders per assigned customer: free delivery <b>{e['free_delivery']:.4f}</b> vs control <b>{e['control']:.4f}</b>, "
                f"a lift of <b>{pct(e['relative_lift'], 1, sign=True)}</b> (95% CI {pct(e['lift_ci_low'], 1)} to {pct(e['lift_ci_high'], 1)}). "
                "It did not bring in more night customers.")
    return Answer(q, "observed", head, rows, ["Metric", "Free delivery", "Control (₹25)", "Lift (95% CI)"],
                  notes=_exp_notes(q) + ["Randomised experiment, so this is a causal effect. Intention-to-treat, since launch."],
                  why="More orders is not the same as more money: the next question is whether the lift paid for the fees given up.",
                  next_questions=["Did free delivery pay for itself?", "Was the treatment effect statistically significant?",
                                  "How did the free delivery effect change week by week?"],
                  audit=_audit("experiment_lift", "verified Stage 6 effects", {"scope": "experiment, since launch"},
                               "reports/stage6/effects.csv", round(float(e["relative_lift"]), 6)), context={"intent": "experiment_lift"})


def a_experiment_significance(q):
    e = D.effect("Night orders per assigned user")
    rows = [["Night orders per assigned customer (8 weeks)", f"free delivery {e['free_delivery']:.4f}, control {e['control']:.4f}", "–"],
            ["1. Absolute difference (free − control)", f"{e['difference']:.4f} night orders per assigned customer", "–"],
            ["2. 95% CI for the absolute difference", f"{e['diff_ci_low']:.4f} to {e['diff_ci_high']:.4f}", "Welch (unequal-variance) interval"],
            ["3. Relative lift", f"{pct(e['relative_lift'], 1, sign=True)} (difference ÷ control)", "–"],
            ["4. 95% CI for the relative lift", f"{pct(e['lift_ci_low'], 1)} to {pct(e['lift_ci_high'], 1)}", "bootstrap over customers"],
            ["5. p-value", f"{e['p_value']:.1e}", "Welch t-test on the absolute difference"]]
    head = (f"Yes, the lift is statistically significant. Free delivery added <b>{e['difference']:.4f}</b> night orders per assigned customer over the "
            f"8 weeks (95% CI for this absolute difference: {e['diff_ci_low']:.4f} to {e['diff_ci_high']:.4f}). Relative to control that is "
            f"<b>{pct(e['relative_lift'], 1, sign=True)}</b> (95% bootstrap CI for the relative lift: {pct(e['lift_ci_low'], 1)} to "
            f"{pct(e['lift_ci_high'], 1)}). Welch t-test p = {e['p_value']:.1e}. Neither interval includes zero.")
    notes = _exp_notes(q) + [
        "Which interval belongs to which number: the first CI is for the absolute difference in night orders per assigned customer; the "
        "second (bootstrap) CI is for the relative lift in percent. The p-value is the Welch t-test on the absolute difference.",
        "Statistical significance means the difference is very unlikely to be chance. It does not show that free delivery was profitable "
        "(it was not: it would need a much larger lift), that customers were retained, or that the effect lasted (it faded to about "
        "zero by week 16).",
        "The experiment ran 8 weeks (weeks 9–16, 28 Sep – 22 Nov 2026); nothing after that is observed.",
        "Possible interference: both groups were served by the same stores and riders, so extra free-delivery orders could affect "
        "control customers (for example through busier stores or slower deliveries). The analysis assumes this is small; the data cannot rule it out.",
        "Intention-to-treat: every assigned customer counts, including those who never ordered at night."]
    return Answer(q, "observed", head, rows, ["Measure", "Value", "Method"], notes=notes,
                  next_questions=["Did free delivery pay for itself?", "Did free night delivery create long-term habits?"],
                  audit={**_audit("experiment_significance", "verified Stage 6 effects (unchanged)", {"scope": "experiment, weeks 9–16", "method": "intention-to-treat"},
                                  "reports/stage6/effects.csv",
                                  {"difference": round(float(e["difference"]), 6), "diff_ci": [round(float(e["diff_ci_low"]), 6), round(float(e["diff_ci_high"]), 6)],
                                   "relative_lift": round(float(e["relative_lift"]), 6), "lift_ci": [round(float(e["lift_ci_low"]), 6), round(float(e["lift_ci_high"]), 6)],
                                   "p_value": float(e["p_value"])}),
                         "validation": "Difference, its CI and the Welch p-value recomputed from the private model in tests/test_ask_experiment_reporting.py"},
                  context={"intent": "experiment_significance"})


def a_experiment_breakeven(q):
    v = D.offer_value
    rows = [["Observed lift in night orders", pct(v("Observed lift in night orders (%)") / 100, 1)],
            ["Lift needed to keep night margin flat", pct(v("Break-even lift in night orders needed to keep margin flat (%)") / 100, 1)],
            ["Margin per night order, control vs free", f"{inr(v('Variable margin per night order - control (Rs)'), 2)} vs "
                                                        f"{inr(v('Variable margin per night order - free delivery (Rs)'), 2)}"],
            ["Fees given up, 8 weeks", inr(v("Fees given up on free-delivery night orders, 8 weeks (Rs)"))],
            ["<b>Net change in night margin, whole free group, 8 weeks</b>",
             f"<b>{inr(v('Net change, whole free-delivery group, 8 weeks (Rs)'))}</b>"]]
    _lead = (f"It cost <b>{inr(-v('Net change, whole free-delivery group, 8 weeks (Rs)'))}</b> of night margin over the 8 weeks. "
             if _has(_norm(q.text), "how much", "what did .* cost", "cost (us|the company|zippto)") else "No. ")
    return Answer(q, "observed", _lead + f"Free delivery would have needed a {pct(v('Break-even lift in night orders needed to keep margin flat (%)') / 100, 1)} "
                                 f"lift to pay for itself; it delivered {pct(v('Observed lift in night orders (%)') / 100, 1)}. Net effect: "
                                 f"<b>{inr(v('Net change, whole free-delivery group, 8 weeks (Rs)'))}</b> of night margin over 8 weeks.",
                  rows, ["", "Value"], notes=_exp_notes(q),
                  why="Stopping blanket free night delivery is the one lever in the plan whose demand response was measured; its saving is still a simulation.",
                  next_questions=["How did the free delivery effect change week by week?"],
                  audit=_audit("experiment_breakeven", "verified Stage 6 offer economics", {"scope": "experiment"},
                               "reports/stage6/offer_economics.csv", round(v("Net change, whole free-delivery group, 8 weeks (Rs)"), 2)),
                  context={"intent": "experiment_breakeven"})


def a_experiment_weekly(q):
    w = D.report(6, "weekly_effect")
    rows = [[f"Week {int(r.week)}", pct(r.relative_lift, 1, sign=True), f"{pct(r.lift_ci_low, 1)} to {pct(r.lift_ci_high, 1)}",
             f"{r.p_value:.3f}"] for r in w.itertuples()]
    fig = _bar_chart([f"Wk {int(x)}" for x in w.week], list(w.relative_lift * 100), "Lift in night orders per user (%)")
    _wk = q.weeks[0] if q.weeks and q.weeks[0] == q.weeks[1] and q.weeks[0] in set(w.week) else None
    _lead = ""
    if _wk is not None:
        r = w.set_index("week").loc[_wk]
        _lead = (f"Week {_wk}: free delivery lifted night orders per assigned customer by <b>{pct(r.relative_lift, 1, sign=True)}</b> "
                 f"(95% CI {pct(r.lift_ci_low, 1)} to {pct(r.lift_ci_high, 1)}, p = {r.p_value:.3g}). ")
    return Answer(q, "observed", _lead + f"The lift faded: {pct(w.relative_lift.iloc[0], 1)} in week {int(w.week.iloc[0])}, "
                                 f"{pct(w.relative_lift.iloc[-1], 1)} by week {int(w.week.iloc[-1])}.", rows,
                  ["Week", "Lift", "95% CI", "p-value"], chart=fig, notes=_exp_notes(q) + ["A novelty effect: the extra orders came early."],
                  audit=_audit("experiment_weekly", "verified Stage 6 weekly effect", {"scope": "experiment"}, "reports/stage6/weekly_effect.csv",
                               [round(float(x), 4) for x in w.relative_lift]), context={"intent": "experiment_weekly"})


def a_experiment_persistence(q):
    """Did free night delivery create lasting behaviour? One analysis for every phrasing: the ITT lift overall and per week
    (recalculated by SQL on the published aggregates), the verified customer-level CIs, early vs late, conversion, the
    daytime spillover test and the break-even lift."""
    wk = SQ.run(SQ.EXPERIMENT_WEEKLY_SQL)
    tot = SQ.run(SQ.EXPERIMENT_TOTAL_SQL).set_index("experiment_group")
    ci = D.report(6, "weekly_effect").set_index("week")
    ev = D.report(6, "early_vs_late").iloc[0]
    eff = D.effect("Night orders per assigned user")
    conv = D.effect("Night conversion (>= 1 night order)")
    day = D.effect("Day orders per assigned user (spillover)")
    seg = D.report(7, "segments").set_index("segment")
    lift = tot.loc["free_delivery", "night_per_user"] / tot.loc["control", "night_per_user"] - 1
    day_lift = tot.loc["free_delivery", "day_per_user"] / tot.loc["control", "day_per_user"] - 1
    m_c, m_f = tot.loc["control", "variable_margin_per_night_order"], tot.loc["free_delivery", "variable_margin_per_night_order"]
    be = m_c / m_f - 1                                     # orders must rise by this share to keep night margin flat
    first, last = wk.iloc[0], wk.iloc[-1]
    w0, w1 = int(first.week), int(last.week)
    last_ci = ci.loc[w1]
    faded = last_ci.lift_ci_low <= 0 <= last_ci.lift_ci_high
    early = wk[wk.week <= 12]
    late = wk[wk.week >= 13]
    e_l = early.free_per_user.sum() / early.control_per_user.sum() - 1
    l_l = late.free_per_user.sum() / late.control_per_user.sum() - 1
    rows = [[f"Week {int(r.week)}", f"{r.free_per_user:.4f}", f"{r.control_per_user:.4f}", pct(r.lift, 1, sign=True),
             f"{pct(ci.loc[int(r.week), 'lift_ci_low'], 1)} to {pct(ci.loc[int(r.week), 'lift_ci_high'], 1)}",
             f"{ci.loc[int(r.week), 'p_value']:.3f}"] for r in wk.itertuples()]
    rows.append(["<b>Weeks 9–16</b>", f"<b>{tot.loc['free_delivery', 'night_per_user']:.4f}</b>", f"<b>{tot.loc['control', 'night_per_user']:.4f}</b>",
                 f"<b>{pct(lift, 1, sign=True)}</b>", f"<b>{pct(eff.lift_ci_low, 1)} to {pct(eff.lift_ci_high, 1)}</b>", f"<b>{eff.p_value:.1e}</b>"])
    t2 = [["Overall lift in night orders per assigned customer", f"{pct(lift, 1, sign=True)} (95% CI {pct(eff.lift_ci_low, 1)} to {pct(eff.lift_ci_high, 1)})"],
          ["Lift in weeks 9–12 vs weeks 13–16", f"{pct(e_l, 1, sign=True)} vs {pct(l_l, 1, sign=True)} (change of {signed(ev.effect_change_orders_per_user, 3)} "
                                                f"orders per customer, 95% CI {signed(ev.ci_low, 3)} to {signed(ev.ci_high, 3)}, p = {ev.p_value:.1e})"],
          [f"Lift in week {w1}", f"{pct(last.lift, 1, sign=True)} (95% CI {pct(last_ci.lift_ci_low, 1)} to {pct(last_ci.lift_ci_high, 1)}): "
                                 + ("indistinguishable from zero" if faded else "still above zero")],
          ["Share of assigned customers who ordered at night at least once", f"{pct(conv.free_delivery, 1)} vs {pct(conv.control, 1)}, "
                                                                             f"difference not significant (p = {conv.p_value:.2f})"],
          ["Day orders per assigned customer (spillover)", f"{pct(day_lift, 1, sign=True)} (95% CI {pct(day.lift_ci_low, 1)} to {pct(day.lift_ci_high, 1)}, "
                                                           f"p = {day.p_value:.2f}): no evidence of extra daytime ordering"],
          ["Free-delivery share of regulars (4+ night orders) vs one-time night customers",
           f"{pct(seg.loc['3 regular', 'share_free_delivery'], 0)} vs {pct(seg.loc['1 one-time', 'share_free_delivery'], 0)}"],
          ["Lift needed for free delivery to pay for itself", f"{pct(be, 2)} (margin per night order {inr(m_c, 2)} control vs {inr(m_f, 2)} free)"]]
    verdict = ("faded to about zero" if faded else "shrank but had not reached zero")
    head = (f"No lasting change was shown. Free night delivery raised night orders per assigned customer by <b>{pct(lift, 1)}</b> over weeks 9–16 "
            f"(95% CI {pct(eff.lift_ci_low, 1)} to {pct(eff.lift_ci_high, 1)}), but the lift was front-loaded: <b>{pct(first.lift, 1)}</b> in week {w0}, "
            f"<b>{pct(last.lift, 1, sign=True)}</b> by week {w1}, so it {verdict}. It did not bring in more night customers, showed no extra "
            f"daytime ordering, and stayed far below the <b>{pct(be, 2)}</b> lift needed to pay for itself.")
    # ---- retention, penetration and acquisition: new ITT measures, kept apart from the verified Stage 6/7 findings above
    ret = D.report(6, "retention_itt").set_index("metric")
    rw = D.report(6, "retention_itt_weekly")
    sig = lambda r: r.p_value < 0.05                                                    # noqa: E731

    def line(name):
        r = ret.loc[name]
        return [name, pct(r.free_delivery, 1), pct(r.control, 1), f"{r.difference * 100:+.1f} pts",
                f"{r.ci_low * 100:+.1f} to {r.ci_high * 100:+.1f} pts", f"{r.p_value:.2g}",
                ("different" if sig(r) else "no significant difference") + ("" if r.randomised_comparison else " (not randomised)")]
    pen = ret.loc["Placed at least one night order (penetration)"]
    rep = ret.loc["Placed two or more night orders (repeat)"]
    late = ret.loc["Ordered at night in weeks 13-16 (still active late)"]
    starters = ret.loc["First night order in weeks 13-16 (late starters)"]
    lw = [m for m in ret.index if m.startswith("Ordered at night in week ") and "last week" in m][0]
    lastw = ret.loc[lw]
    ret_rows = [line(m) for m in ret.index]
    ext1 = ("actual", "Observed data · frequency vs retention: new intention-to-treat measures, recalculated from the database "
            "(denominator: every assigned customer)", ["Measure", "Free delivery", "Control", "Difference", "95% CI", "p-value", "Reading"], ret_rows)
    wk_rows = []
    for w_ in sorted(rw.week.unique()):
        f_, c_ = rw[(rw.week == w_) & (rw.experiment_group == "free_delivery")].iloc[0], rw[(rw.week == w_) & (rw.experiment_group == "control")].iloc[0]
        wk_rows.append([f"Week {int(w_)}", pct(f_.active_night_share, 2), pct(c_.active_night_share, 2), pct(f_.returning_night_share, 2),
                        pct(c_.returning_night_share, 2), pct(f_.first_time_night_share, 2), pct(c_.first_time_night_share, 2)])
    ext2 = ("actual", "Observed data · weekly night customers as a share of all assigned customers",
            ["Week", "Active: free", "Active: control", "Returning: free", "Returning: control", "First-time: free", "First-time: control"], wk_rows)
    t_ = _norm(q.text)
    asks_retention = _has(t_, "retention", "retain\\w*", "habit\\w*", "stick\\w*", "come back", "came back", "return\\w*", "loyal\\w*",
                          "frequency", "lasting", "long.?term", "penetration", "acquisition", "acquire\\w*", "new customers", "temporar\\w*")
    verdict_rows = [
        ["Frequency (night orders per assigned customer)", f"Increased, but temporarily: {pct(lift, 1, sign=True)} over weeks 9–16, "
                                                            f"{pct(first.lift, 1, sign=True)} in week {w0}, {pct(last.lift, 1, sign=True)} in week {w1}. Supported."],
        ["Penetration (ordered at night at least once)", f"{'Increased' if sig(pen) else 'Not increased'}: {pct(pen.free_delivery, 1)} vs {pct(pen.control, 1)} "
                                                         f"(p = {pen.p_value:.2f}). Supported."],
        ["Acquisition (new night customers)", f"{'More' if sig(pen) else 'No more'} customers started ordering at night by week {w1}. Free delivery made people "
                                              f"start earlier: {pct(starters.control, 1)} of control customers placed their first night order in weeks 13–16 "
                                              f"vs {pct(starters.free_delivery, 1)} of free-delivery customers. Supported."],
        ["Retention (still ordering at night later)", f"{'Increased' if sig(late) else 'Not increased'}: {pct(late.free_delivery, 1)} vs {pct(late.control, 1)} ordered at "
                                                      f"night in weeks 13–16 (p = {late.p_value:.2f}); week {w1}: {pct(lastw.free_delivery, 1)} vs {pct(lastw.control, 1)} "
                                                      f"(p = {lastw.p_value:.2f}). Supported for the 8 weeks observed; after week {w1} unknown."],
        ["Repeat ordering within the 8 weeks", f"Higher: {pct(rep.free_delivery, 1)} vs {pct(rep.control, 1)} placed two or more night orders (p = {rep.p_value:.1g}). "
                                               f"This, and the higher share active in both halves of the experiment, comes from the extra early ordering (more free-delivery "
                                               f"customers were active in weeks 9–12), not from a lasting change: by weeks 13–16 the groups are level."]]
    ext0 = ("actual", "Conclusion · what the experiment did and did not change (each line backed by the tables below)", ["Question", "Answer"], verdict_rows)
    extra = [ext0, ext1, ext2]
    if asks_retention:
        head += (f" <b>Frequency vs retention:</b> the extra was in how often customers ordered, not in how many kept ordering. "
                 f"{pct(pen.free_delivery, 1)} vs {pct(pen.control, 1)} ever ordered at night (no difference), and by weeks 13–16 "
                 f"{pct(late.free_delivery, 1)} vs {pct(late.control, 1)} were still ordering at night (no difference, p = {late.p_value:.2f}).")
    fig = _bar_chart([f"Wk {int(x)}" for x in wk.week], list(wk.lift * 100), "Lift in night orders per assigned customer (%)")
    sql = "-- weekly lift (intention-to-treat: every assigned customer counts, with or without orders)\n" + SQ.EXPERIMENT_WEEKLY_SQL.strip() + \
          "\n\n-- whole period, daytime orders and margin per night order\n" + SQ.EXPERIMENT_TOTAL_SQL.strip()
    notes = _exp_notes(q) + [
        "Randomised experiment analysed by intention-to-treat: night orders per assigned customer, including customers who never ordered.",
        "Weekly lifts and the overall lift are recalculated here by SQL on the published aggregates; confidence intervals and p-values come "
        "from the verified Stage 6 customer-level analysis (bootstrap and Welch tests on the private data).",
        "\u201cHabit\u201d here means sustained extra ordering. Transaction data shows behaviour, not a psychological habit, so it cannot "
        "show whether customers formed one; it can show that the extra ordering did not last.",
        f"The experiment ran 8 weeks (to week {w1}); what happens after that is not observed.",
        "Retention measures (reports/stage6/retention_itt.csv) come from which assigned customers ordered at night in which weeks, never "
        "from order counts alone; every rate divides by all assigned customers, so the comparison stays randomised. The one 'of customers "
        "who ordered in weeks 9–12' line conditions on ordering and is marked not randomised.",
        "Penetration recalculated here equals the Stage 6 night conversion exactly, which cross-checks the two analyses."]
    return Answer(q, "observed", head, rows, ["Week", "Free delivery: night orders per customer", "Control", "Lift", "95% CI (Stage 6)", "p-value"],
                  chart=fig, table2=t2, header2=["Question", "Evidence"], table2_kind="actual", extra=extra,
                  table2_label="Observed data · existing Stage 6 and Stage 7 findings (verified)",
                  why="The extra night orders came early and wore off, so the offer bought a temporary spike, not a lasting change, "
                      "while giving up the ₹25 fee on every free-delivery night order.",
                  notes=notes, next_questions=["Did free delivery pay for itself?", "Which customers repeat at night?",
                                               "What if we stop free delivery?"],
                  audit={**_audit("experiment_persistence", "ask_sql.EXPERIMENT_WEEKLY_SQL + EXPERIMENT_TOTAL_SQL; Stage 6 CIs",
                                  {"scope": "experiment, weeks 9–16, all cities", "method": "intention-to-treat"},
                                  "data/public/orders_daily.csv + experiment_groups.csv; reports/stage6/weekly_effect.csv, effects.csv, "
                                  "early_vs_late.csv; reports/stage7/segments.csv",
                                  {"overall_lift": round(float(lift), 6), "week_9": round(float(first.lift), 6), "week_16": round(float(last.lift), 6),
                                   "break_even_lift": round(float(be), 6), "day_lift": round(float(day_lift), 6),
                                   "penetration": [round(float(pen.free_delivery), 6), round(float(pen.control), 6)],
                                   "active_weeks_13_16": [round(float(late.free_delivery), 6), round(float(late.control), 6)],
                                   "repeat_2plus": [round(float(rep.free_delivery), 6), round(float(rep.control), 6)]}),
                         "validation": "Recalculated from the private model in tests/test_ask_experiment.py and reconciled with Stage 6",
                         "sql": sql},
                  data=wk, context={"intent": "experiment_persistence"})


def _val(metric, **filters):
    p = SQ.Plan(metrics=[metric], filters=filters)
    SQ._choose_table(p)
    sql = SQ.to_sql(p)
    return float(SQ.run(sql)[metric].iloc[0]), sql


def a_refund_adjustment(q):
    """Official formula vs refund-adjusted CM (Option A: 22% of refunded amounts deducted), both from the planner."""
    v, sqls = {}, []
    for slot in ("night", "day"):
        for m in ("cm_official_per_order", "cm_per_order", "refund_loss", "orders", "refund_amount"):
            f = {"slot": slot, **({"city": list(q.cities)} if q.cities else {}), **({"week": q.weeks} if q.weeks else {})}
            v[(slot, m)], sql = _val(m, **f)
            sqls.append(f"-- {slot} {m}\n{sql}")
    rows = []
    for slot in ("night", "day"):
        adj = v[(slot, "refund_loss")] / v[(slot, "orders")]
        rows.append([slot.title(), inr(v[(slot, "cm_official_per_order")], 2), inr(-adj, 2), inr(v[(slot, "cm_per_order")], 2),
                     inr(v[(slot, "refund_amount")]), inr(-v[(slot, "refund_loss")])])
    n_adj = v[("night", "refund_loss")] / v[("night", "orders")]
    label = _period(q)[4]
    head = (f"The refund adjustment deducts <b>22% of every refunded amount</b> (the goods margin given back) from contribution margin. "
            f"At night it costs <b>{inr(n_adj, 2)}</b> per order, taking CM from {inr(v[('night', 'cm_official_per_order')], 2)} on the official "
            f"formula to <b>{inr(v[('night', 'cm_per_order')], 2)}</b>; in total {inr(-v[('night', 'refund_loss')])} of night margin ({label}).")
    return Answer(q, "observed", head, rows, ["Slot", "CM per order, official formula", "Refund adjustment per order", "CM per order, after adjustment",
                                              "Refunded amount", "Adjustment in total"],
                  why="The official formula has no line for refunds, but refunded orders gave money back. Deducting the margin share (22%) of "
                      "the refunded amount is the approved headline (Option A); the official figure is always shown beside it.",
                  notes=["Official formula: net revenue − rider − ₹7 packaging − store-night share. Adjusted: the same minus 22% × refund amount.",
                         "Refunds are linked to their original order (its city, hour, night/day and group)."],
                  next_questions=["What is the refund rate by city at night?", "Why is night delivery losing money?"],
                  audit={**_audit("refund_adjustment", "ask_sql planner (10 queries)", {"period": label}, "data/public/orders_daily.csv",
                                  round(float(n_adj), 4)), "sql": "\n\n".join(sqls)},
                  context={"intent": "refund_adjustment", "cities": q.cities})


def a_definition(q):
    t = _norm(q.text)
    hits = SQ._metric_hits(t)
    if not hits:
        return clarify(q, "Which measure would you like defined?", ["How is contribution margin calculated?", "What does on-time mean?",
                                                                    "What is the refund adjustment?"])
    m = SQ.CATALOGUE[hits[0]]
    rows, sqls = [], []
    for slot in ("night", "day"):
        p = SQ.Plan(metrics=[m.key], filters={"slot": slot})
        SQ._choose_table(p)
        if p.dropped or (p.table == "store_nights" and slot == "day"):
            continue
        sql = SQ.to_sql(p)
        rows.append([slot.title(), fmt_metric(m.key, SQ.run(sql)[m.key].iloc[0])])
        sqls.append(sql)
    return Answer(q, "observed", f"<b>{m.label}</b>: {m.definition}", rows or None, ["Since launch", m.label] if rows else None,
                  notes=[f"Formula used by every answer: {m.expr} over the published aggregates."],
                  next_questions=[f"Show {m.label.lower().split(' (')[0]} by city", "What is the refund adjustment?"],
                  audit={**_audit("definition", "ask_sql.CATALOGUE", {"metric": m.key}, ", ".join(m.tables), m.key), "sql": "\n\n".join(sqls)},
                  context={"intent": "definition"})


def a_loss_trend(q):
    f = {"slot": q.slot or "night", **({"city": list(q.cities)} if q.cities else {})}
    loss = _has(_norm(q.text), "loss(es)?", "los(e|es|ing|t)", "total")
    p = SQ.Plan(metrics=["cm_total", "cm_per_order"] if loss else ["cm_per_order", "cm_total"], dim="week", filters=f)
    SQ._choose_table(p)
    q.intent = "generic_query"
    a = a_generic(q, p)
    a.notes.insert(0, "Read as night contribution margin week by week (total and per order).")
    return a


def a_store_cost(q):
    """Fixed store-night cost vs its per-order allocation, kept apart. All figures from the published store-night table."""
    t = _norm(q.text)
    fixed = D.STORE_NIGHT_COST                                            # cost sheet: flat ₹2,300 per night-enabled store per night
    sql = ("select count(*) as store_nights, count(distinct store_id) as stores, sum(store_night_cost) as total_cost, sum(orders) as orders,\n"
           "       min(store_night_cost / orders) as min_alloc, max(store_night_cost / orders) as max_alloc,\n"
           "       median(store_night_cost / orders) as median_alloc, min(orders) as min_orders, max(orders) as max_orders,\n"
           "       corr(orders, store_night_cost) as corr_cost_volume, corr(orders, store_night_cost / orders) as corr_alloc_volume\n"
           "from store_nights where week between 9 and 16")
    r = SQ.run(sql).iloc[0]
    avg_alloc = r.total_cost / r.orders                                    # approved: total fixed cost ÷ delivered night orders
    dens = r.orders / r.store_nights
    be_sql = "select sum(contribution_margin + store_night_cost) / sum(orders) as margin from store_nights where week between 9 and 16"
    margin = float(SQ.run(be_sql).margin.iloc[0])
    flat = abs(r.total_cost - fixed * r.store_nights) < 0.5
    rows = [["Fixed store cost (cost sheet)", f"<b>{inr(fixed)} per night-enabled store per night</b>", "Fixed: the same whatever the orders"],
            ["Night-enabled stores / store-nights since launch", f"{int(r.stores)} stores × 56 nights = {num(r.store_nights)} store-nights", ""],
            ["Total fixed store cost since launch", f"{inr(r.total_cost)}", f"= {num(r.store_nights)} × {inr(fixed)}"],
            ["Allocated cost per order on one store-night", f"{inr(fixed)} ÷ that night's orders: {inr(r.min_alloc, 2)} (busiest, {int(r.max_orders)} orders) "
                                                            f"to {inr(r.max_alloc, 2)} (quietest, {int(r.min_orders)} orders); median {inr(r.median_alloc, 2)}",
             "Allocation: falls as orders rise"],
            ["Average allocated cost per night order", f"{inr(avg_alloc, 2)}", f"= {inr(r.total_cost)} ÷ {num(r.orders)} night orders"],
            ["At break-even density", f"{inr(fixed / (fixed / margin), 2)} per order at {fixed / margin:.1f} orders a night", ""]]
    if _has(t, "change", "vary", "varies", "depend\\w*", "volume", "more orders", "increase\\w*", "busier", "scale", "fall", "drop"):
        lead = (f"The fixed cost does not change with volume: it is <b>{inr(fixed)} per store per night</b> whether the store delivers {int(r.min_orders)} orders or {int(r.max_orders)}. "
                f"What changes is the cost <b>per order</b>, {inr(fixed)} ÷ orders: about {inr(fixed / 20, 0)} at 20 orders, {inr(fixed / dens, 2)} at today's "
                f"average {dens:.1f}, and {inr(fixed / 50, 0)} at 50. More orders per store-night spread the same ₹2,300 thinner.")
    elif _has(t, "total", "all (night )?stores", "across", "in all", "altogether", "overall", "incur"):
        lead = (f"Across all night stores Zippto incurred <b>{inr(r.total_cost)}</b> of fixed store cost since launch: {num(r.store_nights)} store-nights "
                f"× <b>{inr(fixed)}</b> per store-night ({int(r.stores)} stores, 56 nights).")
    elif _has(t, "average", "mean", "typical") and _has(t, "per order", "each order", "an order", "per night order"):
        lead = (f"The average allocated store cost is <b>{inr(avg_alloc, 2)} per night order</b>: {inr(r.total_cost)} of fixed cost ÷ {num(r.orders)} night "
                f"orders. It comes from a fixed <b>{inr(fixed)} per store-night</b>; day orders carry none.")
    elif _has(t, "allocat\\w*", "per order", "each (night )?order", "an order", "one order"):
        lead = (f"Each store-night's fixed <b>{inr(fixed)}</b> is shared equally by that night's delivered orders, so the allocation varies: "
                f"from {inr(r.min_alloc, 2)} on the busiest night to {inr(r.max_alloc, 2)} on the quietest. On average it is "
                f"<b>{inr(avg_alloc, 2)} per night order</b>. Day orders carry none.")
    else:
        lead = (f"The fixed store cost is <b>{inr(fixed)} per night-enabled store per night</b> (cost sheet). Shared over the orders actually delivered, "
                f"it averaged {inr(avg_alloc, 2)} per night order since launch, because a store-night handled {dens:.1f} orders on average.")
    return Answer(q, "observed", lead, rows, ["", "Value", "Note"],
                  why="Because the cost is fixed per store-night, the per-order burden is a density problem: it only falls if each open store "
                      "handles more orders, or fewer stores carry the same orders.",
                  notes=["Fixed cost and allocated cost are different things: ₹2,300 is paid per store-night; the per-order figure is that cost "
                         "divided by the orders delivered that night.",
                         "The average allocation uses the approved method: total store-night cost ÷ delivered night orders (an order-weighted "
                         "average), not a simple average of the per-night figures."
                         + ("" if flat else " Note: the published total does not equal store-nights × ₹2,300 exactly.")],
                  next_questions=["How many orders are needed to break even?", "What is the Flip Point for Mumbai?", "Store cost per order by city"],
                  audit={**_audit("store_cost", "cost sheet ₹2,300 (data.STORE_NIGHT_COST) + ask_sql on store_nights", {"period": "since launch"},
                                  "data/public/store_nights.csv", {"fixed": fixed, "total": round(float(r.total_cost), 2),
                                                                   "avg_alloc": round(float(avg_alloc), 4)}),
                         "sql": sql + "\n\n" + be_sql},
                  context={"intent": "store_cost"})


CITY_DIAGNOSIS_SQL = """
select city,
       sum(orders) as night_orders,
       sum(contribution_margin) as cm_total,
       sum(contribution_margin) / sum(orders) as cm_per_order,
       sum(contribution_margin + refund_margin_loss) / sum(orders) as cm_official_per_order,
       sum(contribution_margin + store_night_cost) / sum(orders) as margin_before_store,
       sum(store_night_cost) as store_cost_total,
       sum(store_night_cost) / sum(orders) as store_cost_per_order,
       avg(orders) as orders_per_store_night,
       count(*) as store_nights,
       sum(case when contribution_margin < 0 then 1 else 0 end) as losing_nights,
       avg(case when contribution_margin < 0 then 1.0 else 0 end) as losing_share,
       sum(refund_margin_loss) / sum(orders) as refund_per_order,
       sum(rider_cost) / sum(orders) as rider_per_order,
       sum(net_revenue) / sum(orders) as net_revenue_per_order,
       sum(packaging_cost) / sum(orders) as packaging_per_order
from store_nights
where {where}
group by city
order by cm_per_order asc
"""


def a_city_diagnosis(q):
    """Which city is worst at night, and which measured factors account for it (association, not proof of cause)."""
    w0, w1, _, _, label = _period(q)
    where = f"week between {int(w0)} and {int(w1)}"
    if q.cities and len(q.cities) >= 2:
        where += " and city in (" + ", ".join(SQ._lit(c) for c in q.cities) + ")"
    sql = CITY_DIAGNOSIS_SQL.format(where=where).strip()
    d = SQ.run(sql).set_index("city")
    worst = d.index[0]
    big_loss = d.cm_total.idxmin()
    W = d.loc[worst]
    others = d.drop(worst)
    o = others.sum(numeric_only=True)
    oth = {  # the other cities pooled, order-weighted (same formulas)
        "net_revenue_per_order": (others.net_revenue_per_order * others.night_orders).sum() / o.night_orders,
        "rider_per_order": (others.rider_per_order * others.night_orders).sum() / o.night_orders,
        "packaging_per_order": (others.packaging_per_order * others.night_orders).sum() / o.night_orders,
        "refund_per_order": (others.refund_per_order * others.night_orders).sum() / o.night_orders,
        "store_cost_per_order": o.store_cost_total / o.night_orders,
        "margin_before_store": (others.margin_before_store * others.night_orders).sum() / o.night_orders,
        "cm_per_order": o.cm_total / o.night_orders, "orders_per_store_night": o.night_orders / o.store_nights,
        "losing_share": o.losing_nights / o.store_nights}
    # CM per order = net revenue − rider − packaging − refund loss − store cost: the gap splits exactly into these parts
    parts = {"Allocated store cost per order (order density)": -(W.store_cost_per_order - oth["store_cost_per_order"]),
             "Net revenue per order": W.net_revenue_per_order - oth["net_revenue_per_order"],
             "Rider cost per order": -(W.rider_per_order - oth["rider_per_order"]),
             "Refund loss per order": -(W.refund_per_order - oth["refund_per_order"]),
             "Packaging per order": -(W.packaging_per_order - oth["packaging_per_order"])}
    gap = W.cm_per_order - oth["cm_per_order"]
    assert abs(sum(parts.values()) - gap) < 1e-6
    main = min(parts, key=parts.get)
    rows = [[c, num(r.night_orders), inr(r.cm_per_order, 2), inr(r.cm_official_per_order, 2), inr(r.cm_total), f"{r.orders_per_store_night:.1f}",
             f"{int(r.losing_nights)} of {int(r.store_nights)} ({pct(r.losing_share, 1)})", inr(r.margin_before_store, 2),
             inr(r.store_cost_per_order, 2), inr(r.rider_per_order, 2), inr(r.refund_per_order, 2)] for c, r in d.iterrows()]
    t2 = [[k, ("+" if v >= 0 else "−") + inr(abs(v), 2)] for k, v in sorted(parts.items(), key=lambda kv: kv[1])]
    t2.append([f"<b>Total gap in CM per order vs the other cities</b>", f"<b>{'+' if gap >= 0 else '−'}{inr(abs(gap), 2)}</b>"])
    head = (f"<b>Worst-performing city: {worst}</b>, at <b>{inr(W.cm_per_order, 2)}</b> per night order after the refund adjustment "
            f"({inr(W.cm_official_per_order, 2)} official), {label}. "
            + (f"The largest total night loss is <b>{big_loss}</b> ({inr(d.loc[big_loss, 'cm_total'])}, against {inr(W.cm_total)} for {worst}) "
               f"because it has more night orders. " if big_loss != worst else f"It also has the largest total night loss ({inr(W.cm_total)}). ")
            + f"{worst} earns {inr(W.margin_before_store, 2)} per order before the store cost "
              f"({'more than' if W.margin_before_store > oth['margin_before_store'] else 'less than'} the other cities' {inr(oth['margin_before_store'], 2)}), but averages only "
              f"<b>{W.orders_per_store_night:.1f} orders per store-night</b> (others {oth['orders_per_store_night']:.1f}), so each order carries "
              f"<b>{inr(W.store_cost_per_order, 2)}</b> of allocated store cost (others {inr(oth['store_cost_per_order'], 2)}). "
              f"That item alone is {'−' if parts[main] < 0 else '+'}{inr(abs(parts[main]), 2)} per order; everything else together is "
              f"{'−' if gap - parts[main] < 0 else '+'}{inr(abs(gap - parts[main]), 2)}, giving a total gap of {'−' if gap < 0 else '+'}{inr(abs(gap), 2)} "
              f"per order against the other cities.")
    notes = [f"Loss-making store-nights: {int(W.losing_nights)} of {int(W.store_nights)} in {worst} ({pct(W.losing_share, 1)}) vs "
             f"{pct(oth['losing_share'], 1)} elsewhere.",
             "The gap table splits the difference in CM per order exactly into its parts (CM = net revenue − rider − packaging − refund loss "
             "− allocated store cost). This identifies which measured items account for the gap; it is an accounting split, not proof of cause.",
             "Night only (00:00–04:00): the store-night table carries the ₹2,300 cost. Ranked by refund-adjusted CM per order, ascending."]
    if q.group:
        notes.append("You asked about a specific experiment group, but this answer cannot be split that way: the store-night table has no "
                     "group split. It is shown for both groups.")
    if len(d) == 2 and _has(_norm(q.text), "than", "compare\\w*", "vs", "versus", "difference", "why does"):
        a_, b_ = d.sort_values("cm_per_order", ascending=False).index
        head = (f"<b>{a_}</b> does better than <b>{b_}</b> at night: <b>{inr(d.loc[a_, 'cm_per_order'], 2)}</b> vs "
                f"<b>{inr(d.loc[b_, 'cm_per_order'], 2)}</b> per order after the refund adjustment; total night CM "
                f"{inr(d.loc[a_, 'cm_total'])} vs {inr(d.loc[b_, 'cm_total'])}. "
                + head.replace(f"<b>Worst-performing city: {worst}</b>", f"Of the two, <b>{worst}</b> is weaker"))
    return Answer(q, "observed", head, rows,
                  ["City", "Night orders", "CM/order (adjusted)", "CM/order (official)", "Total CM", "Orders/store-night", "Loss-making store-nights",
                   "Margin/order before store cost", "Allocated store cost/order", "Rider cost/order", "Refund impact/order"],
                  chart=_bar_chart(d.index, d.cm_per_order, "CM per night order (after refund adjustment)"),
                  table2=t2, header2=[f"Why {worst} is behind: gap per night order vs the other cities", "Effect on CM per order"],
                  table2_kind="actual", table2_label="Observed data · gap per night order, split exactly into its parts",
                  why=f"{worst}'s problem is density: its margin before the store cost is in line with the other cities, but its stores handle "
                      f"too few orders per night to absorb ₹2,300.",
                  notes=notes, next_questions=[f"What is the Flip Point for {worst}?", f"Which {worst} stores are furthest below break-even?",
                                               f"Is {worst} improving?"],
                  audit={**_audit("city_diagnosis", "CITY_DIAGNOSIS_SQL via ask_sql.run (read-only)", {"period": label, "slot": "night"},
                                  "data/public/store_nights.csv", {"worst_per_order": worst, "largest_total_loss": big_loss,
                                                                   "gap": round(float(gap), 4), "main_factor": main}),
                         "validation": "City figures reconciled with the planner, Stage 4 and the private model in tests/test_ask_city_diagnosis.py",
                         "sql": sql},
                  context={"intent": "city_diagnosis", "cities": [worst]})



# ---------------------------------------------------------------------------- stores: ranking and closure scenarios
STORE_RANKING_SQL = """
select store_id, city,
       sum(orders) as night_orders,
       sum(contribution_margin) as cm_total,
       sum(contribution_margin + refund_margin_loss) as cm_official_total,
       sum(contribution_margin) / sum(orders) as cm_per_order,
       sum(contribution_margin + refund_margin_loss) / sum(orders) as cm_official_per_order,
       sum(contribution_margin + store_night_cost) / sum(orders) as margin_before_store,
       sum(contribution_margin + store_night_cost) as margin_before_store_total,
       sum(store_night_cost) as store_cost_total,
       avg(orders) as orders_per_store_night,
       max(orders) as busiest_night,
       count(*) as store_nights,
       sum(case when contribution_margin < 0 then 1 else 0 end) as losing_nights,
       avg(case when contribution_margin < 0 then 1.0 else 0 end) as losing_share
from store_nights
where {where}
group by store_id, city
order by {order}, store_id
"""

WORDS_N = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}


def _store_n(t):
    m = re.search(r"\b(?:top |worst |bottom )?(\d+|two|three|four|five|six|ten) (?:\w+ ){0,3}stores\b", t)
    if m:
        return int(m.group(1)) if m.group(1).isdigit() else WORDS_N[m.group(1)]
    return 1 if not _has(t, "stores") else 3


TRANSFERS = (0.0, 0.25, 0.5, 0.75, 1.0)
STORE_NIGHTS_SQL = "select store_id, city, date, orders from store_nights where {where}"


def closure_scenarios(st, close_ids, nights_df=None, store_cost=D.STORE_NIGHT_COST):
    """Close a set of stores over the period; their orders may move to the same city's remaining stores.

    st: the STORE_RANKING_SQL table for every store (all cities, same period). Per affected city:
      keep CM      = the city's actual night CM (historical)
      close CM(r)  = (CM of the remaining stores) + r * O_closed * m_remaining          (simulated)
    With r = 0 the change equals the fixed store-night cost avoided minus the closed stores' margin before that cost
    (identity checked below). m_remaining is the remaining stores' margin per order before the store-night cost (approved
    CM definition); no extra store cost is added because the remaining stores already pay theirs. r, the share of orders
    that move, was never measured (no store ever closed), so it is shown at 0/25/50/75/100% and as a break-even threshold.
    Capacity (measurable part): with nights_df (one row per store-night), the closed stores' orders on each night are
    spread evenly over that city's remaining stores, and the share of remaining store-nights that would be busier than the
    busiest store-night seen so far is counted. Extra rider cost or delivery time from longer trips is NOT modelled
    (no store or customer locations in the data; closure delivery effects are restricted).
    """
    out = []
    for city, g in st.groupby("city"):
        c = g[g.store_id.isin(close_ids)]
        if c.empty:
            continue
        k = g[~g.store_id.isin(close_ids)]
        oc, cm_city = c.night_orders.sum(), g.cm_total.sum()
        cm_keep_stores = k.cm_total.sum()
        nights = int(g.store_nights.max())
        fixed_avoided, pre_store_lost = c.store_cost_total.sum(), c.margin_before_store_total.sum()
        row = {"city": city, "closed": ", ".join(c.store_id), "kept": ", ".join(k.store_id), "n_kept": len(k), "orders_closed": oc,
               "orders_closed_per_night": oc / nights, "nights": nights, "cm_city_keep": cm_city, "cm_closed_stores": c.cm_total.sum(),
               "fixed_cost_avoided": fixed_avoided, "pre_store_margin_lost": pre_store_lost}
        if k.empty:
            row.update({"m_remaining": float("nan"), "r_city_break_even": float("nan"), "kept_per_store_night_now": float("nan"),
                        "kept_busiest_night": float("nan")})
            for r in TRANSFERS:
                row[f"cm_close_{int(r * 100)}"] = 0.0
                row[f"per_sn_{int(r * 100)}"] = float("nan")
                row[f"over_busiest_{int(r * 100)}"] = float("nan")
        else:
            m = k.margin_before_store_total.sum() / k.night_orders.sum()
            busiest = int(k.busiest_night.max())
            row.update({"m_remaining": m, "r_city_break_even": -cm_keep_stores / (oc * m) if m > 0 else float("inf"),
                        "kept_per_store_night_now": k.night_orders.sum() / k.store_nights.sum(), "kept_busiest_night": busiest})
            for r in TRANSFERS:
                row[f"cm_close_{int(r * 100)}"] = cm_keep_stores + r * oc * m
                row[f"per_sn_{int(r * 100)}"] = (k.night_orders.sum() + r * oc) / k.store_nights.sum()
                if nights_df is not None:
                    nd = nights_df[nights_df.city == city]
                    closed_n = nd[nd.store_id.isin(close_ids)].groupby("date").orders.sum()
                    kept_n = nd[~nd.store_id.isin(close_ids)].copy()
                    kept_n["after"] = kept_n.orders + kept_n.date.map(closed_n).fillna(0) * r / len(k)
                    row[f"over_busiest_{int(r * 100)}"] = float((kept_n.after > busiest).mean())
        row["cm_city_close_0"], row["cm_city_close_50"], row["cm_city_close_100"] = row["cm_close_0"], row["cm_close_50"], row["cm_close_100"]
        row["kept_per_store_night_full"] = row["per_sn_100"]
        # identity: with no transfer, the gain is the fixed cost avoided minus the margin the closed stores earned before it
        assert abs((row["cm_close_0"] - cm_city) - (fixed_avoided - pre_store_lost)) < 1e-6
        out.append(row)
    return pd.DataFrame(out)


def _transfer_text(r):
    if r != r:
        return "no stores left in the city"
    if r <= 0:
        return "none: the city breaks even without any transfer"
    if r > 1:
        return f"not reachable: needs {r * 100:.0f}% (more than all of its orders)"
    return f"{r * 100:.0f}% of its orders"


def _grid_text(sc):
    return "; ".join(f"{int(r * 100)}%: {inr(sc[f'cm_close_{int(r * 100)}'], 0)}" for r in TRANSFERS)


def _capacity_text(sc):
    if sc.n_kept == 0:
        return "no remaining stores"
    over = [int(r * 100) for r in TRANSFERS if sc.get(f"over_busiest_{int(r * 100)}", 0) == sc.get(f"over_busiest_{int(r * 100)}", 0)
            and sc.get(f"over_busiest_{int(r * 100)}", 0) > 0]
    first = over[0] if over else None
    return (f"remaining stores average {sc.per_sn_0:.1f} orders per store-night now, {sc.per_sn_50:.1f} at 50% and {sc.per_sn_100:.1f} at 100% "
            f"(busiest store-night so far {sc.kept_busiest_night}); "
            + (f"from {first}% transfer, {pct(sc[f'over_busiest_{first}'], 0)} of their nights would be busier than anything seen so far"
               f"{' (' + pct(sc.over_busiest_100, 0) + ' at 100%)' if first != 100 else ''}" if first is not None else
               "no night would exceed the busiest seen so far, even at 100%"))


def _closure_call(sc, stage10, close_race=False):
    """Rule-based call. Never 'close permanently' from history alone: order transfer, capacity and coverage were never measured."""
    if sc.n_kept == 0:
        return "City-level decision (no store would remain); see the Stage 10 city call."
    reasons = []
    if sc.r_city_break_even > 1:
        reasons.append(f"{sc.city} still loses money even if every order moves, so the city decision comes first (Stage 10: {stage10})")
    if sc.get("over_busiest_100", 0) > 0:
        reasons.append("full transfer would push remaining stores past their busiest nights, so capacity is untested")
    if close_race:
        reasons.append("its loss is almost the same as the next stores', so history alone does not single it out")
    reasons.append("how many customers would move to another store was never measured")
    return ("Pilot, not a permanent closure: " + "; ".join(reasons) + ". A time-limited closure would measure transfer, delivery times "
            "and retention before anything is made permanent.")


def _nights(w0, w1):
    return SQ.run(STORE_NIGHTS_SQL.format(where=f"week between {int(w0)} and {int(w1)}"))



def a_store_ranking(q):
    """Rank individual night stores by total refund-adjusted night CM and by CM per order, with keep/close scenarios when asked."""
    t = _norm(q.text)
    w0, w1, _, _, label = _period(q)
    label = re.sub(r"^in [A-Za-z ,and]+?, ", "", label)
    per_order = _has(t, "per order", "an order", "each order", "average", "avg", "per night order", "margin per", "cm per")
    n = _store_n(t)
    where = f"week between {int(w0)} and {int(w1)}"
    order = "cm_per_order asc" if per_order else "cm_total asc"
    sql_all = STORE_RANKING_SQL.format(where=where, order=order).strip()
    st_all = SQ.run(sql_all)
    sql, st = sql_all, st_all
    if q.cities:
        sql = STORE_RANKING_SQL.format(where=where + " and city in (" + ", ".join(SQ._lit(c) for c in q.cities) + ")", order=order).strip()
        st = SQ.run(sql)
    scope = ("in " + " and ".join(q.cities)) if q.cities else "across all cities"
    st = st.reset_index(drop=True)
    by_total = st.sort_values(["cm_total", "store_id"]).reset_index(drop=True)
    by_po = st.sort_values(["cm_per_order", "store_id"]).reset_index(drop=True)
    rank_total = {sid: i + 1 for i, sid in enumerate(by_total.store_id)}
    rank_po = {sid: i + 1 for i, sid in enumerate(by_po.store_id)}
    top = st.head(n)
    rows = [[rank_total[r.store_id], rank_po[r.store_id], r.store_id, r.city, num(r.night_orders), inr(r.cm_total), inr(r.cm_per_order, 2),
             f"{r.orders_per_store_night:.1f}", f"{int(r.losing_nights)} of {int(r.store_nights)} ({pct(r.losing_share, 0)})",
             inr(r.cm_official_total), inr(r.store_cost_total), inr(r.margin_before_store, 2)] for r in st.itertuples()]
    what = "night CM per order" if per_order else "total night contribution losses"
    if n == 1:
        r = top.iloc[0]
        head = (f"The store with the {'worst ' + what if per_order else 'largest total night contribution loss'} {scope} is <b>{r.store_id}</b> ({r.city}): "
                f"<b>{inr(r.cm_total)}</b> in total, {inr(r.cm_per_order, 2)} per order ({label}). ")
    else:
        word = {2: "two", 3: "three", 4: "four", 5: "five"}.get(n, str(n))
        head = (f"These are the {word} stores with the {'worst ' + what if per_order else 'largest ' + what} {scope}. Over the period ({label}): "
                + "; ".join(f"<b>{r.store_id}</b> ({r.city}, {inr(r.cm_total)} total, {inr(r.cm_per_order, 2)}/order)" for r in top.itertuples()) + ". ")
    # the other ranking, always shown
    other = by_total if per_order else by_po
    head += (f"By {'total loss' if per_order else 'loss per order'} the order is different: "
             + ", ".join(f"{r.store_id} ({inr(r.cm_total) if per_order else inr(r.cm_per_order, 2)})" for r in other.head(max(n, 3)).itertuples()) + ". ")
    close_race, spread, spread_pct = False, None, None
    if len(st) > n:
        col = "cm_per_order" if per_order else "cm_total"
        spread = abs(st.iloc[n][col] - st.iloc[0][col])
        spread_pct = spread / abs(st.iloc[0][col]) if st.iloc[0][col] else float("nan")
        close_race = spread_pct < 0.02
        if close_race:
            head += (f"These losses are very similar: rank 1 and rank {n + 1} ({st.iloc[n].store_id}) differ by only "
                     f"<b>{inr(spread, 2 if per_order else 0)}</b> ({pct(spread_pct, 1)}){' over ' + str(int(st.iloc[0].store_nights)) + ' nights' if not per_order else ''}, "
                     f"so the exact order among them is not a meaningful difference. ")
    notes = ["Actual historical results: night only (00:00–04:00), refund-adjusted CM (22% of refunds), the approved definition. Total CM "
             "includes the ₹2,300 fixed cost per store-night; margin before store cost excludes it.",
             f"Sorted by {'CM per order' if per_order else 'total night CM'}, most negative first; the table also shows each store's rank by the "
             f"other measure. Every store is ranked from the data; nothing is fixed in advance."]
    if q.group:
        notes.append("You asked about a specific experiment group, but this answer cannot be split that way: the store-night table has no group split.")
    t2 = h2 = None
    closure = _has(t, "clos\\w*", "shut\\w*", "keep or", "should we")
    res = {"ranking": list(st.store_id[:max(n, 3)]), "ranking_per_order": list(by_po.store_id[:max(n, 3)]),
           "ranking_total": list(by_total.store_id[:max(n, 3)]), "by": "cm_per_order" if per_order else "cm_total",
           "spread_to_next": None if spread is None else round(float(spread), 2)}
    if closure:
        rec = D.report(10, "city_recommendations").set_index("city").recommendation.to_dict()
        nd = _nights(w0, w1)
        ids = list(top.store_id) if n > 1 or not _has(t, "first") else list(st.head(3).store_id)
        t2, res["closure"] = [], {}
        for sid in ids:
            sc = closure_scenarios(st_all, [sid], nd).iloc[0]
            t2.append([f"<b>{sid}</b> ({sc.city})",
                       f"{sid} {inr(sc.cm_closed_stores)}; {sc.city} {inr(sc.cm_city_keep)}",
                       f"{sc.city} night CM if closed, by share of orders moving: {_grid_text(sc)}",
                       _transfer_text(sc.r_city_break_even) + f" for {sc.city} to break even",
                       f"No transfer: {inr(sc.fixed_cost_avoided)} fixed cost avoided − {inr(sc.pre_store_margin_lost)} margin before store cost "
                       f"given up = <b>{inr(sc.cm_close_0 - sc.cm_city_keep, 0, sign=True)}</b>. Capacity: {_capacity_text(sc)}.",
                       _closure_call(sc, rec.get(sc.city, "n/a"), close_race)])
            res["closure"][sid] = {f"cm_close_{int(r * 100)}": round(float(sc[f"cm_close_{int(r * 100)}"]), 2) for r in TRANSFERS}
            res["closure"][sid]["gain_at_0"] = round(float(sc.cm_close_0 - sc.cm_city_keep), 2)
        if len(ids) > 1:
            al = closure_scenarios(st_all, ids, nd)
            t2.append([f"<b>All {len(ids)} together</b>", f"Affected cities {inr(al.cm_city_keep.sum())}",
                       "; ".join(f"{int(r * 100)}%: {inr(al[f'cm_close_{int(r * 100)}'].sum(), 0)}" for r in TRANSFERS),
                       "; ".join(f"{r.city}: {_transfer_text(r.r_city_break_even)}" for _, r in al.iterrows()),
                       f"No transfer: {inr(al.cm_close_0.sum() - al.cm_city_keep.sum(), 0, sign=True)}. "
                       + " ".join(f"Capacity in {r.city} ({r.kept}): {_capacity_text(r)}." for _, r in al.iterrows()),
                       " ".join(_closure_call(r, rec.get(r.city, "n/a")) for _, r in al.iterrows())])
        h2 = ["Store", "Actual night CM (historical)", "Keep/close scenario (simulated)", "Required order transfer", "Financial implication",
              "Recommendation"]
        if _has(t, "first"):
            head = (f"<b>If one store is considered first, it is {ids[0]}</b>, by total loss; but see below why a pilot is safer than a permanent closure. " + head)
        head += ("Closing any of them would have cut the period's loss even if no order moved, because the fixed cost avoided is larger than "
                 "the margin the store earns before that cost. That does not by itself mean close: see the decision table.")
        notes += ["Historical vs simulated: the ranking and the 'Actual' column are what happened. Every close figure is a simulation on "
                  "the same period, under an assumed share of orders moving to the same city's other stores.",
                  "Why the worst historical loss does not automatically mean close: closing also gives up the store's margin before the fixed "
                  "cost; customers may not move to another store; the remaining stores' capacity is only known up to their busiest night; "
                  "longer trips can add rider cost and late deliveries; and when the whole city loses money, the city is the better unit to decide on.",
                  "A pilot (time-limited closure) is safer than a permanent one when transfer is unmeasured, when full transfer would exceed "
                  "the remaining stores' busiest nights, or when several stores lose almost the same amount. All three apply here, so no "
                  "permanent closure is recommended from history alone.",
                  "Order transfer was never measured, because no store ever closed: 0–100% are assumptions, and the break-even transfer is a "
                  "threshold, not a prediction.",
                  "Delivery coverage is not measurable: the data has no store or customer locations, and on-time rates are published only by city."]
    return Answer(q, "observed" if not closure else "simulation", head, rows,
                  ["Rank (total loss)", "Rank (loss per order)", "Store", "City", "Night orders", "Total CM", "CM/order", "Orders/store-night",
                   "Loss-making nights", "Official CM (total)", "Fixed store-night cost (total)", "Margin/order before store cost"],
                  chart=_bar_chart(list(st.store_id[::-1]), list((st.cm_per_order if per_order else st.cm_total)[::-1]),
                                   "Night CM per order" if per_order else "Total night CM", horizontal=True),
                  table2=t2, header2=h2, table2_kind="simulation" if t2 else "",
                  table2_label=f"Simulated · same historical period ({label}) with an assumed share of orders moving; not observed",
                  notes=notes, next_questions=[f"What happens if we close {top.iloc[0].store_id}?", f"What is the Flip Point for {top.iloc[0].city}?"],
                  audit={**_audit("store_ranking", "STORE_RANKING_SQL via ask_sql.run (read-only)" + (" + closure_scenarios()" if closure else ""),
                                  {"cities": ", ".join(q.cities) if q.cities else "all (no city carried over)", "period": label, "slot": "night",
                                   "rank by": res["by"], "stores shown": n}, "data/public/store_nights.csv", res),
                         "validation": "Store figures reconciled with the planner and the private model in tests/test_ask_store_ranking.py",
                         "sql": sql},
                  context={"intent": "store_ranking", "cities": q.cities, "store": top.iloc[0].store_id})


def a_store_closure(q):
    """What happens to night CM if one named store closes (simulation; transfer is an assumption)."""
    w0, w1, _, _, label = _period(q)
    sql = STORE_RANKING_SQL.format(where=f"week between {int(w0)} and {int(w1)}", order="cm_total asc").strip()
    st = SQ.run(sql)
    if q.store not in set(st.store_id):
        return Answer(q, "unsupported", f"There is no night store called {q.store}.", notes=["Stores are SBEN00–03, SMUM00–03, SGUR00–03 and SHYD00–03."],
                      audit=_audit("store_closure", "-", {"store": q.store}, "data/public/store_nights.csv", "not found"))
    s = st.set_index("store_id").loc[q.store]
    sc = closure_scenarios(st, [q.store], _nights(w0, w1)).iloc[0]
    rank = int((st.store_id == q.store).values.argmax()) + 1
    rec = D.report(10, "city_recommendations").set_index("city").recommendation.to_dict()
    head = (f"<b>Actual</b> {label}: {q.store} ({s.city}) made {inr(s.cm_total)} at night (rank {rank} of {len(st)} by total loss); {s.city} made "
            f"{inr(sc.cm_city_keep)}. <b>Simulated closure</b>: with no order moving, {s.city} would have made <b>{inr(sc.cm_close_0)}</b> "
            f"({inr(sc.cm_close_0 - sc.cm_city_keep, 0, sign=True)}: {inr(sc.fixed_cost_avoided)} fixed cost avoided minus {inr(sc.pre_store_margin_lost)} "
            f"margin before store cost given up); with every order moving, <b>{inr(sc.cm_close_100)}</b>. "
            f"Break-even transfer for {s.city}: {_transfer_text(sc.r_city_break_even)}.")
    rows = [["Keep (actual, historical)", "–", inr(sc.cm_city_keep), "–", f"{sc.per_sn_0:.1f} (other stores now)", "–"]]
    for r in TRANSFERS:
        k = int(r * 100)
        rows.append([f"Close, {k}% of its orders move (simulated)", num(r * sc.orders_closed), inr(sc[f"cm_close_{k}"]),
                     inr(sc[f"cm_close_{k}"] - sc.cm_city_keep, 0, sign=True), f"{sc[f'per_sn_{k}']:.1f}",
                     pct(sc[f"over_busiest_{k}"], 0)])
    t2 = [["Orders to transfer", f"{num(sc.orders_closed)} ({sc.orders_closed_per_night:.1f} a night)"],
          ["No-transfer check", f"{inr(sc.fixed_cost_avoided)} fixed cost avoided − {inr(sc.pre_store_margin_lost)} margin before store cost = "
                                f"{inr(sc.fixed_cost_avoided - sc.pre_store_margin_lost, 0, sign=True)} (equals the store's own loss reversed)"],
          [f"Transfer for {s.city} to break even", _transfer_text(sc.r_city_break_even)],
          ["Capacity (measurable part)", _capacity_text(sc)],
          ["Delivery coverage", "Not measurable: no store or customer locations in the data; on-time rates are published only by city."],
          ["Recommendation (rule-based)", _closure_call(sc, rec.get(s.city, "n/a"))]]
    return Answer(q, "simulation", head, rows,
                  ["Scenario", "Orders moved", f"{s.city} night CM", "Change vs keeping it", "Orders per remaining store-night",
                   "Remaining store-nights busier than any seen so far"],
                  table2=t2, header2=["Closure check", ""], table2_kind="simulation",
                  table2_label=f"Simulated · same historical period ({label}) with an assumed share of orders moving; not observed",
                  notes=["Order transfer was never measured (no store ever closed): 0–100% are assumptions and the break-even transfer is a "
                         "threshold, not a prediction.",
                         "Moved orders earn the remaining stores' margin before the store cost; no extra ₹2,300 is added because those stores already pay it.",
                         "Capacity: each night, the closed store's orders are spread evenly over the remaining stores and compared with the busiest "
                         "store-night seen so far. That level is an observation, not a proven limit.",
                         "Not modelled: extra rider cost or late deliveries from longer trips, and any effect on daytime orders."],
                  next_questions=[f"What is the Flip Point for {s.city}?", "Which three stores lose the most money at night?"],
                  audit={**_audit("store_closure", "STORE_RANKING_SQL via ask_sql.run + closure_scenarios()", {"store": q.store, "period": label, "slot": "night"},
                                  "data/public/store_nights.csv",
                                  {**{f"cm_close_{int(r * 100)}": round(float(sc[f"cm_close_{int(r * 100)}"]), 2) for r in TRANSFERS},
                                   "cm_keep": round(float(sc.cm_city_keep), 2), "r_city": round(float(sc.r_city_break_even), 4),
                                   "fixed_cost_avoided": round(float(sc.fixed_cost_avoided), 2), "pre_store_margin_lost": round(float(sc.pre_store_margin_lost), 2)}),
                         "validation": "Scenario arithmetic checked in tests/test_ask_store_ranking.py", "sql": sql},
                  context={"intent": "store_closure", "cities": [s.city], "store": q.store})


# ---------------------------------------------------------------------------- hour bands: rank by the metric that was asked
BAND_SQL = """
select case when hour < 2 then '00:00–02:00' when hour < 4 then '02:00–04:00' when hour < 11 then '04:00–11:00'
            when hour < 17 then '11:00–17:00' else '17:00–24:00' end as band,
       sum(orders) as orders,
       sum(contribution_margin) as cm_total,
       sum(contribution_margin) / sum(orders) as cm_per_order,
       sum(net_revenue) as net_revenue,
       sum(net_revenue) / sum(orders) as nr_per_order,
       sum(gmv) / sum(orders) as aov
from orders_hourly
where {where}
group by 1
order by 1
"""
BAND_METRIC = {"orders": ("Delivered orders", lambda v: num(v)), "cm_total": ("Total contribution margin", lambda v: inr(v, 0)),
               "cm_per_order": ("Contribution margin per order", lambda v: inr(v, 2)), "net_revenue": ("Net revenue", lambda v: inr(v, 0)),
               "nr_per_order": ("Net revenue per order", lambda v: inr(v, 2)), "aov": ("Average order value", lambda v: inr(v, 2))}


def band_metrics(t):
    """Which measure(s) an hour-band ranking question asks for. Order volume is chosen only when nothing else is named."""
    per_order = bool(re.search(r"\bper (\w+ )?order\b|\ban order\b|\beach order\b|\bper delivered order\b", t))
    money = _has(t, "contribution\\w*", "cm", "margin", "profit\\w*", "loss(es)?", "los(e|es|ing)", "earn\\w*", "make money")
    out = []
    if _has(t, "aov", "average order value", "order value", "basket( size)?", "ticket size", "average order"):
        out.append("aov")
    if _has(t, "revenue"):
        out.append("nr_per_order" if per_order and not money else "net_revenue")
    if money:
        total = _has(t, "total", "overall", "generat\\w*", "in rupees", "sum", "largest loss", "biggest loss", "largest total loss")
        if (per_order and total) or (_has(t, "profitab\\w*", "best", "worst", "worse", "better") and not per_order and not total):
            out += ["cm_total", "cm_per_order"]
        elif per_order:
            out.append("cm_per_order")
        else:
            out.append("cm_total" if total or _has(t, "contribution") else "cm_per_order")
    if not out and _has(t, "profitab\\w*", "best", "worst", "perform\\w*", "worse", "better", "weaker", "stronger"):
        out = ["cm_total", "cm_per_order"]
    if not out:
        out = ["orders"]
    return list(dict.fromkeys(out))


def band_low(t):
    return _has(t, "lowest", "least", "worst", "worse", "weaker", "smallest", "fewest", "weakest", "quietest", "largest (total )?loss(es)?",
                "biggest (total )?loss(es)?", "most (negative|unprofitable|loss\\w*)", "los(e|es|ing) (the )?most")


def a_band_ranking(q):
    t = _norm(q.text)
    w0, w1, _, _, label = _period(q)
    where = f"week between {int(w0)} and {int(w1)}"
    if q.cities:
        where += " and city in (" + ", ".join(SQ._lit(c) for c in q.cities) + ")"
    sql = BAND_SQL.format(where=where).strip()
    d = SQ.run(sql).set_index("band")
    named = _bands_all(t)
    if len(named) >= 2:
        d = d.loc[[BAND_LABEL[k] for k in named]]          # "which of 00–02 and 02–04 is worse?" compares only those
    ms, low = band_metrics(t), band_low(t)
    winners = {}
    parts = []
    loss_words = _has(t, "loss(es)?", "los(e|es|ing)")
    for m in ms:
        w = d[m].idxmin() if low else d[m].idxmax()
        winners[m] = w
        name, f = BAND_METRIC[m]
        if low and loss_words and m == "cm_total" and d.loc[w, m] < 0:
            lab = "largest total loss"
        elif low and loss_words and m == "cm_per_order" and d.loc[w, m] < 0:
            lab = "largest loss per order"
        else:
            lab = f"{'lowest' if low else 'highest'} {name.lower()}"
        parts.append(f"{lab[0].upper() + lab[1:] if not parts else lab}: <b>{w}</b> ({f(d.loc[w, m])})")
    head = "; ".join(parts) + (f" ({label}, comparing {' and '.join(d.index)})." if len(named) >= 2 else f" ({label}, all hours, IST).")
    if {"cm_total", "cm_per_order"} <= set(ms) and winners["cm_total"] != winners["cm_per_order"]:
        wt, wp = winners["cm_total"], winners["cm_per_order"]
        vol = (d.orders.idxmin() if low else d.orders.idxmax()) == wt
        head += (f" They are different measures: the total also depends on how many orders a band has"
                 + (f" ({wt} has the {'fewest' if low else 'most'}, {num(d.loc[wt, 'orders'])})" if vol else "")
                 + f", while {wp} {'loses the most' if low else 'earns the most'} on each order "
                 f"({inr(d.loc[wp, 'cm_per_order'], 2)} vs {inr(d.loc[wt, 'cm_per_order'], 2)} for {wt}).")
    cols = ["orders", "cm_total", "cm_per_order"] + [m for m in ("net_revenue", "nr_per_order", "aov") if m in ms]
    rows = [[b] + [BAND_METRIC[c][1](r[c]) for c in cols] for b, r in d.iterrows()]
    notes = ["Observed historical data. Contribution margin is refund-adjusted (22% of refunds), the approved definition; the ₹2,300 "
             "store-night cost falls only on night hours (00:00–04:00).",
             f"Ranked by {', '.join(BAND_METRIC[m][0].lower() for m in ms)}. Each measure is ranked separately; nothing is fixed in advance.",
             "Bands use the hour the order was placed (IST). There are no orders between 04:00 and 06:00."]
    if q.group:
        notes.append("You asked about a specific experiment group, but this answer cannot be split that way: the hourly file has no group split.")
    m0 = ms[0]
    return Answer(q, "observed", head, rows, ["Hour band (IST)"] + [BAND_METRIC[c][0] for c in cols],
                  chart=_bar_chart(list(d.index), list(d[m0]), BAND_METRIC[m0][0]), notes=notes,
                  next_questions=["Which hour band has the highest contribution per order?", "Which city loses the most at night?"],
                  audit={**_audit("band_ranking", "BAND_SQL via ask_sql.run (read-only)",
                                  {"period": label, "cities": ", ".join(q.cities) if q.cities else "all", "metrics": ", ".join(ms),
                                   "direction": "lowest first" if low else "highest first"}, "data/public/orders_hourly.csv",
                                  {"winners": winners, "metrics": ms}),
                         "validation": "Band figures reconciled with the planner and the private model in tests/test_ask_band_ranking.py",
                         "sql": sql},
                  data=d.reset_index(), context={"intent": "band_ranking", "cities": q.cities})


# ---------------------------------------------------------------------------- refunds: rate vs contribution impact, night and day
def a_refund_impact(q):
    """Observed refund rates and the calculated CM impact of refunds (22% of refunded amounts, approved Option A), night vs day."""
    label = _period(q)[4]
    v, sqls = {}, []
    for slot in ("night", "day"):
        for m in ("refund_rate", "cm_official_per_order", "cm_per_order", "refund_loss", "orders", "refund_amount", "gmv"):
            f = {"slot": slot, **({"city": list(q.cities)} if q.cities else {}), **({"week": q.weeks} if q.weeks else {})}
            v[(slot, m)], sql = _val(m, **f)
            sqls.append(f"-- {slot}: {m}\n{sql}")
    imp = {s_: -v[(s_, "refund_loss")] / v[(s_, "orders")] for s_ in ("night", "day")}           # negative: lowers CM
    for s_ in ("night", "day"):   # the impact per order is exactly the gap between official and adjusted CM
        assert abs((v[(s_, "cm_per_order")] - v[(s_, "cm_official_per_order")]) - imp[s_]) < 1e-6
    gap_adj = v[("night", "cm_per_order")] - v[("day", "cm_per_order")]
    refund_part = imp["night"] - imp["day"]
    # the sentence uses the per-order figures as displayed (2 decimals), so its parts add up exactly as a reader would check them
    r2 = lambda x: round(float(x), 2)                                                     # noqa: E731
    gap_disp = r2(v[("night", "cm_per_order")]) - r2(v[("day", "cm_per_order")])
    refund_disp = r2(imp["night"]) - r2(imp["day"])
    off_disp = r2(v[("night", "cm_official_per_order")]) - r2(v[("day", "cm_official_per_order")])
    assert abs(gap_disp - (off_disp + refund_disp)) < 0.015
    rows = [["Refund rate (refunded ÷ GMV) · observed", pct(v[("night", "refund_rate")], 2), pct(v[("day", "refund_rate")], 2)],
            ["Refunded amount · observed", inr(v[("night", "refund_amount")]), inr(v[("day", "refund_amount")])],
            ["Delivered orders · observed", num(v[("night", "orders")]), num(v[("day", "orders")])],
            ["Official CM per order (before refund adjustment) · calculated", inr(v[("night", "cm_official_per_order")], 2), inr(v[("day", "cm_official_per_order")], 2)],
            ["Refund-adjusted CM per order · calculated", inr(v[("night", "cm_per_order")], 2), inr(v[("day", "cm_per_order")], 2)],
            ["Refund impact per order (22% of refunds) · calculated", inr(imp["night"], 2), inr(imp["day"], 2)],
            ["Total refund-related CM impact · calculated", inr(-v[("night", "refund_loss")]), inr(-v[("day", "refund_loss")])]]
    more = v[("night", "refund_rate")] > v[("day", "refund_rate")]
    bigger_total = v[("night", "refund_loss")] > v[("day", "refund_loss")]
    head = (f"<b>{'Yes, night refunds are higher' if more else 'No, night refunds are not higher'} relative to GMV</b>: {pct(v[('night', 'refund_rate')], 2)} at night vs "
            f"{pct(v[('day', 'refund_rate')], 2)} by day (observed, {label}). Refunds cut contribution by <b>{inr(-imp['night'], 2)}</b> per night order "
            f"(official {inr(v[('night', 'cm_official_per_order')], 2)} → adjusted {inr(v[('night', 'cm_per_order')], 2)}) and "
            f"<b>{inr(-imp['day'], 2)}</b> per day order ({inr(v[('day', 'cm_official_per_order')], 2)} → {inr(v[('day', 'cm_per_order')], 2)}). "
            f"In total the night impact is {inr(-v[('night', 'refund_loss')])} against {inr(-v[('day', 'refund_loss')])} by day: "
            + ("larger, " if bigger_total else "smaller, because day has far more orders, ")
            + f"so the higher night rate does {'' if bigger_total else 'not '}mean a larger total impact. "
            f"Of the {inr(abs(gap_disp), 2)} per-order gap between night and day CM, refunds explain only <b>{inr(abs(refund_disp), 2)}</b> "
            f"({pct(abs(refund_part) / abs(gap_adj), 1)}); the other {inr(abs(gap_disp) - abs(refund_disp), 2)} is already there on the official "
            f"formula, before any refund adjustment.")
    t_ = _norm(q.text)
    if _has(t_, "impact per (\\w+ )?order", "(loss|adjustment|deduction|cost) per (\\w+ )?order") and not _has(t_, "higher", "more frequent", "than day"):
        sl = q.slot or "night"
        head = (f"Refund impact per {sl} order{' in ' + ', '.join(q.cities) if q.cities else ''}: <b>{inr(imp[sl], 2)}</b> "
                f"(22% of refunds; official {inr(v[(sl, 'cm_official_per_order')], 2)} → adjusted {inr(v[(sl, 'cm_per_order')], 2)}). " + head)
    return Answer(q, "observed", head, rows, ["Measure", "Night (00–04)", "Day (06–24)"],
                  notes=["Observed: refund rates, refunded amounts and orders. Calculated with the approved method: refund impact = 22% of the "
                         "refunded amount (the goods margin given back), so the impact per order equals official CM minus refund-adjusted CM exactly.",
                         "A higher refund rate does not by itself give the CM impact: the impact depends on refunded rupees per order (refund rate × "
                         "order value), and the total also depends on how many orders there are.",
                         "Refunds are linked to their original order (its city, hour, night/day and group). Night is 00:00–04:00 IST; there are no "
                         "orders 04:00–06:00, so day is effectively 06:00–24:00."],
                  next_questions=["What is the refund rate by city at night?", "Why is night delivery losing money?"],
                  audit={**_audit("refund_impact", "ask_sql planner (14 read-only queries)", {"period": label, "cities": ", ".join(q.cities) if q.cities else "all"},
                                  "data/public/orders_daily.csv",
                                  {"impact_per_order": {k: round(float(x), 4) for k, x in imp.items()},
                                   "refund_share_of_gap": round(float(refund_part / gap_adj), 6)}),
                         "validation": "Reconciled with the private model in tests/test_ask_refund_break_even.py", "sql": "\n\n".join(sqls)},
                  context={"intent": "refund_impact", "cities": q.cities})


# ---------------------------------------------------------------------------- stores: break-even orders per store-night
def store_break_even_table(w0=9, w1=16):
    """Per store: observed average orders per store-night, margin per order before the fixed store cost (refund-adjusted),
    break-even orders = fixed cost per store-night / that margin, gap and share of break-even achieved."""
    sql = STORE_RANKING_SQL.format(where=f"week between {int(w0)} and {int(w1)}", order="cm_total asc").strip()
    st = SQ.run(sql)
    st["cost_per_store_night"] = st.store_cost_total / st.store_nights
    m = st.margin_before_store_total / st.night_orders
    st["margin_per_order"] = m
    st["break_even"] = np.where(m > 0, st.cost_per_store_night / m.where(m > 0), np.inf)
    st["break_even_ceil"] = np.where(np.isfinite(st.break_even), np.ceil(st.break_even - 1e-9), np.inf)
    st["gap"] = st.break_even - st.orders_per_store_night
    st["achieved"] = np.where(np.isfinite(st.break_even), st.orders_per_store_night / st.break_even, 0.0)
    # two separate rankings, never mixed: by additional orders needed (exact gap) and by share of break-even achieved
    order = st.sort_values(["achieved", "store_id"], ascending=[False, True]).index
    st.loc[order, "rank_pct"] = range(1, len(order) + 1)
    st["rank_pct"] = st["rank_pct"].astype(int)
    gap_key = st.gap.where(np.isfinite(st.gap), np.inf)
    st = st.assign(_g=gap_key).sort_values(["_g", "store_id"]).drop(columns="_g").reset_index(drop=True)
    st["rank_gap"] = st.index + 1
    st["rank"] = st["rank_gap"]
    return st, sql


def city_break_even_table(w0=9, w1=16):
    """Per city, from the same store query: orders per store-night, margin per order before the fixed store cost,
    break-even orders per store-night = fixed cost per store-night / margin, and share of break-even achieved."""
    st, sql = store_break_even_table(w0, w1)
    g = st.groupby("city").agg(orders=("night_orders", "sum"), nights=("store_nights", "sum"),
                               margin=("margin_before_store_total", "sum"), cost=("store_cost_total", "sum")).reset_index()
    g["orders_per_store_night"] = g.orders / g.nights
    g["margin_per_order"] = g.margin / g.orders
    g["cost_per_store_night"] = g.cost / g.nights
    g["break_even"] = g.cost_per_store_night / g.margin_per_order
    g["achieved"] = g.orders_per_store_night / g.break_even
    return g.sort_values("achieved", ascending=False).reset_index(drop=True), sql


def a_city_break_even(q):
    w0, w1, _, _, label = _period(q)
    g, sql = city_break_even_table(w0, w1)
    if q.cities:
        g = g[g.city.isin(q.cities)].reset_index(drop=True)
    rows = [[i + 1, r.city, f"{r.orders_per_store_night:.1f}", f"{r.break_even:.1f}", f"{r.break_even - r.orders_per_store_night:+.1f}",
             pct(r.achieved, 1), inr(r.margin_per_order, 2)] for i, r in g.iterrows()]
    top, bot = g.iloc[0], g.iloc[-1]
    n_at = int((g.achieved >= 1).sum())
    head = (f"<b>{top.city}</b> is closest to break-even, {label}: its stores average <b>{top.orders_per_store_night:.1f}</b> night orders "
            f"against <b>{top.break_even:.1f}</b> needed (<b>{pct(top.achieved, 1)}</b> of break-even). "
            f"{bot.city} is furthest ({pct(bot.achieved, 1)}). "
            + ("No city reaches break-even." if n_at == 0 else f"{n_at} reach break-even."))
    return Answer(q, "observed", head, rows,
                  ["Rank", "City", "Actual orders / store-night", "Break-even orders / store-night", "Order gap", "Break-even achieved",
                   "Margin per order before store cost"],
                  why="Break-even orders per store-night = fixed store cost per store-night (₹2,300) ÷ margin per order before that cost "
                      "(after the 22% refund loss). A city is the total of its stores.",
                  notes=["For each store's own figure, ask: How many night orders would each store need to break even?",
                         "These are observed figures. The Decision simulator's city shares of break-even ("
                         + ", ".join(f"{c} {pct(v, 0)}" for c, v in D.report(10, "city_recommendations").set_index("city").share_of_break_even.items())
                         + ") are on the 4-week forecast for 23 Nov – 20 Dec 2026, so they differ slightly."],
                  next_questions=["How many night orders would each store need to break even?", "Which city loses the most at night?"],
                  audit=_audit("city_break_even", "store query (published store-nights) summed by city", {"weeks": f"{w0}–{w1}"},
                               "data/public/store_nights.csv", {r.city: round(float(r.achieved), 4) for _, r in g.iterrows()}) | {"sql": sql},
                  context={"intent": "city_break_even", "cities": q.cities})


def a_store_break_even(q):
    t = _norm(q.text)
    w0, w1, _, _, label = _period(q)
    st, sql = store_break_even_table(w0, w1)
    if q.cities:
        st = st[st.city.isin(q.cities)].reset_index(drop=True)
    pct_up = _fee_demand(t) if re.search(r"\d+ ?(%|percent)", t) else 0.0
    if pct_up and pct_up > 0:
        return a_store_growth_sim(q, pct_up)                 # a growth question gets the real simulation, not this table
    st = st.sort_values(["gap", "store_id"]).reset_index(drop=True) if q.cities else st
    rows = [[int(r.rank_gap), int(r.rank_pct), r.store_id, r.city, f"{r.orders_per_store_night:.1f}",
             (f"{r.break_even:.2f} (→ {int(r.break_even_ceil)})" if np.isfinite(r.break_even) else "not reachable"),
             (f"{r.gap:+.2f}" if np.isfinite(r.gap) else "–"), pct(r.achieved, 1), inr(r.margin_per_order, 2)]
            for _, r in st.iterrows()]
    at = st[st.achieved >= 1]
    neg = st[st.margin_per_order <= 0]
    by_gap = st.sort_values(["gap", "store_id"])
    by_pct = st.sort_values(["achieved", "store_id"], ascending=[False, True])
    close3, far3 = by_gap.head(3), by_gap.tail(3).iloc[::-1]
    close3p, far3p = by_pct.head(3), by_pct.tail(3).iloc[::-1]
    # volume or margin? break-even at the network's average margin vs each store's own
    m_all = st.margin_before_store_total.sum() / st.night_orders.sum()
    be_avg_margin = D.STORE_NIGHT_COST / m_all
    margin_effect = (st.break_even - be_avg_margin)
    gap_own = float(st.gap[np.isfinite(st.gap)].sum())
    gap_avg = float((be_avg_margin - st.orders_per_store_night).sum())
    lead = ""
    sim = None
    if q.store:
        r = st.set_index("store_id").loc[q.store] if q.store in set(st.store_id) else None
        if r is not None:
            lead += (f"<b>{q.store}</b> ({r.city}) averages {r.orders_per_store_night:.1f} orders a night (observed) and needs "
                     f"{r.break_even:.2f}, i.e. <b>{int(r.break_even_ceil)}</b> whole orders (calculated): about "
                     f"<b>{int(np.ceil(r.break_even - r.orders_per_store_night - 1e-9))} more orders a night</b>, {pct(r.achieved, 1)} of break-even "
                     f"(rank {int(r.rank_gap)} of {len(st)} by additional orders needed, rank {int(r.rank_pct)} by share achieved). ")
    if _has(t, "can any", "any stores?", "already", "at (its|their) current", "current (order )?volume"):
        lead = (f"<b>{'No' if at.empty else 'Yes'}: {'no store is' if at.empty else ', '.join(at.store_id) + ' ' + ('is' if len(at) == 1 else 'are')} "
                f"at break-even at current volume</b>" + (f"; the closest, {by_gap.iloc[0].store_id}, reaches {pct(by_gap.iloc[0].achieved, 1)}. " if at.empty else ". ")) + lead
    head = (lead + f"Break-even orders per store-night = ₹2,300 fixed cost ÷ margin per order before that cost ({label}). "
            f"<b>By additional orders needed</b> (the table's order): closest " + ", ".join(f"<b>{r.store_id}</b> ({r.gap:.2f} more a night)" for r in close3.itertuples())
            + "; furthest " + ", ".join(f"{r.store_id} ({r.gap:.2f})" for r in far3.itertuples()) + ". "
            + f"<b>By share of break-even achieved</b>: closest " + ", ".join(f"{r.store_id} ({pct(r.achieved, 1)})" for r in close3p.itertuples())
            + "; furthest " + ", ".join(f"{r.store_id} ({pct(r.achieved, 1)})" for r in far3p.itertuples()) + ". "
            + (f"{len(at)} store{'s are' if len(at) != 1 else ' is'} at or above break-even. " if len(at) else "No store is at break-even at its current volume. ")
            + (f"{len(neg)} store(s) earn nothing per order before the fixed cost, so more orders alone cannot help them. " if len(neg) else "")
            + f"The gap is mainly order volume: every store earns a positive margin per order before the fixed cost "
              f"({inr(st.margin_per_order.min(), 2)}–{inr(st.margin_per_order.max(), 2)}), and at the network-average margin "
              f"({inr(m_all, 2)}) a store would still need {be_avg_margin:.1f} orders a night, while the busiest store averages "
              f"{st.orders_per_store_night.max():.1f}. Giving every store the average margin would change the stores' combined gap only from "
              f"{gap_own:.1f} to {gap_avg:.1f} orders a night.")
    _, fnotes = _filters(q, {"city", "weeks", "store"}, label, {"group": "a store serves both experiment groups, so store-nights have no group split"})
    notes = fnotes + ["Observed: average delivered night orders per store-night and the margin per order before the fixed cost (refund-adjusted, "
             "approved definition). Calculated: the break-even threshold, the gap and the share achieved. The final CM per order (after the "
             "store cost) is never used as the denominator.",
             "Break-even is shown exactly and rounded up to the next whole order (in brackets) for operations.",
             "Two separate rankings, never mixed: the table is sorted by the exact order gap (break-even − actual, unrounded), smallest first; "
             "the second rank column orders stores by share of break-even achieved (actual ÷ break-even). Neither is by total loss.",
             f"Combined gap of all stores, from unrounded values: {gap_own:.2f} orders a night."]
    if sim is not None:
        notes.append("The percentage increase is a simulated what-if on the observed period; it assumes margin per order stays the same.")
    return Answer(q, "simulation" if sim is not None else "observed", head, rows,
                  ["Rank by order gap", "Rank by % achieved", "Store", "City", "Actual orders/night", "Break-even orders/night", "Order gap",
                   "Break-even achieved", "Margin/order before store cost"],
                  chart=_bar_chart(list(st.store_id[::-1]), list(st.gap[::-1]), "Additional orders a night needed to break even", horizontal=True),
                  notes=notes, next_questions=["Which stores can become profitable with a 10% increase in orders?", "What is the Flip Point for Mumbai?"],
                  audit={**_audit("store_break_even", "STORE_RANKING_SQL via ask_sql.run + store_break_even_table()",
                                  {"period": label, "cities": ", ".join(q.cities) if q.cities else "all", "store": q.store or "all",
                                   "orders increase (simulated)": pct_up or "none"}, "data/public/store_nights.csv",
                                  {"closest_by_gap": list(close3.store_id), "furthest_by_gap": list(far3.store_id),
                                   "closest_by_pct": list(close3p.store_id), "furthest_by_pct": list(far3p.store_id),
                                   "combined_gap": round(gap_own, 4), "at_break_even": list(at.store_id),
                                   "break_even": {r.store_id: round(float(r.break_even), 4) for r in st.itertuples()}}),
                         "validation": "Reconciled with the private model in tests/test_ask_refund_break_even.py", "sql": sql},
                  context={"intent": "store_break_even", "cities": q.cities, "store": q.store})


# ---------------------------------------------------------------- store-level order-growth simulation (separate from the historical table)
STORE_GROWTH_SQL = """
with nights as (                                -- one row per store-night (published, no IDs below store level)
    select store_id, city, orders, store_night_cost,
           contribution_margin,                                       -- already refund-adjusted: NR - rider - packaging - store cost - 22% of refunds
           contribution_margin + store_night_cost as margin_before_store,   -- refund-adjusted margin before the fixed cost (refund counted once)
           orders * (1 + {growth}) * ((contribution_margin + store_night_cost) / orders)
               - store_night_cost as sim_cm                            -- orders x (1 + growth) x same margin per order - same fixed cost
    from store_nights
    where {where}
)
select store_id, city,
       count(*) as store_nights,
       sum(orders) as orders,
       avg(orders) as cur_orders_per_night,
       avg(orders) * (1 + {growth}) as sim_orders_per_night,
       sum(margin_before_store) / sum(orders) as margin_per_order,
       sum(store_night_cost) / count(*) as fixed_cost_per_night,
       sum(store_night_cost) / count(*) / (sum(margin_before_store) / sum(orders)) as break_even_orders,
       avg(orders) * (sum(margin_before_store) / sum(orders)) - sum(store_night_cost) / count(*) as cur_cm_per_night,
       avg(orders) * (1 + {growth}) * (sum(margin_before_store) / sum(orders)) - sum(store_night_cost) / count(*) as sim_cm_per_night,
       sum(contribution_margin) as cur_cm_total,
       sum(sim_cm) as sim_cm_total
from nights
group by store_id, city
order by sim_cm_per_night desc, store_id
"""


def store_growth_sim(growth=0.10, w0=9, w1=16, cities=None):
    """Simulate every store's night orders rising by `growth` with margin per order and the ₹2,300 fixed cost unchanged."""
    where = f"week between {int(w0)} and {int(w1)}"
    if cities:
        where += " and city in (" + ", ".join(SQ._lit(c) for c in cities) + ")"
    sql = STORE_GROWTH_SQL.format(growth=float(growth), where=where).strip()
    d = SQ.run(sql)
    d["inc_cm_per_night"] = d.sim_cm_per_night - d.cur_cm_per_night
    d["inc_cm_total"] = d.sim_cm_total - d.cur_cm_total
    d["profitable_now"] = d.cur_cm_per_night > 0
    d["profitable_sim"] = d.sim_cm_per_night > 0
    d["newly"] = d.profitable_sim & ~d.profitable_now
    return d.reset_index(drop=True), sql


def a_store_growth_sim(q, growth=None):
    t = _norm(q.text)
    growth = growth if growth is not None else (_fee_demand(t) or 0.10)
    w0, w1, _, _, label = _period(q)
    d, sql = store_growth_sim(growth, w0, w1, q.cities or None)
    cur, sim_ = d.cur_cm_total.sum(), d.sim_cm_total.sum()
    inc = sim_ - cur
    new = d[d.newly]
    g = pct(growth, 0, sign=True)
    rows = [[r.store_id, r.city, f"{r.cur_orders_per_night:.2f}", f"{r.sim_orders_per_night:.2f}", f"{r.break_even_orders:.2f}",
             inr(r.cur_cm_per_night, 0), inr(r.sim_cm_per_night, 0), inr(r.inc_cm_per_night, 0, sign=True),
             "Yes" if r.newly else ("already profitable" if r.profitable_now else "No")] for r in d.itertuples()]
    rows2 = [["Current total night CM (store-night records)", inr(cur)], [f"Simulated total night CM ({g} orders)", inr(sim_)],
             ["Total incremental CM", inr(inc, 0, sign=True)], ["Stores profitable before", f"{int(d.profitable_now.sum())} of {len(d)}"],
             ["Stores profitable after", f"{int(d.profitable_sim.sum())} of {len(d)}"],
             ["Newly profitable stores", ", ".join(new.store_id) if len(new) else "none"]]
    _cs = (" " + " and ".join(q.cities)) if q.cities else ""
    head = (f"<b>Simulation: if every{_cs} store's night orders rose {g}</b> (margin per order and the ₹2,300 fixed cost unchanged), "
            + (f"<b>{len(new)}</b> store{'s' if len(new) != 1 else ''} would become profitable: <b>{', '.join(new.store_id)}</b>"
               + "".join(f" ({r.cur_orders_per_night:.2f} → {r.sim_orders_per_night:.2f} orders a night vs {r.break_even_orders:.2f} needed)" for r in new.itertuples())
               if len(new) else "<b>no</b> store would become profitable")
            + f". Total night CM{(' in' + _cs) if _cs else ''} would improve by <b>{inr(inc, 0)}</b> ({re.sub(r'^in [^,]+, ', '', label)}: {inr(cur)} → {inr(sim_)}). "
            f"Stores profitable: {int(d.profitable_now.sum())} before, {int(d.profitable_sim.sum())} after.")
    return Answer(q, "simulation", head, rows,
                  ["Store", "City", "Current orders/night", "Simulated orders/night", "Break-even orders", "Current CM/store-night",
                   "Simulated CM/store-night", "Incremental CM/store-night", "Newly profitable?"],
                  table2=rows2, header2=["Network summary", "Value"], table2_kind="simulation",
                  table2_label=f"Simulation · network totals from the individual store-night records, {g} orders",
                  chart=_bar_chart(list(d.store_id[::-1]), list(d.sim_cm_per_night[::-1]), "Simulated CM per store-night (₹)", horizontal=True),
                  why=("Each extra order adds the store's margin per order before the fixed cost; the ₹2,300 per store-night does not change, "
                       "so incremental CM = extra orders × margin per order."),
                  notes=["Simulation, not observed history: it applies the growth to the observed weeks with everything else unchanged.",
                         "Margin per order before the fixed cost = contribution margin + store-night cost. Contribution margin in the data is "
                         "already net revenue − rider − packaging − store-night cost − 22% of refunds, so the refund adjustment is counted once. "
                         "Adding the refund loss back would give the official (non-refund-adjusted) margin instead.",
                         "Profitable = average CM per store-night above zero (orders above break-even). Individual nights still vary around that average.",
                         "Network totals are summed over every store-night record and reconcile to the sum of the 16 store totals."],
                  next_questions=["How many night orders would each store need to break even?", "What is the Flip Point for Mumbai?"],
                  audit={**_audit("store_growth_sim", "STORE_GROWTH_SQL via ask_sql.run + store_growth_sim(growth)",
                                  {"period": label, "cities": ", ".join(q.cities) if q.cities else "all 16 stores", "order growth (simulated)": g,
                                   "fixed cost per store-night": "₹2,300 (unchanged)"}, "data/public/store_nights.csv",
                                  {"current_cm": round(float(cur), 2), "simulated_cm": round(float(sim_), 2), "incremental": round(float(inc), 2),
                                   "profitable_before": int(d.profitable_now.sum()), "profitable_after": int(d.profitable_sim.sum()),
                                   "newly_profitable": list(new.store_id)}),
                         "validation": "tests/test_store_growth_sim.py (10% simulation: growth, fixed cost, margin, refund-once, totals, private-model check)",
                         "sql": sql},
                  context={"intent": "store_growth_sim", "cities": q.cities})


# ---------------------------------------------------------------------------- experiment: daytime orders, other metrics by group
def a_experiment_day(q):
    e = D.effect("Day orders per assigned user (spillover)")
    sig = e.p_value < 0.05
    head = (f"<b>{'Yes' if sig and e.difference > 0 else 'No'}</b>, free delivery customers did {'' if sig and e.difference > 0 else 'not '}order "
            f"measurably more during the day: {e.free_delivery:.3f} vs {e.control:.3f} day orders per assigned customer over the 8 weeks "
            f"({pct(e.relative_lift, 1, sign=True)}, 95% CI {pct(e.lift_ci_low, 1)} to {pct(e.lift_ci_high, 1)}, p = {e.p_value:.2f}).")
    rows = [["Day orders per assigned customer", f"{e.free_delivery:.4f}", f"{e.control:.4f}", f"{e.difference:+.4f} ({e.diff_ci_low:+.4f} to {e.diff_ci_high:+.4f})",
             pct(e.relative_lift, 1, sign=True), f"{e.p_value:.2f}"]]
    return Answer(q, "observed", head, rows, ["Measure", "Free delivery", "Control", "Difference (95% CI)", "Relative", "p-value"],
                  notes=_exp_notes(q) + ["Randomised comparison by intention-to-treat (every assigned customer counts). Verified Stage 6 result.",
                                         "Free delivery applied to night orders only; this checks whether it spilled over into daytime ordering."],
                  next_questions=["Did free night delivery create long-term habits?", "Did free delivery pay for itself?"],
                  audit=_audit("experiment_day", "verified Stage 6 effects (day orders per assigned user)", {"scope": "experiment, weeks 9–16"},
                               "reports/stage6/effects.csv", round(float(e.relative_lift), 6)),
                  context={"intent": "experiment_day"})


def a_experiment_metric(q):
    """Any other measure compared between the experiment groups (night orders), via the planner."""
    t = _norm(q.text)
    hits = [m for m in SQ._metric_hits(t) if m != "orders"] or ["aov"]
    p = SQ.Plan(metrics=hits[:1], dim="group", filters={"slot": "night", **({"city": list(q.cities)} if q.cities else {})})
    SQ._choose_table(p)
    q.intent = "generic_query"
    a = a_generic(q, p)
    a.notes = a.notes + ["Free delivery vs control, night orders only. This compares the orders each group placed; it is not a per-assigned-customer "
                         "(intention-to-treat) effect, so read differences as descriptive."]
    return a


# ---------------------------------------------------------------------------- which city improved / worsened the most
CITY_CHANGE_SQL = """
select city, week, sum(contribution_margin) / sum(orders) as cm_per_order, sum(orders) as orders
from orders_daily where slot = 'night' and week between {w0} and {w1}
group by 1, 2 order by 1, 2
"""


def a_city_change(q):
    t = _norm(q.text)
    w0, w1 = q.weeks if q.weeks and q.weeks[0] != q.weeks[1] else (9, 16)
    sql = CITY_CHANGE_SQL.format(w0=int(w0), w1=int(w1)).strip()
    d = SQ.run(sql)
    first = d[d.week == w0].set_index("city")
    last = d[d.week == w1].set_index("city")
    ch = (last.cm_per_order - first.cm_per_order).sort_values(ascending=False)
    worse = _has(t, "got worse", "worsen\\w*", "deteriorat\\w*", "declin\\w*")
    c = ch.idxmin() if worse else ch.idxmax()
    rows = [[city, inr(first.loc[city, "cm_per_order"], 2), inr(last.loc[city, "cm_per_order"], 2), inr(ch[city], 2, sign=True),
             num(first.loc[city, "orders"]), num(last.loc[city, "orders"])] for city in ch.index]
    head = (f"<b>{c}</b> {'worsened' if worse else 'improved'} the most in night CM per order from week {w0} to week {w1}: "
            f"{inr(first.loc[c, 'cm_per_order'], 2)} → {inr(last.loc[c, 'cm_per_order'], 2)} ({inr(ch[c], 2, sign=True)}). "
            + ("No city improved." if (ch <= 0).all() and not worse else "")
            + ("" if worse else f" Change in every city: " + ", ".join(f"{k} {inr(v, 2, sign=True)}" for k, v in ch.items()) + "."))
    return Answer(q, "observed", head, rows, ["City", f"CM/order week {w0}", f"CM/order week {w1}", "Change", f"Orders week {w0}", f"Orders week {w1}"],
                  notes=["Observed: refund-adjusted night CM per order in the first and last week of the range. One week can be noisy; "
                         "ask 'Is Mumbai improving?' for the full weekly trend."],
                  next_questions=["Is Mumbai improving?", "Is the night loss getting worse over time?"],
                  audit={**_audit("city_change", "CITY_CHANGE_SQL via ask_sql.run (read-only)", {"weeks": f"{w0} vs {w1}", "slot": "night"},
                                  "data/public/orders_daily.csv", {k: round(float(v), 4) for k, v in ch.items()}), "sql": sql},
                  context={"intent": "city_change"})


# ---------------------------------------------------------------------------- pricing: charge the free-delivery group ₹25
def fee_scenario(demand_change=0.0, lift="late"):
    """Four-week fee scenario per city: the Stage 8 forecast as it runs today (about half the night customers get free
    delivery, half pay ₹25) against everyone paying ₹25 (Stage 10 preset 1, the same simulator).

    Only the free-delivery group's orders change: they start paying ₹25, and their volume falls by the measured
    free-delivery lift (Stage 6; orders / (1 + lift)), which is the demand response the experiment measured. The control
    group already pays ₹25 and is unchanged. `demand_change` is an extra ASSUMED change applied to every night order in the
    fee scenario (both groups, after the measured response, so the two are not double-counted). Exact split per city:
        fee revenue   = new fee-paying orders after both adjustments x ₹25 = free orders / (1 + lift) x (1 + demand_change) x ₹25
        lost orders   = - orders lost to the measured lift x the free group's margin per order before store cost (fee ₹0)
        extra demand  = demand_change x the fee scenario's margin before store cost, excluding the new fee (counted above)
    The store-night cost does not change, so it cancels out.
    """
    inputs, comps = D.engine_inputs(), D.components()
    base = S.simulate(inputs, comps, S.Scenario(lift=lift)).set_index("city")
    new = S.simulate(inputs, comps, S.Scenario(offer="uniform", fee=S.MEASURED_FEE, lift=lift, demand_change=demand_change)).set_index("city")
    new0 = S.simulate(inputs, comps, S.Scenario(offer="uniform", fee=S.MEASURED_FEE, lift=lift)).set_index("city")
    c = comps.set_index(["city", "experiment_group"])
    rows = []
    for city in D.CITIES:
        r = inputs.loc[city]
        lf = float(r[f"lift_{lift}"])
        free_now = float(r.forecast_orders_4wk * r.free_share)
        free_pay = free_now / (1 + lf)
        p = c.loc[(city, "free_delivery")]
        m0 = p.net_revenue_per_order - p.rider_per_order - p.packaging_per_order - p.refund_loss_per_order
        fee_pay_after = free_pay * (1 + demand_change)          # new fee-paying orders after the measured response and the assumed change
        fee_rev = fee_pay_after * S.MEASURED_FEE
        lost = -(free_now - free_pay) * m0
        lost_costs = (free_now - free_pay) * (p.rider_per_order + p.packaging_per_order + p.refund_loss_per_order)
        extra = demand_change * (new0.loc[city, "margin_before_store_cost"] - free_pay * S.MEASURED_FEE)
        rows.append({"city": city, "orders_now": base.loc[city, "orders"], "orders_fee": new.loc[city, "orders"],
                     "free_orders_now": free_now, "free_orders_paying": free_pay, "fee_paying_after": fee_pay_after,
                     "control_orders_now": float(r.forecast_orders_4wk) - free_now,
                     "control_orders_after": (float(r.forecast_orders_4wk) - free_now) * (1 + demand_change),
                     "fee_revenue_before_extra": free_pay * S.MEASURED_FEE, "lift": lf,
                     "cm_now": base.loc[city, "contribution_margin"], "cm_fee": new.loc[city, "contribution_margin"],
                     "nr_now": base.loc[city, "net_revenue"], "nr_fee": new.loc[city, "net_revenue"],
                     "fee_revenue": fee_rev, "lost_orders_effect": lost, "extra_demand_effect": extra,
                     "lost_orders": free_now - free_pay, "lost_order_costs_avoided": lost_costs})
    d = pd.DataFrame(rows).set_index("city")
    d["change"] = d.cm_fee - d.cm_now
    assert np.allclose(d.change, d.fee_revenue + d.lost_orders_effect + d.extra_demand_effect, atol=1e-6)
    d["nr_change"] = d.nr_fee - d.nr_now
    if demand_change == 0:
        # CM change = net revenue change + variable costs (rider, packaging, refund loss) no longer paid on the orders lost
        assert np.allclose(d.change, d.nr_change + d.lost_order_costs_avoided, atol=1e-6)
    return d


def _fee_status(r):
    """Data-driven wording for a city's position after the fee (rule stated in the answer's notes)."""
    if r.cm_fee >= 0:
        return "becomes contribution-positive"
    if r.cm_now < 0 and (r.cm_fee - r.cm_now) / -r.cm_now >= 0.8:
        return "approaches break-even"
    return "remains loss-making"


def _fee_demand(t):
    m = re.search(r"(\d+(?:\.\d+)?) ?(%|percent|per cent)", t)
    if m and _has(t, "reduc\\w*", "declin\\w*", "drop\\w*", "fall\\w*", "fewer", "lose", "loss of", "lower", "decreas\\w*", "cut"):
        return -float(m.group(1)) / 100
    if m and _has(t, "increas\\w*", "grow\\w*", "rise", "more orders"):
        return float(m.group(1)) / 100
    return 0.0


def a_fee_impact(q):
    t = _norm(q.text)
    dc = _fee_demand(t)
    d = fee_scenario(dc)
    ref = D.report(10, "preset_scenarios").set_index("scenario")
    pre = ref.loc[[i for i in ref.index if i.startswith("1.")][0]]
    base_pre = ref.loc[[i for i in ref.index if i.startswith("0.")][0]]
    tot = d.sum(numeric_only=True)
    best = d.change.idxmax()
    rows = [[c, num(r.orders_now), _money(r.cm_now, 0), _money(r.cm_fee, 0), inr(r.change, 0, sign=True), num(r.orders_fee),
             inr(r.fee_revenue, 0, sign=True), inr(r.lost_orders_effect, 0, sign=True)]
            + ([inr(r.extra_demand_effect, 0, sign=True)] if dc else []) + [inr(r.nr_fee - r.nr_now, 0, sign=True)]
            for c, r in d.iterrows()]
    rows.append(["<b>All cities</b>", num(tot.orders_now), _money(tot.cm_now, 0), _money(tot.cm_fee, 0), f"<b>{inr(tot.change, 0, sign=True)}</b>",
                 num(tot.orders_fee), inr(tot.fee_revenue, 0, sign=True), inr(tot.lost_orders_effect, 0, sign=True)]
                + ([inr(tot.extra_demand_effect, 0, sign=True)] if dc else []) + [inr(tot.nr_fee - tot.nr_now, 0, sign=True)])
    header = (["City", "Current projected night CM orders", "Current projected night CM", "CM after ₹25 fee", "Incremental improvement",
               "Projected orders after fee", "From the ₹25 fee", "From orders lost (measured response)"]
              + (["From the extra demand change (assumed)"] if dc else []) + ["Change in net revenue"])
    header[1] = "Projected orders now"
    period = "23 Nov – 20 Dec 2026 (the 4 weeks after the data, Stage 8 forecast)"
    lf0 = float(d.lift.iloc[0])
    drop = lf0 / (1 + lf0)                         # the lift is measured against paying customers, so the fall from today's free level is lift/(1+lift)
    demand_txt = ("with the measured demand response only (the free-delivery group's orders fall by "
                  f"{pct(drop, 2)} once it pays, because free delivery had lifted them {pct(lf0, 2)} above the paying level)" if not dc else
                  f"with the measured demand response plus an extra assumed {pct(dc, 0, sign=True)} on all night orders")
    lead = ""
    if q.cities:
        cs = list(q.cities)
        ch = float(d.loc[cs, "change"].sum())
        lead += (f"<b>{' and '.join(cs)}{' only' if _has(t, 'only', 'just') else ''}:</b> night CM {inr(float(d.loc[cs, 'cm_now'].sum()), 0)} → "
                 f"{inr(float(d.loc[cs, 'cm_fee'].sum()), 0)} (<b>{inr(ch, 0, sign=True)}</b>). Cities simulate independently, so charging the fee in "
                 f"{' and '.join(cs)} alone moves network CM by the same {inr(ch, 0, sign=True)} ({inr(tot.cm_now, 0)} → {inr(tot.cm_now + ch, 0)}); "
                 "all cities are shown below for comparison. ")
    if not dc and _has(t, "reduc\\w* (night )?(demand|orders)", "fewer orders", "lower demand", "less demand", "demand (falls?|drops?|declines?)",
                       "orders (fall|drop|decline)"):
        lead += (f"<b>No percentage was given, so no extra fall is assumed.</b> The measured response is already included: the free-delivery group's "
                 f"orders fall {pct(drop, 2)} once it pays. Ask e.g. \"What if the ₹25 fee reduces night orders by 5%?\" to add an assumed fall. ")
    if _has(t, "which city (benefits|gains|improves|wins)", "benefits? (the )?most", "gains? (the )?most", "which city"):
        lead = f"<b>{best} benefits most</b> ({inr(d.loc[best, 'change'], 0, sign=True)}). "
    if _has(t, "profitable", "break.?even", "turn (a )?profit", "make money"):
        pos = [c for c in d.index if d.loc[c, "cm_fee"] > 0]
        lead = (f"<b>{'No' if tot.cm_fee < 0 else 'Yes'}: night delivery as a whole stays {'loss-making' if tot.cm_fee < 0 else 'profitable'}</b> "
                f"({inr(tot.cm_fee, 0)} over the 4 weeks). " + (f"Only {', '.join(pos)} turn{'s' if len(pos) == 1 else ''} positive. " if pos else "No city turns positive. "))
    if _has(t, "revenue"):
        lead += (f"Net revenue changes by <b>{inr(tot.nr_fee - tot.nr_now, 0, sign=True)}</b>: {inr(tot.fee_revenue, 0, sign=True)} of new fees, less the "
                 f"revenue of the orders lost. ")
    groups_txt = {}
    for c in D.CITIES:
        groups_txt.setdefault(_fee_status(d.loc[c]), []).append(c)
    plural = {"becomes contribution-positive": "become contribution-positive", "approaches break-even": "approach break-even",
              "remains loss-making": "remain loss-making"}
    status = "; ".join(f"{' and '.join(v)} {k if len(v) == 1 else plural[k]}" for k, v in groups_txt.items())
    # shown rupees are rounded; derive the cost figure from the two rounded totals so the sentence adds up exactly as displayed
    diff_costs = round(tot.change) - round(tot.nr_fee - tot.nr_now) if not dc else None
    lead += (f"<b>Status after the fee (simulated):</b> {status}. ")
    nd = D.daily(slots=("night",))
    fee_obs = nd.groupby("experiment_group").apply(lambda x: x.delivery_fee.sum() / x.orders.sum(), include_groups=False)
    lead += (f"<b>Scenario: every night customer pays ₹25.</b> This is a new charge only for the free-delivery group: the control group "
             f"already pays it (observed since launch: {inr(fee_obs['control'], 2)} per control night order, {inr(fee_obs['free_delivery'], 2)} per "
             f"free-delivery order). ")
    head = (lead + f"Simulated for {period}, {demand_txt}: charging the free-delivery customers ₹25 changes night CM from "
            f"<b>{inr(tot.cm_now, 0)}</b> to <b>{inr(tot.cm_fee, 0)}</b>, an improvement of <b>{inr(tot.change, 0, sign=True)}</b>. "
            f"The ₹25 fee brings in {inr(tot.fee_revenue, 0, sign=True)}; the orders lost cost {inr(tot.lost_orders_effect, 0, sign=True)}"
            + (f"; the extra demand change {inr(tot.extra_demand_effect, 0, sign=True)}" if dc else "") + ". "
            f"The measured demand response applies only to the previously free-delivery group ({num(tot.free_orders_now)} of {num(tot.orders_now)} "
            f"projected orders): {tot.free_orders_now:,.2f} × {pct(lf0, 2)} ÷ {1 + lf0:.4f} = {num(tot.lost_orders)} fewer orders "
            f"({pct(tot.lost_orders / tot.orders_now, 1)} of all night orders), not {pct(lf0, 2)} × {num(tot.free_orders_now)}."
            + (f" The assumed {pct(dc, 0, sign=True)} then applies to both groups: new fee-paying orders {tot.free_orders_paying:,.2f} → "
               f"{tot.fee_paying_after:,.2f} (fee revenue {inr(tot.fee_revenue_before_extra, 0)} → {inr(tot.fee_revenue, 0)}), control "
               f"{tot.control_orders_now:,.2f} → {tot.control_orders_after:,.2f}; {num(tot.orders_fee)} orders in total." if dc else "")
            + (f" Net revenue rises by {inr(tot.nr_fee - tot.nr_now, 0, sign=True)}, less than the CM gain of {inr(tot.change, 0, sign=True)}, because the "
               f"{num(tot.lost_orders)} lost orders also stop costing rider pay, packaging and refund loss ({inr(diff_costs, 0)})." if not dc else ""))
    check = abs(tot.change - pre.change_vs_nothing_changes) < 1 and all(abs(d.loc[c, "cm_fee"] - pre[f"cm_{c}"]) < 1 for c in D.CITIES)
    t2 = [["Who pays more", f"Only the free-delivery group: {num(tot.free_orders_now)} of {num(tot.orders_now)} projected night orders "
                            f"({pct(tot.free_orders_now / tot.orders_now, 0)}). The control group already pays ₹25 and is unchanged."],
          ["Demand response (measured)", f"Free-delivery customers placed {pct(lf0, 2)} more night orders per assigned customer than paying (control) "
                                         f"customers in weeks 13–16 (Stage 6, reports/stage6/early_vs_late.csv). That lift is relative to the paying level, so "
                                         f"once they pay: orders after = free orders ÷ (1 + {lf0:.6f}); lost = free orders × {lf0:.6f} ÷ {1 + lf0:.6f} "
                                         f"= {pct(drop, 2)} of them."],
          ["Denominator (eligible orders)", f"Previously free night orders in the 4-week forecast = Σ city forecast orders × the city's free-delivery share "
                                            f"of night orders since launch = {tot.free_orders_now:,.2f} (shown as {num(tot.free_orders_now)}). "
                                            f"Lost: {tot.lost_orders:,.2f} (shown as {num(tot.lost_orders)})."],
          ["Extra demand change (assumed)", "none" if not dc else
           (f"{pct(dc, 0, sign=True)} on every night order in the fee scenario (your assumption, untested), applied after the measured response, "
            f"to both groups: new fee-paying orders {tot.free_orders_paying:,.2f} → {tot.fee_paying_after:,.2f}; control (already paying ₹25) "
            f"{tot.control_orders_now:,.2f} → {tot.control_orders_after:,.2f}; total orders after both adjustments {tot.orders_fee:,.2f} "
            f"(= {tot.fee_paying_after:,.2f} + {tot.control_orders_after:,.2f}).")],
          *([["New ₹25 fee revenue", f"{inr(tot.fee_revenue_before_extra, 0)} before the extra change ({tot.free_orders_paying:,.2f} orders × ₹25) → "
                                    f"{inr(tot.fee_revenue, 0)} after it ({tot.fee_paying_after:,.2f} × ₹25). The control group's existing ₹25 on its lost "
                                    "orders, and the rider, packaging and refund costs of all lost orders, are inside the extra-demand line."]] if dc else []),
          ["Not double-counted", "₹25 is added only to orders that were free; the store-night cost is the same in both, so it cancels."],
          ["Net revenue vs contribution margin", (f"Net revenue {inr(tot.nr_fee - tot.nr_now, 0, sign=True)} = {inr(tot.fee_revenue, 0, sign=True)} new fees − "
                                                 f"{inr(round(tot.fee_revenue) - round(tot.nr_fee - tot.nr_now), 0)} revenue of the lost orders. CM {inr(tot.change, 0, sign=True)} = "
                                                 f"net revenue change + {inr(round(tot.change) - round(tot.nr_fee - tot.nr_now), 0)} rider, packaging and refund loss no longer paid on those orders.")
                                                if not dc else "With an extra demand change the two also differ by the costs of the extra orders lost; see the table."],
          ["City rows add up", f"Yes: the four cities sum to the all-city row (improvement {inr(d.change.sum(), 0, sign=True)}, orders "
                               f"{num(d.orders_fee.sum())}). Each figure is rounded to the nearest rupee on its own, so a column of "
                               f"rounded city figures can differ from the rounded total by ₹1."],
          ["Benchmark (Stage 10 preset 1)", f"{inr(pre.change_vs_nothing_changes, 0, sign=True)} across the business; "
                                            + ("this answer reproduces it city by city." if (check and not dc) else
                                               ("this answer's base matches it; the extra demand change makes the difference." if dc else "MISMATCH, see tests."))],
          ["Type of result", "Simulated on a forecast. Nothing here is an observed result: the fee was never charged to everyone."]]
    assert abs(d.change.sum() - tot.change) < 1e-6 and abs(d.cm_fee.sum() - tot.cm_fee) < 1e-6
    notes = ["Status wording rule: 'contribution-positive' means CM after the fee is above zero; 'approaches break-even' means still "
             "negative but the fee closes at least 80% of the city's current loss; otherwise 'remains loss-making'.",
             "This is a simulation on the Stage 8 forecast, not an observed outcome: the fee was never charged to everyone.",
             "Sensitivity: with the whole-period lift (weeks 9–16, "
             f"{pct(D.engine_inputs().lift_whole.iloc[0], 1)}) the improvement is {inr(fee_scenario(dc, 'whole').change.sum(), 0, sign=True)}.",
             "Refund adjustment (22% of refunds) and every per-order cost are the measured night values per city and group.",
             "Fees above ₹25 were never tested, so no other fee level is offered."]
    if q.cities:
        notes.append(f"The table shows every city; {' and '.join(q.cities)} {'is' if len(q.cities) == 1 else 'are'} answered in the first sentence.")
    return Answer(q, "simulation", head, rows, header, table2=t2, header2=["Assumption or check", ""], table2_kind="simulation",
                  table2_label="Simulated · weeks 17–20 forecast (23 Nov – 20 Dec 2026), not observed",
                  chart=_bar_chart(list(d.index), list(d.change), "Improvement in night CM over 4 weeks (₹25 for everyone)"),
                  notes=notes, next_questions=["What if the higher fee reduces night orders by 5%?", "What happens with the combined plan?"],
                  audit={**_audit("fee_impact", "fee_scenario() = simulator.simulate(Scenario()) vs simulate(Scenario(offer='uniform', fee=25"
                                  + (f", demand_change={dc}" if dc else "") + "))",
                                  {"period": "weeks 17–20 (forecast)", "slot": "night",
                                   "cities": (f"fee in {' and '.join(q.cities)} only; other cities unchanged (all four shown)" if q.cities else "all four"),
                                   "extra demand change": dc or "none",
                                   "lift": "weeks 13–16 (Stage 6)"}, "reports/stage10/inputs.csv + data/public/orders_daily.csv (components)",
                                  {"total_change": round(float(tot.change), 2), "by_city": {c: round(float(v), 2) for c, v in d.change.items()},
                                   "benchmark_preset_1": round(float(pre.change_vs_nothing_changes), 2), "reproduces_benchmark": bool(check),
                                   **({"named_cities_change": round(float(d.loc[list(q.cities), "change"].sum()), 2),
                                       "network_cm_named_cities_only": round(float(tot.cm_now + d.loc[list(q.cities), "change"].sum()), 2)} if q.cities else {})}),
                         "validation": "Reconciled with reports/stage10/preset_scenarios.csv (preset 1) in tests/test_ask_fee.py"},
                  context={"intent": "fee_impact"})

def a_city_trend(q):
    p = SQ.Plan(metrics=["cm_per_order", "orders"], dim="week", filters={"city": list(q.cities), "slot": "night"})
    SQ._choose_table(p)
    q.intent = "generic_query"
    a = a_generic(q, p)
    a.notes.insert(0, "\u201cImproving\u201d read as night contribution margin per order and night orders, week by week.")
    return a


def a_overview(q):
    """The headline numbers since launch, each from the query planner (so they match every other answer)."""
    vals, sqls = {}, []
    for key, metric, filt in [("orders", "orders", {}), ("night_orders", "orders", {"slot": "night"}), ("nr", "net_revenue", {}),
                              ("cm", "cm_total", {}), ("cm_n", "cm_total", {"slot": "night"}), ("cmpo_n", "cm_per_order", {"slot": "night"}),
                              ("cmpo_d", "cm_per_order", {"slot": "day"}), ("lose", "losing_share", {}), ("dens", "orders_per_store_night", {}),
                              ("be", "break_even", {})]:
        if q.cities:
            filt = {**filt, "city": list(q.cities)}
        if q.weeks:
            filt = {**filt, "week": q.weeks}
        vals[key], sql = _val(metric, **filt)
        sqls.append(f"-- {key}\n{sql}")
    v = vals
    rows = [["Delivered orders", num(v["orders"])], ["  of which night (00:00–04:00)", f"{num(v['night_orders'])} ({pct(v['night_orders'] / v['orders'], 1)})"],
            ["Net revenue", inr(v["nr"])], ["Contribution margin, all orders", inr(v["cm"])], ["Contribution margin, night", inr(v["cm_n"])],
            ["CM per order: night / day", f"{inr(v['cmpo_n'], 2)} / {inr(v['cmpo_d'], 2)}"],
            ["Store-nights losing money", f"{pct(v['lose'], 1)} of store-nights"],
            ["Orders per store-night vs break-even", f"{v['dens']:.1f} vs {v['be']:.1f}"]]
    label = _period(q)[4]
    head = (f"{label[0].upper() + label[1:]}: Zippto delivered <b>{num(v['orders'])}</b> orders for <b>{inr(v['cm'])}</b> of contribution "
            f"margin. Day orders are profitable ({inr(v['cmpo_d'], 2)} each); night orders lose <b>{inr(v['cmpo_n'], 2)}</b> each, "
            f"<b>{inr(v['cm_n'])}</b> in total, because a store-night averages {v['dens']:.1f} orders against {v['be']:.1f} needed to break even.")
    return Answer(q, "observed", head, rows, ["", label[0].upper() + label[1:]],
                  why="The business is profitable by day; night delivery is the problem to solve, and it is a density problem.",
                  next_questions=["Why is night delivery losing money?", "Which city loses the most at night?", "What should we do in each city?"],
                  audit={**_audit("overview", "ask_sql planner, 10 queries", {"period": "since launch"}, "data/public/", round(v["cm"], 2)),
                         "sql": "\n\n".join(sqls)},
                  context={"intent": "overview"})


def a_store_count(q):
    sn = SQ.run("select city, count(distinct store_id) as stores, count(*) as store_nights from store_nights group by 1 order by 1")
    rows = [[r.city, int(r.stores), num(r.store_nights)] for r in sn.itertuples()]
    total = int(sn.stores.sum())
    return Answer(q, "observed", f"<b>{total}</b> stores run night delivery, {', '.join(f'{int(r.stores)} in {r.city}' for r in sn.itertuples())}; "
                                 f"{num(sn.store_nights.sum())} store-nights since launch at ₹2,300 each.",
                  rows, ["City", "Night stores", "Store-nights"],
                  notes=["The full store list has 28 stores; only these 16 are night-enabled. The published data covers the night-enabled ones."],
                  audit={**_audit("store_count", "ask_sql.run", {"period": "since launch"}, "data/public/store_nights.csv", total),
                         "sql": "select city, count(distinct store_id) as stores, count(*) as store_nights from store_nights group by 1 order by 1"},
                  context={"intent": "store_count", "cities": q.cities})


def a_customers_by_city(q):
    c = D.report(7, "night_customers_by_city").set_index("city").loc[_cities_of(q)].sort_values("customers_in_city", ascending=False)
    rows = [[city, num(r.customers_in_city), num(r.night_customers), pct(r.night_adoption_rate, 1), f"{r.night_orders_per_customer:.2f}",
             pct(r.regular_share, 0)] for city, r in c.iterrows()]
    top = c.index[0]
    if len(c) == 1:
        r = c.iloc[0]
        return Answer(q, "observed", f"<b>{top}</b>: {num(r.customers_in_city)} customers, of whom <b>{num(r.night_customers)}</b> ordered at night "
                                     f"since launch ({pct(r.night_adoption_rate, 1)}).", rows,
                      ["City", "Customers", "Night customers", "Ordered at night", "Night orders per night customer", "Regulars (4+)"],
                      notes=["Counts of customers only; no customer is shown. Verified Stage 7 output, since launch."],
                      audit=_audit("customers_by_city", "verified Stage 7 night customers by city", {"cities": top},
                                   "reports/stage7/night_customers_by_city.csv", int(r.night_customers)),
                      context={"intent": "customers_by_city", "cities": q.cities})
    return Answer(q, "observed", f"<b>{top}</b> has the most customers ({num(c.customers_in_city.iloc[0])}, of whom "
                                 f"{num(c.night_customers.iloc[0])} ordered at night). Night adoption is about the same everywhere "
                                 f"({pct(c.night_adoption_rate.min(), 1)}–{pct(c.night_adoption_rate.max(), 1)}).",
                  rows, ["City", "Customers", "Night customers", "Ordered at night", "Night orders per night customer", "Regulars (4+)"],
                  notes=["Counts of customers only; no customer is shown. Verified Stage 7 output, since launch."],
                  audit=_audit("customers_by_city", "verified Stage 7 night customers by city", {"cities": ", ".join(_cities_of(q))},
                               "reports/stage7/night_customers_by_city.csv", int(c.customers_in_city.iloc[0])),
                  context={"intent": "customers_by_city", "cities": q.cities})


def a_conversion(q):
    e = D.effect("Night conversion (>= 1 night order)")
    c = D.report(7, "night_customers_by_city").set_index("city")
    allc = c.night_customers.sum() / c.customers_in_city.sum()
    rows = [["All customers", pct(allc, 1)], ["Free-delivery group", pct(e.free_delivery, 1)], ["Control group", pct(e.control, 1)],
            ["Difference (95% CI)", f"{signed(e.difference * 100, 2)} points ({signed(e.diff_ci_low * 100, 2)} to {signed(e.diff_ci_high * 100, 2)}), p = {e.p_value:.2f}"]]
    rows += [[f"  {city}", pct(r.night_adoption_rate, 1)] for city, r in c.iterrows()]
    return Answer(q, "observed", f"<b>{pct(allc, 1)}</b> of customers placed at least one night order since launch. Free delivery did not change "
                                 f"this: {pct(e.free_delivery, 1)} vs {pct(e.control, 1)} (p = {e.p_value:.2f}).",
                  rows, ["", "Ordered at night at least once"],
                  why="Free delivery made existing night customers order a little more, for a while; it did not bring in new ones.",
                  notes=["Conversion = share of assigned customers with at least one night order, weeks 9–16 (intention-to-treat)."],
                  next_questions=["Did free night delivery create long-term customer habits?"],
                  audit=_audit("conversion", "verified Stage 6 effects + Stage 7 by city", {"period": "since launch"},
                               "reports/stage6/effects.csv; reports/stage7/night_customers_by_city.csv", round(float(allc), 4)),
                  context={"intent": "conversion"})


def a_forecast(q):
    t = D.report(8, "forecast_4wk_totals").set_index("city").loc[_cities_of(q)]
    bt = D.report(8, "backtest_summary").query("chosen").iloc[0]
    f, notes = _filters(q, {"city"}, "weeks 17–20 (forecast)",
                        {"weeks": "the forecast covers weeks 17–20 only", "group": "the forecast is not split by group",
                         "band": "the forecast is per night, not per hour band"})
    rows = [[c, num(r.forecast_orders_4wk), f"{num(r.low_95)}–{num(r.high_95)}", pct(r.share_of_break_even, 0), _money(r.expected_night_cm_4wk, 0)]
            for c, r in t.iterrows()]
    _t = _norm(q.text)
    _lead = ""
    if _has(_t, "which city", "what city") and len(t) > 1:
        if _has(_t, "lose", "loss", "worst", "least profitable"):
            c = t.expected_night_cm_4wk.idxmin()
            _lead = f"<b>{c}</b> is forecast to lose the most: {inr(t.loc[c, 'expected_night_cm_4wk'], 0)} of night CM. "
        elif _has(_t, "most orders", "busiest", "highest orders", "orders"):
            c = t.forecast_orders_4wk.idxmax()
            _lead = f"<b>{c}</b> is forecast to have the most night orders: {num(t.loc[c, 'forecast_orders_4wk'])}. "
        elif _has(_t, "best", "most profitable", "least loss", "closest"):
            c = t.expected_night_cm_4wk.idxmax()
            _lead = f"<b>{c}</b> is forecast to do best: {inr(t.loc[c, 'expected_night_cm_4wk'], 0)} of night CM. "
    return Answer(q, "forecast", _lead + f"Forecast for 23 Nov – 20 Dec 2026 (based on data up to 22 Nov 2026): <b>{num(t.forecast_orders_4wk.sum())}</b> "
                                 f"night orders, expected night CM <b>{inr(t.expected_night_cm_4wk.sum(), 0)}</b> if nothing changes.",
                  rows, ["City", "Night orders", "95% interval", "Of break-even", "Expected night CM"],
                  notes=notes + [f"Method: {bt.method.lower()}, chosen by backtest (WAPE {pct(bt.mean_wape, 2)}). A forecast, not an observation."],
                  next_questions=["What is the Flip Point for Mumbai?"],
                  audit=_audit("forecast", "verified Stage 8 forecast", f, "reports/stage8/forecast_4wk_totals.csv",
                               round(float(t.forecast_orders_4wk.sum()), 1)), context={"intent": "forecast", "cities": q.cities})


def a_flip_point(q):
    if not q.cities:
        q.reason = "flip_city"
        return clarify(q, "Which city? The Flip Point is calculated per city.",
                       ["What is the Flip Point for Bengaluru?", "What is the Flip Point for Mumbai?",
                        "What is the Flip Point for Gurugram?", "What is the Flip Point for Hyderabad?"], keep_intent=True)
    weeks = q.weeks or (13, 16)
    fp = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=weeks)
    fp = fp[(fp.stores_closed > 0) & fp.city.isin(q.cities)]
    f, notes = _filters(q, {"city", "weeks"}, f"weeks {weeks[0]}–{weeks[1]}",
                        {"group": "the Flip Point uses each city's observed fee mix; ask the Decision simulator for ₹25 for everyone",
                         "band": "store closures apply to whole nights"})
    rows = []
    for r in fp.sort_values(["city", "stores_kept"], ascending=[True, False]).itertuples():
        rv = r.required_transfer
        rows.append([r.city, f"{r.stores_kept} of {r.stores_kept + r.stores_closed}",
                     "none needed" if rv <= 0 else f"{rv * 100:.0f}%", r.status, f"{r.break_even_per_store_night:.1f}",
                     f"{r.max_orders_per_store_night:.0f}", _money(S.flip_cm(pd.Series(r._asdict()), 1.0), 0)])
    city = q.cities[0]
    x = fp[fp.city == city].set_index("stores_kept")
    if q.keep and q.keep in x.index:
        r = x.loc[q.keep]
        rv = r.required_transfer
        verdict = ("not possible under these assumptions: even if every closed-store order moved, the kept stores would not break even"
                   if rv > 1 else "the kept stores already break even without any transfer" if rv <= 0 else
                   f"at least <b>{rv * 100:.0f}%</b> of the closed stores' night orders would have to move to the kept stores")
        head = f"If {city} keeps {q.keep} of its {int(q.keep + r.stores_closed)} night stores (weeks {weeks[0]}–{weeks[1]}), {verdict}."
        if 0 < rv <= 1:
            head += f" That means {r.break_even_per_store_night:.1f} orders per kept store-night; the busiest night so far had {r.max_orders_per_store_night:.0f}."
    elif q.keep:
        head = f"{city} has {len(x) + 1 if len(x) else 4} night stores; keeping {q.keep} is not a closure scenario."
    else:
        parts = ["keep {}: {}".format(k, "none needed" if x.loc[k, "required_transfer"] <= 0
                                      else f"{x.loc[k, 'required_transfer'] * 100:.0f}%") for k in sorted(x.index, reverse=True)]
        head = f"Flip Point for {city} (weeks {weeks[0]}–{weeks[1]}): " + "; ".join(parts) + " of the closed stores' orders must move."
    return Answer(q, "simulation", head, rows,
                  ["City", "Stores kept", "Required transfer", "Status", "Orders per kept store-night needed", "Busiest night so far",
                   "Night CM if 100% move (simulated)"],
                  notes=notes + ["Demand transfer is unknown. The model calculates the retention required for break-even; it does not predict "
                                 "how many customers will actually transfer to the remaining stores.",
                                 "Delivery-time effects, service coverage and rider-capacity effects from store consolidation are not "
                                 "established by the historical data.",
                                 "Busiest stores are kept first. The busiest night so far is an observed benchmark, not a capacity limit."],
                  why="It turns a guess (will customers follow?) into one number to test in a pilot.",
                  next_questions=[f"What if we keep only {'two stores' if q.keep == 1 else 'one store'} in {city}?",
                                  f"Which {city} stores are furthest below break-even?"],
                  audit=_audit("flip_point", "simulator.flip_point()", f, "data/public/store_nights.csv; data/public/orders_daily.csv",
                               {int(k): round(float(v), 4) for k, v in x.required_transfer.items()}),
                  context={"intent": "flip_point", "cities": q.cities, "keep": q.keep})


def a_new_store(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "store-nights have no experiment split"})
    rows = []
    for c, x in sn.groupby("city"):
        m = x.margin_before_store_cost.sum() / x.orders.sum()
        best = x.groupby("store_id").orders.mean().max()
        rows.append([c, _money(m), f"{D.STORE_NIGHT_COST / m:.1f}", f"{x.orders.mean():.1f}", f"{best:.1f}",
                     f"{x.orders.max():.0f}", f"{(x.contribution_margin < 0).mean() * 100:.0f}%"])
    rows.sort(key=lambda r: D.CITIES.index(r[0]))
    m = sn.margin_before_store_cost.sum() / sn.orders.sum()
    be = D.STORE_NIGHT_COST / m
    return Answer(q, "observed",
                  f"The data cannot say <b>where</b> to open a store: it has no store locations, no demand by area and no "
                  f"data on places without a store. What it does show: a new night store adds ₹2,300 of cost every night, "
                  f"so it would need about <b>{be:.1f} extra orders a night</b> that do not come from the existing stores just "
                  f"to break even ({label}). No existing store averages that many, and today every city's night stores "
                  f"lose money, so the data points to fewer night stores, not more.", rows,
                  ["City", "Margin per order before store cost", "Orders a new store needs per night", "Average orders per store-night",
                   "Best store's average", "Busiest store-night", "Store-nights losing money"],
                  notes=notes + ["A break-even condition from observed margins, not a site recommendation. If a new store only "
                                 "split existing orders, every store would have fewer orders and the city's loss would grow by "
                                 "up to ₹2,300 a night.", "Day operations have no store-night cost in the cost sheet, so this applies "
                                 "to night stores."],
                  why="Opening more night stores makes sense only after existing ones reach break-even density.",
                  next_questions=["What is the Flip Point for Mumbai?", "Which city is closest to break-even at night?"],
                  audit=_audit("new_store_break_even", "data.store_nights(): 2300 / margin per order", f, "data/public/store_nights.csv",
                               round(be, 2)), context={"intent": "new_store", "cities": q.cities})


def a_scenario(q):
    p = D.report(10, "preset_scenarios").set_index("scenario")
    k = _scenario(_norm(q.text))
    names = list(p.index)
    picks = [k, 6] if k == 5 else [k]
    rows = []
    for i in picks:
        r = p.loc[names[i]]
        rows.append([names[i].split(". ", 1)[1]] + [_money(r[f"cm_{c}"], 0) for c in D.CITIES]
                    + [_money(r.night_cm_4wk, 0), inr(r.change_vs_nothing_changes, 0, sign=True)])
    base = p.loc[names[0]]
    rows.append(["Nothing changes (Stage 8 forecast)"] + [_money(base[f"cm_{c}"], 0) for c in D.CITIES] + [_money(base.night_cm_4wk, 0), "–"])
    r = p.loc[names[k]]
    measured = {1: "The ₹25 demand response is informed by the measured experiment; the four-week contribution margin is a forecast "
                   "simulation, not an observed financial result.",
                2: "The free-delivery demand response is informed by the measured experiment; the four-week contribution margin is a "
                   "forecast simulation, not an observed financial result."}.get(
        k, "The four-week contribution margin is a forecast simulation resting on stated, untested assumptions, not an observed financial result.")
    f, notes = _filters(q, set(), "weeks 17–20 (simulated)", {"city": "the scenario table shows every city", "weeks": "scenarios cover weeks 17–20"})
    if q.cities:
        notes = [n for n in notes if "city" not in n] + [f"The table shows every city; your city is in its own column."]
    return Answer(q, "simulation", f"Projected four-week night CM, simulated for 23 Nov – 20 Dec 2026: <b>{names[k].split('. ', 1)[1]}</b> gives night CM of "
                                   f"<b>{inr(r.night_cm_4wk, 0)}</b>, {inr(r.change_vs_nothing_changes, 0, sign=True)} versus nothing "
                                   f"changing ({inr(base.night_cm_4wk, 0)}). {measured}",
                  rows, ["Scenario"] + D.CITIES + ["All cities", "vs nothing changes"],
                  notes=notes + (["Store closures assume every closed store's orders move to the kept stores (best case). See the "
                                  "Flip Point for the share that must actually move."] if k in (3, 4, 7, 9) else []) +
                  (["Fees above ₹25 were never tested, so the nearest measured option is shown: everyone pays ₹25."]
                   if _has(_norm(q.text), "raise", "increase", "higher", "charge more") else []) +
                  (["Under the cost sheet the ₹2,300 store-night cost does not fall with shorter hours; the second row is a what-if "
                    "where it falls pro rata."] if k == 5 else []) +
                  ["Simulation from the Stage 10 engine on the Stage 8 forecast; the same numbers as the Decision simulator presets."],
                  why="Each lever's size in rupees, side by side, is what the CFO memo's plan is built from.",
                  next_questions=["What should we do in each city?", "What is the Flip Point for Mumbai?"],
                  audit=_audit("scenario", "Stage 10 preset (reproduced by simulator.simulate, tested)", f,
                               "reports/stage10/preset_scenarios.csv", round(float(r.night_cm_4wk), 2)),
                  context={"intent": "scenario", "cities": q.cities})


def a_recommendation(q):
    rec = D.report(10, "city_recommendations").set_index("city").loc[_cities_of(q)]
    rows = [[c, r.recommendation, pct(r.share_of_break_even, 0), _money(r.forecast_night_cm_4wk, 0), r.reason.replace("Rs ", "₹")]
            for c, r in rec.iterrows()]
    head = ("Stage 10 decision rules, on the 4-week forecast: " + "; ".join(f"<b>{c}: {r.recommendation}</b>" for c, r in rec.iterrows()) + ".")
    if _has(_norm(q.text), "invest\\w*", "prioriti[sz]e", "focus", "expand\\w*", "grow") and len(rec) > 1:
        best = [c for c, r in rec.iterrows() if r.recommendation == "OPTIMISE"]
        head = (f"No city makes money at night yet, so the data does not support expanding anywhere. The strongest are "
                f"<b>{' and '.join(best)}</b> (OPTIMISE: fix the economics before growing); the others are exit candidates. " + head)
    return Answer(q, "recommendation", head, rows, ["City", "Call", "Of break-even", "Night CM, 23 Nov – 20 Dec (forecast)", "Why"],
                  notes=["EXIT CANDIDATE means a decision to take, not one taken. The CFO memo's plan: stop blanket free night "
                         "delivery (demand response measured; saving simulated), keep Bengaluru, a 3-store pilot in Mumbai (untested), pause Gurugram and Hyderabad "
                         "nights, do not shorten hours."],
                  next_questions=["What happens with the combined plan?", "What is the Flip Point for Mumbai?"],
                  audit=_audit("recommendation", "Stage 10 decision rules (unchanged)", {"cities": ", ".join(_cities_of(q))},
                               "reports/stage10/city_recommendations.csv", dict(rec.recommendation)),
                  context={"intent": "recommendation", "cities": q.cities})


def _cleaning_buckets():
    """Reconciliation buckets from the verified Stage 2 cleaning audit (reports/stage2_cleaning_audit.md)."""
    txt = (D.ROOT / "reports" / "stage2_cleaning_audit.md").read_text(encoding="utf-8")
    out = {}
    for key, pat in (("raw", r"Raw rows in orders.csv \| ([\d,]+)"), ("duplicates", r"Duplicate rows removed \| ([\d,]+)"),
                     ("test", r"Test orders excluded \(unique\) \| ([\d,]+)"), ("refunds", r"Refund rows moved to ledger \(unique\) \| ([\d,]+)"),
                     ("cancelled", r"Cancelled orders set aside \(unique\) \| ([\d,]+)"), ("delivered", r"\*\*Delivered orders in clean dataset\*\* \| \*\*([\d,]+)")):
        m = re.search(pat, txt)
        if m:
            out[key] = int(m.group(1).replace(",", ""))
    return out


def a_data_quality(q):
    ans = D.report(5, "answer_table").set_index("question")
    rows = [[ans.loc[k, "business_question"], ans.loc[k, "answer"]] for k in ("q01", "q10", "q11")]
    t_ = _norm(q.text)
    b = _cleaning_buckets()
    if len(b) == 6:
        rows += [["Raw rows in orders.csv", num(b["raw"])], ["Test orders excluded", num(b["test"])],
                 ["Refund rows moved to the refund ledger", num(b["refunds"])], ["Cancelled orders set aside", num(b["cancelled"])]]
    lead = ""
    if len(b) == 6 and _has(t_, "cancel\\w*"):
        lead = (f"<b>{num(b['cancelled'])}</b> orders were cancelled (unique orders, all slots, after removing duplicates and test orders); "
                f"they are excluded from delivered metrics. "
                + ("A split by city, week or night/day is not published, so this is the whole-dataset total. "
                   if (q.slot or q.cities or q.weeks or _has(t_, "night", "day")) else ""))
    elif len(b) == 6 and _has(t_, "test orders?"):
        lead = f"<b>{num(b['test'])}</b> test orders were excluded. "
    return Answer(q, "observed", lead + f"Cleaning removed {ans.loc['q10', 'answer']}; {ans.loc['q11', 'answer']} had UTC timestamps "
                                 f"(converted to IST); {ans.loc['q01', 'answer']} remain after cleaning.",
                  rows, ["Question", "Verified answer"],
                  notes=["Cleaning also removed test orders and refund and cancelled rows; refunds are linked back to their original "
                         "order. Full steps: docs/ and the Methods & data page."],
                  audit=_audit("data_quality", "verified Stage 5 answers q01, q10, q11", {"scope": "raw data"},
                               "reports/stage5/answer_table.csv", "q01, q10, q11"), context={"intent": "data_quality"})


def a_trend(q):
    w0, w1, d0, d1, label = _period(q)
    slots = (q.slot,) if q.slot else ("night",)
    d = D.daily(cities=_cities_of(q), d0=d0, d1=d1, slots=slots, groups=_groups_of(q))
    if d.empty or d.orders.sum() == 0:
        return _empty(q, f"{slots[0]} orders", label)
    g = D.totals(d, "week")
    f, notes = _filters(q, {"city", "weeks", "group", "slot"}, label)
    rows = [[f"Week {int(w)}", num(r.orders), _money(r.cm_per_order), inr(r.contribution_margin, 0)] for w, r in g.iterrows()]
    first, last = g.iloc[0], g.iloc[-1]
    ch = last.orders / first.orders - 1
    import plotly.graph_objects as go
    fig = go.Figure(go.Scatter(x=list(g.index), y=list(g.orders), mode="lines+markers", line=dict(color="#23395B", width=2),
                               hovertemplate="Week %{x}<br>%{y:,} orders<extra></extra>"))
    fig.update_layout(yaxis=dict(title=f"{slots[0].title()} orders per week", rangemode="tozero"), xaxis=dict(title="Week", dtick=1))
    return Answer(q, "observed", f"{slots[0].title()} orders went from {num(first.orders)} in week {int(g.index[0])} to "
                                 f"{num(last.orders)} in week {int(g.index[-1])} ({pct(ch, 1, sign=True)}), {label}. CM per order moved "
                                 f"from {_money(first.cm_per_order)} to {_money(last.cm_per_order)}.", rows,
                  ["Week", "Orders", "CM per order", "Total CM"], chart=fig, notes=notes,
                  next_questions=["What is the forecast for the next 4 weeks?"],
                  audit=_audit("trend", "data.totals(data.daily(...), 'week')", f, "data/public/orders_daily.csv",
                               [int(x) for x in g.orders]), context={"intent": "trend", "cities": q.cities})


def a_customers_count(q):
    eg = D.public("experiment_groups").set_index("experiment_group")
    off = D.report(5, "sql_vs_python").set_index("value")["sql"]
    rows = [["Customers assigned to the experiment", num(eg.assigned_customers.sum())],
            ["   free delivery / control", f"{num(eg.loc['free_delivery', 'assigned_customers'])} / {num(eg.loc['control', 'assigned_customers'])}"],
            ["Customers with at least one night order since launch", num(off["night_customers"])],
            ["   of whom ordered on 2+ nights", num(off["repeat_customers"])]]
    head = (f"<b>{num(eg.assigned_customers.sum())}</b> customers were assigned to the experiment; "
            f"<b>{num(off['night_customers'])}</b> placed at least one night order since launch.")
    if _has(_norm(q.text), "ordered at night", "placed (a |at least one )?night orders?", "at least once", "night customers", "ordered at least"):
        head = (f"<b>{num(off['night_customers'])}</b> customers placed at least one night order since launch "
                f"(of {num(eg.assigned_customers.sum())} assigned to the experiment); {num(off['repeat_customers'])} ordered on 2+ nights.")
    elif _has(_norm(q.text), "each (experiment )?group", "per group", "by group", "in each", "both groups", "free delivery (and|vs) control"):
        head = (f"Free delivery group: <b>{num(eg.loc['free_delivery', 'assigned_customers'])}</b> customers; control group: "
                f"<b>{num(eg.loc['control', 'assigned_customers'])}</b> (42,000 assigned in total). " + head.split("; ")[1][0].upper() + head.split("; ")[1][1:])
    return Answer(q, "observed", head, rows, ["", "Customers"],
                  notes=_whole_dataset_notes(q, "Customer counts"),
                  audit=_audit("customers_count", "public experiment groups + verified Stage 5 q08", {"scope": "whole dataset"},
                               "data/public/experiment_groups.csv; reports/stage5/sql_vs_python.csv", int(off["night_customers"])),
                  context={"intent": "customers_count"})


def a_peak_hour(q):
    w0, w1, d0, d1, label = _period(q)
    slots = (q.slot,) if q.slot else ("night", "day")
    h = D.hourly(cities=_cities_of(q), w0=w0, w1=w1, slots=slots)
    f, notes = _filters(q, {"city", "weeks", "slot"}, label, {"group": "the public hourly file has no experiment-group split"})
    g = h.groupby("hour").agg(orders=("orders", "sum"), cm=("contribution_margin", "sum"))
    g = g[g.orders > 0]
    top = g.orders.idxmax()
    rows = [[f"{int(x):02d}:00", num(r.orders), _money(r.cm / r.orders)] for x, r in g.sort_values("orders", ascending=False).head(6).iterrows()]
    return Answer(q, "observed", f"The busiest hour {label} is <b>{int(top):02d}:00–{int(top) + 1:02d}:00 IST</b> with "
                                 f"{num(g.orders.max())} orders.", rows, ["Hour starting (IST)", "Orders", "CM per order"],
                  chart=_bar_chart([f"{int(x):02d}" for x in g.index], list(g.orders), "Orders"), notes=notes,
                  audit=_audit("peak_hour", "data.hourly(): orders by hour", f, "data/public/orders_hourly.csv", int(top)),
                  context={"intent": "peak_hour", "cities": q.cities})


def a_extreme_nights(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "store-nights have no experiment split"})
    t = _norm(q.text)
    worst = _has(t, "worst", "least profitable", "quietest", "slowest", "los(t|e|es|ing) (the )?most", "biggest loss", "largest loss", "most negative")
    col = "orders" if _has(t, "busiest", "quietest", "slowest") else "contribution_margin"
    x = sn.sort_values(col, ascending=worst).head(5)
    rows = [[r.store_id, r.city, f"{r.date:%a %d %b}", num(r.orders), _money(r.contribution_margin, 0)] for r in x.itertuples()]
    r = x.iloc[0]
    word = ("quietest" if worst else "busiest") if col == "orders" else ("worst" if worst else "best")
    return Answer(q, "observed", f"The {word} store-night{'' if col == 'orders' else ' by CM'} {label}: "
                                 f"<b>{r.store_id}</b> ({r.city}) on {r.date:%a %d %b}, {r.orders} orders, CM {_money(r.contribution_margin, 0)}.",
                  rows, ["Store", "City", "Night", "Orders", "CM"], notes=notes,
                  audit=_audit("extreme_nights", "data.store_nights() sorted", f, "data/public/store_nights.csv", f"{r.store_id} {r.date}"),
                  context={"intent": "extreme_nights", "cities": q.cities})


def a_best_store(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "store-nights have no experiment split"})
    g = _store_table(sn).sort_values("gap")
    rows = [[r.store_id, r.city, f"{r.avg:.1f}", f"{r.be:.1f}", f"{r.gap:.1f}", f"{r.losing} of {r.nights}", _money(r.cm, 0)]
            for r in g.head(6).itertuples()]
    top = g.iloc[0]
    return Answer(q, "observed", f"Closest to break-even {label}: <b>{top.store_id}</b> ({top.city}), {top.avg:.1f} orders a night "
                                 f"against {top.be:.1f} needed. It still lost money on {top.losing} of {top.nights} nights.", rows,
                  ["Store", "City", "Orders per night", "Break-even", "Gap", "Losing nights", "Night CM"], notes=notes,
                  next_questions=[f"How did {top.store_id} do?"],
                  audit=_audit("best_store", "data.store_nights(): per-store gap", f, "data/public/store_nights.csv", top.store_id),
                  context={"intent": "best_store", "cities": q.cities or [top.city], "store": top.store_id})


def a_discount_fee(q):
    w0, w1, d0, d1, label = _period(q)
    s = D.slot_totals(cities=_cities_of(q), d0=d0, d1=d1, groups=_groups_of(q))
    f, notes = _filters(q, {"city", "weeks", "group"}, label)
    rows = [[sl.title(), inr(s.loc[sl, "gmv"], 0), inr(s.loc[sl, "discount"], 0),
             pct(s.loc[sl, "discount"] / s.loc[sl, "gmv"], 2) if s.loc[sl, "gmv"] else "–",
             inr(s.loc[sl, "delivery_fee"], 0), inr(s.loc[sl, "delivery_fee"] / s.loc[sl, "orders"], 2) if s.loc[sl, "orders"] else "–"]
            for sl in ("night", "day")]
    _fees = f"Delivery fees collected {label}: night {inr(s.loc['night', 'delivery_fee'], 0)}, day {inr(s.loc['day', 'delivery_fee'], 0)}."
    _disc = (f"Discounts given {label}: night <b>{inr(s.loc['night', 'discount'], 0)}</b> "
             f"({pct(s.loc['night', 'discount'] / s.loc['night', 'gmv'], 2)} of GMV), day {inr(s.loc['day', 'discount'], 0)}.")
    return Answer(q, "observed", (_disc + " " + _fees) if _has(_norm(q.text), "discount\\w*", "coupons?") else (_fees + " " + _disc), rows,
                  ["", "GMV", "Discounts", "Discount ÷ GMV", "Delivery fees", "Fee per order"],
                  notes=notes + ["Half of night customers had free delivery during the experiment, which lowers the night fee per order."],
                  audit=_audit("discount_fee", "data.slot_totals(...)", f, "data/public/orders_daily.csv",
                               round(float(s.loc["night", "delivery_fee"]), 2)), context={"intent": "discount_fee", "cities": q.cities})


def a_weekend(q):
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    if sn.empty:
        return _empty(q, "store-nights", label)
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "store-nights have no experiment split"})
    sn = sn.assign(dow=pd.to_datetime(sn.date).dt.day_name())
    order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    g = sn.groupby("dow").agg(n=("orders", "size"), orders=("orders", "mean"), cm=("contribution_margin", "mean"),
                              lose=("contribution_margin", lambda v: (v < 0).mean())).reindex(order)
    rows = [[d, num(r.n), f"{r.orders:.1f}", _money(r.cm, 0), pct(r.lose, 0)] for d, r in g.iterrows()]
    sim_rows = []
    inputs, comps = D.engine_inputs(), D.components()
    base = S.simulate(inputs, comps, S.Scenario())
    keep_c = [c for c in _cities_of(q)]
    for shift in (0.0, 0.5):
        r = S.simulate(inputs, comps, S.Scenario(nights_per_week=2, night_shift=shift))
        r, b = r[r.city.isin(keep_c)], base[base.city.isin(keep_c)]
        sim_rows.append([f"Weekend only (2 nights), {pct(shift, 0)} of lost nights' orders move to weekends",
                         inr(r.contribution_margin.sum(), 0), inr(r.contribution_margin.sum() - b.contribution_margin.sum(), 0, sign=True)])
    weekend = g.loc[["Saturday", "Sunday"], "cm"].mean()
    z = sim_rows[0][1]
    head = (f"Observed: weekend nights lose money too, on average {_money(weekend, 0)} per store-night on Saturday and Sunday "
            f"({label}); no day of the week breaks even on average. Simulated: with only 2 nights a week, night CM over "
            f"weeks 17–20 would be {z} if lost nights' customers do not move, so it would still lose money "
            f"unless enough of them switch to weekends." if z.startswith("−") else
            f"Observed: weekend nights lose money too ({_money(weekend, 0)} per store-night, {label}).")
    return Answer(q, "observed", head, rows, ["Night (IST date)", "Store-nights", "Average orders", "Average CM", "Share losing"],
                  notes=notes + ["Saturday and Sunday here are the IST dates of the 00:00–04:00 nights. Simulated (not observed), weeks 17–20, simulator engine. Fewer nights cut both cost and orders; "
                                 "whether lost nights' customers move to weekends is an assumption (second table)."],
                  why="Weekend demand is not higher, so weekend-only operation shrinks the loss only by running fewer loss-making nights.",
                  next_questions=["What is the Flip Point for Mumbai?"],
                  audit=_audit("weekend", "data.store_nights() by weekday + simulator.simulate(nights_per_week=2)", f,
                               "data/public/store_nights.csv; reports/stage10/inputs.csv", round(float(weekend), 2)),
                  table2=sim_rows, header2=["Scenario (simulated)", "Night CM, weeks 17–20", "vs nothing changes"],
                  table2_kind="simulation", context={"intent": "weekend", "cities": q.cities})


# ============================================================================ clarify / unsupported
def clarify(q, question, options, keep_intent=False):
    return Answer(q, "clarify", question, next_questions=options,
                  audit=_audit("clarify", "-", {}, "-", "asked for clarification"),
                  context={"intent": q.intent if keep_intent else None, "cities": q.cities})


UNSUPPORTED_WHY = {
    "unsupported_rider": "Rider-level data is private and not part of the approved aggregates. Rider cost per order by hour is available.",
    "unsupported_rows": "Individual orders, customers and riders are never shown: only privacy-checked aggregates are public.",
    "unsupported_closure_effects": "The historical data does not show what happens to delivery times, coverage or rider capacity when "
                                   "stores close, because no store ever closed. The Flip Point gives the break-even demand transfer instead.",
    "unsupported_long_forecast": "The approved forecast covers only the 4 weeks after the data ends (23 Nov – 20 Dec 2026).",
    "unsupported_expansion": "The data covers only four cities and their 16 existing night stores. It has no data on "
                             "other cities or markets, so it cannot say ""whether another city would work. Ask \u201cWhat would a new night store need to break even?\u201d "
                             "for what the data can say.",
    "no_match": "The question does not match any approved calculation.",
}


def _no_match_help(q):
    """For a question nothing matched: say what was understood, and offer questions built from it."""
    import ask_sql as _SQ
    t = _norm(q.text)
    dim = _SQ.detect_dim(t)
    got = ([f"{_SQ.DIMS[dim].label.lower()} as the split"] if dim else []) + ([", ".join(q.cities)] if q.cities else []) + \
          ([f"weeks {q.weeks[0]}–{q.weeks[1]}"] if q.weeks else []) + ([f"{q.slot} orders"] if q.slot else [])
    note = ("I understood " + "; ".join(got) + ", but not which number you want. " if got else "") + \
        "Name a metric, for example orders, GMV, average order value, contribution margin, refund rate, on-time rate, delivery " \
        "time, rider cost or orders per store-night (full list in docs/data_dictionary_full.md)."
    by = f" by {_SQ.DIMS[dim].label.lower()}" if dim else " by city"
    scope = f" in {q.cities[0]}" if q.cities else ""
    nq = [f"Night CM per order{by}{scope}", f"Orders{by}{scope}", f"Average delivery time{by}{scope}"]
    return note, nq


def unsupported(q):
    why = UNSUPPORTED_WHY.get(q.intent or q.reason, UNSUPPORTED_WHY["no_match"])
    nq = SUGGESTED["Profitability"][:2]
    notes = [why]
    if (q.intent or q.reason) == "no_match":
        hint, nq = _no_match_help(q)
        notes.append(hint)
    return Answer(q, "unsupported", UNSUPPORTED, notes=notes, next_questions=nq,
                  audit=_audit(q.intent or "no_match", "-", {}, "-", "not answered"), context={})


# ============================================================================ dispatch
CALC = {"orders": a_orders, "net_gmv": a_net_gmv, "aov": a_aov, "refund_rate": a_refund_rate, "on_time": a_on_time,
        "night_share": a_night_share, "cm": a_cm, "night_vs_day": a_night_vs_day, "worst_city": a_worst_city,
        "best_city": lambda q: a_worst_city(q, best=True), "city_ranking": a_city_ranking, "break_even": a_break_even,
        "explain_cm": a_explain_cm, "hour_band": a_hour_band, "stores": a_stores, "store_detail": a_store_detail,
        "losing_store_nights": a_losing_store_nights, "repeat_rate": a_repeat_rate, "segments": a_segments,
        "spillover": a_spillover, "experiment_lift": a_experiment_lift, "experiment_significance": a_experiment_significance,
        "experiment_breakeven": a_experiment_breakeven, "experiment_weekly": a_experiment_weekly, "forecast": a_forecast,
        "flip_point": a_flip_point, "weekend": a_weekend, "new_store": a_new_store,
        "scenario": a_scenario, "recommendation": a_recommendation, "data_quality": a_data_quality, "trend": a_trend,
        "customers_count": a_customers_count, "peak_hour": a_peak_hour, "extreme_nights": a_extreme_nights,
        "best_store": a_best_store, "discount_fee": a_discount_fee,
        "why_night_loses": a_why_night_loses, "experiment_persistence": a_experiment_persistence,
        "overview": a_overview, "city_trend": a_city_trend, "city_diagnosis": a_city_diagnosis, "store_ranking": a_store_ranking, "store_closure": a_store_closure, "fee_impact": a_fee_impact, "band_ranking": a_band_ranking, "refund_impact": a_refund_impact, "experiment_day": a_experiment_day, "experiment_metric": a_experiment_metric, "city_change": a_city_change, "store_break_even": a_store_break_even, "city_break_even": a_city_break_even, "store_growth_sim": a_store_growth_sim, "store_cost": a_store_cost, "loss_trend": a_loss_trend, "refund_adjustment": a_refund_adjustment, "definition": a_definition, "store_count": a_store_count, "customers_by_city": a_customers_by_city, "conversion": a_conversion}


def answer(q):
    if q.intent is None and q.reason == "city_only":
        c = q.cities[0]
        return clarify(q, f"What would you like to know about {c}?",
                       [f"Why is {c}'s night contribution margin negative?", f"Which {c} stores are furthest below break-even?",
                        f"What is the Flip Point for {c}?"])
    if q.intent is None or q.intent.startswith("unsupported"):
        return unsupported(q)
    if q.intent == "explain_cm" and not q.cities and not re.search(r"night|margin|cm|loss|los", _norm(q.text)):
        return clarify(q, "Why what? I can explain why night contribution margin is negative for a city, for example.",
                       ["Why is Mumbai's night contribution margin negative?"])
    return CALC[q.intent](q)


def ask(text, context=None):
    return answer(parse(text, context))


SUGGESTED = {
    "Any metric, any split": ["Which city has the slowest night deliveries?", "Show refund rate by city at night",
                              "Which hours have the highest rider costs?", "Top 5 stores by orders per store-night"],
    "What if": ["What if rider costs go up 10%?", "What if demand increases by 20%?", "What if we run night delivery only in Bengaluru?"],
    "Profitability": ["Which city loses the most at night?", "Which hour band is least profitable?",
                      "How many orders to break even?", "Why is Mumbai's night margin negative?"],
    "Customers": ["Do night users also order more during the day?", "Which customers repeat at night?"],
    "Experiment": ["Did free delivery increase night orders?", "Was the treatment effect statistically significant?",
                   "Did free delivery pay for itself?"],
    "Decisions": ["What should we do in each city?", "What happens with the combined plan?", "What if we stop free delivery?",
                  "What happens if we close at 3am?"],
    "Operations": ["Which stores are furthest below break-even?", "What is the Flip Point for Mumbai?",
                   "What happens if we close one store in Bengaluru?", "Would weekend-only night delivery work?"],
}


# ============================================================================ small charts
def _bar_chart(x, y, title, horizontal=False):
    import plotly.graph_objects as go
    x, y = list(x), [float(v) for v in y]
    cols = ["#B4473A" if v < 0 else "#1F5C4F" for v in y]
    if horizontal:
        fig = go.Figure(go.Bar(y=x, x=y, orientation="h", marker_color="#B4473A", hovertemplate="%{y}: %{x:.1f}<extra></extra>"))
        fig.update_layout(xaxis=dict(title=title))
    else:
        fig = go.Figure(go.Bar(x=x, y=y, marker_color=cols, hovertemplate="%{x}: %{y:,.2f}<extra></extra>"))
        fig.update_layout(yaxis=dict(title=title))
    return fig


# ============================================================================ generic questions: semantic layer + read-only SQL
import ask_sql as SQ  # noqa: E402

GENERIC_OK = {  # template intent -> (metrics it answers, dimensions it answers); anything else goes to the query planner
    "orders": ({"orders"}, set()), "net_gmv": ({"net_gmv"}, set()), "aov": ({"aov"}, set()),
    "refund_rate": ({"refund_rate"}, set()), "on_time": ({"on_time_rate"}, {"slot"}),
    "night_share": ({"night_share"}, set()), "cm": ({"cm_per_order", "cm_official_per_order"}, set()),
    "night_vs_day": ({"cm_per_order", "cm_official_per_order", "rider_per_order", "packaging_per_order", "store_cost_per_order",
                      "margin_before_store"}, {"slot"}),
    "city_ranking": ({"cm_per_order", "cm_total"}, {"city"}), "worst_city": ({"cm_per_order", "cm_total", "cm_official_per_order"}, {"city"}),
    "best_city": ({"cm_per_order", "cm_total", "cm_official_per_order"}, {"city"}), "trend": ({"orders"}, {"week"}),
    "peak_hour": ({"orders"}, {"hour"}), "hour_band": ({"cm_per_order"}, {"band"}), "experiment_lift": ({"orders"}, set()),
    "discount_fee": ({"discount", "delivery_fee"}, set()), "break_even": ({"break_even", "orders"}, {"city"}),
    "stores": ({"cm_total", "cm_per_order", "break_even", "losing_share"}, {"store"}),
    "best_store": ({"cm_total", "cm_per_order", "orders_per_store_night", "break_even", "orders"}, {"store"}),
    "losing_store_nights": ({"losing_share", "store_nights", "cm_total", "cm_per_order"}, set()),
    "weekend": ({"cm_per_order", "orders", "cm_total", "orders_per_store_night"}, {"weekday"}),
}
KEEP_RANKING = {"worst_city", "best_city", "city_ranking", "hour_band", "break_even", "experiment_lift"}  # templates that rank well
DIM_SINGULAR = {"city": "city", "store": "store", "week": "week", "weekday": "day of the week", "date": "date", "hour": "hour",
                "band": "hour band", "slot": "time slot", "group": "experiment group"}
DIM_PLURAL = {"city": "cities", "store": "stores", "week": "weeks", "weekday": "days of the week", "date": "dates", "hour": "hours",
              "band": "hour bands", "slot": "night and day", "group": "experiment groups"}
FILTER_NAMES = {"city": "city", "week": "week or date range", "group": "experiment group", "band": "hour band", "slot": "night/day choice",
                "store": "store"}


def generic_plan(q):
    """The planner's reading of the question, when the planner should answer it instead of a fixed template."""
    if q.prev:
        p = SQ.plan(_norm(q.text), q)
        if p is None or p.metrics == ["orders"] and "orders" not in q.prev["metrics"]:
            p = SQ.Plan(metrics=list(q.prev["metrics"]), dim=q.prev["dim"])
            for k, v in q.prev.get("filters", {}).items():
                p.filters[k] = tuple(v) if k == "week" else v
            for k, v in (("city", q.cities), ("week", q.weeks), ("slot", q.slot), ("group", q.group), ("band", q.band), ("store", q.store)):
                if v:
                    p.filters[k] = v
            SQ._choose_table(p)
        return p
    if q.intent and q.intent not in GENERIC_OK:
        return None
    p = SQ.plan(_norm(q.text), q)
    if p is None:
        return None
    if q.intent is None:
        return p
    metrics, dims = GENERIC_OK[q.intent]
    if p.metrics == ["orders"] and not p.dim and not p.top and q.intent != "orders":
        return None                                   # "orders" is incidental ("share of orders at night"): the template knows better
    if (p.top or p.positive_only) and q.intent not in KEEP_RANKING:
        return p                                      # a ranking the template does not do
    if p.metrics[0] not in metrics or (p.dim and p.dim not in dims) or (len(p.metrics) > 1 and not set(p.metrics) <= metrics):
        return p
    return None


def fmt_metric(key, v):
    f = SQ.CATALOGUE[key].fmt
    if v is None or v != v:
        return "n/a"
    return {"money": lambda: inr(v, 2), "money0": lambda: inr(v, 0), "pct": lambda: pct(v, 1), "count": lambda: num(v),
            "num1": lambda: f"{v:,.1f}", "min": lambda: f"{v:.2f} min"}[f]()


def _dim_value(dim, v):
    if dim == "week":
        return f"Week {int(v)} ({week_start(int(v)):%d %b})"
    if dim == "hour":
        return f"{int(v):02d}:00"
    if dim == "group":
        return {"free_delivery": "Free delivery", "control": "Control"}.get(v, v)
    if dim == "slot":
        return {"night": "Night (00–04)", "day": "Day (06–24)"}.get(v, v)
    return str(v)


def _scope(p, q):
    parts = []
    s = p.filters.get("slot") or ("night" if p.table == "store_nights" else None)
    if s:
        parts.append({"night": "night orders", "day": "day orders"}[s])
    elif p.dim != "slot" and p.table in ("orders_daily", "orders_hourly", "delivery_times") and not p.metrics[0].startswith("night_"):
        parts.append("night and day orders combined")
    if "group" in p.filters:
        parts.append({"free_delivery": "free-delivery group", "control": "control group"}[p.filters["group"]])
    if "band" in p.filters:
        parts.append(BAND_LABEL[p.filters["band"]])
    if "store" in p.filters:
        parts.append(f"store {p.filters['store']}")
    if "city" in p.filters:
        parts.append("in " + ", ".join(p.filters["city"]))
    if p.table == "delivery_times":
        period = "since launch, 28 Sep – 22 Nov 2026"
    else:
        qq = Query(text="", weeks=p.filters.get("week"))
        period = _period(qq)[4]
    return ", ".join(parts + [period])


def a_generic(q, p=None):
    p = p or generic_plan(q) or SQ.plan(_norm(q.text), q)
    top = p.top
    show_all = bool(p.dim and top == 1)
    if show_all:
        p.top = None
    sql = SQ.to_sql(p)
    df = SQ.run(sql)
    scope = _scope(p, q)
    m0 = p.metrics[0]
    lab0 = SQ.CATALOGUE[m0].label
    lab0l = lab0[0].lower() + lab0[1:] if lab0[1:2].islower() else lab0
    notes = [f"You asked about a specific {FILTER_NAMES[f]}, but this answer cannot be split that way: {why}. "
             f"It is shown for the whole scope instead." for f, why in p.dropped]
    notes += p.notes
    if (SQ.CATALOGUE[m0].fmt in ("money", "pct", "num1") and "slot" not in p.filters and p.dim != "slot"
            and p.table in ("orders_daily", "orders_hourly", "delivery_times")):
        notes.append("Night and day are combined here. Add \u201cat night\u201d or \u201cby day\u201d to the question to narrow it.")
    if p.table == "store_nights" and "slot" not in p.filters:
        notes.append("Store-night figures cover night orders only (the ₹2,300 store cost applies at night).")
    filt = {"table": p.table, "filters": {k: (v if not isinstance(v, tuple) else f"weeks {v[0]}–{v[1]}") for k, v in p.filters.items()} or "none",
            "group by": p.dim or "none", "period": scope}
    ctx = {"intent": None, "cities": q.cities, "generic": {"metrics": p.metrics, "dim": p.dim, "filters": dict(p.filters)}}
    if df.empty or df[m0].isna().all():
        return Answer(q, "observed", f"No rows match this question ({scope}).",
                      notes=notes + ["Night delivery started on 28 September 2026 (week 9), so weeks 1–8 have no night orders."],
                      audit={**_audit("generic_query", "ask_sql.plan → to_sql → run", filt, SQ.TABLE_SOURCE[p.table], "empty"), "sql": sql},
                      context=ctx)
    table, header, chart, table2, header2 = None, None, None, None, None
    if not p.dim:
        vals = [f"{SQ.CATALOGUE[k].label}: <b>{fmt_metric(k, df[k].iloc[0])}</b>" for k in p.metrics]
        head = f"{scope[0].upper() + scope[1:]}: " + "; ".join(vals) + "."
        if p.table in ("orders_daily", "orders_hourly", "delivery_times") and "slot" not in p.filters:
            p2 = SQ.Plan(metrics=p.metrics, dim="slot", table=p.table, filters=dict(p.filters))
            s2 = SQ.to_sql(p2)
            d2 = SQ.run(s2)
            table2 = [[_dim_value("slot", r["slot"])] + [fmt_metric(k, r[k]) for k in p.metrics] for _, r in d2.iterrows()]
            header2 = ["Slot"] + [SQ.CATALOGUE[k].label for k in p.metrics]
            sql += "\n\n-- split by night / day\n" + s2
        result = round(float(df[m0].iloc[0]), 4)
    else:
        dl = SQ.DIMS[p.dim].label
        rows = df.to_dict("records")
        header = [dl] + [SQ.CATALOGUE[k].label for k in p.metrics] + (["Orders"] if "n_orders" in df else ["Store-nights"] if "n_rows" in df else [])
        table = [[_dim_value(p.dim, r[p.dim])] + [fmt_metric(k, r[k]) for k in p.metrics]
                 + ([num(r["n_orders"])] if "n_orders" in r else [num(r["n_rows"])] if "n_rows" in r else []) for r in rows]
        first, last = rows[0], rows[-1]
        valid = df.dropna(subset=[m0])
        hi = valid.loc[valid[m0].idxmax()]
        lo = valid.loc[valid[m0].idxmin()]
        if p.share_of is not None and SQ.CATALOGUE[m0].fmt in ("count", "money0"):
            tot_all = valid[m0].sum()
            header.insert(2, "Share")
            for row, r in zip(table, rows):
                row.insert(2, pct(r[m0] / tot_all, 1))
        if p.share_of:
            sel = valid[valid[p.dim].isin(p.share_of)]
            head = (f"<b>{', '.join(p.share_of)}</b> {'accounts' if len(p.share_of) == 1 else 'account'} for <b>{pct(sel[m0].sum() / valid[m0].sum(), 1)}</b> "
                    f"of {lab0l} ({fmt_metric(m0, sel[m0].sum())} of {fmt_metric(m0, valid[m0].sum())}; {scope}).")
        elif show_all:
            w = first
            word = {"desc": "highest", "asc": "lowest"}[p.order]
            if m0 == "delivery_minutes":
                word = "slowest" if p.order == "desc" else "fastest"
            other = {"highest": "lowest", "lowest": "highest", "slowest": "fastest", "fastest": "slowest"}[word]
            tied = [r for r in rows if fmt_metric(m0, r[m0]) == fmt_metric(m0, w[m0])]
            if len(tied) > 1:
                names = " and ".join(_dim_value(p.dim, r[p.dim]) for r in tied)
                head = (f"<b>{names}</b> tie for the {word} {lab0l}: <b>{fmt_metric(m0, w[m0])}</b> each ({scope}). "
                        f"The {other} is {_dim_value(p.dim, last[p.dim])} at {fmt_metric(m0, last[m0])}.")
            else:
                head = (f"<b>{_dim_value(p.dim, w[p.dim])}</b> has the {word} {lab0l}: <b>{fmt_metric(m0, w[m0])}</b> ({scope}). "
                        f"The {other} is {_dim_value(p.dim, last[p.dim])} at {fmt_metric(m0, last[m0])}.")
            if p.dim == "city":
                ctx["cities"] = [w["city"]]
        elif p.order and top:
            names = ", ".join(f"{_dim_value(p.dim, r[p.dim])} ({fmt_metric(m0, r[m0])})" for r in rows)
            head = f"{'Top' if p.order == 'desc' else 'Bottom'} {len(rows)} {DIM_PLURAL[p.dim]} by {lab0l} ({scope}): {names}."
        elif p.positive_only:
            pos = [r for r in rows if r[m0] > 0]
            head = (f"{len(pos)} of {len(rows)} {DIM_PLURAL[p.dim]} have positive {lab0l} ({scope}): "
                    + ", ".join(f"{_dim_value(p.dim, r[p.dim])} ({fmt_metric(m0, r[m0])})" for r in pos[:10]) + "." if pos else
                    f"None of the {len(rows)} {DIM_PLURAL[p.dim]} has positive {lab0l} ({scope}). Closest: "
                    f"<b>{_dim_value(p.dim, hi[p.dim])}</b> at <b>{fmt_metric(m0, hi[m0])}</b>.")
        elif p.dim in ("week", "date"):
            ch = (last[m0] - first[m0]) / abs(first[m0]) if first[m0] else float("nan")
            head = (f"{lab0} went from <b>{fmt_metric(m0, first[m0])}</b> in {_dim_value(p.dim, first[p.dim])} to "
                    f"<b>{fmt_metric(m0, last[m0])}</b> in {_dim_value(p.dim, last[p.dim])} ({pct(ch, 1, sign=True)}), {scope}. "
                    f"Highest: {_dim_value(p.dim, hi[p.dim])} ({fmt_metric(m0, hi[m0])}).")
        elif p.dim == "group" and len(rows) == 2 and _has(_norm(q.text), "(did|does|do|has)") and _has(_norm(q.text), "(increase\\w*|raise\\w*|change\\w*|affect\\w*|boost\\w*|higher|lower|differ\\w*)"):
            fr = next(r for r in rows if r["group"] == "free_delivery"); co = next(r for r in rows if r["group"] == "control")
            head = (f"{lab0}: free delivery <b>{fmt_metric(m0, fr[m0])}</b> vs control <b>{fmt_metric(m0, co[m0])}</b> ({scope}). "
                    f"This is a plain comparison of the two groups' averages, not a significance test.")
        elif fmt_metric(m0, hi[m0]) == fmt_metric(m0, lo[m0]):
            head = (f"{lab0} is the same for every {DIM_SINGULAR.get(p.dim, p.dim)} ({scope}): "
                    f"<b>{fmt_metric(m0, hi[m0])}</b>.")
        else:
            head = (f"{lab0} by {dl if 'IST' in dl else dl.lower()} ({scope}): highest <b>{_dim_value(p.dim, hi[p.dim])}</b> at <b>{fmt_metric(m0, hi[m0])}</b>, "
                    f"lowest <b>{_dim_value(p.dim, lo[p.dim])}</b> at <b>{fmt_metric(m0, lo[m0])}</b>.")
        if len(rows) <= 40:
            chart = _bar_chart([_dim_value(p.dim, r[p.dim]) for r in rows], [r[m0] for r in rows], lab0)
            if SQ.CATALOGUE[m0].fmt == "pct":
                chart.update_layout(yaxis=dict(tickformat=".1%", title=lab0))
        result = f"{len(rows)} rows; first {first[p.dim]} = {round(float(first[m0]), 4)}"
    why = " ".join(f"<b>{SQ.CATALOGUE[k].label}</b>: {SQ.CATALOGUE[k].definition}" for k in p.metrics)
    nxt = []
    word = lab0.lower().split(" (")[0]
    if p.dim != "city":
        nxt.append(f"Show {word} by city")
    if p.dim != "week" and p.table != "delivery_times":
        nxt.append(f"How has {word} changed week by week?")
    if "slot" not in p.filters and p.dim != "slot" and p.table != "store_nights":
        nxt.append(f"Compare {word} night vs day")
    if not nxt:
        nxt = ["Why is night delivery losing money?", "Which city loses the most at night?"]
    return Answer(q, "observed", head, table, header, chart, table2=table2, header2=header2, data=df,
                  table2_kind="actual" if table2 else "", why=why, notes=notes, next_questions=nxt[:3],
                  audit={**_audit("generic_query", "ask_sql.plan → to_sql → run (read-only, schema-checked)", filt,
                                  SQ.TABLE_SOURCE[p.table], result),
                         "validation": "Metric formulas reconciled with independent SQL on the private model in tests/test_ask_sql.py",
                         "sql": sql},
                  context=ctx)


# ============================================================================ free-form what-ifs (simulator, weeks 17-20)
def _whatif(t):
    """Levers named in a what-if question -> dict, or None. Explicitly excluded levers ("no demand change") are removed first."""
    t = strip_negations(t)[0]
    lv = {}
    up = r"(go(es)? up|went up|rises?|rose|increase[sd]?|grows?|grew|up|higher|more|jump(s|ed)?|climb(s|ed)?|doubles?)"
    down = r"(go(es)? down|went down|falls?|fell|drop(s|ped)?|decrease[sd]?|decline[sd]?|down|lower|less|cut|shrinks?|shrank)"
    for key, subj in (("rider", r"rider (costs?|pay|wages?|expenses?)"), ("demand", r"(demand|orders?|order volume|volume)"),
                      ("store_cost", r"(store(.?night)? costs?|fixed costs?|rent)")):
        m = re.search(subj + r"\D{0,25}?" + f"(?:{up}|{down})" + r"\D{0,12}?(\d+(?:\.\d+)?)\s*(%|percent)", t) or \
            re.search(r"(\d+(?:\.\d+)?)\s*(%|percent) (?:" + f"({up})|({down})" + r") ?(in )?" + subj, t)
        if m:
            nums = [g for g in m.groups() if g and re.fullmatch(r"\d+(\.\d+)?", g)]
            pctv = float(nums[0]) / 100
            sign = -1 if re.search(r"\b" + down + r"\b", m.group(0)) else 1
            lv[key] = sign * pctv
    m = re.search(r"\b(?:only|just)(?: (?:in|run|keep|operate|offer|do)(?: (?:night )?delivery)?(?: in)?)? (bengaluru|bangalore|mumbai|bombay|gurugram|gurgaon|hyderabad)\b", t) or \
        re.search(r"\b(bengaluru|bangalore|mumbai|bombay|gurugram|gurgaon|hyderabad) only\b", t)
    if m and _has(t, "what if", "suppose", "if we", "simulate", "what happens", "only", "just"):
        cs = _cities(t[m.start():])
        lv["only_city"] = cs if len(cs) > 1 else _cities(m.group(1))[0]
    m2 = re.search(r"(store(.?night)? costs?|fixed costs?|rent)\D{0,25}?(?:to|of|at|=) ?(?:₹|rs\.? ?|inr ?)?(\d[\d,]{2,6})", t)
    if m2 and "store_cost" not in lv:
        lv["store_cost"] = float(m2.group(3).replace(",", "")) / 2300.0 - 1
    cw = r"(bengaluru|bangalore|mumbai|bombay|gurugram|gurgaon|hyderabad)"
    m = re.search(r"\b(?:clos\w*|shut\w*|exit\w*|pull\w* out of|stop\w*(?: night delivery)? in|pause\w*|drop\w*)(?: down)?(?: night delivery in)?(?: in)? " + cw, t)
    if m and "only_city" not in lv and _has(t, "what if", "suppose", "if we", "what happens", "would happen", "impact", "effect", "save"):
        lv["close_city"] = [c for c in _cities(t)]
    return lv or None


def a_whatif(q):
    t = _norm(q.text)
    lv = _whatif(t)
    inputs, comps = D.engine_inputs(), D.components().copy()
    sc = S.Scenario()
    desc = []
    lvs = scenario_levers(t)
    fee_on = lvs["fee"] and lvs["amount"] in (None, S.MEASURED_FEE)
    if fee_on:
        sc.offer, sc.fee = "uniform", S.MEASURED_FEE
        desc.append("₹25 fee for the previously free-delivery group (measured demand response, Stage 10 preset 1)")
    if "rider" in lv:
        comps["rider_per_order"] = comps["rider_per_order"] * (1 + lv["rider"])
        desc.append(f"rider cost per order {pct(lv['rider'], 0, sign=True)}")
    if "demand" in lv:
        sc.demand_change = lv["demand"]
        desc.append(f"night demand {pct(lv['demand'], 0, sign=True)}")
    if "store_cost" in lv:
        sc.store_cost_per_night = 2300.0 * (1 + lv["store_cost"])
        desc.append(f"store-night cost {pct(lv['store_cost'], 0, sign=True)} (₹{sc.store_cost_per_night:,.0f})")
    if "only_city" in lv:
        keep = lv["only_city"] if isinstance(lv["only_city"], list) else [lv["only_city"]]
        sc.stores = {c: (4 if c in keep else 0) for c in D.CITIES}
        desc.append(f"night delivery only in {' and '.join(keep)} (other cities closed)")
    if "close_city" in lv:
        sc.stores = {c: (0 if c in lv["close_city"] else 4) for c in D.CITIES}
        desc.append(f"night delivery closed in {', '.join(lv['close_city'])} (other cities unchanged)")
    base = S.simulate(inputs, D.components(), S.Scenario()).set_index("city")
    new = S.simulate(inputs, comps, sc).set_index("city")
    only_named = bool(q.cities) and not ({"only_city", "close_city"} & set(lv))
    if only_named:
        # the simulator works city by city, so a lever for named cities = their simulated rows + every other city's baseline row
        new = pd.concat([new.loc[[c for c in new.index if c in q.cities]], base.loc[[c for c in base.index if c not in q.cities]]]).loc[base.index]
        desc = [", ".join(desc) + f" in {' and '.join(q.cities)} only"]
    rows = []
    for c in D.CITIES:
        rows.append([c, num(base.loc[c, "orders"]), _money(base.loc[c, "contribution_margin"], 0), num(new.loc[c, "orders"]),
                     _money(new.loc[c, "contribution_margin"], 0),
                     inr(new.loc[c, "contribution_margin"] - base.loc[c, "contribution_margin"], 0, sign=True),
                     "n/a" if new.loc[c, "night_stores"] == 0 else f"{new.loc[c, 'orders_per_store_night']:.1f} / {new.loc[c, 'break_even_per_store_night']:.1f}"])
    b, n = base.contribution_margin.sum(), new.contribution_margin.sum()
    rows.append(["All cities", num(base.orders.sum()), _money(b, 0), num(new.orders.sum()), _money(n, 0), inr(n - b, 0, sign=True), ""])
    t2 = None
    if fee_on and len(desc) > 1:
        # decomposition: fee alone, the other levers alone, both together (the overlap = cost savings on the orders the fee loses)
        sc_nofee = S.Scenario(**{**sc.__dict__, "offer": "current"})
        fee_only = S.simulate(inputs, D.components(), S.Scenario(offer="uniform", fee=S.MEASURED_FEE)).contribution_margin.sum() - b
        other_only = S.simulate(inputs, comps, sc_nofee).contribution_margin.sum() - b
        both = n - b
        t2 = [["₹25 fee alone (fee-only benchmark)", inr(fee_only, 0, sign=True)],
              [", ".join(desc[1:]) + " alone", inr(other_only, 0, sign=True)],
              ["Overlap (the cost change also applies to the orders the fee loses)", inr(both - fee_only - other_only, 0, sign=True)],
              ["<b>Both together</b>", f"<b>{inr(both, 0, sign=True)}</b>"]]
    _, notes = _filters(q, set(), "weeks 17–20 (simulated)", {"city": "the what-if is shown for every city", "weeks": "what-ifs cover weeks 17–20"})
    notes = [x for x in notes if "city" not in x or not ({"only_city", "close_city"} & set(lv)) and not only_named]
    if lvs["excluded"]:
        notes.insert(0, "Kept unchanged, as you asked: " + " and ".join({"fee": "the delivery fee (no ₹25 fee, no fee demand response)",
                                                                     "demand": "demand (projected orders as forecast)"}[k] for k in sorted(lvs["excluded"])) + ".")
    if only_named:
        notes.append(f"The change is applied to {' and '.join(q.cities)} only; the other cities stay at their forecast.")
    notes += ["Simulation on the Stage 8 forecast for 23 Nov – 20 Dec 2026, with the simulator used by the Decision simulator page. "
              "Everything not named in the question stays as measured.",
              "These are assumptions applied to the forecast, not observed results."]
    if "demand" in lv:
        notes.append(("A demand change scales the named cities' night orders" if only_named else "A demand change scales every city's night orders by the same share")
                     + "; the data cannot say whether such growth is achievable.")
    return Answer(q, "simulation", f"Simulated for 23 Nov – 20 Dec 2026 with {', '.join(desc)}: night CM <b>{inr(n, 0)}</b> versus "
                                   f"<b>{inr(b, 0)}</b> if nothing changes ({inr(n - b, 0, sign=True)}).",
                  rows, ["City", "Orders (base)", "CM (base)", "Orders (what-if)", "CM (what-if)", "Change", "Orders per store-night / break-even"],
                  table2=t2, header2=["Change in network night CM vs nothing changing", "4 weeks"] if t2 else None,
                  table2_kind="simulation" if t2 else "", table2_label="Simulation · how the combined change splits between the levers" if t2 else "",
                  why="The ₹2,300 store-night cost is fixed, so changes that add orders per store-night help most; per-order cost changes move CM "
                      "in proportion to volume.",
                  notes=notes, next_questions=["What is the Flip Point for Mumbai?", "What happens with the combined plan?"],
                  audit={**_audit("whatif", "simulator.simulate(engine_inputs, components, Scenario)", {"levers": desc, "period": "weeks 17–20"},
                                  "reports/stage10/inputs.csv + data/public/orders_daily.csv", round(float(n), 2)),
                         "validation": "simulator.simulate reproduces all 10 Stage 10 presets (tests/test_dashboard.py); levers tested in tests/test_ask_sql.py"},
                  context={"intent": "whatif", "cities": q.cities})



# ---------------------------------------------------------------- a calendar month ("in October")
MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
NO_MONTH = {"forecast", "whatif", "scenario", "fee_impact", "flip_point", "definition", "refund_adjustment", "data_quality", "customers_count",
            "repeat_rate", "segments", "conversion", "spillover", "recommendation", "new_store", "store_count", "store_cost", "store_closure"}


def a_month(q):
    import calendar
    y, m = q.month
    m0, m1 = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    d0, d1 = max(m0, D.FIRST), min(m1, D.LAST)
    name = f"{MONTH_NAMES[m]} {y}"
    if d0 > d1:
        return Answer(q, "unsupported", f"There is no observed data for {name}: the data covers 3 Aug – 22 Nov 2026 "
                                        "(night delivery from 28 Sep 2026).",
                      notes=["Forecasts cover only the 4 weeks after the data (23 Nov – 20 Dec 2026); ask for the forecast instead."],
                      audit=_audit("month", "no data in range", {"month": name}, "-", "none"), context={})
    slots = (q.slot,) if q.slot else ("night", "day")
    d = D.daily(cities=_cities_of(q), d0=d0, d1=d1, slots=("night", "day"), groups=_groups_of(q))
    t = D.totals(d, "slot").reindex(["night", "day"])
    f, notes = _filters(q, {"city", "group", "slot"}, name, {"weeks": "a month and a week range together are ambiguous; the month is used",
                                                           "band": "the daily file has no hour detail", "store": "this answer is by city, not by store"})
    nd0, nd1 = max(d0, D.LAUNCH), d1
    cover = f"{d0:%d %b} – {d1:%d %b %Y}"
    if m0 < D.FIRST or m1 > D.LAST:
        notes.append(f"The data covers only part of {name}: {cover}.")
    if "night" in slots and nd0 <= nd1 and (nd0, nd1) != (d0, d1):
        notes.append(f"Night delivery started on 28 Sep 2026, so night figures for {name} cover {nd0:%d %b} – {nd1:%d %b %Y}.")
    rows = []
    for sl in ("night", "day"):
        if sl in slots and t.loc[sl, "orders"] > 0:
            r = t.loc[sl]
            rows.append([sl.title(), num(r.orders), inr(r.net_revenue), inr(r.contribution_margin), inr(r.cm_per_order, 2),
                         inr(r.cm_official_per_order, 2)])
    sl = slots[0]
    if not (t.loc[sl, "orders"] > 0):
        return _empty(q, f"{sl} orders", f"{name} ({cover})")
    r = t.loc[sl]
    tt = _norm(q.text)
    where = f" in {', '.join(q.cities)}" if q.cities else ""
    if _has(tt, "how many orders", "orders", "volume") and not _has(tt, "cm", "margin", "profit\\w*", "los\\w*", "loss\\w*", "revenue", "money"):
        head = f"<b>{num(r.orders)}</b> delivered {sl} orders{where} in {name}."
    elif _has(tt, "revenue"):
        head = f"Net revenue from {sl} orders{where} in {name}: <b>{inr(r.net_revenue)}</b> ({inr(r.net_revenue_per_order, 2)} per order)."
    else:
        verb = "lost" if r.contribution_margin < 0 else "made"
        head = (f"{sl.title()} delivery{where} {verb} <b>{inr(abs(r.contribution_margin))}</b> of contribution margin in {name} "
                f"({num(r.orders)} orders, <b>{inr(r.cm_per_order, 2)}</b> per order after the refund adjustment; "
                f"{inr(r.cm_official_per_order, 2)} on the official formula).")
    by_city = D.totals(d[d.slot == sl], "city")
    rows2 = [[c, num(x.orders), inr(x.contribution_margin), inr(x.cm_per_order, 2)] for c, x in by_city.iterrows() if x.orders > 0]
    return Answer(q, "observed", head, rows, ["", "Orders", "Net revenue", "Total CM", "CM per order (after refund loss)", "CM per order (official)"],
                  table2=rows2, header2=["City", "Orders", "Total CM", "CM per order"], table2_kind="actual",
                  table2_label=f"Observed data · {sl} orders by city, {name}", notes=notes,
                  why="Contribution margin = net revenue − rider − packaging − allocated store cost − 22% of refunds (approved definition).",
                  audit=_audit("month", "data.daily(d0, d1) → data.totals by slot and city", {**f, "dates": cover} if isinstance(f, dict) else {"dates": cover},
                               "data/public/orders_daily.csv", {"orders": int(r.orders), "cm": round(float(r.contribution_margin), 2)}),
                  context={"intent": "month", "cities": q.cities})


# ---------------------------------------------------------------- one clock hour ("is the 03:00 hour profitable?")
def a_hour_detail(q):
    h = _single_hour(_norm(q.text))
    w0, w1, _, _, label = _period(q)
    x = D.hourly(cities=_cities_of(q), w0=w0, w1=w1)
    x = x[x.hour == h]
    if x.empty or x.orders.sum() == 0:
        return Answer(q, "observed", f"There were no delivered orders at {h:02d}:00 IST ({label}).",
                      notes=["Night runs 00:00–04:00 IST; there are no orders between 04:00 and 06:00."],
                      audit=_audit("hour_detail", "data.hourly()", {"hour": h}, "data/public/orders_hourly.csv", 0), context={})
    o, cm, off, nr = x.orders.sum(), x.contribution_margin.sum(), x.cm_before_refunds.sum(), x.net_revenue.sum()
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "the hourly file has no experiment split"})
    yn = ""
    if _has(_norm(q.text), "profitable", "make money", "making money", "lose money", "losing money"):
        yn = "<b>No.</b> " if cm < 0 and off < 0 else "<b>Yes.</b> " if cm > 0 and off > 0 else "<b>Only on one formula.</b> "
    rows = [["Delivered orders", num(o)], ["CM per order (after refund loss)", inr(cm / o, 2)], ["CM per order (official)", inr(off / o, 2)],
            ["Total CM", inr(cm)], ["Net revenue per order", inr(nr / o, 2)]]
    return Answer(q, "observed", yn + f"The {h:02d}:00–{(h + 1) % 24:02d}:00 hour (IST), {label}: <b>{inr(cm / o, 2)}</b> per order after the refund "
                                      f"adjustment ({inr(off / o, 2)} official), <b>{inr(cm)}</b> in total over {num(o)} orders.",
                  rows, ["", f"{h:02d}:00"], notes=notes + (["Night hours (00:00–04:00) carry the allocated ₹2,300 store-night cost."] if h < 4 else []),
                  audit=_audit("hour_detail", "data.hourly() filtered to one hour", f, "data/public/orders_hourly.csv",
                               {"orders": int(o), "cm_per_order": round(float(cm / o), 4)}),
                  context={"intent": "hour_detail", "cities": q.cities})


# ---------------------------------------------------------------- stores losing on more than N% of nights
def a_store_losing_share(q):
    t = _norm(q.text)
    m = re.search(r"(more than|over|above|at least|>) ?(\d{1,3}) ?(%|percent) of (the |their )?nights", t)
    thr = int(m.group(2)) / 100
    strict = m.group(1) != "at least"
    w0, w1, d0, d1, label = _period(q)
    sn = D.store_nights(cities=_cities_of(q), d0=d0, d1=d1)
    g = sn.groupby(["store_id", "city"]).agg(nights=("orders", "size"), losing=("contribution_margin", lambda v: int((v < 0).sum()))).reset_index()
    g["share"] = g.losing / g.nights
    g = g.sort_values(["share", "store_id"], ascending=[False, True])
    hit = g[(g.share > thr) if strict else (g.share >= thr)]
    rows = [[r.store_id, r.city, f"{r.losing} of {r.nights}", pct(r.share, 1), "yes" if r.store_id in set(hit.store_id) else ""]
            for _, r in g.iterrows()]
    cond = f"{'more than' if strict else 'at least'} {thr:.0%}"
    head = (f"<b>{len(hit)} of {len(g)}</b> stores lost money on {cond} of their nights ({label}): "
            + (", ".join(f"{r.store_id} ({pct(r.share, 1)})" for _, r in hit.iterrows()) if len(hit) else "none") + ".")
    f, notes = _filters(q, {"city", "weeks"}, label, {"group": "a store serves both groups, so store-nights have no experiment split"})
    return Answer(q, "observed", head, rows, ["Store", "City", "Losing nights", "Share of nights", f"Above {thr:.0%}"], notes=notes,
                  audit=_audit("store_losing_share", "data.store_nights(): share of nights with CM < 0, per store", {**f, "threshold": cond},
                               "data/public/store_nights.csv", list(hit.store_id)),
                  context={"intent": "store_losing_share", "cities": q.cities})



# ---------------------------------------------------------------- combined scenario: ₹25 fee + store closures + order transfers
TRANSFER_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)


def closure_candidates(named=None, weeks=(13, 16)):
    """Stores to close. Named stores if the question names them; otherwise the existing evidence: every store in a city the
    Stage 10 decision rules mark EXIT CANDIDATE, except that city's busiest store in weeks 13–16, which stays open to receive
    transferred orders (the Flip Point's keep-the-busiest rule)."""
    sn = D.public("store_nights")
    sn = sn[sn.week.between(*weeks)]
    busy = sn.groupby(["city", "store_id"]).orders.sum().reset_index().sort_values(["city", "orders", "store_id"], ascending=[True, False, True])
    if named:
        return sorted(named), "named in the question"
    rec = D.report(10, "city_recommendations").set_index("city").recommendation
    exit_cities = [c for c in D.CITIES if rec.get(c) == "EXIT CANDIDATE"]
    out = []
    for c in exit_cities:
        stores = list(busy[busy.city == c].store_id)
        out += stores[1:]                                    # keep the busiest
    return sorted(out), (f"stores in the Stage 10 EXIT CANDIDATE cities ({', '.join(exit_cities)}), keeping each city's busiest store "
                         "(weeks 13–16) open to receive orders")


def combined_scenario(close, transfer, fee=True, weeks=(13, 16), equal_shares=False, cap=False):
    """Four-week scenario per city on the Stage 8 forecast.
    B = the ₹25 fee scenario from the Stage 10 simulator (or the current operation when fee=False).
    C = B with the `close` stores shut: their fixed cost (₹2,300 × 28 nights) is saved, a share `transfer` of their orders moves
        to the city's remaining stores at the same per-order economics, the rest is lost.
    Orders at each store = the city's forecast × the store's share of the city's night orders in `weeks` (equal_shares=True
    uses 1/4 each, which reproduces simulator.simulate's own store_retention arithmetic).
    cap=True limits the transfer in each city to what the kept stores can take without going above their busiest night
    observed since launch (the only capacity evidence in the data)."""
    inputs, comps = D.engine_inputs(), D.components()
    A = S.simulate(inputs, comps, S.Scenario(lift="late")).set_index("city")
    B = S.simulate(inputs, comps, S.Scenario(offer="uniform", fee=S.MEASURED_FEE, lift="late")).set_index("city") if fee else A
    sn = D.public("store_nights")
    sn13 = sn[sn.week.between(*weeks)]
    share = sn13.groupby(["city", "store_id"]).orders.sum()
    share = share / share.groupby(level=0).transform("sum")
    busiest = sn.groupby("store_id").orders.max()               # busiest single night observed, weeks 9–16
    nights = S.WEEKS * 7
    rows = []
    for c in D.CITIES:
        stores = list(share.loc[c].index)
        n = len(stores)
        closed = [x for x in stores if x in close]
        kept = [x for x in stores if x not in close]
        csh = (len(closed) / n) if equal_shares else float(share.loc[c].loc[closed].sum()) if closed else 0.0
        b = B.loc[c]
        orders_b, margin_b = float(b.orders), float(b.margin_before_store_cost)
        m = margin_b / orders_b                                     # per-order margin before the fixed cost (fee scenario), unchanged
        v = float(b.rider_cost + b.packaging_cost + b.refund_loss) / orders_b
        nr = float(b.net_revenue) / orders_b
        # observed headroom: kept stores up to their busiest night since launch
        ksh_all = share.loc[c].loc[kept] if kept else pd.Series(dtype=float)
        headroom = float(sum(max(0.0, float(busiest[x]) * nights - orders_b * ksh_all[x]) for x in kept))
        closed_orders = orders_b * csh
        r_cap = min(1.0, headroom / closed_orders) if closed_orders > 0 else 0.0
        r = min(transfer, r_cap) if cap else transfer
        moved = closed_orders * r
        lost = closed_orders * (1 - r)
        orders_c = orders_b - lost
        fixed_b = float(b.store_cost)
        fixed_c = len(kept) * nights * D.STORE_NIGHT_COST
        cm_c = orders_c * m - fixed_c
        # capacity: transferred orders spread over kept stores in proportion to their size
        cap_rows = []
        if kept and moved > 0:
            ksh = share.loc[c].loc[kept]
            for x in kept:
                per_night = (orders_b * ksh[x] + moved * ksh[x] / ksh.sum()) / nights
                cap_rows.append((x, per_night, float(busiest[x])))
        over = [x for x, pn, bmax in cap_rows if pn > bmax + 1e-9]
        r_star = (1 - len(closed) * nights * D.STORE_NIGHT_COST / (margin_b * csh)) if closed and csh > 0 else float("nan")
        rows.append({"city": c, "stores": n, "kept": len(kept), "closed": len(closed), "closed_ids": closed, "kept_ids": kept,
                     "closed_share": csh, "cm_a": float(A.loc[c, "contribution_margin"]), "cm_b": float(b.contribution_margin),
                     "orders_a": float(A.loc[c, "orders"]), "orders_b": orders_b, "orders_c": orders_c, "moved": moved, "lost": lost,
                     "fixed_b": fixed_b, "fixed_c": fixed_c, "fixed_saved": fixed_b - fixed_c, "var_cost_moved": moved * v,
                     "var_cost_avoided": lost * v, "revenue_lost": lost * nr, "margin_lost": lost * m, "cm_c": cm_c,
                     "capacity": cap_rows, "over_capacity": over, "r_star": r_star, "r_cap": r_cap, "r_used": r, "headroom": headroom})
    d = pd.DataFrame(rows).set_index("city")
    # identity: C = B + fixed cost saved - margin of the lost orders (moved orders keep their margin: no double count)
    assert np.allclose(d.cm_c, d.cm_b + d.fixed_saved - d.margin_lost, atol=1e-6)
    assert np.allclose(d.orders_c, d.orders_b - d.lost) and np.allclose(d.moved + d.lost, d.orders_b * d.closed_share)
    return d


def transfer_share(t):
    """Transfer share the question asks for -> (share or None, how it was stated). None = not specified (default: capped)."""
    zero = (r"\bzero (orders? )?transfers?\b", r"\btransfer\w* (zero|none|no|nothing|0 ?%)\b", r"\bno (orders? )?(are |is |get |being )?(transfers?|transferred|moved)\b",
            r"\bno transfers?\b", r"\b(without|with no) (any )?(order )?transfers?\b", r"\b(don'?t|do not|never) (transfer|move)\b", r"\bnone (of (their|the) orders )?(are |is )?(transferred|moved)\b",
            r"\b0 ?% (of (their|the) orders )?(transfer\w*|moved?)\b", r"\btransfer\w* 0 ?%")
    if any(re.search(p, t) for p in zero):
        return 0.0, "zero transfers, as you asked"
    if re.search(r"\bcapped transfers?\b|\btransfers? (capped|limited)\b|\b(what|as much as) (the )?(receiving |remaining )?stores? can (take|handle|serve)\b|\bcapacity.?(capped|limited)\b", t):
        return None, "capped at capacity, as you asked"
    m = re.search(r"(\d{1,3}) ?(%|percent) (of (their|the) orders|transfers?|transferred|of orders)", t) or re.search(r"transfer\w* (\d{1,3}) ?(%|percent)", t)
    if m:
        return min(float(m.group(1)) / 100, 1.0), f"{m.group(1)}% transferred, as you asked"
    if re.search(r"\b(all|every one) of (their|the) orders\b|\ball (their|the) orders\b|\bfull transfers?\b|\btransfer\w* (all|everything|every order)\b", t):
        return 1.0, "100% transferred, as you asked"
    if re.search(r"\bhalf (of )?(their|the) orders\b|\btransfer\w* half\b", t):
        return 0.5, "50% transferred, as you asked"
    return None, ""


UNVERIFIED_BADGE = (' <span style="display:inline-block;margin-left:0.35rem;padding:0 0.35rem;border:1px solid #B4473A;'
                    'border-radius:3px;color:#B4473A;font-size:0.72rem;font-weight:600;letter-spacing:0.04em">UNVERIFIED</span>')
RANK_WORDS = r"(worst|weakest|least viable|lowest|poorest|bottom|most loss.?making|biggest loss.?making)"


def closure_selection(t, cities=None):
    """Which stores a closure question asks to close -> (store ids, rule text, mode). Never substitutes one rule for another:
       named stores > "N worst stores in each city" (per city) > "the N worst stores" (network) > the Stage 10 exit-candidate
       rule, used only when the question names no count. Ranking = the approved store ranking: total refund-adjusted
       night CM since launch (STORE_RANKING_SQL), worst first."""
    t = _dehyphen(t)
    named = _named_stores(t)
    if named:
        return named, "named in the question", "named"
    num_ = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)"
    nmap = {**WORDS_N, "one": 1, "seven": 7, "eight": 8, "nine": 9, "twelve": 12}
    per_city = re.search(num_ + r" (\w+ ){0,2}" + RANK_WORDS + r"( performing)? (night )?stores? (in|per|for|of|from) (each|every|all) (of the )?(four )?(cit(y|ies))", t) \
        or re.search(num_ + r" (\w+ ){0,2}" + RANK_WORDS + r"( performing)? (night )?stores? (in|per) cit(y|ies)", t) \
        or re.search(r"(each|every) cit(y|ies)'?s? " + num_ + r" (\w+ ){0,2}" + RANK_WORDS, t) \
        or re.search(RANK_WORDS + r"( performing)? " + num_ + r" (night )?stores? (in|per|for|of|from) (each|every|all) (of the )?(four )?cit(y|ies)", t) \
        or re.search(RANK_WORDS + r"( performing)? " + num_ + r" (night )?stores? (in|per) cit(y|ies)", t)
    network = re.search(r"\b(the )?" + num_ + r" (\w+ ){0,2}" + RANK_WORDS + r"( performing)? (night )?stores?\b", t) \
        or re.search(r"\b" + RANK_WORDS + r"( performing)? " + num_ + r" (night )?stores?\b", t)
    if not per_city and re.search(r"\b(each|every|per) cit(y|ies)\b|\bin all (four )?cities\b", t) and re.search(RANK_WORDS, t):
        return [], ("a per-city closure count that could not be read from the question, so nothing is simulated rather than substituting "
                    "the Stage 10 exit-candidate plan"), "unreadable"
    m = per_city or network
    n = next(nmap.get(g, None) or int(g) for g in m.groups() if g and (g.isdigit() or g in nmap)) if m else None
    # "least viable" is the Stage 10 viability label: network-wide it means the exit candidates unless the count differs
    if network and not per_city and "least viable" in network.group(0) and n == len(closure_candidates()[0]):
        network = None
    if (per_city or network) and not _has(t, "exit.?candidates?", "stage 10"):
        st = SQ.run(STORE_RANKING_SQL.format(where="week between 9 and 16", order="cm_total asc").strip())
        if cities:
            st = st[st.city.isin(cities)]
        if per_city:
            pick = st.groupby("city", sort=False).head(n)
            close = sorted(pick.store_id)
            return close, (f"the {n} worst-performing stores in each city ({n} × {st.city.nunique()} = {len(close)} closures), ranked within "
                           "each city by total refund-adjusted night CM since launch (the approved store ranking)"), "per_city"
        close = sorted(st.head(n).store_id)
        return close, (f"the {n} worst-performing stores across all cities, ranked by total refund-adjusted night CM since launch "
                       "(the approved store ranking)"), "network"
    close, rule = closure_candidates()
    if cities:
        sn = D.public("store_nights")
        close = [x for x in close if sn[sn.store_id == x].city.iloc[0] in cities]
    return close, ("the Stage 10 exit-candidate stores: " + rule + ("" if _has(t, "exit candidates?", "stage 10") else
                   ". Your question gave no number of stores, so this predefined rule is used")), "stage10"


def _named_stores(t):
    return sorted({m.group(0).upper() for m in re.finditer(r"\bs(ben|mum|gur|hyd)\d\d\b", t)})


def a_combined_scenario(q):
    t = _norm(q.text)
    fee = scenario_levers(t)["fee"]
    close, rule, mode = closure_selection(t, q.cities)
    if mode == "unreadable":
        return Answer(q, "clarify", "How many stores per city should close? Your question asks for the worst stores in each city, but I could not "
                                    "read the number, and I will not substitute the Stage 10 exit-candidate plan for it.",
                      next_questions=["What if we close the three worst-performing stores in each city?",
                                      "What if we close the two worst stores in each city?",
                                      "What if we close the six Stage 10 exit-candidate stores?"],
                      audit=_audit("combined_scenario", "closure_selection(): per-city count unreadable", {"closure rule": mode}, "-",
                                   "clarification"), context={})
    named = mode == "named"
    asked, stated = transfer_share(t)
    grid = sorted(set(TRANSFER_GRID) | ({asked} if asked is not None else set()))
    runs = {r: combined_scenario(close, r, fee=fee) for r in grid}                    # unconstrained sensitivity
    capped_run = combined_scenario(close, 1.0, fee=fee, cap=True)                     # the default: as much as capacity allows
    # an explicit share is a hard instruction: the main result uses exactly that share; capped is only the default
    ds = runs[asked] if asked is not None else capped_run
    tot = {r: x.sum(numeric_only=True) for r, x in runs.items()}
    T = ds.sum(numeric_only=True)
    cm_a, cm_b = T.cm_a, T.cm_b
    bname = "₹25 fee only" if fee else "no fee change (current operation)"
    rows = []
    for c, r in ds.iterrows():
        rows.append([c, f"{r.kept} / {r.closed}",
                     inr(r.cm_a), inr(r.cm_b), inr(r.cm_c), (pct(r.r_used, 0) if r.closed else "–"), num(r.moved), num(r.lost),
                     inr(r.fixed_saved), inr(r.var_cost_moved), inr(r.cm_c - r.cm_a, 0, sign=True), inr(r.cm_c - r.cm_b, 0, sign=True)])
    share_used = T.moved / (T.moved + T.lost) if (T.moved + T.lost) else 0.0
    rows.append(["<b>Network</b>", f"{int(T.kept)} / {int(T.closed)}", inr(cm_a), inr(cm_b), f"<b>{inr(T.cm_c)}</b>",
                 pct(share_used, 0), num(T.moved), num(T.lost), inr(T.fixed_saved), inr(T.var_cost_moved),
                 f"<b>{inr(T.cm_c - cm_a, 0, sign=True)}</b>", inr(T.cm_c - cm_b, 0, sign=True)])
    header = ["City", "Stores kept / closed", "A: current", "B: ₹25 fee" if fee else "B: no fee change", "C: + closures",
              "Share moved", "Orders moved", "Orders lost", "Fixed cost saved", "Extra variable cost", "C vs A", "C vs B"]
    grid_over = {r: sorted({x for c in runs[r].over_capacity for x in c}) for r in grid}
    unverified_rows = [r for r in grid if grid_over[r]]
    grid_rows = [[pct(r, 0) + (UNVERIFIED_BADGE if grid_over[r] else ""), inr(tot[r].cm_c), inr(tot[r].cm_c - cm_a, 0, sign=True), inr(tot[r].cm_c - cm_b, 0, sign=True), num(tot[r].moved),
                  num(tot[r].lost), ", ".join(sorted({x for c in runs[r].over_capacity for x in c})) or "none"] for r in grid]
    over = sorted({x for c in ds.over_capacity for x in c})
    CT = capped_run.sum(numeric_only=True)
    if asked is None:
        tsent = (("<b>Transfer share: capped at capacity, as you asked:</b> transfers capped" if stated else
                  "<b>Transfer share not specified, so the default is used:</b> transfers capped") + " at what each store that stays open handled on "
                 "its busiest observed night. The data has no store locations, distances or capacity, so this share is an UNVERIFIED ASSUMPTION. ")
        full = [f"{sid} ({num(b_)} orders a night)" for c in capped_run.capacity for sid, b_, proj in c if proj >= b_ - 0.5]
        if full:
            tsent += (f"<b>Capacity check:</b> {', '.join(full)}: these receiving stores are filled to their busiest observed "
                      "night and none goes above it; any larger transfer would push them past it (see the sensitivity table). ")
    elif asked == 0:
        tsent = "<b>Transfer share: 0%, as you asked.</b> No orders move to other stores; every order of the closed stores is lost. "
    elif over:
        tsent = (f"<b>Transfer share: {pct(asked, 0)}, as you asked. UNCONSTRAINED and NOT VERIFIED:</b> {', '.join(over)} would have to serve more "
                 f"orders a night than on their busiest observed night, and the data has no capacity, location or distance information. "
                 f"With transfers capped at that busiest night, C would be {inr(CT.cm_c)} ({num(CT.moved)} orders moved). ")
    else:
        tsent = (f"<b>Transfer share: {pct(asked, 0)}, as you asked.</b> It stays within every receiving store's busiest observed night, but the "
                 "share itself is an UNVERIFIED ASSUMPTION (no location, distance or capacity data). ")
    by_city = {c: sum(1 for x in close if x[1:4].upper() == c[:3].upper()) for c in D.CITIES}
    short = {"per_city": f"the worst-performing stores in each city ({' + '.join(str(by_city[c]) for c in D.CITIES)} = {len(close)} closures, "
                         "ranked within each city), not the Stage 10 exit-candidate plan",
             "network": f"the {len(close)} worst-performing stores across all cities, not the Stage 10 exit-candidate plan",
             "named": f"the {len(close)} store{'s' if len(close) != 1 else ''} you named",
             "stage10": f"the Stage 10 exit-candidate stores ({len(close)} closures, " + ", ".join(f"{c} {n}" for c, n in by_city.items() if n) + ")"}[mode]
    head = (f"<b>Closure rule: {short}.</b> "
            f"<b>Simulation, 23 Nov – 20 Dec 2026 (4-week forecast).</b> A current operation: {inr(cm_a)}. "
            f"B {bname}: {inr(cm_b)}" + (f" ({inr(cm_b - cm_a, 0, sign=True)}, the fee-only benchmark)" if fee else "") + ". "
            f"C {'the fee plus ' if fee else ''}closing {len(close)} store{'s' if len(close) != 1 else ''} ({', '.join(close) or 'none'}): "
            f"<b>{inr(T.cm_c)}</b> ({inr(T.cm_c - cm_a, 0, sign=True)} vs A, {inr(T.cm_c - cm_b, 0, sign=True)} vs B), with "
            f"{num(T.moved)} of the closed stores' {num(T.moved + T.lost)} orders transferred ({pct(share_used, 0)}) and {num(T.lost)} lost; "
            f"fixed cost saved {inr(T.fixed_saved)}. " + tsent
            + ("" if asked == 0 else
               (f"Even with no transfer C is {inr(tot[0.0].cm_c)}, {inr(tot[0.0].cm_c - cm_b, 0, sign=True)} vs B: the closed stores' fixed cost "
                f"({inr(T.fixed_saved)}) is larger than the margin their orders earn." if tot[0.0].cm_c > cm_b else
                f"With no transfer C is {inr(tot[0.0].cm_c)}, which does not beat B.")))
    be = store_break_even_table()[0]
    be = be.sort_values(["achieved", "store_id"])
    low = list(be.store_id.head(len(close))) if close else []
    agree = close and set(close) <= set(be.store_id.head(max(len(close), 8)))
    notes = [(f"Closure candidates: {rule}." if not named else f"Closure candidates: {', '.join(close)} ({rule}).")
             + (f" Cross-check with the store break-even analysis: all {len(close)} are among the {max(len(close), 8)} stores with the lowest share "
                f"of break-even achieved ({pct(be.achieved.head(max(len(close), 8)).min(), 1)}–{pct(be.achieved.head(max(len(close), 8)).max(), 1)}; "
                f"the next store is at {pct(be.achieved.iloc[max(len(close), 8)], 1)})." if agree and mode == "stage10" and len(be) > max(len(close), 8) else ""),
             "Not an operational feasibility check: a positive simulated CM does not show that the stores left open, their riders and delivery "
             "areas could actually serve the transferred customers.",
             "B is the unchanged ₹25 fee simulation (Stage 10 preset 1): only the previously free-delivery group starts paying, with the measured "
             "7.46% demand response." if fee else "No fee change: B is the current operation.",
             "Each store's orders = its city's forecast × the store's share of the city's night orders in weeks 13–16 (the Flip Point's basis). "
             "Transferred orders keep the city's per-order margin, rider, packaging and refund costs; lost orders lose their revenue and "
             "variable costs. C = B + fixed cost saved − margin of the lost orders, so no order is counted twice.",
             (("Capacity limit used, as you asked: each" if stated else "Capacity limit used (default, because no transfer share was given): each") + " store that stays open can take orders up to its busiest "
              "single night since launch. That is observed, but it is not a measured capacity: real limits on riders, stock and delivery "
              "distance are not in the data." if asked is None else
              f"Main result uses exactly the transfer share you gave ({pct(asked, 0)}); the capacity-capped default is not applied."),
             "ASSUMPTIONS NOT IN THE DATA: which store a customer would switch to, how far it is, whether rider pay per order rises for longer "
             "trips, and whether customers accept a slower delivery. A higher rider cost on transferred orders would lower C.",
             *[f"{c}: with only {', '.join(r.kept_ids)} left open, C is still {inr(r.cm_c)}. Pausing {c}'s night service entirely (as in the "
               "Stage 10 combined plan) would bring the city to ₹0 but lose all its night orders." for c, r in ds.iterrows() if r.closed and r.cm_c < 0],
             "Table columns: A, B and C are 4-week night CM. Share moved = transferred ÷ closed stores' orders. Extra variable cost = rider, "
             "packaging and refund loss on the transferred orders at the receiving stores (already inside C).",
             "The second table ignores the capacity limit and shows C at each assumed transfer share. Shares above the capacity limit are "
             "UNCONSTRAINED and NOT VERIFIED: the last column names the stores that would exceed their busiest night."]
    if unverified_rows:
        notes.append(f"<b>UNVERIFIED rows ({', '.join(pct(r, 0) for r in unverified_rows)}):</b> "
                     + ("in every one of these scenarios" if len(unverified_rows) > 1 else "in this scenario")
                     + " the assumed transfer share takes at least one receiving store above its busiest observed night. They are "
                     "hypothetical sensitivity scenarios, not validated operational capacity.")
    return Answer(q, "simulation", head, rows, header,
                  table2=grid_rows, header2=["Share of closed stores' orders transferred (assumed)", "C: network CM", "C vs A", "C vs B",
                                              "Orders transferred", "Orders lost", "Stores above their busiest observed night"],
                  table2_kind="simulation", table2_label="Assumption sensitivity · scenario C at each transfer share, no capacity limit (network totals)",
                  why="The ₹2,300 per store-night is the biggest cost at night. Closing a store saves it in full; the store's orders are worth "
                      "keeping only if they can move to a store that stays open.",
                  notes=notes, next_questions=["What is the Flip Point for Gurugram?", "How many orders does each store need to break even?",
                                               "What happens if we charge a ₹25 night delivery fee?"],
                  audit={**_audit("combined_scenario", "combined_scenario(close, transfer, fee, cap) on simulator.simulate (Stage 10) + store shares (weeks 13–16)",
                                  {"fee": "₹25 for the previously free group" if fee else "none", "closure rule": mode, "closed": ", ".join(close) or "none",
                                   "transfer": (f"{pct(asked, 0)} (explicitly requested; no capacity cap applied)" if asked is not None
                                                else ("capped at receiving stores' busiest observed night (requested)" if stated else
                                                      "not specified: default, capped at receiving stores' busiest observed night")),
                                   "period": "23 Nov – 20 Dec 2026 (forecast)", "fixed cost per store-night": "₹2,300 (saved only for closed stores)"},
                                  "reports/stage10/inputs.csv + reports/stage8 forecast + data/public/store_nights.csv + data/public/orders_daily.csv",
                                  {"cm_a": round(float(cm_a), 2), "cm_b": round(float(cm_b), 2), "cm_c": round(float(T.cm_c), 2),
                                   "transfer_share_requested": asked, "fixed_saved": round(float(T.fixed_saved), 2),
                                   "moved": round(float(T.moved), 1), "lost": round(float(T.lost), 1), "closed": close, "closure_rule": mode,
                                   "closed_by_city": by_city, "over_capacity_capped": over,
                                   **{f"cm_c_unconstrained_{int(r * 100)}": round(float(tot[r].cm_c), 2) for r in grid}}),
                         "validation": "tests/test_combined_scenario.py (identities, capacity limit, independence from the fee-only result, simulator cross-check)"},
                  context={"intent": "combined_scenario", "cities": q.cities})


def a_scenario_clarify(q):
    return Answer(q, "clarify", "That combines the ₹25 fee with a cost change the fee simulation does not model together. I can answer the fee "
                                "with an extra demand change (\"What if the ₹25 fee reduces night orders by 5%?\"), the fee with store closures "
                                "(\"What if we charge ₹25 and close the least viable stores?\"), or the cost change on its own "
                                "(\"What if rider costs fall 10%?\"). Which one do you mean?",
                  next_questions=["What if the ₹25 fee reduces night orders by 5%?", "What if we charge ₹25 and close the least viable stores?",
                                  "What if rider costs fall 10%?"],
                  audit=_audit("scenario_clarify", "scenario_route(): fee + an unmodelled lever", {}, "-", "clarification"), context={})


def a_fee_other(q):
    t = _norm(q.text)
    lv = scenario_levers(t)
    f = lv["amount"]
    if f > S.MEASURED_FEE:
        return Answer(q, "unsupported", f"A ₹{f:,.0f} fee was never tested: the experiment only compared ₹0 with ₹25, so the demand response above "
                                        "₹25 is unknown and no number is shown.",
                      next_questions=["What happens if we charge a ₹25 night delivery fee?"],
                      audit=_audit("fee_other", "refused: outside the tested ₹0–₹25 range", {"fee": f}, "-", "none"), context={})
    # Scope: like the ₹25 scenario, only the previously free-delivery group changes; the control group keeps paying ₹25.
    # Lowering the control group's fee too happens only when the question says so.
    everyone = bool(_has(t, "including (those|customers|people|the ones)? ?(who are |already |currently )*paying", "control group",
                         "cut the fee for everyone", "for everyone including", "lower\\w* the ₹25", "reduce\\w* the ₹25", "instead of ₹25 for everyone"))
    offer = "uniform" if everyone else "free_group"
    inputs, comps = D.engine_inputs(), D.components()
    A = S.simulate(inputs, comps, S.Scenario(lift="late")).set_index("city")
    B = S.simulate(inputs, comps, S.Scenario(offer="free_group", fee=S.MEASURED_FEE, lift="late")).set_index("city")
    F = S.simulate(inputs, comps, S.Scenario(offer=offer, fee=f, lift="late")).set_index("city")
    inp = inputs
    lift = inp.lift_late
    free_now = inp.forecast_orders_4wk * inp.free_share
    ctrl_now = inp.forecast_orders_4wk * (1 - inp.free_share)
    free_25 = free_now / (1 + lift)
    free_f = free_now + (free_25 - free_now) * f / S.MEASURED_FEE
    ctrl_f = ctrl_now if not everyone else ctrl_now + (ctrl_now * (1 + lift) - ctrl_now) * (1 - f / S.MEASURED_FEE)
    rows = [[c, num(A.loc[c, "orders"]), inr(A.loc[c, "contribution_margin"]), inr(B.loc[c, "contribution_margin"]),
             inr(F.loc[c, "contribution_margin"]), num(F.loc[c, "orders"]),
             inr(F.loc[c, "contribution_margin"] - A.loc[c, "contribution_margin"], 0, sign=True),
             inr(B.loc[c, "contribution_margin"] - A.loc[c, "contribution_margin"], 0, sign=True)] for c in D.CITIES]
    da, db, df_ = A.contribution_margin.sum(), B.contribution_margin.sum(), F.contribution_margin.sum()
    rows.append(["<b>Network</b>", num(A.orders.sum()), inr(da), inr(db), f"<b>{inr(df_)}</b>", num(F.orders.sum()),
                 f"<b>{inr(df_ - da, 0, sign=True)}</b>", inr(db - da, 0, sign=True)])
    who = (f"previously free-delivery customers pay ₹{f:,.0f} while customers already paying ₹25 keep paying ₹25" if not everyone else
           f"every night customer pays ₹{f:,.0f}, including the control group, whose fee falls from ₹25")
    head = (f"<b>Simulation with an interpolated (assumed) demand response:</b> if {who}, night CM over 23 Nov – 20 Dec 2026 would be "
            f"<b>{inr(df_)}</b>, {inr(df_ - da, 0, sign=True)} versus current operations ({inr(da)}). For comparison, a ₹25 fee for the same "
            f"previously free group gives {inr(db)} ({inr(db - da, 0, sign=True)}). Projected orders: {num(A.orders.sum())} now, "
            f"{num(F.orders.sum())} at ₹{f:,.0f}, {num(B.orders.sum())} at ₹25. Only ₹0 and ₹25 were measured; the ₹{f:,.0f} demand response is a "
            "straight line between them, not a measured result.")
    t2 = [["Previously free-delivery group", f"₹0 → ₹{f:,.0f}",
           f"{free_now.sum():,.2f} → {free_f.sum():,.2f} orders (₹25 would give {free_25.sum():,.2f})"],
          ["Control group (already paying ₹25)", "₹25 → ₹25 (unchanged)" if not everyone else f"₹25 → ₹{f:,.0f}",
           f"{ctrl_now.sum():,.2f} → {ctrl_f.sum():,.2f} orders" + (" (unchanged)" if not everyone else " (interpolated rise)")],
          ["Demand response at ₹25 (MEASURED)", "Stage 6 lift, weeks 13–16",
           f"{pct(float(lift.iloc[0]), 2)}: free-group orders at ₹25 = free orders ÷ (1 + lift)"],
          [f"Demand response at ₹{f:,.0f} (ASSUMPTION)", "straight line between ₹0 and ₹25",
           f"free-group orders at ₹{f:,.0f} = now − (now − orders at ₹25) × {f:g}/25 = now − {f / S.MEASURED_FEE:.0%} of the ₹25 loss"]]
    return Answer(q, "simulation", head, rows,
                  ["City", "Orders now", "A: current CM", "B: ₹25 for the free group", f"C: ₹{f:,.0f} for the free group" if not everyone else f"C: ₹{f:,.0f} for everyone",
                   f"Orders at ₹{f:,.0f}", "C vs A", "B vs A"],
                  table2=t2, header2=["Group", "Fee per night order", "Projected night orders, 4 weeks"], table2_kind="simulation",
                  table2_label="Who pays what · measured response at ₹25, interpolated (assumed) response at other fees",
                  notes=["The ₹25 column is the unchanged fee-only benchmark (Stage 10 preset 1): only the previously free group starts paying.",
                         f"The ₹{f:,.0f} figure is a SIMULATION with an ASSUMED demand response: the experiment only measured ₹0 against ₹25. The "
                         "Decision simulator's fee slider uses the same straight-line rule.",
                         "Per-order rider, packaging and refund costs and the ₹2,300 store-night cost are the measured values; only the fee and the "
                         "free group's order volume change."]
                        + ([] if everyone else ["To also lower the fee for customers already paying ₹25, ask e.g. \"What if everyone, including "
                                                "customers already paying, pays ₹15?\""]),
                  next_questions=["What happens if we charge a ₹25 night delivery fee?", "What if the ₹25 fee reduces night orders by 5%?"],
                  audit={**_audit("fee_other", f"simulator.simulate(Scenario(offer='{offer}', fee={f:g}, lift='late'))",
                                  {"fee": f, "who pays": who, "control group fee": "₹25 (unchanged)" if not everyone else f"₹{f:g}",
                                   "demand response": f"measured at ₹25 (lift {float(lift.iloc[0]):.6f}); interpolated at ₹{f:g} (assumption)",
                                   "period": "23 Nov – 20 Dec 2026 (forecast)"},
                                  "reports/stage10/inputs.csv + data/public/orders_daily.csv",
                                  {"cm_current": round(float(da), 2), "cm_fee25_free_group": round(float(db), 2), "cm_fee": round(float(df_), 2),
                                   "change": round(float(df_ - da), 2), "orders_current": round(float(A.orders.sum()), 2),
                                   "orders_fee": round(float(F.orders.sum()), 2), "by_city": {c: round(float(F.loc[c, "contribution_margin"]), 2) for c in D.CITIES}}),
                         "validation": "tests/test_fee_free_group.py (control group's fee and orders unchanged; ₹25 reproduces preset 1)"},
                  context={"intent": "fee_other"})


def a_scenario_compare(q):
    ref = D.report(10, "preset_scenarios")
    hits = sorted(set(_scenario_all(_norm(q.text))))
    if len(hits) > 1:                                        # the wording names several genuinely different scenarios
        sel = ref.iloc[[0] + hits]
        names = [ref.scenario.iloc[i].split(". ", 1)[1] for i in hits]
        rows = [[r.scenario, inr(r.night_cm_4wk), inr(r.change_vs_nothing_changes, 0, sign=True)] for r in sel.itertuples()]
        return Answer(q, "clarify", f"Your question matches {len(hits)} different scenarios: {' and '.join(names)}. Their projected 4-week night CM "
                                    f"(23 Nov – 20 Dec 2026) is below. Which one do you mean?",
                      rows, ["Scenario (simulation)", "Projected night CM, 4 weeks", "vs nothing changing"],
                      notes=["Every row is a simulation on the Stage 8 forecast, read from reports/stage10/preset_scenarios.csv."],
                      next_questions=[f"What is the projected four-week CM under the {n.split(' (')[0].lower()} scenario?" for n in names],
                      audit=_audit("scenario_compare", "Stage 10 presets matching the wording", {"matched": names},
                                   "reports/stage10/preset_scenarios.csv", len(rows)),
                      context={})
    rows = [[r.scenario, inr(r.night_cm_4wk), inr(r.change_vs_nothing_changes, 0, sign=True)] for r in ref.itertuples()]
    c = combined_scenario(closure_candidates()[0], 0.5)
    rows.append(["Ask the Data: ₹25 fee + close 6 exit-candidate stores, 50% of their orders transferred (assumed)", inr(c.cm_c.sum()),
                 inr(c.cm_c.sum() - c.cm_a.sum(), 0, sign=True)])
    base = ref[ref.scenario.str.startswith("0.")].iloc[0]
    return Answer(q, "simulation", f"Projected 4-week night CM (23 Nov – 20 Dec 2026) under each approved scenario, all forecast simulations. "
                                f"Nothing changing: {inr(base.night_cm_4wk)}.",
                  rows, ["Scenario (simulation)", "Projected night CM, 4 weeks", "vs nothing changing"],
                  notes=["Every row is a simulation on the Stage 8 forecast, not an observed result."],
                  next_questions=["What happens if we charge a ₹25 night delivery fee?", "What happens with the combined plan?",
                                  "What happens if we combine the ₹25 fee with closing the least viable stores?"],
                  audit=_audit("scenario_compare", "Stage 10 presets + combined_scenario()", {}, "reports/stage10/preset_scenarios.csv", len(rows)),
                  context={})


CALC["generic_query"] = a_generic
CALC["whatif"] = a_whatif
CALC["hour_detail"] = a_hour_detail
CALC["combined_scenario"] = a_combined_scenario
CALC["scenario_clarify"] = a_scenario_clarify
CALC["fee_other"] = a_fee_other
def a_simulator_selection(q):
    """'Under the selected scenario': the Decision simulator's current selection, run through the same simulator."""
    sel = q.sim
    ask_pick = ["Open the Decision simulator, choose a scenario under 'Start from a scenario', then ask again."]
    if not sel or not sel.get("preset"):
        return Answer(q, "clarify", "<b>No scenario is currently selected in the Decision simulator.</b> Select one there (or name it, e.g. "
                                    "\"under the stop free delivery scenario\") and ask again.",
                      notes=ask_pick, next_questions=["What is the projected four-week CM under the stop free delivery scenario?",
                                                      "What is the projected four-week CM under the combined plan?"],
                      audit=_audit("simulator_selection", "Decision simulator session state", {"selected": "none"}, "-", "no selection"),
                      context={})
    name = sel["preset"]
    try:
        if name in S.PRESETS:
            sc, label = S.preset(name), name
        elif name == S.CUSTOM:
            sc, label = S.scenario_from_widgets(sel["state"]), "Custom settings in the Decision simulator"
        else:
            raise KeyError(name)
        inputs, comps = D.engine_inputs(), D.components()
        res = S.simulate(inputs, comps, sc).set_index("city")
        base = S.simulate(inputs, comps, S.Scenario()).set_index("city")
    except (KeyError, ValueError, TypeError) as ex:
        return Answer(q, "unsupported", f"The scenario selected in the Decision simulator (\"{name}\") is not available, so no number is shown. "
                                        "Select one of the listed scenarios there and ask again.",
                      notes=ask_pick, audit=_audit("simulator_selection", "Decision simulator session state", {"selected": str(name)}, "-",
                                                   f"unavailable: {type(ex).__name__}"), context={})
    sid = name.split(".", 1)[0] if name in S.PRESETS else "custom"
    cm, b = float(res.contribution_margin.sum()), float(base.contribution_margin.sum())
    rows = [[c, num(base.loc[c, "orders"]), _money(base.loc[c, "contribution_margin"], 0), num(res.loc[c, "orders"]),
             _money(res.loc[c, "contribution_margin"], 0), inr(res.loc[c, "contribution_margin"] - base.loc[c, "contribution_margin"], 0, sign=True)]
            for c in D.CITIES]
    rows.append(["<b>All cities</b>", num(base.orders.sum()), _money(b, 0), num(res.orders.sum()), f"<b>{_money(cm, 0)}</b>",
                 f"<b>{inr(cm - b, 0, sign=True)}</b>"])
    return Answer(q, "simulation", f"<b>Selected in the Decision simulator: {label}</b> (scenario {sid}). Projected four-week night CM, "
                                   f"23 Nov – 20 Dec 2026: <b>{inr(cm, 0)}</b>, {inr(cm - b, 0, sign=True)} versus nothing changing ({inr(b, 0)}). "
                                   "This is a forecast simulation, not an observed financial result.",
                  rows, ["City", "Orders (nothing changes)", "CM (nothing changes)", "Orders (selected)", "CM (selected)", "Change"],
                  notes=["Read from the Decision simulator's current selection and run through the same simulator (simulator.simulate), so the "
                         "figures match that page. Change the selection there and ask again to update."],
                  next_questions=["What is the Flip Point for Mumbai?", "What happens with the combined plan?"],
                  audit=_audit("simulator_selection", "simulator.simulate(engine_inputs, components, selected Scenario)",
                               {"selected": label, "scenario id": sid}, "reports/stage10/inputs.csv + data/public/orders_daily.csv",
                               {"scenario_id": sid, "cm": round(cm, 2), "baseline": round(b, 2), "change": round(cm - b, 2)}),
                  context={})


CALC["simulator_selection"] = a_simulator_selection

def _preset_assumptions(sc):
    """Plain description of what a Stage 10 preset assumes, read from its Scenario fields."""
    base, out = S.Scenario(), []
    if sc.offer == "uniform":
        out.append("₹25 demand response informed by the experiment" if sc.fee == S.MEASURED_FEE else
                   "free-delivery demand response informed by the experiment" if sc.fee == 0 else f"₹{sc.fee:g} fee: interpolated demand (assumption)")
    closed = any(int(sc.stores.get(c, 4)) not in (0, 4) for c in D.CITIES)
    if closed:
        out.append(f"closed stores' orders kept by the others: {pct(sc.store_retention, 0)} (untested assumption)")
    if any(int(sc.stores.get(c, 4)) == 0 for c in D.CITIES):
        out.append("night service paused in " + ", ".join(c for c in D.CITIES if int(sc.stores.get(c, 4)) == 0))
    if sc.close_hour != base.close_hour:
        out.append(f"close at {sc.close_hour:02d}:00, later orders lost (measured hour shares)")
    if sc.cost_by_hours:
        out.append("store cost falls with hours (what-if, not the cost sheet)")
    return "; ".join(out) or "Stage 8 forecast with measured costs"


def scenario_league():
    """Every scenario result, one row each: the ten Decision simulator presets (simulator.simulate) and the Ask the Data
    closure / transfer simulations (combined_scenario). capacity_ok = no open store is projected above its busiest
    observed night."""
    inputs, comps = D.engine_inputs(), D.components()
    base = S.simulate(inputs, comps, S.Scenario()).set_index("city").contribution_margin
    rows = []
    for name, kw in S.PRESETS.items():
        sc = S.preset(name)
        r = S.simulate(inputs, comps, sc).set_index("city")
        over = list(r.index[r.beyond_observed])
        rows.append({"id": name.split(".", 1)[0], "scenario": name.split(". ", 1)[1], "source": "Decision simulator preset",
                     "cm": float(r.contribution_margin.sum()), "cities": {c: float(r.loc[c, "contribution_margin"]) for c in D.CITIES},
                     "open": {c: int(sc.stores.get(c, 4)) > 0 for c in D.CITIES}, "over": over, "capacity_ok": not over,
                     "assumptions": _preset_assumptions(sc)})
    close = closure_candidates()[0]
    for label, r, cap in (("₹25 fee + close 6 stores, transfers capped at capacity", 1.0, True),
                          ("₹25 fee + close 6 stores, no transfers", 0.0, False),
                          ("₹25 fee + close 6 stores, 100% transferred", 1.0, False)):
        d = combined_scenario(close, r, cap=cap)
        over = sorted({x for v in d.over_capacity for x in v})
        rows.append({"id": "AtD", "scenario": label, "source": "Ask the Data closure / transfer simulation", "cm": float(d.cm_c.sum()),
                     "cities": {c: float(d.loc[c, "cm_c"]) for c in D.CITIES}, "open": {c: True for c in D.CITIES}, "over": over,
                     "capacity_ok": not over,
                     "assumptions": ("transfer share limited to receiving stores' busiest observed night (assumption)" if cap else
                                     "all closed stores' orders lost" if r == 0 else "every closed store's order moves (UNCONSTRAINED)")})
    out = pd.DataFrame(rows).sort_values("cm", ascending=False).reset_index(drop=True)
    out["rank"] = out.index + 1
    return out, float(base.sum())


def a_best_scenario(q):
    lg, base = scenario_league()
    best = lg.iloc[0]
    ok = lg[lg.capacity_ok]
    alt = ok.iloc[0] if len(ok) else None

    def city_status(r):
        pos = [c for c in D.CITIES if r.open[c] and r.cities[c] > 0.5]
        neg = [c for c in D.CITIES if r.open[c] and r.cities[c] < -0.5]
        paused = [c for c in D.CITIES if not r.open[c]]
        return pos, neg, paused

    def describe(r):
        pos, neg, paused = city_status(r)
        txt = (("loss-making: " + ", ".join(f"{c} ({inr(r.cities[c], 0)})" for c in neg)) if neg else "no city loss-making")
        txt += ("; profitable: " + ", ".join(f"{c} ({inr(r.cities[c], 0)})" for c in pos)) if pos else ""
        txt += ("; paused (₹0): " + ", ".join(paused)) if paused else ""
        return txt

    std = lg[lg.source == "Decision simulator preset"].iloc[0]            # best standard Decision simulator scenario
    head = (f"<b>Best Decision simulator scenario: {std.scenario}</b>, projected four-week network CM {inr(std.cm, 0)}, "
            f"{inr(std.cm - base, 0, sign=True)} versus nothing changing ({inr(base, 0)}). Under it, {describe(std)}. ")
    if not std.capacity_ok:
        head += (f"<b>Not an operational recommendation:</b> it needs open stores in {', '.join(std.over)} to serve more orders a night than "
                 "on their busiest observed night, which the data cannot verify. ")
    if best.scenario != std.scenario:
        head += (f"An Ask the Data simulation, {best.scenario}, is higher in theory ({inr(best.cm, 0)})"
                 + (f" but is UNCONSTRAINED: {', '.join(best.over)} would exceed their busiest observed night. " if not best.capacity_ok else ". "))
    if alt is not None and alt.scenario != std.scenario:
        head += (f"<b>Best capacity-verified alternative: {alt.scenario}</b> ({alt.source.lower()}), {inr(alt.cm, 0)} "
                 f"({inr(alt.cm - base, 0, sign=True)}); {describe(alt)}. ")
    head += "All figures are forecast simulations for 23 Nov – 20 Dec 2026, not observed financial results."
    rows = [[str(r["rank"]), r.scenario, "Simulator preset" if r.id != "AtD" else "Ask the Data", inr(r.cm, 0), inr(r.cm - base, 0, sign=True),
             "OK" if r.capacity_ok else ("EXCEEDS: " + ", ".join(r.over) if len(r.over) <= 2 else f"EXCEEDS: {len(r.over)} cities")]
            for _, r in lg.iterrows()]
    assumptions = [[r.scenario, r.assumptions] for _, r in lg.iterrows()]
    picks, seen = [], set()
    for lab, r in (("Best simulator scenario", std), ("Best capacity-verified", alt), ("Highest in theory", best)):
        if r is not None and r.scenario not in seen:
            picks.append((lab, r))
            seen.add(r.scenario)
    t2 = []
    for c in D.CITIES:
        row = [c]
        for _, r in picks:
            row += [inr(r.cities[c], 0) if r.open[c] else "₹0 (paused)",
                    "paused" if not r.open[c] else "profitable" if r.cities[c] > 0.5 else "loss-making" if r.cities[c] < -0.5 else "break-even"]
        t2.append(row)
    t2.append(["<b>Network</b>"] + sum([[f"<b>{inr(r.cm, 0)}</b>", ""] for _, r in picks], []))
    h2 = ["City"] + sum([[f"{lab} ({'scenario ' + r.id if r.id != 'AtD' else 'Ask the Data'})", "Status"] for lab, r in picks], [])
    return Answer(q, "simulation", head, rows,
                  ["Rank", "Scenario", "Source", "Projected network CM, 4 weeks", "vs nothing changing", "Capacity check"],

                  table2=t2, header2=h2, table2_kind="simulation",
                  table2_label="Simulation · city CM from the same simulation output as each ranked scenario",
                  notes=["Decision simulator presets are run through simulator.simulate (the Decision simulator page's engine); Ask the Data "
                         "closure / transfer simulations through combined_scenario. Ranked by projected four-week network night CM.",
                         "Capacity check: a scenario passes when no open store is projected above its busiest night since launch. Passing it "
                         "does not make the scenario tested: store closures still assume where the closed stores' orders go.",
                         "'Paused' cities have no night service, so their CM is ₹0: neither profitable nor loss-making.",
                         "Capacity check failures: " + "; ".join(f"{r.scenario}: {', '.join(r.over)}" for _, r in lg.iterrows() if not r.capacity_ok) + ".",
                         "Assumptions behind each scenario: " + " · ".join(f"{a}: {b}" for a, b in assumptions) + "."],
                  next_questions=["What is the Flip Point for Mumbai?", "What happens with the combined plan?"],
                  audit=_audit("best_scenario", "scenario_league(): simulator.simulate over every preset + combined_scenario()", {"period": "23 Nov – 20 Dec 2026 (forecast)"},
                               "reports/stage10/inputs.csv + data/public/orders_daily.csv + data/public/store_nights.csv",
                               {"best_simulator": std.scenario, "best_simulator_cm": round(std.cm, 2), "best_simulator_capacity_ok": bool(std.capacity_ok),
                                "best_simulator_cities": {c: round(v, 2) for c, v in std.cities.items()},
                                "best_simulator_loss_making": city_status(std)[1], "best_simulator_profitable": city_status(std)[0],
                                "best": best.scenario, "best_cm": round(best.cm, 2), "best_capacity_ok": bool(best.capacity_ok),
                                "verified_alternative": None if alt is None else alt.scenario,
                                "verified_cm": None if alt is None else round(alt.cm, 2),
                                "ranking": [r.scenario for _, r in lg.iterrows()]}),
                  context={})


CALC["best_scenario"] = a_best_scenario

CALC["scenario_compare"] = a_scenario_compare
CALC["store_losing_share"] = a_store_losing_share
_SCENARIO_IDX = [i for i, (k, _) in enumerate(RULES) if k == "scenario"][0]
RULES.insert(_SCENARIO_IDX, ("whatif", lambda t: _whatif(t) is not None and _scenario(t) is None))
_answer_templates = answer


def answer(q):  # noqa: F811
    """Templates for the project's analyses; the query planner for any other metric × dimension question."""
    if q.month and not (q.intent or "").startswith("unsupported") and q.intent not in NO_MONTH and not (q.intent or "").startswith("experiment"):
        q.intent = "month"
        return a_month(q)
    p = None
    if q.intent == "generic_query" or (not (q.intent or "").startswith("unsupported") and q.reason != "city_only"):
        try:
            p = generic_plan(q)
        except Exception:      # a planner problem must never hide a template answer
            p = None
    if p is not None:
        q.intent = "generic_query"
        try:
            return a_generic(q, p)
        except Exception as e:  # noqa: BLE001
            return Answer(q, "unsupported", "Something went wrong while running this query, so no number is shown.",
                          notes=[f"Error: {type(e).__name__}. Try rephrasing, or pick a suggested question."],
                          audit=_audit("generic_query", "error", {}, "-", "failed"), context={})
    try:
        a = _answer_templates(q)
    except _Early as e:
        return e.answer
    if q.intent in GENERIC_OK and any(n.startswith("You asked about a specific") for n in a.notes):
        # the template could not apply a filter: answer with the planner instead if it can apply every one
        try:
            p2 = SQ.plan(_norm(q.text), q)
            if p2 is not None and not p2.dropped and p2.filters:
                intent = q.intent
                q.intent = "generic_query"
                g = a_generic(q, p2)
                g.notes.append(f"Answered with the query planner because the standard {intent.replace('_', ' ')} answer cannot apply "
                               f"every filter you named.")
                return g
        except Exception:  # noqa: BLE001
            pass
    return a


def ask(text, context=None):  # noqa: F811
    return answer(parse(text, context))
