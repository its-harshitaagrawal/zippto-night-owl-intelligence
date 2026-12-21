# CFO memo: the future of Night Owl delivery

To: CFO and Growth leadership · From: Harshita Agrawal, Data Analyst · Date: 21 Dec 2026  
Data: 8 weeks since launch (28 Sep 2026), 16 night stores in 4 cities, midnight to 4 AM IST. All rupee figures are contribution margin (CM) after refunds, unless marked otherwise.

## Recommendation

- **Stop blanket free night delivery now.** It is the only lever we have actually tested, and charging every customer the ₹25 night fee saves an estimated ₹1,58,645 over the next 4 weeks.
- **Bengaluru: keep night delivery, with the fee for everyone.** This gets it to about 42 orders per store-night and an estimated +₹23,673 over 4 weeks.
- **Mumbai: keep night delivery and pilot 3 stores instead of 4.** The model says +₹57,990 over 4 weeks for Mumbai under the combined plan, but fewer stores has never been tested, so run it as a pilot first.
- **Gurugram and Hyderabad: pause night delivery (exit candidates).** Neither has come close to break-even on any night so far. Pausing both avoids an expected loss of ₹2,93,875 over 4 weeks.
- **Do not shorten night hours.** Under the current cost sheet the ₹2,300 store cost is fixed per night, so closing at 03:00 only removes orders and makes the loss worse (−₹65,487 over 4 weeks).

Taken together, this plan moves the expected 4-week night result from **−₹3,81,421 to +₹81,663**, a swing of ₹4,63,084. Only the free-delivery part of that is measured; the rest is modelled.

## Evidence

| What we checked | Result |
|---|---|
| Night CM per delivered order | −₹24.36 (−₹21.52 before refund deductions) |
| Day CM per delivered order | +₹94.88 (+₹97.17 before refund deductions) |
| Total night CM since launch | −₹7,14,893 |
| Store-nights that lost money | 795 of 896 (89%) |
| Free delivery: extra night orders per customer | +14.9% (95% CI +10.4% to +19.7%) |
| Free delivery: effect on trying night delivery at all | No significant change (p = 0.377) |
| Free delivery lift over time | 36.6% in week 9, about 0 by week 16 |
| Free delivery: net effect on night margin | −₹2,68,664 |
| Lift needed for free delivery to pay for itself | 71.75% (we measured 14.9%) |
| Night customers who return in a later week | About 32%, steady from week +1 to week +7 |
| Extra daytime orders from night customers (vs never-night customers, pre/post launch) | None found (−0.0066 orders per week, p = 0.089) |
| Forecast, weeks 17–20, if nothing changes | 14,152 night orders, CM −₹3,81,421 |

Sources: Stage 4 (unit economics), Stage 6 (experiment), Stage 7 (customers), Stage 8 (forecast). The forecast method is the average of the last 7 nights, which had the lowest error in backtests (WAPE 7.27%).

## Why night loses money

Each night order does earn money before store cost. Across all night orders, margin before store cost was about ₹13.46 lakh. The problem is the fixed cost of keeping a store open: ₹2,300 per store per night, or about ₹20.61 lakh across 896 store-nights.

A store needs roughly **49 to 51 delivered orders a night** to cover that cost. The average store-night got **32.7**. So the loss is a density problem: too few orders per open store, not a bad margin on each order.

This matters for every option below. Anything that raises orders per open store (fewer stores, the same demand) helps. Anything that adds cost per order without enough new orders (free delivery) hurts. Customer segments confirm it: one-time, occasional and regular night customers are all profitable before store cost. Regulars bring 59.3% of that margin (₹7,98,579 of ₹13,45,907), so they are worth keeping, but they cannot pay for 16 stores on their own.

## City actions and expected 4-week impact

