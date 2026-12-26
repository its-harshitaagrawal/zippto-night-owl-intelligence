# Ask the Data: how it works

Author: Harshita Agrawal. Page: dashboard → **Ask the data** (`dashboard/views_ask.py`).

## 1. Weaknesses of the earlier version
- It matched keywords to about 40 fixed calculations. A question outside them ("Which city has the slowest night
  deliveries?", "Which hours have the highest rider costs?") either fell back to "not available" or got the wrong answer.
  For example, the slowest-deliveries question returned the quietest store-night.
- Each fixed calculation handled only its own filters. An experiment group or hour band it could not use was dropped,
  with a note.
- There was no way to see the query behind an answer.
- There were no free-form what-ifs: rider cost, demand and store cost changes were not supported.

## 2. Architecture
```
question ─▶ parse (ask_engine.parse): city, weeks, night/day, hour band, group, store, follow-up context
        ─▶ route
            ├─ analysis template (why night loses, experiment, spillover, segments, repeat, forecast, Flip Point,
            │  preset scenarios, recommendations, new store, data cleaning, worst/best city with both measures …)
            ├─ what-if (ask_engine.a_whatif → simulator.simulate): rider cost ±x%, demand ±x%, store cost ±x%, one city only
            ├─ query planner (ask_sql): metric catalogue × dimension × filters → one read-only SELECT
            │     plan() → to_sql() → validate() (SELECT only, no forbidden words, known tables) → run() in DuckDB
            └─ unsupported, with the exact reason, or a clarifying question
        ─▶ answer: headline, table, chart, definition, notes (incl. every filter that could not be applied),
           next questions, "How this was calculated" (function, filters, source, validation, and the SQL)
```
- **Single source of truth.** `ask_sql.CATALOGUE` holds 32 metrics. Each has a formula over the published additive
  columns, its synonyms, the tables that carry it, its definition, and whether higher is better. The approved rules are
  reused unchanged: rider cost by hour, ₹7 packaging, ₹2,300 per store-night, the 22% refund loss (Option A), and the
  official formula kept separately.
- **Dimensions.** There are nine: city, store, week, date, weekday, hour, hour band, night/day and experiment group.
- **Tables.** The planner sees only the four published, privacy-checked tables: `orders_daily`, `orders_hourly`,
  `store_nights` and `delivery_times` (the on-time benchmark). They are registered in an in-memory DuckDB. The private
  model is never opened by the dashboard; a test enforces this.
- **Routing rule.** A template answers when it covers the metric and the split that were asked. Otherwise the planner
  answers. If a template cannot apply a filter you named, the planner answers instead, as long as it can apply every one.
- **Safety.** The question's words never become SQL. Only catalogue expressions, whitelisted column names, known
  city/store/slot/group strings and integers do. Every query is a single SELECT, checked for forbidden keywords and
  unknown tables, capped at 200 rows, and protected against division by zero (`nullif`). Store-night joins are not
  needed because `store_nights` is already one row per store-night, and the test checks that there is no double counting.

## 2b. Experiment persistence ("did free night delivery create lasting habits?")
- **Why it failed before:** no rule covered habits or persistence, and the experiment patterns needed the exact words
  "free delivery", so "free night delivery" missed them. Other phrasings were caught by unrelated rules: "retention"
  went to the Flip Point (where retention means demand kept after a store closes), "regular night shoppers" went to
  segments, and "sustainable" went to an order count. The question then fell through to "not available".
- **Fix:** one analysis, `a_experiment_persistence`, reached by every phrasing about habits, retention, persistence,
  fading, lasting or temporary effects. "Free night delivery" is normalised before matching. The analysis recalculates
  the following by read-only SQL on the published aggregates (`EXPERIMENT_WEEKLY_SQL`, `EXPERIMENT_TOTAL_SQL`), using
  intention-to-treat (all assigned customers):
  - the weekly and overall lift in night orders per assigned customer
  - daytime orders per assigned customer
  - the break-even lift

  It adds the verified Stage 6 customer-level confidence intervals, the early-vs-late test, conversion and the Stage 7
  segment shares.
- **Reconciled** in `tests/test_ask_experiment.py` against Stage 6 and independent calculations on the private model:
  - overall lift 14.9%
  - week 9 36.6%, week 16 −0.03% (CI includes 0)
  - break-even 71.75%
  - day spillover CI includes 0
- **Finding.** An independent bootstrap and the delta method give a lower 95% bound of about 10.0–10.2% for the
  overall lift, against the 10.4% reported by Stage 6. The upper bound (19.7%) matches, and the conclusion is the same.
  The approved Stage 6 figure is not changed.
- **Habit vs behaviour.** The answer states that transaction data shows repeat ordering, not a psychological habit.

## 3. How discovery works
The full data dictionary, `docs/data_dictionary_full.md`, is generated by `src/build_data_dictionary.py` from the actual
schemas. It covers every private and public table, each column's type, null and distinct counts, the primary keys
(verified unique), every relationship (orphan rows counted: all 0), the business rules and the known limitations. The
catalogue was written from that dictionary. The planner checks each generated query against the live schema of the
registered tables before running it.

## 4. Example answers (real output)
| Question | Answer |
|---|---|
| Which city has the slowest night deliveries? | Gurugram, 12.56 min (fastest: Mumbai, 12.50 min), night orders since launch |
| Top 5 stores by orders per store-night | SBEN01 46.2, SBEN00 44.9, SBEN02 44.5, SBEN03 44.1, SMUM02 41.3 |
| How much money do we lose per store-night? | CM per store-night −₹797.87 |
| What if rider costs go up 10%? | Weeks 17–20 night CM −₹4,63,503 vs −₹3,81,421 (−₹82,082); simulated |
| What if we run night delivery only in Bengaluru? | −₹30,272 vs −₹3,81,421 (+₹3,51,149); simulated, the other cities closed |
| Refund rate by hour in the free delivery group | By hour (03:00 highest, 3.3%), with a note that the hourly table has no group split |
| Which rider delivered the most orders? | Declined: rider-level data is private |

## 5. Tests
- `tests/test_ask_sql.py`:
  - every metric in 5 scopes, plus the store-night metrics in 3 scopes, equals independent SQL on the private model
    (129 of 129)
  - the benchmarks are recalculated: night CM −24.36, official −21.52, day 94.88, night loss ₹7.15 lakh, 795 of 896,
    32.7, break-even 50.1 overall and 48.8–51.3 by city ("49–51" when rounded), and ₹2,300
  - SQL safety (10 unsafe statements rejected, injection, whitelist)
  - what-if levers checked against the simulator
  - the question bank
- `tests/ask_bank.py`: 191 questions across overview, night vs day, stores, cities, customers, operations, refunds,
  experiment, what-if, advanced, synonyms, multi-filter, follow-ups, empty, ambiguous, invalid, unsupported and a
  40-question holdout. Each planner answer must read the expected metric, split and filters, and its numbers must equal
  an independent pandas calculation.
- `src/ask_test_report.py` writes `reports/ask/test_report.md` with the counts.
- **Holdout disclosure.** The holdout's first, untouched run was 27 correct, 5 partial and 8 wrong. The 8 were fixed
  afterwards, so the holdout is no longer an unseen test.

## 5b. Everyday-question rounds (26 Dec)
After the user reported wrong answers, three fresh rounds of plain business questions were run untouched:
- **First runs:** 15 of 30, 13 of 30 and 10 of 20 were wrong or weak.
- **Typical faults:**
  - "which hour loses the most" picked the most profitable hour
  - "which city grew fastest" answered delivery speed
  - "what share of night orders come from Bengaluru" answered Bengaluru's night share
  - "close night delivery in Gurugram and Hyderabad" simulated closing every city
  - overview, store count, conversion, customers by city, definitions and the refund adjustment had no answer
- **Now:** all were fixed and added to the bank (category "everyday").
- **Limit:** the engine is keyword- and catalogue-based, so unseen phrasings can still miss. Each one either declines
  with a reason or shows exactly what it read (metric, split, filters and SQL), so a miss is visible rather than silent.

## 6. Genuinely unsupported (and why)
- **Rider-level, order-level or customer-level answers:** identifiers are private and never published.
- **Delivery-time or rider-capacity effects of closing stores:** no store ever closed, so there is no evidence.
- **Forecasts beyond 4 weeks:** only the 4-week forecast is approved.
- **Other cities, store sites, distances or areas:** these are not in the data.
- **Repeat-rate breakdowns by city, week or group:** the definition was not approved. The whole-dataset results are in
  Stage 7.
- **Cancellations beyond the cleaning count (8,661):** there are no published cancellation aggregates.
- **Customer-level behaviour** (time between orders, lifetime value): it needs the private model. Verified Stage 7
  results answer the approved questions.
- **Experiment group by hour:** not published, because the cells would be under 10 orders. The answer says so and
  shows the hour split without the group.

## Store ranking, store closure and the ₹25 fee scenario (26 Dec)

- **store_ranking** ranks every night store by total refund-adjusted night CM and by CM per order (both ranks shown), from
  `STORE_RANKING_SQL` on the published store-night table. When the top stores are within 2% of each other, the answer says so.
  Closure questions add a decision table: actual (historical) CM next to simulated city CM at 0/25/50/75/100% order transfer,
  the break-even transfer, the no-transfer identity (fixed cost avoided − margin before store cost given up), and a capacity
  check (share of remaining store-nights that would be busier than the busiest seen so far). Recommendations are rule-based
  and never "close permanently" from history alone; a pilot is recommended when transfer is unmeasured, capacity is exceeded
  or losses are near-identical. Delivery coverage is not measurable (no locations in the data).
- **store_closure** answers "what happens if we close SGUR01?" with the same engine.
- **fee_impact** answers ₹25-fee / stop-free-delivery questions per city with `fee_scenario()`, which runs the Stage 10
  simulator (preset 1) and splits each city's change exactly into fee revenue, orders lost to the measured lift and any extra
  assumed demand change. Its total reproduces the Stage 10 preset 1 benchmark (tests/test_ask_fee.py).
- A question that sets its own scope ("which stores", "across all cities") never inherits a city from the previous question.

## Hour-band rankings and experiment reporting (26 Dec)

- **band_ranking** ranks hour bands by the measure the question names (orders, total CM, CM per order, net revenue, AOV) from
  `BAND_SQL` on `orders_hourly`; questions that name both total and per-order CM, or ask about "profitability", get both winners.
  Other band metrics (refund rate, delivery speed) still go to the query planner.
- **Frequency vs retention:** `src/experiment_retention.py` builds `reports/stage6/retention_itt.csv` and
  `retention_itt_weekly.csv` from the private model (aggregated by experiment group, every count above 10). Every rate divides by
  all assigned customers (intention-to-treat). The habits/retention answer shows these in their own tables, apart from the
  verified Stage 6/7 findings, with a conclusion line each for frequency, penetration, acquisition, retention and repeat.
- **Significance** labels which interval belongs to which number and states what significance does not show.
- **Second-table labels** now say exactly what each table is (closure tables: same historical period, assumed transfer).

## Refunds, break-even, months and the accuracy sweep (27 Dec)

- **refund_impact** compares night and day: observed refund rate, refunded amount and orders; calculated official CM per order,
  refund-adjusted CM per order, refund impact per order (22% of refunds = the gap between the two CM figures) and the total
  refund-related CM impact. The sentence that splits the night/day gap uses the figures as displayed, so its parts add up.
- **store_break_even** ranks every store by share of break-even achieved: break-even orders per store-night = ₹2,300 ÷ the
  store's margin per order before the fixed cost (rounded up to a whole order in the table), gap = break-even − actual average.
  **city_break_even** is the same query summed by city.
- **month** applies a calendar month ("in October") from the daily file, states partial coverage (data 3 Aug – 22 Nov 2026,
  night from 28 Sep) and says plainly when a month has no data. Forecast and simulation questions are not affected.
- **hour_detail** answers one clock hour ("is the 03:00 hour profitable?"); two named hour bands are compared with each other.
- **store_losing_share** lists stores that lost money on more than (or at least) a given share of their nights.
- What-if levers named with a city ("demand +15% in Hyderabad") apply to that city only; the simulator works city by city, so
  the result is that city's simulated row plus every other city's forecast row.
- Generic answers say when values tie or are the same for every group, label "night and day orders combined" when no slot is
  named, and a question about daytime is never answered by a night-only template.
- Accuracy: a 100-question sweep and two fresh rounds of unseen questions (30 and 25) were run; first-try results were 19/30 and
  15/25 fully right. Every failure found was fixed and is covered in tests/test_ask_sweep.py. New wordings can still miss.
- **store_break_even** (27 Dec update): the 16-store table is sorted by the exact order gap (break-even − actual, unrounded),
  smallest first, with a separate rank column by share of break-even achieved; the summary names the closest and furthest three
  under each method separately. The combined gap is summed from unrounded values.
- **store_growth_sim** is a separate simulation (`STORE_GROWTH_SQL`): each store-night's orders × (1 + growth) × the same
  refund-adjusted margin per order − the unchanged ₹2,300. Margin before the fixed cost = contribution_margin + store_night_cost,
  because the stored contribution margin already subtracts 22% of refunds (adding refund_margin_loss back would give the official
  margin). Network totals come from the store-night records and reconcile to the 16 store totals (tests/test_store_growth_sim.py).

## 27 Dec audit: scenario routing layer and the combined scenario

**Scenario routing layer** (`scenario_levers`, `scenario_route` in `dashboard/ask_engine.py`). After the keyword rules, a
question is classified by the levers it names and routed with a fixed precedence, so a two-lever question can never be
answered by a one-lever simulation:

1. ₹25 fee + closures or transfers → `combined_scenario` (fee on)
2. closures + transfers, no fee → `combined_scenario` (fee off)
3. "close the least viable / weakest stores", "consolidate stores" → `combined_scenario`
4. fee + a rider or store-cost change with a % → `whatif` (one simulator run with both levers, split shown); without a % → `scenario_clarify`
5. a fee other than ₹25 → `fee_other` (₹0–₹25: simulator's straight-line assumption, labelled; above ₹25: refused)
6. the ₹25 fee → `fee_impact` (fee_scenario). An extra demand % is a parameter of the same function (fee_scenario(demand_change)), so "fee + 5% fall" gives its own result (+₹1,18,264) while fee-only stays +₹1,58,645
7. "projected four-week CM under the selected scenario" with none named → `scenario_compare` (lists every scenario, asks which)

**Combined scenario** (`closure_candidates`, `combined_scenario`, `a_combined_scenario`). Four-week forecast, per city:

- A = current operation (Stage 8 forecast through the Stage 10 simulator).
- B = ₹25 fee only (Stage 10 preset 1, unchanged).
- C = B with stores closed. Closure candidates come from existing evidence: every store in a Stage 10 EXIT CANDIDATE city
  except the city's busiest store in weeks 13–16 (the Flip Point rule), which stays open to receive orders. They are
  also the lowest stores by share of break-even achieved. Named stores ("close SGUR00 and SGUR01") override this.
- Each store's orders = city forecast × the store's share of the city's night orders in weeks 13–16.
- Closed stores' fixed cost (₹2,300 × 28 nights each) is saved. Transferred orders keep the city's per-order margin, rider,
  packaging and refund cost; lost orders lose their revenue and variable cost. Identity checked in code:
  C = B + fixed cost saved − margin of lost orders.
- Transfers are capped at what each receiving store handled on its busiest observed night. The data has no store
  locations, distances or capacity, so the transfer share is an unverified assumption; a second table shows C at
  0–100% transfer with no cap, flagging stores that would exceed their busiest night.
- Cross-check: with equal store shares and full transfer it reproduces Stage 10 presets 3 and 7 exactly.

Tests: `tests/test_combined_scenario.py` (40), `tests/test_ask_required12.py` (23, the 12 required questions).

Other fixes: "financially worthwhile" and "should we keep free delivery" → experiment_breakeven (No, −₹2,68,664);
growth questions without a profit word → store_growth_sim; the fee answer leads with a named city and its network effect;
"the fee also reduces demand" without a % says no extra fall is assumed; frequency lead no longer starts with "Yes";
"which cities are losing money" lists them; answer badges now read Observed result / Measured experimental result /
Simulation / Simulation with an unverified assumption / Data unavailable.

**Explicit "no change" instructions** (`strip_negations`). Phrases such as "no delivery fee change", "the fee stays the
same", "without changing the fee", "no demand change", "orders do not fall" are removed before levers are detected and
listed in the answer as "Kept unchanged, as you asked". A fee template can no longer answer a question that rules the fee
out. Bug found 27 Dec: "with no delivery fee change" matched the fee words, so a rider-only question also applied the ₹25
fee and its measured demand response (orders 14,152 → 13,624). Tests: `tests/test_ask_no_change.py`.

**Explicit transfer share** (`transfer_share`). "zero transfers", "no orders transferred", "transfer none", "0% transfer",
"without any transfers", "don't transfer" → 0%; "N% of their orders", "N% transfer" → N%; "all their orders",
"100% transfers" → 100%; "capped transfers" → the capacity cap. An explicit share is used exactly for the main result,
table and audit record (above capacity it is labelled UNCONSTRAINED and NOT VERIFIED, with the capped figure beside it).
The capacity-capped transfer is only the default when no share is given, and the answer says so. Bug found 27 Dec:
"transfer zero orders" was not recognised, so the capped default (−₹146) answered a zero-transfer question (−₹40,190).
Tests: `tests/test_ask_transfer_share.py`.

**Fees other than ₹25** (`fee_other`, `simulator.Scenario(offer="free_group")`). Corrected 27 Dec: a ₹15 question had used
`offer="uniform"`, which also cut the control group's fee from ₹25 to ₹15. Now only the previously free-delivery group
changes (₹0 → ₹15); the control group keeps paying ₹25 with unchanged orders. The answer compares current operations,
₹25 for the free group (measured, Stage 10 preset 1) and ₹15 for the free group (interpolated: free-group orders =
now − (now − orders at ₹25) × fee/25, an assumption). Lowering everyone's fee is used only when the question says so
("everyone, including customers already paying"). Tests: `tests/test_fee_free_group.py`.

**Named scenarios** (`_scenario_all`, `_dehyphen`). A projection or scenario question that names exactly one Stage 10
scenario ("stop free delivery", "stop-free-delivery", "end / remove free delivery", "everyone pays ₹25") is answered
directly from reports/stage10/preset_scenarios.csv; stopping night delivery entirely stays a separate scenario. Wording
that names two different scenarios lists just those and asks which; no scenario named lists all. Bug found 27 Dec: the
hyphenated "stop-free-delivery" was not recognised. Tests: `tests/test_ask_scenario_match.py`.

**Selected scenario** (`simulator_selection`). "Under the selected / current / chosen scenario" reads the Decision
simulator's current selection from the shared session state (`keep_sim_preset` and the `keep_sim_*` lever values) at the
moment the question is asked, builds the Scenario with `simulator.scenario_from_widgets` (the same builder the simulator
page now uses) and runs `simulator.simulate`. No selection → "No scenario is currently selected" and a request to pick
one; an unknown selection → refused; custom settings → computed from the levers. No silent default. "Under each
scenario" still lists all ten. Wording fix: scenario answers no longer say the effect is "measured in the experiment";
the ₹25 demand response is informed by the experiment, the four-week CM is a forecast simulation. Tests:
`tests/test_ask_simulator_selection.py`.

**Best scenario** (`best_scenario`, `scenario_league`). "Best-performing / best financial scenario", "highest projected
contribution margin", "rank the scenarios", "under the best scenario" compare every scenario result: the ten Decision
simulator presets (simulator.simulate) and three Ask the Data closure simulations (capped, zero and 100% transfer). Ranked
by projected four-week network CM; city CM comes from the same simulation; each row shows its capacity check (any open
store above its busiest observed night, from the simulator's `beyond_observed` flag or combined_scenario's capacity check)
and its assumptions. The answer leads with the best Decision simulator scenario, says when it exceeds observed capacity,
names the higher but unconstrained Ask the Data result, and gives the best capacity-verified alternative. Paused cities
(₹0) are neither profitable nor loss-making. Tests: `tests/test_ask_best_scenario.py`.

### 27 Dec: which stores a closure question closes

"Close the three worst-performing stores in each city" had closed only the six Stage 10 exit-candidate stores. `closure_selection()` now reads the closure rule from the question and never swaps one rule for another:

- stores named in the question, else
- "N worst / weakest / lowest-performing stores in each (every, per) city": the bottom N in **each** city by the approved store ranking (total refund-adjusted night CM since launch, worst first). Three per city = 12 closures, else
- "the N worst stores" without per-city wording: the bottom N across all cities, else
- "exit candidates", "Stage 10" or "least viable" with no count (or with the Stage 10 count): the Stage 10 exit-candidate rule (6 stores), unchanged.
- A per-city request whose number cannot be read gets a clarifying question; nothing is substituted.

The headline starts with the closure rule used ("… = 12 closures, ranked within each city, not the Stage 10 exit-candidate plan"). The default capacity cap still applies; the headline names each receiving store filled to its busiest observed night. Transfer allocation stays an unverified assumption, and a note says a positive simulated CM is not an operational feasibility check. Formulas, the simulation engine, Stage 10 scenarios and the six-store results are unchanged. Tests: tests/test_ask_closure_rule.py.

### 27 Dec: UNVERIFIED badge in the closure sensitivity table

Presentation only. In the combined-scenario "Assumption sensitivity" table, every transfer-share row that takes at least one receiving store above its busiest observed night now carries an UNVERIFIED badge (computed from the same over-capacity list as the last column, not from the percentage). A note under the table names those rows and says they are hypothetical sensitivity scenarios, not validated operational capacity. The 0% row, the title, the other notes and every number are unchanged (checked by comparing all outputs before and after for six closure questions).
