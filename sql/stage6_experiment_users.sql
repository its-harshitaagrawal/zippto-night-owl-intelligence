-- Zippto Night Owl - Stage 6: one row per ASSIGNED user (42,000), the unit of the experiment.
-- Starts from dim_experiment_assignment so users with zero orders stay in (intention-to-treat).
-- pre_  = weeks 1-8, before launch (randomisation balance check)
-- post_ = weeks 9-16, since launch (outcomes)
-- night_var_margin = night CM before the fixed store-night cost
--                    (net revenue - rider - packaging - 22% refund loss)
SELECT a.customer_id,
       a.experiment_group,
       c.city,
       CAST(c.signup_date AS DATE)                                              AS signup_date,
       DATE '2026-09-28' - CAST(c.signup_date AS DATE)                          AS tenure_days_at_launch,
       -- pre-launch behaviour (all orders were day orders then)
       count(o.order_id) FILTER (WHERE NOT o.is_since_launch)                   AS pre_orders,
       coalesce(sum(o.gmv) FILTER (WHERE NOT o.is_since_launch), 0)             AS pre_gmv,
       -- night outcomes since launch
       count(o.order_id) FILTER (WHERE o.is_since_launch AND o.is_night)        AS post_night_orders,
       coalesce(sum(o.gmv) FILTER (WHERE o.is_since_launch AND o.is_night), 0)  AS post_night_gmv,
       coalesce(sum(o.refund_amount) FILTER (WHERE o.is_since_launch AND o.is_night), 0) AS post_night_refunds,
       coalesce(sum(o.delivery_fee) FILTER (WHERE o.is_since_launch AND o.is_night), 0)  AS post_night_fees,
       coalesce(sum(o.contribution_margin) FILTER (WHERE o.is_since_launch AND o.is_night), 0) AS post_night_cm,
       coalesce(sum(o.contribution_margin + o.store_night_cost)
                FILTER (WHERE o.is_since_launch AND o.is_night), 0)             AS post_night_var_margin,
       -- day outcomes since launch (spillover check)
       count(o.order_id) FILTER (WHERE o.is_since_launch AND NOT o.is_night)    AS post_day_orders,
       coalesce(sum(o.gmv) FILTER (WHERE o.is_since_launch AND NOT o.is_night), 0) AS post_day_gmv,
       coalesce(sum(o.contribution_margin) FILTER (WHERE o.is_since_launch AND NOT o.is_night), 0) AS post_day_cm
FROM dim_experiment_assignment a
JOIN dim_customers c USING (customer_id)
LEFT JOIN fact_orders o USING (customer_id)
GROUP BY ALL
ORDER BY a.customer_id;
