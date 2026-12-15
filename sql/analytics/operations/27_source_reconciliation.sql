-- name: source_reconciliation
-- title: Source-to-warehouse reconciliation
-- category: operations
-- objective: Prove that the published warehouse matches the validated source state (counts, money, units).
-- techniques: UNION ALL of scalar subqueries (inside marts.v_reconciliation), computed difference and status flag
-- params: (none)
-- outputs: measure, source_value, warehouse_value, difference, status
SELECT measure, source_value, warehouse_value, warehouse_value - source_value AS difference,
       CASE WHEN warehouse_value = source_value THEN 'MATCH' ELSE 'MISMATCH' END AS status
FROM marts.v_reconciliation
