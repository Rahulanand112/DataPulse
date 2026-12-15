-- name: customer_state_as_of
-- title: Point-in-time customer state (time travel over SCD2)
-- category: history
-- objective: Reconstruct every customer's segment and location as they were at a given instant.
-- techniques: half-open interval predicate effective_from <= t < effective_to, aggregation of the reconstructed state
-- params: as_of:timestamptz=2026-01-01T00:00:00+05:30
-- outputs: segment, region_name, customers
-- notes: compare with as_of = now() to see the current state; customers registered after as_of are absent by design.
SELECT h.segment, h.region_name, count(*) AS customers
FROM marts.v_customer_history h
WHERE h.effective_from <= %(as_of)s AND %(as_of)s < h.effective_to
GROUP BY ROLLUP (h.segment, h.region_name)
ORDER BY h.segment NULLS LAST, h.region_name NULLS LAST
