# Stage 7: Customer habit, daytime spillover and segments

**Script:** `src/customer_analysis.py`
**SQL:** `sql/stage7_customers.sql`
**Tests:** `tests/test_customers.py`
**Outputs:** `reports/stage7/*.csv` and three charts in `reports/stage7/charts/`

Every table in this stage is built twice: once in SQL (DuckDB) and once independently in pandas straight from `data/model/fact_orders.csv`. The script stops if any of the 28 column checks disagree. All numbers below come from the script's output.

---

## Why this stage exists

Stage 6 showed that free night delivery does not pay for itself. Growth's remaining argument is different:

> "Night delivery builds a habit, and night customers become more valuable customers overall, including during the day."

If that were true, the night losses could be an investment. This stage tests that argument with three questions:

1. **Habit.** Once someone orders at night, do they keep coming back?
2. **Spillover.** Did night customers start ordering *more during the day* after launch?
3. **Segments.** Who are the night customers, and what is each group worth?

Definitions used throughout:

| Term | Meaning |
|---|---|
| Pre-launch | Weeks 1–8 (3 Aug – 27 Sep 2026). Night delivery did not exist. |
| Post-launch | Weeks 9–16 (28 Sep – 22 Nov 2026). |
| Night customer | A customer with at least 1 delivered night order since launch (8,968 customers). |
| Never-night customer | Every other customer (33,032). |
| One-time | Exactly 1 night order in the 8 post-launch weeks. |
| Occasional | 2–3 night orders. |
| Regular | 4 or more night orders, roughly every other week or more often. |

---

## A. Habit: do night customers come back?

### Cohort retention (chart 01)

A **cohort** is a group of customers who did something for the first time in the same week. Here, cohort "Week 9" is the 3,191 customers whose first night order was in week 9.

For each cohort, we ask: what share ordered at night again 1, 2, 3 … weeks later? Weeks after week 16 are outside the data, so those cells are shown as "not yet observed". They are never counted as zero, because zero would wrongly mean "they stopped".

Pooled across cohorts, the share ordering at night again in a given later week:

| Weeks since first night order | +1 | +2 | +3 | +4 | +5 | +6 | +7 |
|---|---|---|---|---|---|---|---|
| Share active again | 32.6% | 32.1% | 31.9% | 31.5% | 31.6% | 32.0% | 31.8% |

Every observed cohort-week sits between 27.3% and 34.0%.

**What this means:** the habit is **steady but light**. About 1 in 3 night customers orders at night in any given week, and this neither fades nor grows over 7 weeks. Night delivery does not turn customers into ever-more-frequent night users.

### Fixed-window repeat rate

Q8 in Stage 5 (85.72%) counted anyone who *ever* ordered twice. That answer is "right-censored": early customers had 8 weeks to repeat, late customers had days. A fairer measure gives everyone the **same window**, and only counts customers whose whole window is inside the data.

| Window | Eligible first-time night customers | Repeated | Repeat rate |
|---|---|---|---|
| 14 days | 8,504 | 4,640 | 54.6% |
| 28 days | 7,496 | 5,910 | 78.8% |

By experiment group: within 14 days, free delivery 57.5% vs control 51.5%; within 28 days, 80.9% vs 76.6% (both p < 0.0001).

**Caution:** this comparison only looks at people who already became night customers. It describes them; it is not a clean causal test. The clean, randomised comparison is the segment mix below.

### Segment mix by experiment group (randomised, all 42,000 customers)

| Segment | Free delivery | Control |
|---|---|---|
| Never-night | 78.47% | 78.82% |
| One-time | 2.56% | 3.55% |
| Occasional | 9.28% | 10.33% |
| Regular | 9.69% | 7.30% |

Chi-square test: p < 0.0001.

