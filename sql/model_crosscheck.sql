-- Zippto Night Owl - Stage 3 independent recount of contribution margin.
-- Uses Stage 2's orders_delivered.csv plus the RAW cost files. It does not
-- read anything the Stage 3 pandas model wrote. {ROOT} is filled in by Python.

WITH cost AS (
    SELECT gross_margin_on_goods AS gm,
           packaging_cost_per_order AS pack,
           night_store_cost_per_store_per_night_inr AS store_night
    FROM read_json_auto('{ROOT}/data/raw/cost_sheet.json')
),
rider AS (
    SELECT hour, rider_cost_per_order AS rider_cost
    FROM read_csv('{ROOT}/data/raw/cost_rider_by_hour.csv', header = true)
),
orders AS (
    SELECT o.*,
           r.rider_cost,
           -- night store cost: 2,300 shared equally by that store-night's delivered night orders
           CASE WHEN o.is_night AND o.is_since_launch
                THEN c.store_night / count(*) OVER (
                         PARTITION BY o.store_id, o.ist_date, (o.is_night AND o.is_since_launch))
                ELSE 0 END                                  AS store_night_cost,
           c.gm * (o.gmv - o.discount) + o.delivery_fee     AS net_revenue,
           c.pack                                           AS packaging_cost,
           c.gm * o.refund_amount                           AS refund_margin_loss
    FROM read_csv('{ROOT}/data/processed/orders_delivered.csv', header = true) AS o
    JOIN rider r ON r.hour = o.ist_hour
    CROSS JOIN cost c
),
calendar AS (   -- every night-enabled store x every night since launch
    SELECT count(*) * max(c.store_night) AS total_cost
    FROM read_csv('{ROOT}/data/raw/stores.csv', header = true, all_varchar = true) s
    CROSS JOIN generate_series(DATE '2026-09-28', DATE '2026-11-22', INTERVAL 1 DAY) d(night)
    CROSS JOIN cost c
    WHERE s.night_enabled = 'True'
)
SELECT 'orders' AS metric, count(*)::BIGINT AS value FROM orders
UNION ALL SELECT 'net revenue (paise)', round(sum(net_revenue) * 100)::BIGINT FROM orders
UNION ALL SELECT 'rider cost (paise)', round(sum(rider_cost) * 100)::BIGINT FROM orders
UNION ALL SELECT 'packaging cost (paise)', round(sum(packaging_cost) * 100)::BIGINT FROM orders
UNION ALL SELECT 'store-night cost in calendar (paise)', round(total_cost * 100)::BIGINT FROM calendar
UNION ALL SELECT 'store-night cost allocated to orders (paise)', round(sum(store_night_cost) * 100)::BIGINT FROM orders
UNION ALL SELECT 'refund margin loss (paise)', round(sum(refund_margin_loss) * 100)::BIGINT FROM orders
UNION ALL SELECT 'CM before refunds (paise)',
          round(sum(net_revenue - rider_cost - packaging_cost - store_night_cost) * 100)::BIGINT FROM orders
UNION ALL SELECT 'contribution margin (paise)',
          round(sum(net_revenue - rider_cost - packaging_cost - store_night_cost - refund_margin_loss) * 100)::BIGINT
          FROM orders;
