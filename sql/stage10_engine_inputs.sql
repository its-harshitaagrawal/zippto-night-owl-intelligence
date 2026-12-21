-- Zippto Night Owl - Stage 10 decision engine: measured inputs.
-- Runs against data/model/night_owl.duckdb. Each query starts with a "-- name:" line;
-- src/decision_engine.py runs them one by one. Scope: night orders since launch (weeks 9-16).
-- "margin before store cost" = net revenue - rider - packaging - 22% refund loss
-- (the Stage 4 break-even definition), i.e. contribution margin before the 2,300.

-- name: city_group_margin
-- Night orders and margin before store cost by city and experiment group.
-- Control customers pay a 25 night fee; free-delivery customers pay 0.
SELECT city,
       experiment_group,
       count(*)                                                              AS night_orders,
       avg(delivery_fee)                                                     AS delivery_fee,
       avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss)   AS margin_before_store_cost
FROM fact_orders
WHERE is_night AND is_since_launch
GROUP BY city, experiment_group
ORDER BY city, experiment_group;

-- name: city_hour_orders
-- Night orders and margin by city and IST hour (00-03).
SELECT city,
       ist_hour,
       count(*)                                                              AS night_orders,
       avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss)   AS margin_before_store_cost
FROM fact_orders
WHERE is_night AND is_since_launch
GROUP BY city, ist_hour
ORDER BY city, ist_hour;

-- name: city_store_nights
-- Store count, store-nights and the busiest store-night ever seen per city.
SELECT city,
       count(DISTINCT store_id)            AS night_stores,
       count(*)                            AS store_nights,
       avg(delivered_night_orders)         AS avg_orders_per_store_night,
       max(delivered_night_orders)         AS max_orders_per_store_night
FROM fact_store_nights
GROUP BY city
ORDER BY city;

-- name: city_trend
-- Night orders in the first 4 and last 4 weeks since launch.
SELECT city,
       count(*) FILTER (WHERE week BETWEEN 9 AND 12)   AS orders_weeks_9_12,
       count(*) FILTER (WHERE week BETWEEN 13 AND 16)  AS orders_weeks_13_16
FROM fact_orders
WHERE is_night AND is_since_launch
GROUP BY city
ORDER BY city;
