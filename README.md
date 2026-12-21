# Zippto Night Owl Intelligence

**Is midnight-to-4 AM grocery delivery worth it, and does free night delivery pay for itself?**

Zippto, a 10-minute grocery app, launched night delivery (00:00–04:00 IST) in Bengaluru, Mumbai, Gurugram and Hyderabad on 28 Sep 2026. Half of the assigned customers were randomly given free night delivery. The CFO said night operations lose money; the Growth team said they build habits. This project settles the question with the data: 340,249 raw order rows over 16 weeks, cleaned, modelled, tested and turned into a decision.

**Full report (PDF, 32 pages):** [reports/zippto_night_owl_report.pdf](reports/zippto_night_owl_report.pdf) · **CFO memo:** [docs/cfo_memo.md](docs/cfo_memo.md)

![Executive overview](docs/screenshots/01_executive_overview.png)

## Answer in one paragraph

Night delivery, as run today, **loses money**: −₹24.36 contribution margin per night order against +₹94.88 per day order, −₹7,14,893 in 8 weeks, and 795 of 896 store-nights in the red. Each night order is profitable on its own. The loss comes from the fixed ₹2,300 cost of keeping a store open: a store needs about 49–51 orders a night, and the average store-night got 32.7. Free delivery raised night orders per customer by **14.9%** (95% CI 10.4%–19.7%), but did not bring in new night customers. The lift faded to about zero by week 16, and it would need a 71.75% lift to pay for itself. The recommendation ([CFO memo](docs/cfo_memo.md)): stop blanket free night delivery (a measured saving of ₹1,58,645 over 4 weeks), keep Bengaluru, pilot 3 stores instead of 4 in Mumbai, and pause Gurugram and Hyderabad. That moves the expected next-4-week result from −₹3,81,421 to +₹81,663. Only the free-delivery part is backed by the experiment; the store changes are untested and need a pilot.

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
| 9. Dashboard | 11-page Streamlit and Plotly app | `dashboard/app.py`, `dashboard/data.py`, `docs/stage9_dashboard_guide.md` |
| 10. Decision engine | City labels, operations simulator, customer value, safe "Ask Night Owl" questions, executive scorecard | `src/decision_engine.py`, `sql/stage10_*.sql`, `docs/stage10_decision_engine.md` |
| 11. CFO memo | The recommendation, evidence and risks on one page | `docs/cfo_memo.md` |
| 12. AI judgment | How AI was used, how its work was checked, and real mistakes it made | `docs/ai_judgment.md`, `src/spot_check.py` |
| 14. Report | Cover-to-appendix PDF report of the whole project | `reports/zippto_night_owl_report.pdf` |
| 15. QA audit | The 15 final checks, re-tested from the raw files; all pass | `src/qa_audit.py`, `docs/qa_checklist.md`, `reports/stage15/qa_results.csv` |

![Executive scorecard](docs/screenshots/11_executive_scorecard.png)

## Key definitions

- **Night** = order placed 00:00–03:59 IST. Legacy-system timestamps are UTC and are converted to IST before classifying.
- **Net revenue** = 22% × (GMV − discount) + delivery fee (from `cost_sheet.json`).
- **Contribution margin (CM)** = net revenue − rider cost (by IST hour) − ₹7 packaging − allocated store-night cost − 22% × refund amount. The literal formula without the refund deduction is reported alongside.
- **Store-night cost** = ₹2,300 for every night-enabled store on every night since launch (16 stores × 56 nights), shared over that store-night's delivered orders.
- **Refunds** are linked to their original order and take its time, city and group, not the refund row's own timestamp.

## How the results were checked

- **113 automated tests** (`tests/`), covering cleaning rules, the model, every stage's outputs, every dashboard page and the final 15-point QA audit ([docs/qa_checklist.md](docs/qa_checklist.md)).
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

The dashboard opens at http://localhost:8501. It runs locally only; it is not deployed.

## Data and privacy

No raw data, row-level tables, customer-level outputs or database files are published. `.gitignore` excludes them, and `src/check_public_safe.py` is run before every push to confirm that no file contains a customer or rider ID. The published CSVs in `reports/` are aggregates (by city, hour, week, store, segment or scenario).

## Limits

- Only 8 weeks of post-launch data. The forecast is a 4-week view, not a long-term one.
- No store was ever closed and hours were never cut, so those scenarios are model estimates, not measurements.
- The store cost is treated as flat per night, as the cost sheet states.

## Author

Harshita Agrawal, Data Analyst.

## Tools

Python 3.13, pandas, DuckDB, SciPy, NumPy, Matplotlib, Plotly, Streamlit, pytest. Built with help from an AI assistant; see [docs/ai_judgment.md](docs/ai_judgment.md).
