-- name: segment_migrations
-- title: Customer segment migrations with revenue before and after the change
-- category: history
-- objective: Quantify upgrades/downgrades between segments and the revenue each version generated.
-- techniques: LAG over SCD2 versions, self-join of consecutive versions, revenue attributed to the historical version
-- params: (none)
-- outputs: from_segment, to_segment, migrations, revenue_before, revenue_after
WITH versions AS (
    SELECT customer_id, version, segment, recognized_revenue,
           lag(segment) OVER (PARTITION BY customer_id ORDER BY version)            AS previous_segment,
           lag(recognized_revenue) OVER (PARTITION BY customer_id ORDER BY version) AS previous_revenue
    FROM marts.v_customer_history
)
SELECT previous_segment AS from_segment, segment AS to_segment, count(*) AS migrations,
       sum(previous_revenue) AS revenue_before, sum(recognized_revenue) AS revenue_after
FROM versions
WHERE previous_segment IS NOT NULL AND previous_segment <> segment
GROUP BY previous_segment, segment
ORDER BY migrations DESC
