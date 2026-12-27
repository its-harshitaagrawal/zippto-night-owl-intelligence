# AI judgment: how AI was used in this project, and how its work was checked

This project was built with an AI assistant (Claude, by Anthropic) working alongside me, Harshita Agrawal, the analyst. This page says plainly what the AI did, what I did, how the work was checked, and where the AI got things wrong.

## 1. Who did what

| Work | AI assistant | Harshita Agrawal (analyst) |
|---|---|---|
| Reading the raw files and spotting data problems (Stage 1) | Profiled every file and listed the problems found | Read the report and approved the findings |
| Cleaning rules (Stage 2) | Proposed options for refunds, duplicates, cities, test and cancelled orders | **Chose** each rule before any code was written (for example: deduct 22% of each refund from margin, dedupe on `order_id` first) |
| Python and SQL code (Stages 2–10) | Wrote every script, SQL file and test | Ran every script on my own Windows PC and pasted the output back |
| Statistics (Stage 6–8) | Chose and coded the methods (bootstrap, difference-in-differences, backtested forecasts) | Reviewed the explanations; approved each stage before the next began |
| Dashboard and decision engine (Stages 9–10), public data layer and live deployment | Built the Streamlit app, the simulator, the aggregated public tables and their reconciliation tests | Ran it locally, deployed it on Streamlit Community Cloud and checked the live app in a signed-out browser. The on-screen figures are checked by automated tests against the verified answers, not by me line by line |
| "Ask the data" page (26–27 Dec) | Wrote the rule-based question parser, the approved query catalogue, the scenario logic and the 355-question test bank | Asked fresh questions of my own, reported every wrong answer, set the rules (no LLM numbers, no free SQL, never ignore a filter, never swap one scenario for another) and approved each fix |
| Findings documents and the CFO memo (Stage 11) | Drafted them | Reviewed them; owns the final recommendation |

The AI never had direct access to my computer. It worked on its own copy of the same data with the same package versions, and nothing counted as done until my own run printed the same result.

## 2. How the AI's SQL and Python were checked

No result was accepted because the AI said it was right. Every number had to pass at least one check that ran outside the AI's own reasoning:

1. **The same answer two ways.** Most numbers were computed once in pandas and again in a separate DuckDB SQL file, and the two had to match exactly. Examples: 14 of 14 cleaning counts (Stage 2), 9 of 9 money totals (Stage 3), 17 of 17 unit-economics checks (Stage 4), 32 of 32 business answers (Stage 5).
2. **Automated tests.** The project has 1,160 pytest tests (`python -m pytest`: 1,154 passed, 6 skipped, 0 failed on 27 Dec 2026; the 6 skipped are generated question-bank combinations that have no meaningful answer, such as night share within the night slot). They fail if, for example, a duplicate order survives, a refund takes its own timestamp instead of the original order's, a UTC time is relabelled instead of converted, or a store-night is missing from the cost calendar.
3. **Totals that must add up.** The 340,249 raw rows must equal 3,702 duplicates + 900 test orders + 10,005 refund rows + 8,661 cancelled + 316,981 delivered. They do. The store cost pool must be 16 stores × 56 nights × ₹2,300 = ₹20,60,800. It is.
4. **Separate code paths that must agree.** The Stage 8 forecast and the Stage 10 decision engine are different scripts, but the engine's "nothing changes" scenario must equal the forecast (−₹3,81,421). It does.
5. **My own machine.** Every stage was re-run on my PC with the pinned package versions. Each time the test count and the printed numbers matched the AI's copy before we moved on.
6. **A hand check by me (Stage 12), done on 25 Dec 2026.** `src/spot_check.py` traces one real night order from its raw CSV line to its contribution margin and prints the inputs. I ran it on my PC and redid the arithmetic with a calculator, without the code. My result, −₹68.795, matches the model's −₹68.80. See section 4.

**An honest limit.** The AI wrote both the pandas and the SQL versions, and it wrote the tests. Two versions agreeing catches coding slips, but it cannot catch a misunderstanding that both versions share. That is why the definitions come from the dataset's own README and questions.md, why I approved each business rule myself, and why the hand check in section 4 matters: it is the one check the AI cannot perform.

## 3. Where the AI was wrong

These all happened in this project. None is invented.

### The main example: a backwards claim about the free-delivery saving

**What happened.** In Stage 10 the decision engine estimates how much Zippto saves by stopping free night delivery. It uses the recent experiment lift (7.46%). The first version of the Stage 10 document also said that using the whole-test lift (14.85%) instead would give a **larger** saving.

**Why it was wrong.** A bigger lift means free delivery was creating more orders. So stopping it loses more orders, and the saving is **smaller**, not larger. The sentence sounded reasonable, but the logic was backwards.

**How it was found.** The claim was tested by running the simulator both ways instead of trusting the sentence. The recent lift gives a saving of ₹1,58,645 over 4 weeks; the whole-test lift gives ₹1,31,584. The document's claim was the wrong way round.

**How it was fixed.** The document was corrected to state both numbers, with the smaller one for the larger lift, and I was told about the correction. The recommendation did not change, because stopping free delivery saves money either way.

**The lesson.** Tests check numbers, not sentences. Any claim in a document that compares two scenarios should be checked by running both scenarios.

### Other real mistakes