**What this means:** free delivery did **not** bring in new night customers (the never-night share is almost identical, matching Stage 6's flat conversion). It moved existing night customers from one-time and occasional into regular. That is the +14.9% lift from Stage 6, seen customer by customer.

---

## B. Daytime spillover: did night customers order more during the day?

### Step 1: selection check

People choose whether to order at night, so night customers might simply be heavier shoppers to begin with. We check this first, using the 8 weeks **before** night delivery existed:

| Before launch | Night customers | Never-night | Difference | 95% CI | p |
|---|---|---|---|---|---|
| Day orders per week | 0.4317 | 0.4249 | +0.0069 | −0.0020 to +0.0157 | 0.1302 |
| Day CM per customer (8 weeks) | ₹328.01 | ₹323.76 | +₹4.25 | −₹2.99 to +₹11.50 | 0.2499 |

Before launch, future night customers looked the same as everyone else. They were not already more valuable.

### Step 2: difference-in-differences (DiD)

**How DiD works.** For each customer, take *post-launch day orders minus pre-launch day orders*. That is their change. Then compare the average change of night customers with the average change of never-night customers. Anything that hit everyone (season, festivals, app changes) cancels out. What is left is the extra change linked to night ordering.

| Post-launch minus pre-launch | Night customers | Never-night | DiD | 95% CI | p |
|---|---|---|---|---|---|
| Day orders per week | −0.0019 | +0.0048 | −0.0066 | −0.0143 to +0.0010 | 0.0889 |
| Day CM per customer | −₹2.21 | +₹2.52 | −₹4.73 | −₹11.63 to +₹2.16 | 0.1784 |
| Edge-hour orders (22–23 h; the data has no orders at 04–05 h) | +0.0038 | +0.0032 | +0.0006 | −0.0191 to +0.0203 | 0.9513 |

By segment, the DiD for day orders per week is also small and not significant:
- One-time: +0.0060 (p 0.5167).
- Occasional: −0.0087 (p 0.1081).
- Regular: −0.0088 (p 0.1298).

Chart 02 shows the two groups' weekly day orders moving almost on top of each other, both before and after launch. That is also the evidence that DiD's key assumption holds: the two groups had parallel trends before launch.

### Step 3: the randomised check from Stage 6

Free delivery raised night orders by 14.9%, but day orders per assigned user moved only +1.0% (p 0.275). If extra night ordering caused extra day ordering, this randomised comparison would have picked it up.

**What this means:**
- **No daytime spillover.** Night customers did not start ordering more during the day. If anything the estimate leans slightly negative, but it is not significant.
- **No cannibalisation of late-evening orders.** Late-evening orders (22–23 h) did not shift into the night window. The script also counts 04–05 h, but no orders exist at those hours, so in practice this test is about 22–23 h. Night orders are additional orders, not moved ones.
- So the "halo" argument is **not supported** by this data. Night delivery has to justify itself on night margin alone.

---

## C. Segments: who are the night customers and what are they worth? (chart 03)

| Segment | Customers | Share of night customers | Share of night orders | Night orders each |
|---|---|---|---|---|
| One-time | 1,281 | 14.3% | 4.4% | 1.00 |
| Occasional | 4,116 | 45.9% | 35.1% | 2.50 |
| Regular | 3,571 | 39.8% | 60.6% | 4.98 |

Margin per customer, 8 weeks since launch:

| Segment | Day CM | Night margin before store cost | Store-night cost share | Night CM | Total CM |
|---|---|---|---|---|---|
| Never-night | ₹326.28 | – | – | – | ₹326.28 |
| One-time | ₹323.87 | +₹47.25 | −₹69.49 | −₹22.24 | ₹301.64 |
| Occasional | ₹326.42 | +₹118.27 | −₹175.64 | −₹57.37 | ₹269.05 |
| Regular | ₹325.78 | +₹223.63 | −₹349.73 | −₹126.10 | ₹199.69 |

**How to read this honestly.**
1. Day CM is the same in every segment, about ₹324–326. This confirms there is no spillover.
2. Before the store cost, **every segment earns money at night**. Regulars earn the most: +₹224 each.
3. The fixed ₹2,300 per store-night is shared across the orders that night. A customer with more orders carries more of it, so on a fully allocated basis the regulars look worst (−₹126 each).
4. **Do not read this as "regulars are bad customers".** The store cost is fixed. Removing a regular would not save their ₹350 share; it would remove their +₹224 and leave the same cost for everyone else. Each extra night order adds positive margin towards the fixed cost.
5. The real problem is **density**: about 33 orders per store-night against a break-even of about 50 (Stage 4). Regulars are the customers who would close that gap if there were more of them per store.

### By city

| City | Adoption | Regular share | Night CM per night customer | Day CM per night customer |
|---|---|---|---|---|
| Bengaluru | 21.5% | 39.7% | −₹15.30 | ₹325.63 |
| Mumbai | 21.6% | 39.9% | −₹40.47 | ₹340.45 |
| Gurugram | 21.0% | 39.7% | −₹177.02 | ₹311.02 |
| Hyderabad | 20.9% | 39.9% | −₹177.37 | ₹315.45 |

Customers behave the same way in every city: about 21% adopt night ordering and about 40% of those become regulars. The big city gap in night CM comes from **store-night volume**, not from customer behaviour. Gurugram and Hyderabad spread the same ₹2,300 over far fewer orders per store (Stage 4: about 46% of break-even vs 91% in Bengaluru).

---

## What Stage 7 means for the CFO vs Growth debate

| Claim | Verdict | Evidence |
|---|---|---|
| "Night delivery builds a habit." | **Partly true.** The habit is steady (about 1 in 3 come back each week) but light, and it does not deepen. | Cohort chart, flat at 27–34%. |
| "Night customers become more valuable by day." | **Not supported.** | Selection check equal; DiD −0.0066 orders/week (n.s.); experiment day +1.0% (n.s.). |
| "Free delivery creates night customers." | **No.** It makes existing ones order more often. | Never-night share 78.47% vs 78.82%. |
| "Night customers are unprofitable people." | **Misleading.** Their orders earn positive margin before the fixed store cost. The loss is a density problem. | Segment table and city table. |

This points the next stages towards **density** questions rather than discounts: which cities and stores reach enough orders per night, and what happens if fewer stores serve the night window. Those ideas are *hypotheses for Stage 10's simulator*, not results. Consolidating stores would also change delivery distances and times, which this data does not test.

---

## Limits to state in any presentation

- **Only 8 weeks of night data.** A habit that grows over months would not show up yet.
- **Segments are based on counts over the full window.** A customer who started in week 15 had little chance to become "regular", so segment shares are slightly tilted towards one-time customers.
- **Being a night customer is a choice.** The DiD and the selection check reduce, but cannot fully remove, the risk that night customers differ in ways we cannot see. The randomised Stage 6 day-order result is the strongest evidence, and it agrees.
- **Store-night allocation is an accounting split.** It is right for totals, but it is not the cost saved by losing a single customer.
