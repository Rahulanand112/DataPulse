-- name: data_freshness
-- title: Data freshness and materialized-view staleness
-- category: operations
-- objective: How old is the data a reader sees? Lag between source extraction, publication and mart refresh.
-- techniques: interval arithmetic, CROSS JOIN of single-row views, LEFT JOIN LATERAL for the latest refresh per view
-- params: (none)
-- outputs: last_published_batch, source_extracted_at, last_published_at, hours_since_publish, mview_name, mview_refreshed_at, refresh_after_publish
SELECT f.last_published_batch, f.source_extracted_at, f.last_published_at,
       round(extract(epoch FROM (now() - f.last_published_at)) / 3600.0, 2) AS hours_since_publish,
       m.mview_name, m.refreshed_at AS mview_refreshed_at,
       (m.refreshed_at >= f.last_published_at - interval '1 minute') AS refresh_after_publish
FROM marts.v_data_freshness f
CROSS JOIN LATERAL (
    SELECT DISTINCT ON (mview_name) mview_name, refreshed_at
    FROM marts.v_mview_freshness
    ORDER BY mview_name, refreshed_at DESC
) m
ORDER BY m.mview_name
