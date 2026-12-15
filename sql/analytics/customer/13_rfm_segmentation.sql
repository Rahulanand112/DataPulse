-- name: rfm_segmentation
-- title: RFM segmentation as of a reference date
-- category: customer
-- objective: Score customers on recency, frequency and monetary value (quintiles) and summarise segments.
-- techniques: CTE pipeline, NTILE(5) scoring windows, CASE-based segment rules, aggregation of window output
-- params: as_of:date=2026-07-01
-- outputs: rfm_segment, customers, avg_recency_days, avg_frequency, avg_monetary, revenue, revenue_share_pct
WITH base AS (
    SELECT customer_id,
           (%(as_of)s::date - max(order_date)) AS recency_days,
           count(DISTINCT order_id)              AS frequency,
           sum(net_sales_amount)                 AS monetary
    FROM marts.v_sales_lines
    WHERE is_recognized AND order_date < %(as_of)s
    GROUP BY customer_id
), scored AS (
    SELECT *,
           ntile(5) OVER (ORDER BY recency_days DESC) AS r_score,   -- more recent = higher score
           ntile(5) OVER (ORDER BY frequency, monetary) AS f_score,
           ntile(5) OVER (ORDER BY monetary) AS m_score
    FROM base
), labelled AS (
    SELECT *, CASE
        WHEN r_score >= 4 AND f_score >= 4 AND m_score >= 4 THEN 'Champions'
        WHEN r_score >= 3 AND f_score >= 3                  THEN 'Loyal'
        WHEN r_score >= 4 AND f_score <= 2                  THEN 'New / Promising'
        WHEN r_score <= 2 AND f_score >= 3                  THEN 'At Risk'
        WHEN r_score <= 2 AND f_score <= 2                  THEN 'Hibernating'
        ELSE 'Needs Attention' END AS rfm_segment
    FROM scored
)
SELECT rfm_segment, count(*) AS customers,
       round(avg(recency_days), 1) AS avg_recency_days, round(avg(frequency), 2) AS avg_frequency,
       round(avg(monetary), 2) AS avg_monetary, sum(monetary) AS revenue,
       round(100 * sum(monetary) / sum(sum(monetary)) OVER (), 2) AS revenue_share_pct
FROM labelled
GROUP BY rfm_segment
ORDER BY revenue DESC
