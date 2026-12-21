-- Zippto Night Owl - Stage 8 night demand forecast inputs.
-- Runs against data/model/night_owl.duckdb (built by src/build_model.py).
-- Each query starts with a "-- name:" line; src/forecast_demand.py runs them one by one.
-- History = the 56 nights since launch (28 Sep - 22 Nov 2026, weeks 9-16).
-- A "night" is the 00:00-03:59 IST window that starts on night_date.

-- name: daily_city
-- One row per city per night: delivered night orders and store-nights open.
SELECT s.city,
       s.night_date,
       d.week,
       d.day_of_week,
       sum(s.delivered_night_orders)  AS night_orders,
       count(*)                       AS store_nights
FROM fact_store_nights AS s
JOIN dim_date AS d ON d.date = s.night_date
GROUP BY s.city, s.night_date, d.week, d.day_of_week
ORDER BY s.city, s.night_date;

-- name: free_delivery_share
-- Share of each city's night orders (last 4 weeks, 13-16) placed by free-delivery customers.
-- Used only for the "free delivery stopped" scenario.
SELECT city,
       count(*)                                                    AS night_orders,
       count(*) FILTER (WHERE experiment_group = 'free_delivery')  AS free_delivery_orders,
       count(*) FILTER (WHERE experiment_group = 'free_delivery') / count(*) AS free_delivery_share
FROM fact_orders
WHERE is_night AND is_since_launch AND week BETWEEN 13 AND 16
GROUP BY city
ORDER BY city;

-- name: break_even
-- Same definition as Stage 4: orders a store needs per night to cover its 2,300.
WITH per_order AS (
    SELECT city,
           avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss) AS margin_before_store_cost
    FROM fact_orders
    WHERE is_since_launch AND is_night
    GROUP BY city
)
SELECT city,
       margin_before_store_cost,
       2300 / margin_before_store_cost AS break_even_orders_per_store_night
FROM per_order
ORDER BY city;
