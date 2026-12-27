# Zippto Night Owl Intelligence

**Is midnight-to-4 AM grocery delivery worth it, and does free night delivery pay for itself?**

Zippto, a 10-minute grocery app, launched night delivery (00:00–04:00 IST) in Bengaluru, Mumbai, Gurugram and Hyderabad on 28 Sep 2026. Half of the assigned customers were randomly given free night delivery. The CFO said night operations lose money; the Growth team said they build habits. This project settles the question with the data: 340,249 raw order rows over 16 weeks, cleaned, modelled, tested and turned into a decision.

### [Live dashboard → night-owl.streamlit.app](https://night-owl.streamlit.app/)

**Full report (PDF, 32 pages):** [reports/zippto_night_owl_report.pdf](reports/zippto_night_owl_report.pdf) · **CFO memo:** [docs/cfo_memo.md](docs/cfo_memo.md)

[![Dashboard overview](docs/screenshots/dashboard_overview.png)](https://night-owl.streamlit.app/)

## Answer in one paragraph

Night delivery, as run today, **loses money**: −₹24.36 contribution margin per night order against +₹94.88 per day order, −₹7,14,893 in 8 weeks, and 795 of 896 store-nights in the red. Each night order is profitable on its own. The loss comes from the fixed ₹2,300 cost of keeping a store open: a store needs about 49–51 orders a night, and the average store-night got 32.7. Free delivery raised night orders per customer by **14.9%** (95% CI 10.4%–19.7%), but did not bring in new night customers. The lift faded to about zero by week 16, and it would need a 71.75% lift to pay for itself. The recommendation ([CFO memo](docs/cfo_memo.md)): stop blanket free night delivery (a measured saving of ₹1,58,645 over 4 weeks), keep Bengaluru, pilot 3 stores instead of 4 in Mumbai, and pause Gurugram and Hyderabad. For 23 Nov – 20 Dec 2026 (the 4 weeks after the data ends, forecast from data up to 22 Nov 2026), that moves the modelled result from −₹3,81,421 to +₹81,663. Only the free-delivery part is backed by the experiment; the store changes are untested and need a pilot.

## What is in this repository

| Stage | What it does | Main files |
|---|---|---|
| 1. Inspection | Profiles every raw file; finds UTC/IST mix, 3,702 duplicate rows, refund rows, test orders, 13 city spellings | `src/inspect_raw_data.py`, `docs/stage1_data_inspection_report.md`, `docs/data_dictionary.csv` |
| 2. Cleaning | Reproducible pipeline: 340,249 rows = 3,702 duplicates + 900 test + 10,005 refunds + 8,661 cancelled + 316,981 delivered | `src/clean_pipeline.py`, `src/duckdb_crosscheck.py`, `sql/crosscheck_counts.sql`, `reports/stage2_cleaning_audit.md` |
| 3. Data model | Star schema in DuckDB with a 896 store-night cost calendar | `src/build_model.py`, `sql/model_crosscheck.sql` |
| 4. Unit economics | Contribution margin by slot, city, hour and week; waterfall; break-even | `src/unit_economics.py`, `sql/stage4_unit_economics.sql` |
| 5. The 12 questions | Every official question answered in SQL and checked in Python | `src/answer_questions.py`, `sql/stage5_business_questions.sql`, `reports/stage5/master_answer_table.md` |
| 6. Experiment | Balance checks, bootstrap CIs, weekly novelty analysis, margin effect | `src/experiment_analysis.py`, `docs/stage6_experiment_findings.md` |
| 7. Customers | Cohort retention, repeat windows, daytime spillover (difference-in-differences), segments | `src/customer_analysis.py`, `docs/stage7_customer_findings.md` |
| 8. Forecast | Six methods backtested on time splits; 4-week forecast with intervals | `src/forecast_demand.py`, `docs/stage8_forecast_findings.md` |
| 9. Dashboard | Public 8-section Streamlit and Plotly app with a decision simulator ([live](https://night-owl.streamlit.app/)); the first, 11-page local version is described in the Stage 9 guide | `dashboard/`, `docs/stage9_dashboard_guide.md` |
| 10. Decision engine | City labels, operations simulator, customer value, safe "Ask Night Owl" SQL questions, executive scorecard | `src/decision_engine.py`, `sql/stage10_*.sql`, `docs/stage10_decision_engine.md` |
| 11. CFO memo | The recommendation, evidence and risks on one page | `docs/cfo_memo.md` |
| 12. AI judgment | How AI was used, how its work was checked, and real mistakes it made | `docs/ai_judgment.md`, `src/spot_check.py` |
| 13. Public safety check | Checks the repository before a public push | `src/check_public_safe.py` |
| 14. Report | Cover-to-appendix PDF report of the whole project | `reports/zippto_night_owl_report.pdf` |
| Public data | Aggregated, identifier-free tables that the live dashboard reads, rebuilt from the private model and reconciled to it by tests | `src/build_public_data.py`, `data/public/`, `tests/test_public_data.py` |
| 15. QA audit | The 15 final checks, re-tested from the raw files; all pass | `src/qa_audit.py`, `docs/qa_checklist.md`, `reports/stage15/qa_results.csv` |

## The live dashboard

**[night-owl.streamlit.app](https://night-owl.streamlit.app/)** opens in any browser, with no sign-in. It shows the verified results only: every headline figure is tested against the official answers, so the dashboard and this report always agree.

| Section | What it answers |
|---|---|
| **Overview** | The verdict in one screen: orders, net GMV, night share, order value, margin per order (night vs day, with the official formula alongside), repeat rate, on-time rate, the free-delivery test's net effect, and the call for each city |
| **Night vs day** | How a night order differs: basket, rider cost, store cost, refunds, on-time, orders by hour and by hour band, margin week by week |
| **Cities** | Margin per night order by city, and why: every city earns about ₹45–47 per order before the store cost, so volume decides the result |
| **Store-nights** | All 896 store-nights in a heatmap, actual orders vs break-even per store, and the spread of profit and loss |
| **Customers** | Segments, a night repeat rate that follows the city, week, group and night hour-band filters, weekly return by first-order week, repeat windows, and the day-order spillover check (marked as observational) |
| **Free delivery test** | Group sizes and balance, lift with 95% confidence intervals, the weekly fade, the break-even lift, and why the extra orders did not pay |
| **Decision simulator** | What weeks 17–20 (23 Nov – 20 Dec 2026, forecast from data up to 22 Nov 2026) would look like under your own choices (below) |
| **Ask the data** | Questions typed in plain English, answered only with the approved calculations (below) |
| **Methods & data** | Definitions, data sources, privacy rules, how the numbers are checked, and what is deliberately not shown |

**Filters** (city, period by weeks or dates, experiment group, and hour band: 00–02, 02–04, 04–11, 11–17, 17–24) sit in the sidebar and keep their values as you move between sections. Each section says which filters it uses.

[![Store-night profitability](docs/screenshots/dashboard_store_nights.png)](https://night-owl.streamlit.app/store-nights)

### The decision simulator

The simulator starts from the Stage 8 forecast for weeks 17–20 (23 Nov – 20 Dec 2026, based on data up to 22 Nov 2026) and lets you change the levers: night stores per city, the delivery fee (today's half-free offer, or one fee from ₹0 to ₹25 for everyone), which measured free-delivery lift to use, closing hour, nights per week, demand, and the cost inputs. It returns orders, net revenue, rider and packaging cost, store cost, contribution margin and break-even per city.

- The page keeps three things apart, each with its own label: **actual** (measured since launch), **your assumptions**, and **simulated** results.
- Every assumption the result depends on is listed under it in plain words. Two examples: a ₹10 fee was never tested, so demand between ₹0 and ₹25 is a straight line between the two measured points; closing a store assumes some of its customers order from the others.
- It refuses values that were never tested, such as fees above ₹25, and flags any store that would need to be busier than on any night so far.
- With the Stage 10 engine's settings it reproduces all ten engine scenarios exactly (tested), from −₹3,81,421 if nothing changes to +₹81,663 for the recommended plan.
- It models no effects that were never measured, such as changes to delivery times, refunds or day orders.

[![Decision simulator](docs/screenshots/dashboard_simulator.png)](https://night-owl.streamlit.app/simulator)

### Ask the data

Type a question in plain English, for example "Which city loses the most per night order?", "What if we charge ₹25 and close the least viable stores?" or "Close the three worst-performing stores in each city: what happens to night CM?". The page answers it with the same approved calculations as the rest of the dashboard.

- **No AI writes the numbers.** A rule-based parser (`dashboard/ask_engine.py`) maps the question to one approved calculation. That is either a fixed query over the published aggregates (`dashboard/ask_sql.py`, read-only, no free SQL) or the decision simulator. No language model is used, and nothing is looked up row by row.
- **Every answer says what kind of number it is:** *Observed result*, *Measured experimental result*, *Simulation* (with its assumptions listed) or *Data unavailable*. "How this was calculated" shows the query or function, the filters it read and the inputs.
- **Filters are never ignored silently.** A city, period, hour band or group in the question is applied, or the answer says why it cannot be. A question that can be read two ways gets a short clarifying question. A question the data cannot answer is declined.
- **Scenarios are kept apart.** Examples: the ₹25 fee alone, the fee with closures, closing the six Stage 10 exit-candidate stores, and closing the N worst stores in each city. Each answer names the rule it used. Transfers of orders between stores are capped at each receiving store's busiest observed night unless the question gives a share. Shares above that are marked UNVERIFIED, because the data has no store locations or capacity, and a positive simulated result is not an operational feasibility check.
- **Tested:** a bank of 355 questions (`tests/ask_bank.py`), each checked for its route, filters and numbers against an independent calculation. 129 of them are also reconciled against the private model (report: [reports/ask/test_report.md](reports/ask/test_report.md)). Wording that was never tested can still be misread. The answer always shows which calculation it ran, so that can be checked. Details: [docs/ask_the_data.md](docs/ask_the_data.md).

## Key definitions

- **Night** = order placed 00:00–03:59 IST. Legacy-system timestamps are UTC and are converted to IST before classifying.
- **Net revenue** = 22% × (GMV − discount) + delivery fee (from `cost_sheet.json`).
- **Contribution margin (CM)** = net revenue − rider cost (by IST hour) − ₹7 packaging − allocated store-night cost − 22% × refund amount. The literal formula without the refund deduction is reported alongside.
- **Store-night cost** = ₹2,300 for every night-enabled store on every night since launch (16 stores × 56 nights), shared over that store-night's delivered orders.
- **Refunds** are linked to their original order and take its time, city and group, not the refund row's own timestamp.

## How the results were checked

- **1,160 automated tests** (`tests/`; `python -m pytest` on 27 Dec 2026: 1,154 passed, 6 skipped, 0 failed), covering cleaning rules, the model, every stage's outputs, the public tables (every cell rebuilt from the private model), every dashboard section and filter, all ten simulator scenarios, the Ask the data question bank, and the final 15-point QA audit ([docs/qa_checklist.md](docs/qa_checklist.md)).
- **Pandas vs SQL**: key numbers are computed twice, once in Python and once in a separate DuckDB SQL file, and must match exactly.
- **Reconciliations**: raw rows, cost pools and scenario baselines must add up across stages.
- **Re-run on a second machine**: every stage was run on the analyst's own PC with the pinned versions and produced identical output.
- **A hand calculation**: `src/spot_check.py` traces one real order from the raw file to its margin for a calculator check.

Details, and the limits of these checks, are in [docs/ai_judgment.md](docs/ai_judgment.md).

## Reproduce the analysis

Requirements: Python 3.13 and the pinned packages in `requirements.txt`. The commands below are for Windows PowerShell; on macOS or Linux use `source .venv/bin/activate` and forward slashes.

```powershell
git clone https://github.com/its-harshitaagrawal/zippto-night-owl-intelligence.git
cd zippto-night-owl-intelligence
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Put the dataset in `data/raw/` as described in [data/README.md](data/README.md). Then run the stages in order:

```powershell
python src/inspect_raw_data.py
python src/clean_pipeline.py
python src/duckdb_crosscheck.py
python src/build_model.py
python src/unit_economics.py
python src/answer_questions.py
python src/experiment_analysis.py
python src/customer_analysis.py
python src/forecast_demand.py
python src/decision_engine.py
python src/qa_audit.py
python -m pytest
streamlit run dashboard/app.py
```

The dashboard opens at http://localhost:8501.

### Run only the dashboard

The dashboard needs no raw data: it reads the aggregated tables in `data/public/` and the result files in `reports/`, so it runs straight from a fresh clone.

```powershell
git clone https://github.com/its-harshitaagrawal/zippto-night-owl-intelligence.git
cd zippto-night-owl-intelligence
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r dashboard/requirements.txt
streamlit run dashboard/app.py
```

The live version runs the same code on Streamlit Community Cloud (entry point `dashboard/app.py`, Python 3.13, packages from `dashboard/requirements.txt`).

## Data and privacy

No raw data, row-level tables, customer-level outputs or database files are published. `.gitignore` excludes them, and `src/check_public_safe.py` is run before every push to confirm that no file contains a customer, rider or order ID. The published CSVs in `reports/` are aggregates (by city, hour, week, store, segment or scenario).

The live dashboard reads only `data/public/`: four aggregated tables (city × date × day/night × experiment group, city × week × hour, store × night, and group sizes) built by `src/build_public_data.py`. Any row covering fewer than 10 orders would have its numbers blanked; none needed it. The tables carry no customer, rider or order identifiers. Tests rebuild every cell from the private model and check that the public tables reproduce the verified answers.

## Limits

- Only 8 weeks of post-launch data. The forecast is a 4-week view, not a long-term one.
- No store was ever closed and hours were never cut, so those scenarios are model estimates, not measurements.
- The store cost is treated as flat per night, as the cost sheet states.

## Author

Harshita Agrawal, Data Analyst.

## Tools

Python 3.13, pandas, DuckDB, SciPy, NumPy, Matplotlib, Plotly, Streamlit (deployed on Streamlit Community Cloud), pytest. Typefaces: Source Serif 4 and IBM Plex Sans (SIL Open Font License). Built with help from an AI assistant; see [docs/ai_judgment.md](docs/ai_judgment.md).
