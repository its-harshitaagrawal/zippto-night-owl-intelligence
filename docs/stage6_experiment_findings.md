# Stage 6: the night free-delivery experiment

*Source: `src/experiment_analysis.py`, `sql/stage6_experiment_users.sql`, `tests/test_experiment.py`. Every number is from my copy, using your exact package versions plus scipy 1.18.1. Treat them as final once your run prints the same. The bootstrap uses a fixed seed (2026), so its intervals come out identical on every run.*

---

## The answer in four sentences

Free delivery made existing night customers order **more often**: +14.9% night orders per assigned user (95% CI +10.4% to +19.7%). It did **not** bring in new night customers: the conversion change, +1.7%, is not significant. The effect **faded**, from +37% in the first week to zero by week 16. And because every free-delivery order gives up the ₹25 fee, the extra orders **cost more than they earned**. Night margin per assigned user fell 33%, and total margin per customer, including day orders, fell 2.1% (p = 0.014). **Free delivery as tested does not generate profitable incremental demand.**

---

## 1. How the experiment works (in plain words)

- **Unit:** the customer. On 28 Sep 2026 all 42,000 customers were randomly split. **21,098** got free delivery at night (₹0 fee) and **20,902** paid the normal ₹25. Day orders cost ₹15 for everyone.
- **Intention-to-treat (ITT):** we compare the groups *as assigned*, counting every user, including the roughly 33,000 who never ordered at night. Why? Randomisation only guarantees the groups are alike *as assigned*. If we compared only people who ordered at night, we'd be comparing people who chose to order, and the offer itself changes who chooses. That would bias the comparison.
- **Integrity** (checked in Stages 1–2): one group per customer, no one missing, no one in both groups, and every night order charged exactly the fee its group should pay.

---

## 2. Was the randomisation fair? Yes.

| Check | Free delivery | Control | Result |
|---|---:|---:|---|
| Group sizes vs 50/50 | 21,098 | 20,902 | p = 0.34: no sample-ratio mismatch |
| City mix | BLR 34.4%, MUM 30.3%, GUR 17.7%, HYD 17.7% | 34.1%, 29.9%, 18.2%, 17.8% | p = 0.49 |
| Pre-launch orders per user (weeks 1–8) | 3.408 | 3.414 | p = 0.83, SMD −0.002 |
| Pre-launch GMV per user | ₹1,961.78 | ₹1,972.91 | p = 0.53, SMD −0.006 |
| Share who ordered before launch | 86.8% | 85.8% | p = 0.002, SMD +0.031 |
| Days since signup at launch | 253.6 | 256.6 | p = 0.009, SMD −0.026 |

**An honest note on the last two rows.** With 42,000 users, even tiny differences show up as "statistically significant". What matters is the size, measured by the **standardised mean difference (SMD)**. Below 0.1 counts as balanced, and these are 0.03. The two groups' pre-launch spending is the same.

To be sure, we re-estimated the key effects with **regression adjustment** (controlling for pre-launch orders, GMV, activity, tenure and city). Nothing moved:

| Effect | Simple difference | Adjusted difference (95% CI) |
|---|---:|---:|
| Night orders per assigned user | +0.0966 | +0.0969 (+0.067 to +0.127) |
| Night conversion | +0.0035 | +0.0035 (−0.004 to +0.011) |
| Night variable margin per user | −₹12.73 | −₹12.75 (−₹14.36 to −₹11.13) |
| Total margin per user | −₹7.75 | −₹7.43 (−₹12.51 to −₹2.35) |

---

## 3. What free delivery changed (since launch, weeks 9–16)

| Metric | Free delivery | Control | Effect (95% CI) | p-value |
|---|---:|---:|---|---:|
| **Night conversion** (≥ 1 night order) | 21.53% | 21.18% | +0.35 pts (−0.43 to +1.14) | 0.38 |
| **Night orders per assigned user** | 0.7467 | 0.6501 | **+14.9%** (+10.4% to +19.7%) | < 0.0001 |
| Night orders per night customer* | 3.47 | 3.07 | +13.0% | < 0.0001 |
| Night average order value | ₹475.54 | ₹474.54 | +0.2% (−0.9% to +1.4%) | 0.74 |
| Night GMV per assigned user | ₹355.09 | ₹308.51 | +15.1% (+10.3% to +20.2%) | < 0.0001 |
| Night refund rate | 2.70% | 2.73% | −1.1% (−13.5% to +12.1%) | 0.82 |
| **Night variable margin per assigned user** | ₹25.71 | ₹38.44 | **−₹12.73 (−33%)** (−₹14.35 to −₹11.12) | < 0.0001 |
| Day orders per assigned user (spillover) | 3.454 | 3.421 | +1.0% (−0.7% to +2.7%) | 0.28 |
| **Total margin per assigned user** (night variable + day CM) | ₹354.37 | ₹362.12 | **−₹7.75 (−2.1%)** (−₹13.93 to −₹1.57) | 0.014 |

\* *Among users who ordered at night at all. Converting is itself an outcome, so this row isn't a clean randomised comparison. Use it only to see where the lift comes from.*

Methods used:
- **Conversion:** two-proportion z-test.
- **Per-user averages:** Welch t-test, which doesn't assume equal variances. It's valid with many zeros at this sample size, and a Mann-Whitney test agrees.
- **Ratios** (order value, refund rate) and **all % lift intervals:** bootstrap. We resampled users 2,000 times, because ratios have no simple formula.

