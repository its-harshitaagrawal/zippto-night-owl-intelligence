# Stage 8: 4-week night demand forecast (weeks 17–20)

**Script:** `src/forecast_demand.py`
**SQL:** `sql/stage8_forecast.sql`
**Tests:** `tests/test_forecast.py`
**Outputs:** `reports/stage8/*.csv` and three charts in `reports/stage8/charts/`

All numbers below come from the script's output.

---

## The question

How many night orders should each city expect over the next 4 weeks? The forecast covers weeks 17–20, which are the nights of 23 Nov to 20 Dec 2026, the first 4 weeks after the data ends. It also asks whether any city will get close to break-even.

This matters for two decisions later on:
- The **operations simulator** (Stage 10) needs a realistic demand baseline.
- The **CFO memo** needs to know what loss to expect if nothing changes.

---

## Step 1–2: the data, built twice

The SQL query `daily_city` adds up delivered night orders per city per night from `fact_store_nights`. That gives 4 cities × 56 nights = 224 rows.

The script then rebuilds the same series in pandas from a *different* table, `fact_orders.csv`, by counting the night orders themselves. All 224 city-nights match. The night total equals the official Q3 answer (29,343).

## Step 3: does the day of the week matter?

For each city, we remove each week's average level and test whether the weekdays still differ, using a one-way ANOVA:

| City | p-value | Weekday index range |
|---|---|---|
| Bengaluru | 0.3655 | 0.944 (Thu) to 1.023 (Wed) |
| Gurugram | 0.6663 | 0.962 (Mon) to 1.033 (Fri) |
| Hyderabad | 0.0084 | 0.932 (Tue) to 1.134 (Wed) |
| Mumbai | 0.2891 | 0.971 (Thu) to 1.066 (Tue) |

Only Hyderabad shows a weekday pattern that survives a correction for testing 4 cities (0.05 / 4 = 0.0125). The backtest in Step 4 then shows that adding a weekday pattern makes forecasts **worse**, not better (7.76% error vs 7.45% without it). With 8 weeks of data, the pattern is mostly noise. So no weekday adjustment is used.

## Step 4: backtesting, the fair way to choose a method

**The idea.** A forecast method can always fit the past. The real test is whether it predicts weeks it has **not seen**. So we hide the later weeks, let each method learn from the early weeks only, and measure how wrong it was:

| Test | Method learns from | Method must predict |
|---|---|---|
| A | weeks 9–12 | weeks 13–16 (a 4-week horizon, like the real forecast) |
| B | weeks 9–14 | weeks 15–16 |

**The error measure is WAPE** (weighted absolute percentage error): the total of the absolute daily errors divided by the total actual orders. A WAPE of 7% means the forecast was off by 7 orders for every 100 that actually happened.

The six methods are all simple enough to explain in one sentence:

| Method | What it does | Daily WAPE | Bias | Weekly-total error | 95% range caught the actual |
|---|---|---|---|---|---|
| **Average of last 7 nights** | "Next weeks look like last week" | **7.27%** | +1.24% | 2.79% | 24 of 24 weeks |
| Exponential smoothing | Weighted average, recent nights count more | 7.29% | +2.16% | 3.13% | 24 of 24 |
| Average of last 14 nights | Last two weeks | 7.45% | +2.11% | 3.04% | 23 of 24 |
| Last 14 nights × weekday pattern | As above, scaled by weekday | 7.76% | +2.11% | 3.04% | 23 of 24 |
| Average of all nights | Everything since launch | 8.16% | +4.88% | 4.99% | 19 of 24 |
| Straight-line trend | Fits a line and extends it | 9.63% | −3.98% | 6.77% | 12 of 24 |

