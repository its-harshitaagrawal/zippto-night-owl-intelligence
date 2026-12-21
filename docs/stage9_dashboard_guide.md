# Stage 9: The Night Owl dashboard

**Files:**
- `dashboard/app.py`: the pages, filters and charts (Streamlit + Plotly).
- `dashboard/data.py`: every query and number. It has no Streamlit code, so it can be tested on its own.
- `.streamlit/config.toml`: the theme colour (blue) and switches off usage statistics.
- `tests/test_dashboard.py`: 8 tests. The dashboard must reproduce the verified numbers, and every page must open without an error.

**Run it** (from the project root, with the `.venv` active):

```
streamlit run dashboard\app.py
```

It opens at `http://localhost:8501`. Press **Ctrl+C** in PowerShell to stop it. It runs only on your computer; nothing is published.

---

## Design rule: the dashboard never invents a number

The dashboard gets its numbers from only two places:

1. **The Stage 3 model** (`data/model/night_owl.duckdb`), queried live so that the filters work. The queries copy the Stage 4 SQL definitions word for word and only add `WHERE` filters for city, week and slot.
2. **The verified report files** (`reports/stage4` … `reports/stage8`) for results that need statistics: the experiment effects, cohorts, spillover tests and forecast.

`tests/test_dashboard.py` checks that, with the default filters, the dashboard shows exactly the numbers verified earlier:

| Number | Verified in | Dashboard test |
|---|---|---|
| 29,343 night orders, 16.89% of orders | Stage 5 Q3 | ✓ |
| Night CM −₹24.36 per order (literal −₹21.52), day ₹94.88 | Stages 4–5 | ✓ |
| Total night CM −₹7,14,893 | Stage 4 | ✓ |
| 795 of 896 store-nights lose money | Stage 4 | ✓ |
| Hyderabad night CM per order when filtered | Stage 5 Q7 | ✓ |
| Break-even orders per store-night by city | Stage 4 | ✓ |
| Free-delivery lift +14.85%, offer effect −₹2,68,664 | Stages 5–6 | ✓ |

One more test checks that the four single-city totals add up to the all-city total. That proves the city filter neither drops nor double-counts orders.

## The filters (sidebar)

| Filter | Options | Default |
|---|---|---|
| City | Any of the 4 cities | All 4 |
| Weeks | Any range from 1 to 16 | 9–16 (since launch) |
| Night or day | Night and day / Night only / Day only | Night and day |

Every page has a grey line under its title that says which filters it uses. Results that come from statistics (the experiment, cohorts, the forecast method) cannot be re-filtered without redoing the statistics, so those pages say so.

Tip: add `?page=4` to the address to open page 4 directly, which is useful for sharing a screen.

## The six pages

| Page | What it answers | Filters used |
|---|---|---|
| **1. Executive overview** | Is night delivery making money? 8 headline numbers and the weekly night CM by city. | City, weeks |
| **2. Unit economics** | Where does each rupee of an average order go? Night and day waterfalls, a city table, profit per store-night, orders vs break-even. | City, weeks, night/day |
| **3. City x hour** | Which city and hour combinations lose money? A heatmap of CM per order, orders or total CM. | City, weeks, night/day |
| **4. Free-delivery experiment** | Did free delivery pay for itself? Lift, effects table, weekly lift fading, offer economics. | None (randomised result, all customers) |
| **5. Customers and habit** | Do night customers stick, and are they worth more? Segment margins, cohort heatmap, day orders before vs after launch. | City (segments only) |
| **6. Forecast** | What happens in weeks 17–20 if nothing changes? Actual + forecast per city, table vs break-even, backtest. | City |

### Things worth trying

- **Weeks 1–8:** the overview says there were no night orders, because night delivery started in week 9.
- **Only Hyderabad:** night CM becomes −₹54.67 per order, the Q7 answer. 223 of its 224 store-nights lose money.
- **Night only on page 3:** every night cell is red. Bengaluru is close to zero; Gurugram and Hyderabad are about −₹52 to −₹55.
- **Page 3, "Orders":** demand falls sharply after 1 AM. The 00–01 hour alone carries 42% of night orders (12,281 of 29,343).

## How the code is organised (for explaining it)

- **Caching.** `@st.cache_data` remembers each query result for a given set of filters, so moving back to a page is instant. `@st.cache_resource` keeps one read-only DuckDB connection open, and each run uses its own cursor.
- **Pages.** Each page is one function (`page_overview`, `page_unit_economics`, …). The last lines of `app.py` call the one chosen in the sidebar.
- **Charts.** Every chart uses the same colours as the Stage 4–8 PNG charts: blue for night or free delivery, orange for day or control, red for losses and break-even, and grey for totals. Each city has a fixed colour on every page.
- **Read-only.** The database is opened `read_only=True`, so the dashboard can never change the data.

## Limits

- It runs locally. Publishing it online (Streamlit Community Cloud) belongs to the GitHub stage. It is only public once that is actually done and checked.
- If you rebuild the model (`src/build_model.py`) while the dashboard is running, stop the dashboard first. DuckDB will not let one program write while another holds the file open.
- Hours 04:00–05:59 IST have no orders in the data, so those columns are missing from the heatmap.
