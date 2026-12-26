# CFO memo: Night Owl delivery

To: CFO · From: Harshita Agrawal, Data Analyst · Data: 3 Aug – 22 Nov 2026 (night delivery since 28 Sep; 16 stores, 4 cities, 00:00–04:00 IST)

## Decision

**Keep night delivery only where store density can cover the fixed cost.** Stop blanket free night delivery now, keep Bengaluru, pilot 3 stores in Mumbai, and pause Gurugram and Hyderabad. For 23 Nov – 20 Dec 2026, this moves the modelled night result from −₹3,81,421 to +₹81,663. Only the free-delivery part of that change has been measured.

## Three pieces of evidence

1. **Night loses money because of fixed cost** *(observed)*. A night order earns about ₹46 before store cost, but each store-night costs a flat ₹2,300. After that cost, a night order lost −₹24.36 (−₹21.52 without the refund deduction); a day order earned +₹94.88. Night CM since launch: −₹7,14,893.
2. **Stores are far below break-even** *(observed)*. A store needs about 50 orders a night and averaged 32.7; 795 of 896 store-nights lost money. Gurugram and Hyderabad stores averaged about 23.
3. **Free delivery did not pay** *(randomised experiment, 42,000 customers)*. It raised night orders per customer by 14.9% (95% CI 10.4% to 19.7%), but it needed 71.75% to cover the ₹25 fee given up. Net effect over 8 weeks: −₹2,68,664. The lift fell from 36.6% in week 9 to about zero by week 16.

## Actions and stop rules

| City | Action | Basis | Stop rule (proposed) |
|---|---|---|---|
| All | Charge the ₹25 night fee to everyone: +₹1,58,645 over 4 weeks | Experiment + forecast | Review if night orders run more than 10% below forecast for 2 weeks |
| Bengaluru | Keep 4 stores: modelled +₹23,673 | Modelled | Night CM negative for 4 weeks running: re-run the store-count model |
| Mumbai | 4-week pilot with 3 stores: modelled +₹57,990 | **Untested**: no store has ever closed | Under 51 orders per open store-night, or slower deliveries or more refunds: reopen the 4th store |
| Gurugram, Hyderabad | Pause: avoids a modelled loss of ₹2,93,875 | Modelled | Reopen only with a plan that reaches about 50 orders per store-night |

**Could one store each keep Gurugram and Hyderabad open?** *(Flip Point, observed weeks 13–16, today's fee mix)*. Keeping only SGUR01 breaks even if 40.5% of the 3 closed stores' orders move to it; for SHYD03 it is 37.9%. That store would then need 51 (Gurugram) and 47 (Hyderabad) orders a night, but no store-night in either city has ever had more than 35 and 34. So one store per city is not demonstrated, and the pause stands. The transfer share itself is untested.

Do not shorten night hours. With a fixed store cost, closing at 03:00 makes the modelled loss worse (−₹65,487). The stop-rule thresholds are proposed management rules, not results.

## Risks

- **Store closures are untested.** The savings assume that customers of a closed store order from another one. No store closed during the data period, so this is an assumption, not a finding.
- **The forecast covers a past window.** It covers 23 Nov to 20 Dec 2026, based on data up to 22 Nov 2026 (average of the last 7 nights; backtest WAPE 7.27%). It is not a forecast for the current weeks.
- **On-time rates use different promises.** Night orders have a 15-minute promise and day orders a 10-minute promise, so 80.3% on time at night and 66.6% by day do not use the same threshold. Against a common 10-minute benchmark, only 28.4% of night orders arrive in time (average 12.5 minutes at night, 9.1 by day).
- **Limits of the data.** Only 8 weeks since launch, one fee pair tested (₹0 vs ₹25), and a flat ₹2,300 store cost. Refunds are deducted at 22%; using the literal formula instead changes no recommendation.

*Observed* = historical data; *experiment* = randomised test; *modelled* = decision-engine estimate; *untested* = never observed. Sources: Stages 4, 6, 7, 8 and 10 (`docs/stage*_*.md`).
