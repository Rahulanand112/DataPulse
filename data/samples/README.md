# Sample excerpts

The first 10 data rows of each file in `data/generated/standard/batch_001`, produced by
`datapulse generate --profile standard --seed 42`. They are committed only to show the source format. They are
**synthetic** and not loadable as a batch, because there is no manifest and they are truncated. Generate full
batches with `datapulse generate`.

| file | business key | notes |
|---|---|---|
| `regions.csv` | state_code | Indian states/UTs → sales region |
| `channels.csv` | channel_code | channel and channel category |
| `categories.csv` | category_id | adjacency list (`parent_category_id`) |
| `suppliers.csv` | supplier_id | fictional supplier names |
| `customers.csv` | customer_id | segment, city and state change over time (SCD2 source) |
| `products.csv` | product_id | list price and unit cost in INR, changed in later batches |
| `orders.csv` | order_id | `order_ts` with +05:30 offset, status, shipping fee |
| `order_items.csv` | order_item_id | quantity, unit price, discount (INR, two decimals) |
