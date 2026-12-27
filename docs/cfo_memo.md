# CFO memo: Night Owl delivery

To: CFO · From: Harshita Agrawal, Data Analyst · Data: 3 Aug – 22 Nov 2026 (night since 28 Sep; 16 stores, 4 cities, 00:00–04:00 IST)

## Decision

**Keep night delivery only where store density can cover the fixed cost.** Stop blanket free night delivery now, keep Bengaluru, pilot 3 stores in Mumbai, and pause Gurugram and Hyderabad. For 23 Nov – 20 Dec 2026, this moves modelled night CM from −₹3,81,421 to +₹81,663. Only its free-delivery part is measured.

## Three pieces of evidence

1. **Night loses money because of fixed cost** *(observed)*. A night order earns about ₹46 before the flat ₹2,300 store-night cost, and −₹24.36 after it (−₹21.52 without refund deduction); a day order earns +₹94.88. Night CM since launch: −₹7,14,893.
2. **Stores are far below break-even** *(observed)*. A store needs about 50 orders a night and averaged 32.7; 795 of 896 store-nights lost money. Gurugram and Hyderabad averaged about 23.
3. **Free delivery did not pay** *(randomised experiment, 42,000 customers)*. Night orders per customer rose 14.9% (95% CI 10.4% to 19.7%); covering the ₹25 fee given up needed 71.75%. Net effect over 8 weeks: −₹2,68,664. The lift fell from 36.6% (week 9) to about zero (week 16).

## Actions and stop rules

| City | Action | Basis | Stop rule (proposed) |
|---|---|---|---|
| All | Charge the ₹25 night fee to everyone: +₹1,58,645 over 4 weeks | Experiment + forecast | Review if night orders are over 10% below forecast for 2 weeks |
| Bengaluru | Keep 4 stores: modelled +₹23,673 | Modelled | 4 weeks of negative night CM: re-run the store-count model |
| Mumbai | 4-week pilot with 3 stores: modelled +₹57,990 | **Untested**: no store has ever closed | Under 51 orders per open store-night, or slower deliveries or more refunds: reopen the 4th store |
| Gurugram, Hyderabad | Pause: avoids a modelled loss of ₹2,93,875 | Modelled | Reopen only with a plan that reaches about 50 orders per store-night |

**One store each in Gurugram and Hyderabad?** *(Flip Point, weeks 13–16, today's fee mix)*. SGUR01 alone breaks even if 40.5% of the 3 closed stores' orders move to it (SHYD03: 37.9%), i.e. 51 and 47 orders a night vs a busiest-ever 35 and 34. Not demonstrated: the pause stands.

Do not shorten night hours: with a fixed store cost, closing at 03:00 makes it worse (−₹65,487). Stop-rule thresholds are proposals, not results. *Modelled* = engine estimate; *untested* = never observed; sources: Stages 4, 6, 7, 8, 10.

## Risks

- **Store closures are untested:** no store closed in the data, so customer switching is assumed.
- **Forecast:** 23 Nov – 20 Dec 2026, from data to 22 Nov 2026 (7-night average; WAPE 7.27%).
- **On-time promises differ** (15 min night, 10 day): 80.3% vs 66.6% is not like-for-like; within 10 min, 28.4% of night orders (avg 12.5 vs 9.1 min).
- **Limits:** 8 weeks of data, one fee pair (₹0 vs ₹25), flat ₹2,300 store cost, refunds at 22% (literal formula: same advice).
