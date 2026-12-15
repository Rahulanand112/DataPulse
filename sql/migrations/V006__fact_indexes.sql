-- =============================================================================
-- V006 - Fact table access paths
-- =============================================================================
-- Each index is justified by a workload measured in benchmarks/ (see
-- docs/PERFORMANCE_BENCHMARKS.md). PostgreSQL does not index foreign keys
-- automatically.

-- Loader: order-level re-allocation of shipping and status updates touch all
-- lines of an order.
CREATE INDEX ix_fact_sales_order ON warehouse.fact_sales (order_id);

-- Date-range reporting. INCLUDE columns make the common "revenue for a date
-- range" aggregate answerable with an index-only scan.
CREATE INDEX ix_fact_sales_date ON warehouse.fact_sales (order_date_key)
    INCLUDE (status_code, net_sales_amount, gross_profit_amount, quantity);

-- Customer transaction history and SCD re-keying.
CREATE INDEX ix_fact_sales_customer ON warehouse.fact_sales (customer_key);

-- Product drill-downs and SCD re-keying.
CREATE INDEX ix_fact_sales_product ON warehouse.fact_sales (product_key);
