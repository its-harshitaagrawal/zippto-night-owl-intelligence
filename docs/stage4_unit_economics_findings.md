# Stage 4: unit economics findings

*Scope: delivered orders placed since launch (28 Sep – 22 Nov 2026, weeks 9–16), from `data/model`. Every number comes from `sql/stage4_unit_economics.sql`, and an independent pandas recomputation agrees on all of them (`src/unit_economics.py`, `tests/test_unit_economics.py`). "CM" means contribution margin, with refund loss = 22% × refund (your approved headline). The literal official formula is shown beside it as a sensitivity check.*

*These numbers were produced on my copy with your exact package versions. Treat them as final once your run prints the same headline lines.*

---

## The answer in three sentences

Night orders **lose money**: **−₹24.36 per order** (−₹21.52 under the literal formula), or **−₹7.15 lakh** over the 8 weeks since launch. In the same weeks, day orders earned +₹94.88 per order. The loss is not caused by any particular hour or by the orders themselves. Each night order earns about ₹46 *before* the fixed store cost. But a night store needs about 50 orders a night to cover its ₹2,300, and the average store-night got only **33**. Bengaluru is close to break-even (91% of the volume it needs), Mumbai is at 79%, and Gurugram and Hyderabad are at about 46%.

---

## 1. Night vs day, per average order since launch

| | Night | Day | Gap (day − night) |
|---|---:|---:|---:|
| Orders | 29,343 | 144,383 | |
| Average order value (GMV) | ₹475.08 | ₹575.30 | |
| Net revenue per order | ₹113.71 | ₹138.99 | |
| Rider cost per order | ₹58.00 | ₹34.81 | |
| Store-night cost per order | ₹70.23 | ₹0 | |
| **CM per order (headline)** | **−₹24.36** | **₹94.88** | **₹119.24** |
| CM per order (literal formula, no refund loss) | −₹21.52 | ₹97.17 | |
| Total CM since launch | −₹7,14,893 | ₹1,36,99,482 | |

**Where the ₹119 gap comes from.** These five pieces add up exactly:

| Driver | ₹ per order | Share of gap |
|---|---:|---:|
| Night store cost (₹2,300 spread over the night's orders) | 70.23 | 59% |
| Higher rider cost at night (₹58 vs ₹34.81) | 23.19 | 19% |
| Smaller baskets (22% margin on ~₹99 less goods) | 21.85 | 18% |
| Lower delivery fee (free delivery for half of users) | 3.42 | 3% |
| Slightly higher refunds | 0.55 | <1% |

So the **fixed store cost is the single biggest problem**, followed by rider cost and smaller baskets.

**The refund choice doesn't change the conclusion.** Under the literal formula, night is −₹21.52 per order instead of −₹24.36. Both are clearly negative.

Charts: `02_waterfall_per_order.png` (GMV to CM, step by step) and `06_hourly_cm_per_order.png`.

---

## 2. Before vs after the fixed store cost: the key insight

Total night margin **before** the ₹2,300 store cost was **+₹13.46 lakh**. The 896 store-nights cost **₹20.61 lakh**. The ₹7.15 lakh loss is the difference.

In plain words: **each night order pays for itself, but there are not enough of them to pay for keeping the store open.** That changes what fixes the problem. Raising order volume per store-night, or running fewer night stores, attacks the real cause. Trimming per-order costs alone cannot close a ₹70-per-order gap.

---

## 3. Cities

| City | Night orders | CM per night order | Store cost per order | Total night CM | Loss-making store-nights |
|---|---:|---:|---:|---:|---:|
| Hyderabad | 5,061 | **−₹54.67** (most negative) | ₹101.80 | −₹2,76,700 | 223 of 224 |
| Gurugram | 5,239 | −₹53.49 | ₹98.34 | −₹2,80,222 | 224 of 224 |
| Mumbai | 8,973 | −₹12.34 | ₹57.42 | −₹1,10,718 | 199 of 224 |
| Bengaluru | 10,070 | −₹4.69 | ₹51.16 | −₹47,253 | 149 of 224 |

All four cities lose money at night. Look at *why* they differ. Basket size (₹471–478), fees and margin before store cost (₹45–47 per order) are almost identical across cities. **The only real difference is volume.** Bengaluru and Mumbai night stores get 40–45 orders a night, and Gurugram and Hyderabad stores only about 23. The same ₹2,300 spread over half as many orders doubles the cost per order.

By day, every city earns about ₹95 per order, so this is purely a night problem.

Chart: `04_city_night_cm.png`.

---

## 4. Hours (the City × Hour heatmap)

Within each city, the four night hours look almost identical: Bengaluru −₹3 to −₹6, Mumbai −₹12 to −₹13, Gurugram and Hyderabad −₹52 to −₹55.

**Be careful how you read this.** The store cost is shared *equally* by every order on a store-night, whatever hour it came in. So hours can't differ much by construction. The honest reading is:
- **No single hour is the problem.** The city is.
- Every night hour earns positive margin *before* store cost (about ₹45–47 per order).
- So closing, say, 3–4 AM would remove orders that each contribute about ₹45, while the ₹2,300 is charged *per night*, not per hour. Under the cost sheet as written, shortening hours would make losses *worse*, unless shorter hours also cut the store cost. The data doesn't tell us whether they would. That's a question for operations.

Charts: `01_city_hour_heatmap.png` (the Feature 1 heatmap) and `06_hourly_cm_per_order.png`.

---

## 5. Weeks

| Week | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Night orders | 3,946 | 3,766 | 3,791 | 3,560 | 3,538 | 3,637 | 3,567 | 3,538 |
| Night CM per order | −₹21.44 | −₹22.45 | −₹22.05 | −₹26.82 | −₹26.67 | −₹24.31 | −₹26.49 | −₹25.26 |

Night loses money **every week**. It got slightly worse as weekly night orders slipped from about 3,950 to about 3,540, which spreads the same fixed cost over fewer orders. Day stayed at ₹94–96 per order across all 16 weeks, before and after launch. This trend is an early signal only: whether night demand is fading is a question for the experiment and habit stages.

Chart: `03_weekly_cm_per_order.png`.

---

## 6. Store-nights and break-even

- **795 of 896** store-nights (89%) lost money after the ₹2,300 store cost. Every one of the 16 night stores lost money in total.
- Best store: SBEN01, 46.2 orders a night on average, −₹6,753 over 56 nights. Worst: SGUR00, −₹70,873.

| City | Margin per night order before store cost | **Break-even orders per store-night** | Actual average | % of break-even |
|---|---:|---:|---:|---:|
| Bengaluru | ₹46.47 | 49.5 | 45.0 | 91% |
| Mumbai | ₹45.08 | 51.0 | 40.1 | 79% |
| Hyderabad | ₹47.12 | 48.8 | 22.6 | 46% |
| Gurugram | ₹44.85 | 51.3 | 23.4 | 46% |

The break-even line is about **49–51 orders per store per night**. Bengaluru needs about 5 more orders per store-night, but Gurugram and Hyderabad would need to roughly double. One possible lever (a hypothesis, not a finding) is to consolidate night service into fewer stores per city. That only helps if one store can still serve the same customers within the delivery promise, which the data can't confirm.

Chart: `05_store_night_distribution.png`.

---

## 7. Discounts, fees and refunds (since launch)

| | Night | Day |
|---|---:|---:|
| Discounts given | ₹3,18,079 | ₹16,93,107 |
| Delivery fees collected | ₹3,39,725 | ₹21,65,745 |
| Refunded amount | ₹3,78,998 | ₹15,03,783 |
| Margin lost to refunds (22%) | ₹83,380 | ₹3,30,832 |

The lower night fee average (₹11.58 against ₹15 by day) reflects the experiment design: free delivery at night for half of users, ₹25 for the rest. Whether that subsidy pays for itself is the experiment stage's question. It's not settled here.

---

## What this stage does *not* claim yet

- It doesn't claim **long-term value**. Whether night customers come back, or spend more by day, is Stage 7 (customer habits and daytime spillover). A night loss could still be worth it if it creates enough daytime value. The CFO-versus-Growth debate is not settled by margin alone.
- It doesn't claim the **effect of free delivery**. That's Stage 6 (experiment, intention-to-treat).
- It doesn't recommend **closing hours**, for the reason in section 4.

## How you'd defend these numbers

- "Did you double-count refunds?" No. Refunds reduce margin by 22% of the refund amount: the margin we had booked. They are never treated as negative orders.
- "Did you include stores with no orders?" The P&L is built from the full 896-row calendar, so a zero-order night would still show −₹2,300. There were none: every store-night had at least 10 orders.
- "How do you know the SQL is right?" The same tables were recomputed in pandas without SQL. All 17 column checks match, and 8 tests confirm everything reconciles back to the model.