**How to read this:**
- The rule fixed in advance was: lowest average WAPE wins. **Average of last 7 nights** wins.
- The top four are within 0.5 points of each other, so they are effectively tied. Any of them would give a similar answer.
- **"Average of all nights" over-forecasts by about 5%.** It still remembers the launch weeks, when demand was higher (the novelty and free-delivery lift that faded in Stage 6).
- **The straight-line trend is worst.** It sees the early decline and extends it downwards for ever, so it under-forecasts by about 4%, and its range catches the actual only half the time. Demand fell and then *flattened*; a straight line cannot capture that.
- Daily errors (about 7%) are larger than weekly ones (about 3%) because single nights are noisy. The decisions in this project are weekly, so the weekly accuracy is the one that matters.

## Step 5: the forecast

The chosen method is refitted on all 8 weeks. The forecast for each night in weeks 17–20 is the average of the last 7 nights (week 16). The 95% range combines two sources of uncertainty:
1. **Night-to-night noise.** This is how much single nights scatter, measured over the last 28 nights after removing their trend.
2. **Uncertainty in the level itself.** A 7-night average is an estimate. Its error does not average out over the forecast weeks.

In the backtest, this range contained the actual weekly total in 24 of 24 test weeks. That is reassuring, but 24 weeks is a small sample.

| City | 4-week forecast | 95% range | Last 4 weeks actual | Orders per store-night | Break-even | % of break-even |
|---|---|---|---|---|---|---|
| Bengaluru | 4,892 | 4,586 – 5,198 | 4,844 | 43.7 | 49.5 | 88% |
| Mumbai | 4,444 | 4,092 – 4,796 | 4,418 | 39.7 | 51.0 | 78% |
| Gurugram | 2,476 | 2,297 – 2,655 | 2,567 | 22.1 | 51.3 | 43% |
| Hyderabad | 2,340 | 2,127 – 2,553 | 2,451 | 20.9 | 48.8 | 43% |
| **All cities** | **14,152** | | | | | |

Break-even uses the same definition as Stage 4: ₹2,300 ÷ the city's average night margin per order before the store cost.

### What it means in money (estimate)

Expected night contribution margin is the forecast orders × the city's average margin before store cost, minus ₹2,300 × 112 store-nights per city:

| City | Expected night CM, weeks 17–20 |
|---|---|
| Bengaluru | −₹30,272 |
| Mumbai | −₹57,275 |
| Gurugram | −₹1,46,547 |
| Hyderabad | −₹1,47,328 |
| **Total** | **−₹3,81,421** |

**If nothing changes, night delivery is expected to lose about ₹3.8 lakh over the next 4 weeks.** About 77% of that comes from Gurugram and Hyderabad. Even the top of the 95% range leaves every city below break-even (chart 03).

### Scenario: free delivery switched off

Stage 6 measured a 7.46% night-order lift from free delivery in weeks 13–16. Removing that lift from the free-delivery customers' share of orders gives **13,641 night orders** instead of 14,152, about 3.6% fewer.

This is an **assumption-based scenario, not a forecast**. It also ignores the other side of the trade: those customers would pay the ₹25 fee again, so margin per order rises. Stage 10's simulator is the right place to combine both effects.

---

## Charts

1. `01_history_and_forecast.png`: weekly actuals for weeks 9–16 and the forecast for weeks 17–20 with its 95% band, one panel per city.
2. `02_backtest_error.png`: backtest error by method; the chosen method is in blue.
3. `03_forecast_vs_break_even.png`: forecast orders per store-night against break-even per city.

---

## Limits to state in any presentation

- **Only 8 weeks of history.** There is no way to learn yearly seasonality (Diwali, year-end, exam seasons, weather). Weeks 17–20 include late December, and the model cannot know whether that changes night demand.
- **The forecast assumes nothing changes:** the same 16 stores, the same prices, free delivery still running for half the customers, and no marketing push.
- **A flat forecast is a finding, not laziness.** After the launch novelty faded, night demand has been roughly level since week 12. The backtest shows that methods which assume a trend do worse.
- **The weeks 17–20 nights have already happened in real life** (the data ends on 22 Nov 2026). If Zippto has those actuals, scoring this forecast against them is the best possible test.
- The 95% range assumes nights vary independently around a stable level. A sudden shock, such as a competitor launch or a store outage, is outside it.
