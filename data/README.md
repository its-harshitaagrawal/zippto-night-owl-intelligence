# Data

The dataset is **not** included in this repository.

It is `zippto_night_owl_v1.1.zip` from the India AI Open (Round 2, Data Analyst build task). Its README gives no licence for redistribution, and it holds row-level customer, rider and order records. So only code, documents and aggregated results are published here.

## To reproduce the analysis

1. Obtain `zippto_night_owl_v1.1.zip` from the competition organisers.
2. Unzip it so that these files sit directly in `data/raw/`:
   `orders.csv`, `customers.csv`, `stores.csv`, `riders.csv`, `experiment_assignment.csv`, `cost_sheet.json`, `cost_rider_by_hour.csv`, `questions.md`, `README.md`.
3. Follow "Reproduce the analysis" in the main README.

The scripts never change `data/raw/`. Everything they build goes to `data/processed/`, `data/model/` and `reports/`. All of those folders except the aggregated CSVs and charts in `reports/` are ignored by Git.
