-- Zippto Night Owl - Stage 4 unit economics.
-- Runs against data/model/night_owl.duckdb (built by src/build_model.py).
-- Each query starts with a "-- name:" line; src/unit_economics.py runs them one by one.
-- Scope: delivered orders SINCE LAUNCH (28 Sep 2026 00:00 IST) unless the name says otherwise.
-- contribution_margin = headline (Option A, refund loss = 22% x refund)
-- cm_before_refunds   = literal official formula (Option B, sensitivity)

-- name: slot_economics
-- Night vs day: totals and per-order averages for every step from GMV to CM.
SELECT slot,
       count(*)                                   AS orders,
       sum(gmv)                                   AS gmv,
       sum(discount)                              AS discount,
       sum(delivery_fee)                          AS delivery_fee,
       sum(net_revenue)                           AS net_revenue,
       sum(rider_cost)                            AS rider_cost,
       sum(packaging_cost)                        AS packaging_cost,
       sum(store_night_cost)                      AS store_night_cost,
       sum(cm_before_refunds)                     AS cm_before_refunds,
       sum(refund_amount)                         AS refund_amount,
       sum(refund_margin_loss)                    AS refund_margin_loss,
       sum(contribution_margin)                   AS contribution_margin,
       avg(gmv)                                   AS aov,
       avg(net_revenue)                           AS net_revenue_per_order,
       avg(cm_before_refunds)                     AS cm_before_refunds_per_order,
       avg(contribution_margin)                   AS cm_per_order,
       sum(contribution_margin) / sum(gmv)        AS cm_pct_of_gmv
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot;

-- name: per_order_waterfall
-- How one average order's GMV turns into contribution margin, night vs day.
-- cost_of_goods = the 78% of (GMV - discount) that Zippto does not keep.
SELECT slot,
       avg(gmv)                                        AS gmv,
       -avg(discount)                                  AS discount,
       -avg((gmv - discount) * 0.78)                   AS cost_of_goods,
       avg(delivery_fee)                               AS delivery_fee,
       avg(net_revenue)                                AS net_revenue,
       -avg(rider_cost)                                AS rider_cost,
       -avg(packaging_cost)                            AS packaging_cost,
       -avg(store_night_cost)                          AS store_night_cost,
       -avg(refund_margin_loss)                        AS refund_margin_loss,
       avg(contribution_margin)                        AS contribution_margin
FROM fact_orders
WHERE is_since_launch
GROUP BY slot
ORDER BY slot;

-- name: city_slot
-- City x night/day. cm_per_order for night is the basis of business question 7.
SELECT city, slot,
       count(*)                                   AS orders,
       avg(gmv)                                   AS aov,
       avg(delivery_fee)                          AS delivery_fee_per_order,
       avg(store_night_cost)                      AS store_night_cost_per_order,
       avg(cm_before_refunds)                     AS cm_before_refunds_per_order,
       avg(contribution_margin)                   AS cm_per_order,
       sum(contribution_margin)                   AS contribution_margin
FROM fact_orders
WHERE is_since_launch
GROUP BY city, slot
ORDER BY slot, cm_per_order;

-- name: hour_economics
-- Every IST hour since launch. cm_before_store_cost shows the margin an hour
-- earns before the fixed night-store cost, which is shared evenly across a night.
SELECT ist_hour,
       any_value(slot)                            AS slot,
       count(*)                                   AS orders,
       avg(rider_cost)                            AS rider_cost_per_order,
       avg(cm_before_refunds + store_night_cost - refund_margin_loss) AS cm_before_store_cost_per_order,
       avg(contribution_margin)                   AS cm_per_order,
       sum(contribution_margin)                   AS contribution_margin
FROM fact_orders
WHERE is_since_launch
GROUP BY ist_hour
ORDER BY ist_hour;

-- name: city_hour_night
-- The 4 x 4 grid for the City x Hour heatmap (night hours only).
SELECT city, ist_hour,
       count(*)                                   AS orders,
       avg(contribution_margin)                   AS cm_per_order,
       avg(cm_before_refunds + store_night_cost - refund_margin_loss) AS cm_before_store_cost_per_order,
       sum(contribution_margin)                   AS contribution_margin
FROM fact_orders
WHERE is_since_launch AND is_night
GROUP BY city, ist_hour
ORDER BY city, ist_hour;

-- name: weekly_all_weeks
-- All 16 weeks: day has weeks 1-16, night only exists from week 9.
SELECT week, slot,
       count(*)                                   AS orders,
       avg(contribution_margin)                   AS cm_per_order,
       sum(contribution_margin)                   AS contribution_margin
FROM fact_orders
GROUP BY week, slot
ORDER BY slot, week;

-- name: store_night_pnl
-- One row per store-night, starting from the full 896-row calendar so a
-- zero-order night would still show its 2,300 cost.
SELECT s.store_id, s.city, s.night_date, s.week,
       s.delivered_night_orders                                   AS orders,
       coalesce(sum(o.net_revenue), 0)                            AS net_revenue,
       coalesce(sum(o.rider_cost + o.packaging_cost), 0)          AS variable_cost,
       coalesce(sum(o.refund_margin_loss), 0)                     AS refund_margin_loss,
       s.store_night_cost                                         AS store_night_cost,
       coalesce(sum(o.net_revenue - o.rider_cost - o.packaging_cost - o.refund_margin_loss), 0)
           - s.store_night_cost                                   AS contribution_margin
FROM fact_store_nights s
LEFT JOIN fact_orders o
       ON o.store_id = s.store_id AND o.ist_date = s.night_date AND o.is_night
GROUP BY s.store_id, s.city, s.night_date, s.week, s.delivered_night_orders, s.store_night_cost
ORDER BY s.night_date, s.store_id;

-- name: break_even
-- Orders a store needs per night to cover its 2,300, by city.
-- margin_per_order_before_store_cost = average night order margin before the fixed cost.
WITH per_order AS (
    SELECT city,
           avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss) AS margin_before_store_cost
    FROM fact_orders
    WHERE is_since_launch AND is_night
    GROUP BY city
), per_night AS (
    SELECT city, avg(delivered_night_orders) AS avg_orders_per_store_night
    FROM fact_store_nights
    GROUP BY city
)
SELECT p.city,
       p.margin_before_store_cost                         AS margin_per_order_before_store_cost,
       2300 / p.margin_before_store_cost                  AS break_even_orders_per_store_night,
       n.avg_orders_per_store_night,
       n.avg_orders_per_store_night / (2300 / p.margin_before_store_cost) AS share_of_break_even
FROM per_order p JOIN per_night n USING (city)
ORDER BY share_of_break_even DESC;
