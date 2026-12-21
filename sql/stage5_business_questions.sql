-- Zippto Night Owl - Stage 5: the 12 official business questions (questions.md).
-- Runs against data/model/night_owl.duckdb. Questions 10 and 11 are about RAW rows,
-- so they read data/raw/orders.csv directly ({ROOT} is filled in by Python).
-- Definitions (questions.md): night = 00:00-03:59 IST; since launch = on/after
-- 28 Sep 2026 00:00 IST; cleaned delivered orders only; refunds are linked to
-- (and take their timing from) the original order.

-- name: q01
-- Delivered orders after cleaning, all 16 weeks.
SELECT count(*) AS delivered_orders
FROM fact_orders;

-- name: q02
-- Net GMV (GMV minus refunds) by city since launch, ranked.
SELECT row_number() OVER (ORDER BY sum(net_gmv) DESC) AS rank,
       city,
       sum(gmv)           AS gmv,
       sum(refund_amount) AS refunds,
       sum(net_gmv)       AS net_gmv
FROM fact_orders
WHERE is_since_launch
GROUP BY city
ORDER BY rank;

-- name: q03
-- Share of delivered orders since launch that are night orders.
SELECT count(*) FILTER (WHERE is_night)                  AS night_orders,
       count(*)                                          AS all_orders,
       100.0 * count(*) FILTER (WHERE is_night) / count(*) AS night_share_pct
FROM fact_orders
WHERE is_since_launch;

-- name: q04
-- Average order value (GMV) of night and day orders since launch.
SELECT slot, count(*) AS orders, avg(gmv) AS aov
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot DESC;

-- name: q05
-- On-time % (delivered_minutes <= promised_minutes) for night and day since launch.
SELECT slot,
       count(*)                                        AS orders,
       count(*) FILTER (WHERE is_on_time)              AS on_time_orders,
       100.0 * count(*) FILTER (WHERE is_on_time) / count(*) AS on_time_pct
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot DESC;

-- name: q06
-- Contribution margin per order, night and day, since launch.
-- cm_official   = the definition in questions.md: net revenue after discounts
--                 minus rider, packaging and night store cost (store-nights with
--                 no orders included via the store-night calendar).
-- cm_refund_adj = the same minus 22% of refunded GMV (approved headline measure).
SELECT slot,
       count(*)                   AS orders,
       avg(cm_before_refunds)     AS cm_per_order_official,
       avg(contribution_margin)   AS cm_per_order_refund_adjusted,
       sum(cm_before_refunds)     AS cm_total_official,
       sum(contribution_margin)   AS cm_total_refund_adjusted
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot DESC;

-- name: q07
-- City with the most negative contribution margin per night order (since launch).
SELECT city,
       count(*)                   AS night_orders,
       avg(cm_before_refunds)     AS cm_per_night_order_official,
       avg(contribution_margin)   AS cm_per_night_order_refund_adjusted
FROM fact_orders
WHERE is_since_launch AND is_night
GROUP BY city
ORDER BY cm_per_night_order_official;

-- name: q08
-- Night repeat rate: of customers with >= 1 night order since launch, % with >= 2.
WITH per_customer AS (
    SELECT customer_id, count(*) AS night_orders
    FROM fact_orders
    WHERE is_since_launch AND is_night
    GROUP BY customer_id
)
SELECT count(*)                                         AS night_customers,
       count(*) FILTER (WHERE night_orders >= 2)        AS repeat_customers,
       100.0 * count(*) FILTER (WHERE night_orders >= 2) / count(*) AS repeat_rate_pct
FROM per_customer;

-- name: q09
-- Refund rate = refunded GMV / GMV, night and day, since launch.
-- Refunds are counted against the ORIGINAL order's night/day slot.
SELECT slot,
       sum(gmv)                               AS gmv,
       sum(refund_amount)                     AS refunded_gmv,
       100.0 * sum(refund_amount) / sum(gmv)  AS refund_rate_pct
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot DESC;

-- name: q10
-- Duplicate order rows removed (dedup on order_id across all raw rows).
SELECT count(*) - count(DISTINCT order_id) AS duplicate_rows_removed
FROM read_csv('{ROOT}/data/raw/orders.csv', header = true, all_varchar = true);

-- name: q11
-- Raw rows whose timestamp is stamped in UTC (ends in 'Z'; all from legacy_pos).
SELECT count(*) FILTER (WHERE created_at LIKE '%Z') AS utc_rows,
       count(*)                                     AS raw_rows
FROM read_csv('{ROOT}/data/raw/orders.csv', header = true, all_varchar = true);

-- name: q12
-- Night orders per ASSIGNED user since launch, by experiment group, and % lift.
-- Denominator = every assigned customer (intention-to-treat), including those
-- who never ordered at night.
WITH users AS (
    SELECT experiment_group, count(*) AS assigned_users
    FROM dim_experiment_assignment
    GROUP BY experiment_group
), night AS (
    SELECT experiment_group, count(*) AS night_orders
    FROM fact_orders
    WHERE is_since_launch AND is_night
    GROUP BY experiment_group
), g AS (
    SELECT u.experiment_group, u.assigned_users, n.night_orders,
           n.night_orders / u.assigned_users AS night_orders_per_user
    FROM users u JOIN night n USING (experiment_group)
)
SELECT g.*,
       100.0 * (g.night_orders_per_user
                / (SELECT night_orders_per_user FROM g WHERE experiment_group = 'control') - 1)
           AS lift_vs_control_pct
FROM g
ORDER BY experiment_group DESC;
