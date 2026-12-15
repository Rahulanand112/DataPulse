-- name: rejection_breakdown
-- title: Rejected source records by batch, entity and error category
-- category: operations
-- objective: Explain what was quarantined and why, with subtotals per batch and entity.
-- techniques: GROUPING SETS for multi-level subtotals, GROUPING() labels, join to per-batch totals for shares
-- params: (none)
-- outputs: batch_id, source_entity, error_category, rejected_records, share_of_batch_pct, level
WITH grouped AS (
    SELECT batch_id, source_entity, error_category, sum(rejected_records) AS rejected_records,
           grouping(batch_id, source_entity, error_category) AS grouping_level
    FROM marts.v_rejected_summary
    GROUP BY GROUPING SETS ((batch_id, source_entity, error_category), (batch_id, source_entity), (batch_id), ())
), batch_totals AS (
    SELECT batch_id, rejected_records AS batch_total FROM grouped WHERE grouping_level = 3
)
SELECT coalesce(g.batch_id, 'ALL') AS batch_id,
       coalesce(g.source_entity, '(all)')  AS source_entity,
       coalesce(g.error_category, '(all)') AS error_category,
       g.rejected_records,
       round(100.0 * g.rejected_records / nullif(t.batch_total, 0), 2) AS share_of_batch_pct,
       CASE g.grouping_level WHEN 0 THEN 'detail' WHEN 1 THEN 'entity subtotal'
                             WHEN 3 THEN 'batch subtotal' ELSE 'grand total' END AS level
FROM grouped g
LEFT JOIN batch_totals t ON t.batch_id = g.batch_id
ORDER BY g.batch_id NULLS LAST, g.source_entity NULLS LAST, g.grouping_level DESC, g.rejected_records DESC
