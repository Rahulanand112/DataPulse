-- =============================================================================
-- Catalogue documentation (COMMENT ON). docs/DATA_DICTIONARY.md is generated from
-- these comments by scripts/generate_docs.py, so the dictionary cannot drift from
-- the real schema.
-- =============================================================================

-- ------------------------------------------------------------------ schemas
COMMENT ON SCHEMA raw IS 'Landing zone: source rows exactly as received (all text) plus batch, file and line lineage.';
COMMENT ON SCHEMA staging IS 'Validated, typed latest state per business key; one row per key; rejects go to ops.';
COMMENT ON SCHEMA warehouse IS 'Dimensional model: conformed dimensions (SCD1/SCD2) and the order-item sales fact.';
COMMENT ON SCHEMA marts IS 'Presentation layer read by BI: views, materialized views and parameterised metric functions.';
COMMENT ON SCHEMA ops IS 'Pipeline metadata: batch manifests, runs, steps, entity statistics, rejects, data-quality results.';

-- ------------------------------------------------------------------ warehouse.fact_sales
COMMENT ON TABLE warehouse.fact_sales IS 'Sales fact. GRAIN: one row per source order item (order_item_id). Facts reference the dimension versions valid at order_ts.';
COMMENT ON COLUMN warehouse.fact_sales.sales_key IS 'Surrogate key of the fact row.';
COMMENT ON COLUMN warehouse.fact_sales.order_id IS 'Source order identifier (degenerate dimension); an order has one or more items.';
COMMENT ON COLUMN warehouse.fact_sales.order_item_id IS 'Source order-item identifier; unique, guarantees one fact per item (idempotent upsert key).';
COMMENT ON COLUMN warehouse.fact_sales.customer_key IS 'FK to the dim_customer version valid at order_ts (point-in-time lookup).';
COMMENT ON COLUMN warehouse.fact_sales.product_key IS 'FK to the dim_product version valid at order_ts (historical price and cost).';
COMMENT ON COLUMN warehouse.fact_sales.region_key IS 'FK to dim_region of the shipping state.';
COMMENT ON COLUMN warehouse.fact_sales.channel_key IS 'FK to dim_channel through which the order was placed.';
COMMENT ON COLUMN warehouse.fact_sales.order_date_key IS 'FK to dim_date: order date in business time (Asia/Kolkata), YYYYMMDD.';
COMMENT ON COLUMN warehouse.fact_sales.order_ts IS 'Business event timestamp of the order (timestamptz); drives SCD2 version selection.';
COMMENT ON COLUMN warehouse.fact_sales.status_code IS 'Current order status (FK dim_order_status); revenue recognition depends on it.';
COMMENT ON COLUMN warehouse.fact_sales.quantity IS 'Units ordered; CHECK > 0.';
COMMENT ON COLUMN warehouse.fact_sales.unit_sale_price IS 'Actual unit selling price in INR (may differ from list price).';
COMMENT ON COLUMN warehouse.fact_sales.discount_amount IS 'Line discount in INR; CHECK 0 <= discount <= gross sales.';
COMMENT ON COLUMN warehouse.fact_sales.gross_sales_amount IS 'quantity * unit_sale_price, INR.';
COMMENT ON COLUMN warehouse.fact_sales.cogs_amount IS 'Cost of goods sold: quantity * historical unit_cost, INR.';
COMMENT ON COLUMN warehouse.fact_sales.gross_profit_amount IS 'net_sales_amount - cogs_amount, INR (can be negative).';
COMMENT ON COLUMN warehouse.fact_sales.allocated_shipping_amount IS 'Order shipping fee allocated pro rata to gross sales (remainder to largest line). Not part of revenue; sums exactly to the order fee.';
COMMENT ON COLUMN warehouse.fact_sales.source_updated_at IS 'Latest source updated_at of the order or item that produced this row.';
COMMENT ON COLUMN warehouse.fact_sales.ingested_at IS 'When the batch that last changed this row was ingested.';
COMMENT ON COLUMN warehouse.fact_sales.batch_id IS 'Batch that last inserted or updated this row.';
COMMENT ON COLUMN warehouse.fact_sales.first_batch_id IS 'Batch that first inserted this row (lineage).';
COMMENT ON COLUMN warehouse.fact_sales.dw_inserted_at IS 'Warehouse insert timestamp.';
COMMENT ON COLUMN warehouse.fact_sales.dw_updated_at IS 'Warehouse last-update timestamp.';

