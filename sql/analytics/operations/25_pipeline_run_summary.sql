-- name: pipeline_run_summary
-- title: ETL run outcomes and duration percentiles by run type
-- category: operations
-- objective: Operational health of the pipeline: success rate and latency distribution.
-- techniques: conditional aggregation, percentile_cont on durations, NULLIF guard
-- params: (none)
-- outputs: run_type, runs, succeeded, failed, skipped, rejected, success_rate_pct, p50_ms, p95_ms, last_run_at
SELECT run_type, count(*) AS runs,
       count(*) FILTER (WHERE status = 'SUCCEEDED') AS succeeded,
       count(*) FILTER (WHERE status = 'FAILED')    AS failed,
       count(*) FILTER (WHERE status = 'SKIPPED')   AS skipped,
       count(*) FILTER (WHERE status = 'REJECTED')  AS rejected,
       round(100.0 * count(*) FILTER (WHERE status IN ('SUCCEEDED', 'SKIPPED'))
             / nullif(count(*) FILTER (WHERE status <> 'RUNNING'), 0), 2) AS success_rate_pct,
       percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
       max(started_at) AS last_run_at
FROM marts.v_etl_runs
GROUP BY run_type
ORDER BY runs DESC
