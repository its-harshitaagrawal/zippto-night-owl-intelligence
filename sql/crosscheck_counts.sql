-- Zippto Night Owl - independent DuckDB recount of the Stage 2 cleaning.
-- Reads ONLY data/raw/orders.csv and data/raw/stores.csv, never the pandas outputs.
-- Run from the project root (src/duckdb_crosscheck.py does this for you).

-- 1. Raw orders, every column kept as text, plus a row number.
CREATE OR REPLACE VIEW raw_orders AS
SELECT row_number() OVER () AS rn, *
FROM read_csv('data/raw/orders.csv', header = true, all_varchar = true);

-- 2. IST timestamp. Different method from pandas on purpose:
--    UTC rows get +5h30m added by plain arithmetic (India has no daylight saving),
--    app rows are already India time.
CREATE OR REPLACE VIEW orders_ist AS
SELECT *,
       CASE WHEN created_at LIKE '%Z'
            THEN strptime(created_at, '%Y-%m-%dT%H:%M:%SZ') + INTERVAL 330 MINUTE
            ELSE strptime(created_at, '%Y-%m-%d %H:%M:%S')
       END AS created_ist_local
FROM raw_orders;

-- 3. Deduplicate: one row per order_id, app copy preferred.
CREATE OR REPLACE VIEW orders_dedup AS
SELECT *
FROM orders_ist
QUALIFY row_number() OVER (
          PARTITION BY order_id
          ORDER BY (source_system <> 'app'), rn) = 1;

-- 4. Classify each unique row into exactly one bucket.
CREATE OR REPLACE VIEW orders_bucketed AS
SELECT *,
       CASE WHEN is_test = 'True'       THEN 'test'
            WHEN status  = 'REFUNDED'   THEN 'refund'
            WHEN status  = 'CANCELLED'  THEN 'cancelled'
            WHEN status  = 'DELIVERED'  THEN 'delivered'
            ELSE 'unknown' END                      AS bucket,
       hour(created_ist_local) BETWEEN 0 AND 3      AS is_night,
       created_ist_local >= TIMESTAMP '2026-09-28 00:00:00' AS is_since_launch
FROM orders_dedup;

-- 5. Store-night calendar built from the stores table and a date series.
CREATE OR REPLACE VIEW calendar AS
SELECT s.store_id, CAST(d.night AS DATE) AS night_date
FROM read_csv('data/raw/stores.csv', header = true, all_varchar = true) AS s
CROSS JOIN generate_series(DATE '2026-09-28', DATE '2026-11-22', INTERVAL 1 DAY) AS d(night)
WHERE s.night_enabled = 'True';

-- 6. Every metric the pandas pipeline also produces, one row each.
SELECT 'raw order rows' AS metric, count(*)::BIGINT AS value FROM raw_orders
UNION ALL SELECT 'rows stamped in UTC', count(*) FILTER (WHERE created_at LIKE '%Z') FROM raw_orders
UNION ALL SELECT 'duplicate rows removed', count(*) - count(DISTINCT order_id) FROM raw_orders
UNION ALL SELECT 'unique orders after dedup', count(*) FROM orders_dedup
UNION ALL SELECT 'test rows excluded (unique)', count(*) FILTER (WHERE bucket = 'test') FROM orders_bucketed
UNION ALL SELECT 'refund rows (unique)', count(*) FILTER (WHERE bucket = 'refund') FROM orders_bucketed
UNION ALL SELECT 'cancelled orders (unique)', count(*) FILTER (WHERE bucket = 'cancelled') FROM orders_bucketed
UNION ALL SELECT 'delivered orders (unique)', count(*) FILTER (WHERE bucket = 'delivered') FROM orders_bucketed
UNION ALL SELECT 'rows with unknown status', count(*) FILTER (WHERE bucket = 'unknown') FROM orders_bucketed
UNION ALL SELECT 'refunds linked to a delivered order', count(*)
          FROM orders_bucketed r
          JOIN orders_bucketed o
            ON o.order_id = regexp_replace(r.order_id, '-R$', '') AND o.bucket = 'delivered'
          WHERE r.bucket = 'refund'
UNION ALL SELECT 'store-nights in calendar', count(*) FROM calendar
UNION ALL SELECT 'delivered night orders since launch', count(*)
          FROM orders_bucketed WHERE bucket = 'delivered' AND is_night AND is_since_launch
UNION ALL SELECT 'delivered GMV in paise', CAST(round(sum(CAST(gmv AS DECIMAL(12,2))) * 100) AS BIGINT)
          FROM orders_bucketed WHERE bucket = 'delivered'
UNION ALL SELECT 'refund amount in paise', CAST(round(-sum(CAST(gmv AS DECIMAL(12,2))) * 100) AS BIGINT)
          FROM orders_bucketed WHERE bucket = 'refund';