| Stage | What the AI got wrong | How it was caught | Fix |
|---|---|---|---|
| 7 | The SQL-vs-pandas check for each customer's first night order failed | The automated cross-check reported a mismatch | The two sides stored the date in different types; both were compared as text, and they matched |
| 7 | The findings said a test covered "edge hours 22–23 h and 04–05 h" | Checking the data showed there are no orders at all at 04–05 h | The document now says the test is effectively 22–23 h only |
| 7 | A segment chart spread the whole store cost over each segment, which made regular customers look loss-making | Reviewing the chart against the Stage 4 finding that each order is profitable before store cost | The chart was redesigned to show store cost separately |
| 9 | Dashboard waterfall labels showed "−0.00" | Looking at a screenshot of the running dashboard | Values are rounded before display |
| 9 | The AI told me to download "2 more files" when only 1 was needed | Noticed by the AI after sending | The message was corrected |
| 10 | An "Ask Night Owl" query counted joined order rows instead of customers, so the per-customer figure would have been wrong | Found and fixed before the file was delivered | `count(DISTINCT customer_id)` |
| 11 | The CFO memo described the daytime-spillover test as an effect of *free delivery*. The test actually compared night customers with never-night customers, before and after launch | Re-reading the Stage 7 document while writing this page | The memo wording was corrected in both the shared memo and `docs/cfo_memo.md` |
| 11 | The CFO memo said Gurugram and Hyderabad would need 42.5 and 40.3 orders per store-night "with only 3 stores". The decision engine's figures are for **2** stores | Comparing the memo with the dashboard's executive scorecard while taking screenshots for the repo | The memo was corrected; the recommendation did not change |

Most of these were found by an automated check or by the AI re-reading the source documents. Being caught by a re-read is not the same as being independently validated, which is why the hand check below exists.

## 4. My hand spot-check

**Manual verification: done by me on 25 Dec 2026. My calculator result, −₹68.795, matches the model's −₹68.80.**

Command: `python src/spot_check.py`. It only reads files.

It picks the first night order (by order ID) that came from the legacy system in UTC and also has a refund, so one order tests the timezone fix, the refund rule and the store cost. On the AI's copy it selects a Gurugram order from store SGUR03 (its order ID is kept out of this public page):

| Step | Value | Hand calculation |
|---|---|---|
| Raw time | 2026-09-30 20:42:24 UTC | |
| IST time | 2026-10-01 02:12:24 | add 5 h 30 min: the date changes, and it becomes a **night** order |
| Net revenue | ₹122.12 | 0.22 × (441.44 − 0) + 25 = 122.12 |
| Rider cost (hour 2) | ₹58.00 | from `cost_rider_by_hour.csv` |
| Packaging | ₹7.00 | from `cost_sheet.json` |
| Store cost share | ₹104.55 | 2,300 ÷ 22 orders that store-night |
| Margin before refund | −₹47.43 | 122.12 − 58 − 7 − 104.55 |
| Refund deduction | ₹21.37 | 0.22 × 97.12 |
| Contribution margin | **−₹68.80** | −47.43 − 21.37 |

The script printed the same order and inputs on my PC (25 Dec 2026). I then worked each line on a calculator: net revenue 122.1168, store-night share 104.5454, margin before refund −47.4286, refund deduction 21.3664, contribution margin **−68.795**. That rounds to the model's −₹68.80.

## 5. "Ask the data": how the AI built it and how it was checked

**What it is.** A page where you type a question in plain English. The AI wrote a rule-based parser (`dashboard/ask_engine.py`) that maps each question to one approved calculation: a fixed, read-only query over the published aggregates (`dashboard/ask_sql.py`) or the decision simulator. No language model runs inside the app, nothing writes free SQL, and no number comes from generated text. Every answer says whether it is an observed result, a measured experimental result, a simulation (with its assumptions) or unavailable, and shows how it was calculated.

**How it was checked.**

- A bank of 355 questions (`tests/ask_bank.py`) checks each answer's route, filters and numbers against an independent pandas calculation. 129 of them are also reconciled against the private model. Report: `reports/ask/test_report.md`.
- I kept asking fresh questions the AI had not seen. On first try, the AI's version got many of them wrong or weak: 15 of 30, 13 of 30 and 10 of 20 in the first three rounds, and 11 of 30 and 10 of 25 in two later rounds. Every one found was fixed and added as a test. So the bank passing does not prove that new wording will always be read correctly.

**Real mistakes I caught in it.** None is invented.

| What the AI's version did | Fix |
|---|---|
| "Worst city" questions returned a single store-night | A city-level query that shows both the per-order and the total loss |
| Mixed up the fixed ₹2,300 store-night cost with its per-order share (₹70.23) | Always leads with the fixed cost, with the allocation kept separate |
| A question saying "no delivery fee change" still applied the ₹25 fee, because it contained the word "fee" | Negations are read first; only the levers asked for are changed |
| "Transfer zero orders" was ignored, and the capped default was used | A stated transfer share is always honoured; the cap applies only when none is given |
| A ₹15 fee was applied to everyone, so the control group's ₹25 fee changed too | Only the previously free group pays the new fee |
| "Close the three worst-performing stores in each city" closed the six Stage 10 exit-candidate stores instead of 12 | The closure rule is read from the question and named in the answer; it is never swapped silently |
| "Best scenario" questions returned historical city profitability | Scenarios are ranked from the simulator, and any that exceed observed store capacity are flagged as not operational |

**The lesson.** The same as section 3: a passing test bank checks the questions it contains. The page therefore always shows which calculation it ran, so a misread question is visible rather than hidden.

## 6. What I would tell a reviewer

- The AI made the work much faster, especially writing code, tests and documents.
- It did not make the business decisions. I chose the cleaning rules and approved every stage.
- Its mistakes were the kind a fast junior analyst makes: a type mismatch, a wrong join count, and confident sentences that were wrong. Running the numbers caught them, so every comparison in the final documents was checked by running it.