-- ------------------------------------------------------------------ warehouse.dim_customer
COMMENT ON COLUMN warehouse.dim_customer.customer_key IS 'Surrogate key; one per customer version.';
COMMENT ON COLUMN warehouse.dim_customer.customer_id IS 'Business (source) customer identifier.';
COMMENT ON COLUMN warehouse.dim_customer.full_name IS 'SCD1: corrected in place on every version. Synthetic.';
COMMENT ON COLUMN warehouse.dim_customer.email IS 'SCD1: corrected in place on every version. Synthetic (example.com).';
COMMENT ON COLUMN warehouse.dim_customer.segment IS 'SCD2: Standard / Premium / Business. A change opens a new version.';
COMMENT ON COLUMN warehouse.dim_customer.city IS 'SCD2: city of residence.';
COMMENT ON COLUMN warehouse.dim_customer.state_code IS 'SCD2: state of residence.';
COMMENT ON COLUMN warehouse.dim_customer.region_name IS 'SCD2 (derived from state_code).';
COMMENT ON COLUMN warehouse.dim_customer.registration_date IS 'SCD1: registration date; version 1 starts at its IST midnight.';
COMMENT ON COLUMN warehouse.dim_customer.effective_from IS 'Version validity start (inclusive).';
COMMENT ON COLUMN warehouse.dim_customer.effective_to IS 'Version validity end (exclusive); 9999-12-31 for the open current version.';
COMMENT ON COLUMN warehouse.dim_customer.is_current IS 'True for exactly one version per customer_id (partial unique index).';
COMMENT ON COLUMN warehouse.dim_customer.version IS 'Version number 1..n per customer_id.';
COMMENT ON COLUMN warehouse.dim_customer.scd2_hash IS 'md5 of the Type-2 attributes; change detection.';
COMMENT ON COLUMN warehouse.dim_customer.source_updated_at IS 'Source updated_at that produced the version.';
COMMENT ON COLUMN warehouse.dim_customer.batch_id IS 'Batch that created the version.';

-- ------------------------------------------------------------------ warehouse.dim_product
COMMENT ON COLUMN warehouse.dim_product.product_key IS 'Surrogate key; one per product version.';
COMMENT ON COLUMN warehouse.dim_product.product_id IS 'Business (source) product identifier.';
COMMENT ON COLUMN warehouse.dim_product.product_name IS 'SCD1: corrected in place on every version.';
COMMENT ON COLUMN warehouse.dim_product.category_id IS 'SCD2: leaf category of the product.';
COMMENT ON COLUMN warehouse.dim_product.category_name IS 'Denormalised category name (SCD1 propagation from dim_category).';
COMMENT ON COLUMN warehouse.dim_product.department_name IS 'Top-level category (department), denormalised.';
COMMENT ON COLUMN warehouse.dim_product.category_path IS 'Full path of the category in the hierarchy.';
COMMENT ON COLUMN warehouse.dim_product.supplier_id IS 'SCD2: supplying company (synthetic).';
COMMENT ON COLUMN warehouse.dim_product.supplier_name IS 'Supplier name (SCD1 propagation).';
COMMENT ON COLUMN warehouse.dim_product.supplier_country IS 'Supplier country (SCD1 propagation).';
COMMENT ON COLUMN warehouse.dim_product.unit_cost IS 'SCD2: unit cost in INR valid for this version; used for historical COGS.';
COMMENT ON COLUMN warehouse.dim_product.list_price IS 'SCD2: list price in INR valid for this version.';
COMMENT ON COLUMN warehouse.dim_product.effective_from IS 'Version validity start (inclusive); version 1 starts at product creation.';
COMMENT ON COLUMN warehouse.dim_product.effective_to IS 'Version validity end (exclusive); 9999-12-31 when current.';
COMMENT ON COLUMN warehouse.dim_product.is_current IS 'True for exactly one version per product_id.';
COMMENT ON COLUMN warehouse.dim_product.version IS 'Version number 1..n per product_id.';
COMMENT ON COLUMN warehouse.dim_product.scd2_hash IS 'md5 of the Type-2 attributes (price, cost, category, supplier).';
COMMENT ON COLUMN warehouse.dim_product.source_updated_at IS 'Source updated_at that produced the version.';
COMMENT ON COLUMN warehouse.dim_product.batch_id IS 'Batch that created the version.';

-- ------------------------------------------------------------------ other dimensions
COMMENT ON COLUMN warehouse.dim_date.date_key IS 'Smart key YYYYMMDD.';
COMMENT ON COLUMN warehouse.dim_date.full_date IS 'Calendar date.';
COMMENT ON COLUMN warehouse.dim_date.day_of_week IS 'ISO day of week, 1 = Monday.';
COMMENT ON COLUMN warehouse.dim_date.is_weekend IS 'Saturday or Sunday.';
COMMENT ON COLUMN warehouse.dim_date.iso_week IS 'ISO week number.';
COMMENT ON COLUMN warehouse.dim_date.week_start_date IS 'Monday of the ISO week.';
COMMENT ON COLUMN warehouse.dim_date.month_start IS 'First day of the month (grouping key).';
COMMENT ON COLUMN warehouse.dim_date.fiscal_year IS 'Indian fiscal year (April-March), labelled by the starting year.';
COMMENT ON COLUMN warehouse.dim_date.fiscal_quarter IS 'Quarter of the Indian fiscal year (Q1 = Apr-Jun).';
COMMENT ON COLUMN warehouse.dim_region.region_key IS 'Surrogate key.';
COMMENT ON COLUMN warehouse.dim_region.state_code IS 'Business key: Indian state/UT code.';
COMMENT ON COLUMN warehouse.dim_region.region_name IS 'Sales region (North, South, East, West, Central, Northeast). SCD1.';
COMMENT ON COLUMN warehouse.dim_channel.channel_key IS 'Surrogate key.';
COMMENT ON COLUMN warehouse.dim_channel.channel_code IS 'Business key (APP, WEB, MKT, STORE, CALL).';
COMMENT ON COLUMN warehouse.dim_channel.channel_category IS 'Online / Marketplace / Offline. SCD1.';
COMMENT ON COLUMN warehouse.dim_category.level IS 'Depth in the hierarchy; 1 = department.';
COMMENT ON COLUMN warehouse.dim_category.category_path IS 'Path from department to this category, built with a recursive CTE.';
COMMENT ON COLUMN warehouse.dim_category.is_leaf IS 'True when no category has this one as parent.';
COMMENT ON COLUMN warehouse.dim_order_status.is_recognized_revenue IS 'Revenue policy: only DELIVERED lines count as recognized revenue.';
COMMENT ON COLUMN warehouse.dim_order_status.is_terminal IS 'Status cannot change any more (DELIVERED may still become REFUNDED).';