**Why "variable margin" and not the store-cost-allocated margin?** The ₹2,300 a night is paid whether or not anyone gets free delivery, so the offer can't change it. Allocating it to orders makes free-delivery orders look worse (−₹35.74 against −₹11.17 per order). Part of that gap is real (no ₹25 fee). Part of it is just how a fixed cost happens to be shared. For the question *"is the offer worth it?"*, the right measure is the money the offer actually changes: net revenue minus rider, packaging and refund loss. Both versions are in `effects.csv`. The allocated version is flagged as secondary.

**What this means:**
- **Conversion:** no. Free delivery didn't persuade new people to try night ordering.
- **Frequency:** yes. People who already ordered at night ordered more often. Basket size and refunds didn't change.
- **Margin:** down. Every night order from the free-delivery group earns ₹24.70 less (₹34.43 against ₹59.13 in variable margin), almost exactly the waived ₹25. The extra orders don't make up for it.
- **Daytime:** no measurable spillover. Day orders are +1.0%, not significant.

---

## 4. Did the effect last? No: it faded.

| Week | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Lift in night orders per user | **+36.6%** | +27.2% | +12.0% | +14.4% | +10.2% | +12.5% | +7.5% | **0.0%** |
| 95% CI | +28% to +45% | +19% to +36% | +4% to +20% | +7% to +22% | +2% to +18% | +5% to +20% | −0.4% to +15% | −7.5% to +7.4% |

- Weeks 9–12 average **+22.4%**; weeks 13–16 average **+7.5%**.
- The drop is statistically clear. We compared, user by user, how night ordering changed from the first four weeks to the last four, between the groups. The effect shrank by 0.048 orders per user (95% CI −0.064 to −0.032, p < 0.0001).
- The pattern is driven by the free-delivery group *falling back*: control stays flat at about 0.08 night orders per user per week. That is the classic **novelty effect**. People tried the free offer early, then returned to normal.
- One caution: by weeks 15–16 the interval includes zero, so we can't rule out a small lasting effect. We also can't confirm one.

Chart: `02_weekly_lift.png`.

---

## 5. Is the extra demand worth the subsidy?

| Item | Value |
|---|---:|
| Extra night orders per assigned user (8 weeks) | +0.0966 |
| Extra night orders, whole free-delivery group | ≈ 2,038 |
| Fees given up on *all* free-delivery night orders | ₹3,93,850 |
| Volume effect (extra orders × control margin of ₹59.13) | +₹5.71 per user |
| Price effect (every order earns ₹24.70 less) | −₹18.44 per user |
| **Net change in night variable margin** | **−₹12.73 per user, ≈ −₹2.69 lakh** over 8 weeks |
| **Lift needed just to break even** | **+71.7%** |
| Lift observed | +14.9% (and fading) |

In plain words: Zippto gave up about ₹3.9 lakh in delivery fees to win about 2,000 extra night orders. Most of the fees were given away on orders that **would have happened anyway**. To pay for itself, free delivery would have to raise night ordering by about 72%. It managed 15% at first, and almost nothing by the end.

Chart: `03_margin_bridge.png`.

---

## 6. Conclusion: the experiment's verdict

| Question | Answer |
|---|---|
| Does free delivery generate incremental *profitable* demand? | **No.** It creates extra demand, but at a loss of ₹12.73 in night margin per user. |
| Does it improve frequency? | **Yes, temporarily**: +14.9% overall, fading from +37% to about 0%. |
| Does it improve conversion? | **No** (+0.35 pts, not significant). |
| Does it reduce contribution margin? | **Yes.** Night variable margin −33% per user; total margin per customer −2.1% (p = 0.014). |
| Is the effect worth the subsidy? | **No.** It would need a +72% lift to break even. |

**Recommendation from this stage:** stop blanket free night delivery. Keep the ₹25 night fee as the default. If Growth wants a night incentive, test narrower options in a new experiment. Examples: a first-night-order offer aimed at *conversion* (the one thing this test didn't move), or a fee waiver only above a basket threshold. Judge any such test on **margin per assigned user**, not order counts.

## What this stage does *not* claim

- It doesn't say whether night customers are valuable in general. That's habit and daytime spillover across *all* customers, which is Stage 7. The experiment only tells us that *making night delivery free* doesn't pay.
- The roughly ₹2.69 lakh is for 8 weeks with this design only. It's not a forecast.
- The fade is measured over 8 weeks. A longer test could find a small lasting effect, but the current data shows none.

## Defending it

- **"Were the groups comparable?"** Sizes, cities and pre-launch spending all match. Two tiny differences (SMD 0.03) disappear under regression adjustment.
- **"Why not just compare night customers?"** That breaks randomisation. We use every assigned user (ITT), including the 1,666 who never had a single delivered order.
- **"Isn't 14.9% a win?"** It's a real, significant increase in orders. But orders aren't the goal: margin is. Each extra order costs about ₹25 on every *existing* order too, and the lift disappears within 8 weeks.
- **"How do you know the user table is right?"** It's built in SQL from the assignment table, rebuilt in pandas from the order CSV, and checked against the official Q12 answer and the Q3 night-order count by the tests.