| City | Forecast orders, wk 17–20 | Share of break-even | Expected CM if nothing changes | Label | Action | Expected CM under the plan |
|---|---|---|---|---|---|---|
| Bengaluru | 4,892 | 88% | −₹30,272 | OPTIMISE | Charge the ₹25 fee to everyone | +₹23,673 |
| Mumbai | 4,444 | 78% | −₹57,275 | OPTIMISE | Fee for everyone + pilot 3 stores | +₹57,990 (untested) |
| Gurugram | 2,476 | 43% | −₹1,46,547 | EXIT CANDIDATE | Pause night delivery | ₹0 |
| Hyderabad | 2,340 | 43% | −₹1,47,328 | EXIT CANDIDATE | Pause night delivery | ₹0 |
| **Total** | **14,152** | | **−₹3,81,421** | | | **+₹81,663** |

Why Gurugram and Hyderabad are exit candidates: even after stopping free delivery and running only 2 stores (with every order kept), each store would have to handle 42.5 orders a night in Gurugram and 40.3 in Hyderabad. Their busiest store-nights so far reached 35 and 34. In Mumbai, 3 stores would get about 52.9 orders per store-night, and its busiest store-night has already reached 61, so that volume is within what we have seen.

## Measured vs untested

| Lever | 4-week effect vs doing nothing | How sure are we? |
|---|---|---|
| Stop free delivery for everyone | +₹1,58,645 | **Measured** in a randomised experiment |
| Free delivery for everyone | −₹1,47,129 | Measured lift, applied to all customers |
| 3 stores per city instead of 4 | +₹2,57,600 | **Untested.** Assumes all orders stay with the remaining stores; this is a best case |
| Stop free delivery + 3 stores | +₹4,16,245 | Half measured, half untested |
| Close at 03:00, store cost fixed (current cost sheet) | −₹65,487 | Modelled on the actual cost sheet |
| Close at 03:00, store cost cut pro rata | +₹1,92,113 | **What-if only.** The cost sheet does not say costs fall with shorter hours |
| Stop night delivery entirely | +₹3,81,421 | Arithmetic: avoids the forecast loss, but gives up the night customers |
| Combined plan (this memo) | +₹4,63,084 | Free-delivery part measured; Mumbai store change untested |

The store-count savings assume customers whose nearest store closes still order from another store. We have no data on that. That is why the Mumbai change should be a pilot, not a rollout.

## Proposed Mumbai pilot (4 weeks)

- **What changes:** close 1 of Mumbai's 4 night stores for 4 weeks; the other 3 cover its area. Keep the ₹25 night fee for everyone, as in all cities.
- **What we measure:** night orders per open store-night, night orders that stay with Zippto from the closed store's area, delivery time, and refund rate.
- **Success looks like:** at least 51 delivered orders per open store-night on average, with no clear rise in delivery time or refunds.
- **If it fails:** reopen the fourth store, or move Mumbai to the exit list if orders fall away.
- **Why only Mumbai:** it is the only city where closing a store lifts the rest above break-even at a volume its stores have already handled. Bengaluru reaches break-even with the fee alone.

## Risks, limits and sources

- **8 weeks of data.** The forecast assumes the next 4 weeks look like the last 7 nights. Festivals, weather or a competitor could change that.
- **Store-closing effects are assumptions.** No store was ever closed during the period, so we do not know how many orders would be lost.
- **Flat store cost.** All results use ₹2,300 per store-night from the cost sheet. If real costs vary with hours, the case for shorter hours changes.
- **Refund treatment.** The headline CM deducts 22% of each refund. The literal formula without that deduction is shown for comparison and does not change any recommendation.
- **The novelty effect may hide lost demand.** The free-delivery lift faded to about zero by week 16, so removing it should cost few orders now. Watch Bengaluru and Mumbai night orders in the first 2 weeks after the change.
- **Pausing is reversible.** Pausing Gurugram and Hyderabad gives up their night orders. Night customers' daytime ordering changed no more than never-night customers' did after launch, so we do not expect daytime sales to fall, but this was not tested by pausing.

**Sources:** project repository `zippto-night-owl-intelligence`, docs for Stages 4, 6, 7, 8 and 10 (`docs/stage4_unit_economics_findings.md`, `docs/stage6_experiment_findings.md`, `docs/stage7_customer_findings.md`, `docs/stage8_forecast_findings.md`, `docs/stage10_decision_engine.md`). Every number above was produced by those scripts and checked against independent DuckDB SQL on the analyst's own machine (112 tests passing).
