-- name: category_tree_rollup
-- title: Revenue rolled up through the category hierarchy
-- category: product
-- objective: Aggregate leaf-category revenue to every ancestor level (department, sub-department, leaf).
-- techniques: recursive CTE walking each category up to all its ancestors, then GROUP BY ancestor
-- params: (none)
-- outputs: category_id, category_path, level, descendant_categories, recognized_revenue, units_sold, share_of_parent_pct
WITH RECURSIVE ancestry AS (
    -- anchor: every category is its own ancestor
    SELECT category_id AS descendant_id, category_id AS ancestor_id, parent_category_id
    FROM marts.v_category_hierarchy
    UNION ALL
    -- step: climb one level from the current ancestor to its parent
    SELECT a.descendant_id, h.category_id, h.parent_category_id
    FROM ancestry a
    JOIN marts.v_category_hierarchy h ON h.category_id = a.parent_category_id
), rolled AS (
    SELECT a.ancestor_id, count(*) - 1 AS descendant_categories,
           sum(d.direct_recognized_revenue) AS recognized_revenue, sum(d.direct_units_sold) AS units_sold
    FROM ancestry a
    JOIN marts.v_category_hierarchy d ON d.category_id = a.descendant_id
    GROUP BY a.ancestor_id
)
SELECT h.category_id, h.category_path, h.level, r.descendant_categories, r.recognized_revenue, r.units_sold,
       round(100 * r.recognized_revenue / nullif(pr.recognized_revenue, 0), 2) AS share_of_parent_pct
FROM rolled r
JOIN marts.v_category_hierarchy h ON h.category_id = r.ancestor_id
LEFT JOIN rolled pr ON pr.ancestor_id = h.parent_category_id
ORDER BY h.category_path
