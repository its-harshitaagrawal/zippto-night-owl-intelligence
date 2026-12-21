-- Zippto Night Owl - Stage 7 customer habit, daytime spillover and segments.
-- Runs against data/model/night_owl.duckdb (built by src/build_model.py).
-- Each query starts with a "-- name:" line; src/customer_analysis.py runs them one by one.
-- Pre-launch  = weeks 1-8  (3 Aug - 27 Sep 2026): no night delivery existed.
-- Post-launch = weeks 9-16 (28 Sep - 22 Nov 2026): night delivery live.
-- "Night customer" = at least one delivered night order since launch.
-- Segments (8-week post-launch window): one-time = 1 night order,
-- occasional = 2-3, regular = 4+ (about every other week or more often).

-- name: customer_table
-- One row per customer (all 42,000 in dim_customers, including those with no orders).
SELECT c.customer_id,
       c.city,
       c.experiment_group,
       count(o.order_id) FILTER (WHERE o.is_night AND o.is_since_launch)               AS night_orders,
       min(o.ist_date)  FILTER (WHERE o.is_night AND o.is_since_launch)                AS first_night_date,
       min(o.week)      FILTER (WHERE o.is_night AND o.is_since_launch)                AS first_night_week,
       count(o.order_id) FILTER (WHERE NOT o.is_night AND NOT o.is_since_launch)       AS pre_day_orders,
       count(o.order_id) FILTER (WHERE NOT o.is_night AND o.is_since_launch)           AS post_day_orders,
       count(o.order_id) FILTER (WHERE NOT o.is_since_launch AND o.ist_hour IN (22, 23, 4, 5)) AS pre_edge_orders,
       count(o.order_id) FILTER (WHERE o.is_since_launch AND o.ist_hour IN (22, 23, 4, 5))     AS post_edge_orders,
       coalesce(sum(o.contribution_margin) FILTER (WHERE NOT o.is_night AND NOT o.is_since_launch), 0) AS pre_day_cm,
       coalesce(sum(o.contribution_margin) FILTER (WHERE NOT o.is_night AND o.is_since_launch), 0)     AS post_day_cm,
       coalesce(sum(o.contribution_margin) FILTER (WHERE o.is_night AND o.is_since_launch), 0)         AS night_cm,
       coalesce(sum(o.contribution_margin + o.store_night_cost)
                FILTER (WHERE o.is_night AND o.is_since_launch), 0)                                    AS night_var_margin,
       CASE WHEN count(o.order_id) FILTER (WHERE o.is_night AND o.is_since_launch) = 0 THEN '0 never-night'
            WHEN count(o.order_id) FILTER (WHERE o.is_night AND o.is_since_launch) = 1 THEN '1 one-time'
            WHEN count(o.order_id) FILTER (WHERE o.is_night AND o.is_since_launch) <= 3 THEN '2 occasional'
            ELSE '3 regular' END                                                                       AS segment
FROM dim_customers AS c
LEFT JOIN fact_orders AS o ON o.customer_id = c.customer_id
GROUP BY c.customer_id, c.city, c.experiment_group
ORDER BY c.customer_id;

-- name: cohort_retention
-- Cohort = week of a customer's FIRST night order. For each later week, how many of
-- that cohort ordered at night again. Weeks after week 16 are not observed (no row).
WITH active AS (
    SELECT DISTINCT customer_id, week
    FROM fact_orders
    WHERE is_night AND is_since_launch
), first_week AS (
    SELECT customer_id, min(week) AS cohort_week
    FROM active
    GROUP BY customer_id
), sizes AS (
    SELECT cohort_week, count(*) AS cohort_size
    FROM first_week
    GROUP BY cohort_week
)
SELECT f.cohort_week,
       a.week - f.cohort_week               AS weeks_since_first,
       s.cohort_size,
       count(*)                             AS active_customers,
       count(*) / s.cohort_size             AS active_share
FROM first_week AS f
JOIN active AS a ON a.customer_id = f.customer_id
JOIN sizes  AS s ON s.cohort_week = f.cohort_week
GROUP BY f.cohort_week, a.week - f.cohort_week, s.cohort_size
ORDER BY f.cohort_week, weeks_since_first;

-- name: repeat_windows
-- Fixed-window repeat: did a first-time night customer order at night again within
-- 14 / 28 days of the first night order? Only customers whose whole window falls
-- inside the data are eligible (last night in the data = 22 Nov 2026).
WITH nights AS (
    SELECT customer_id, ist_date
    FROM fact_orders
    WHERE is_night AND is_since_launch
), firsts AS (
    SELECT customer_id, min(ist_date) AS first_date
    FROM nights
    GROUP BY customer_id
), flags AS (
    SELECT f.customer_id,
           f.first_date,
           max(CASE WHEN n.ist_date > f.first_date AND n.ist_date <= f.first_date + 14 THEN 1 ELSE 0 END) AS repeat_14d,
           max(CASE WHEN n.ist_date > f.first_date AND n.ist_date <= f.first_date + 28 THEN 1 ELSE 0 END) AS repeat_28d
    FROM firsts AS f
    JOIN nights AS n ON n.customer_id = f.customer_id
    GROUP BY f.customer_id, f.first_date
)
SELECT c.experiment_group,
       count(*) FILTER (WHERE first_date <= DATE '2026-11-22' - 14) AS eligible_14d,
       sum(repeat_14d) FILTER (WHERE first_date <= DATE '2026-11-22' - 14) AS repeated_14d,
       count(*) FILTER (WHERE first_date <= DATE '2026-11-22' - 28) AS eligible_28d,
       sum(repeat_28d) FILTER (WHERE first_date <= DATE '2026-11-22' - 28) AS repeated_28d
FROM flags
JOIN dim_customers AS c USING (customer_id)
GROUP BY c.experiment_group
ORDER BY c.experiment_group;

-- name: weekly_day_orders
-- Day orders per customer per week (all 16 weeks): night customers vs never-night customers.
WITH night_customers AS (
    SELECT DISTINCT customer_id FROM fact_orders WHERE is_night AND is_since_launch
), groups AS (
    SELECT c.customer_id,
           CASE WHEN n.customer_id IS NULL THEN 'never-night' ELSE 'night customer' END AS customer_type
    FROM dim_customers AS c
    LEFT JOIN night_customers AS n ON n.customer_id = c.customer_id
)
SELECT o.week,
       g.customer_type,
       count(*) AS day_orders
FROM fact_orders AS o
JOIN groups AS g ON g.customer_id = o.customer_id
WHERE NOT o.is_night
GROUP BY o.week, g.customer_type
ORDER BY g.customer_type, o.week;
