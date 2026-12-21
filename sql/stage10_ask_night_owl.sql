-- Zippto Night Owl - Stage 10 "Ask Night Owl": the approved questions.
-- The dashboard can ONLY run the queries in this file. Each starts with two lines:
--   -- name: <key>
--   -- question: <the question as shown to the user>
-- A question that needs a city uses the bound parameter $city (never pasted text).
-- src/decision_engine.py refuses to load this file if any query contains a statement
-- that could change data (INSERT, UPDATE, DELETE, DROP, CREATE, ATTACH, COPY, ...),
-- and the database is opened read-only as a second lock.
-- Scope: since launch (weeks 9-16) unless the question says otherwise.

-- name: night_by_city
-- question: How many night orders did each city get, and what did each order earn?
SELECT city,
       count(*)                                 AS night_orders,
       round(avg(contribution_margin), 2)       AS cm_per_order,
       round(sum(contribution_margin), 0)       AS total_night_cm
FROM fact_orders
WHERE is_night AND is_since_launch
GROUP BY city
ORDER BY cm_per_order DESC;

-- name: worst_store_nights
-- question: Which 10 store-nights lost the most money in a city?
SELECT s.store_id,
       s.night_date,
       s.delivered_night_orders                                                    AS orders,
       round(coalesce(sum(o.net_revenue - o.rider_cost - o.packaging_cost - o.refund_margin_loss), 0)
             - s.store_night_cost, 0)                                              AS night_cm
FROM fact_store_nights AS s
LEFT JOIN fact_orders AS o
       ON o.store_id = s.store_id AND o.ist_date = s.night_date AND o.is_night
WHERE s.city = $city
GROUP BY s.store_id, s.night_date, s.delivered_night_orders, s.store_night_cost
ORDER BY night_cm ASC
LIMIT 10;

-- name: night_by_hour
-- question: How do night orders and margin change hour by hour in a city?
SELECT ist_hour                                AS hour_ist,
       count(*)                                AS night_orders,
       round(avg(contribution_margin), 2)      AS cm_per_order
FROM fact_orders
WHERE is_night AND is_since_launch AND city = $city
GROUP BY ist_hour
ORDER BY ist_hour;

-- name: weekly_night_cm
-- question: What was a city's night contribution margin each week?
SELECT week,
       count(*)                                AS night_orders,
       round(sum(contribution_margin), 0)      AS night_cm
FROM fact_orders
WHERE is_night AND is_since_launch AND city = $city
GROUP BY week
ORDER BY week;

-- name: stores_by_volume
-- question: How busy is each night store in a city?
SELECT store_id,
       count(*)                                 AS store_nights,
       round(avg(delivered_night_orders), 1)    AS avg_orders_per_night,
       min(delivered_night_orders)              AS quietest_night,
       max(delivered_night_orders)              AS busiest_night
FROM fact_store_nights
WHERE city = $city
GROUP BY store_id
ORDER BY avg_orders_per_night DESC;

-- name: break_even_by_city
-- question: How many orders does a store need per night to break even, by city?
WITH per_order AS (
    SELECT city, avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss) AS margin
    FROM fact_orders WHERE is_night AND is_since_launch GROUP BY city
), per_night AS (
    SELECT city, avg(delivered_night_orders) AS avg_orders FROM fact_store_nights GROUP BY city
)
SELECT city,
       round(margin, 2)                         AS margin_per_order_before_store_cost,
       round(2300 / margin, 1)                  AS break_even_orders_per_store_night,
       round(avg_orders, 1)                     AS actual_orders_per_store_night,
       round(100 * avg_orders / (2300 / margin), 1) AS pct_of_break_even
FROM per_order JOIN per_night USING (city)
ORDER BY pct_of_break_even DESC;

-- name: experiment_by_city
-- question: In each city, how many night orders per customer did each experiment group place? (descriptive)
SELECT a.city,
       a.experiment_group,
       count(DISTINCT a.customer_id)                                       AS customers,
       round(count(o.order_id) / count(DISTINCT a.customer_id), 4)         AS night_orders_per_customer
FROM dim_customers AS a
LEFT JOIN fact_orders AS o
       ON o.customer_id = a.customer_id AND o.is_night AND o.is_since_launch
GROUP BY a.city, a.experiment_group
ORDER BY a.city, a.experiment_group;

-- name: on_time_by_city
-- question: How often were orders on time, night vs day, by city?
SELECT city,
       slot,
       count(*)                                        AS orders,
       round(100 * avg(CAST(is_on_time AS INTEGER)), 2) AS on_time_pct,
       round(avg(delivered_minutes), 1)                AS avg_delivery_minutes
FROM fact_orders
WHERE is_since_launch
GROUP BY city, slot
ORDER BY city, slot;

-- name: refunds_by_city
-- question: What share of orders were refunded, night vs day, by city?
SELECT city,
       slot,
       count(*)                                         AS orders,
       round(100 * avg(CAST(has_refund AS INTEGER)), 2) AS refund_rate_pct,
       round(sum(refund_amount), 0)                     AS refunded_amount
FROM fact_orders
WHERE is_since_launch
GROUP BY city, slot
ORDER BY city, slot;

-- name: night_customers_by_city
-- question: How many customers ordered at night in each city, and how often?
WITH n AS (
    SELECT customer_id, count(*) AS k
    FROM fact_orders WHERE is_night AND is_since_launch GROUP BY customer_id
)
SELECT c.city,
       count(*)                                   AS customers,
       count(n.customer_id)                       AS night_customers,
       count(*) FILTER (WHERE n.k = 1)            AS one_time,
       count(*) FILTER (WHERE n.k BETWEEN 2 AND 3) AS occasional,
       count(*) FILTER (WHERE n.k >= 4)           AS regular
FROM dim_customers AS c
LEFT JOIN n ON n.customer_id = c.customer_id
GROUP BY c.city
ORDER BY night_customers DESC;