-- ------------------------------------------------------------------ ops
COMMENT ON TABLE ops.batch_manifest IS 'One row per received batch: identity (batch_id + content checksum), counts and publication status.';
COMMENT ON COLUMN ops.batch_manifest.content_checksum IS 'sha256 over the per-file sha256 values; a reused batch_id with a different checksum is rejected.';
COMMENT ON COLUMN ops.batch_manifest.status IS 'INGESTED (raw loaded), PUBLISHED (warehouse committed) or FAILED (publish rolled back).';
COMMENT ON TABLE ops.etl_run IS 'Every pipeline execution (LOAD, QUALITY, REFRESH, RESET). Written on an autocommit connection so failures survive rollbacks.';
COMMENT ON COLUMN ops.etl_run.status IS 'RUNNING, SUCCEEDED, FAILED, SKIPPED (idempotent replay) or REJECTED (conflict, lock, ordering, invalid batch).';
COMMENT ON COLUMN ops.etl_run.rows_inserted IS 'Fact rows inserted by the run.';
COMMENT ON COLUMN ops.etl_run.rows_updated IS 'Fact rows updated by the run (status changes, corrections, SCD2 re-keying).';
COMMENT ON TABLE ops.etl_step_log IS 'Per-step timing, row counts and details for each run.';
COMMENT ON TABLE ops.batch_entity_stats IS 'Per-entity received/valid/rejected/duplicate/inserted/updated/unchanged counts per run.';
COMMENT ON TABLE ops.rejected_record IS 'Quarantine: rejected source records with category, reason and the original values.';
COMMENT ON COLUMN ops.rejected_record.error_category IS 'Fixed taxonomy (MISSING_REQUIRED_FIELD, DUPLICATE, MISSING_FOREIGN_KEY, ...).';
COMMENT ON COLUMN ops.rejected_record.original_record IS 'Original raw values as jsonb (dashboards show a PII-redacted view).';
COMMENT ON TABLE ops.dq_check IS 'Data-quality check catalogue; check_sql returns (violations, diagnostics) for batch $1.';
COMMENT ON TABLE ops.dq_result IS 'Result of every check execution per run; CRITICAL failures block publication.';
COMMENT ON TABLE ops.mview_refresh_log IS 'Materialized view refreshes with duration and row count (freshness evidence).';
COMMENT ON TABLE ops.schema_migration IS 'Applied versioned and repeatable SQL migrations with checksums.';

-- ------------------------------------------------------------------ staging / raw (table level)
COMMENT ON TABLE staging.customers IS 'Latest valid version of each customer; row_hash detects unchanged re-deliveries.';
COMMENT ON TABLE staging.products IS 'Latest valid version of each product.';
COMMENT ON TABLE staging.orders IS 'Latest valid version of each order (status changes overwrite older versions).';
COMMENT ON TABLE staging.order_items IS 'Latest valid version of each order item.';
COMMENT ON TABLE staging.regions IS 'Validated state/region reference data.';
COMMENT ON TABLE staging.channels IS 'Validated sales channel reference data.';
COMMENT ON TABLE staging.categories IS 'Validated category hierarchy (adjacency list).';
COMMENT ON TABLE staging.suppliers IS 'Validated supplier reference data.';
COMMENT ON TABLE raw.customers IS 'Customer rows as received (text), with batch_id, source_file and source_row_number lineage.';
COMMENT ON TABLE raw.products IS 'Product rows as received (text).';
COMMENT ON TABLE raw.orders IS 'Order rows as received (text).';
COMMENT ON TABLE raw.order_items IS 'Order-item rows as received (text).';
COMMENT ON TABLE raw.regions IS 'Region rows as received (text).';
COMMENT ON TABLE raw.channels IS 'Channel rows as received (text).';
COMMENT ON TABLE raw.categories IS 'Category rows as received (text).';
COMMENT ON TABLE raw.suppliers IS 'Supplier rows as received (text).';
