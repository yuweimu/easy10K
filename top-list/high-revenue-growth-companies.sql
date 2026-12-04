-- Prompt:
--   fill the other three empty files as their file name says
-- Interpreted scope: select the top 10 stocks by average revenue growth in
-- 2024 and 2025, with revenue above 100m yuan in each of 2023, 2024, and 2025,
-- following the existing earnings-growth query's three-year minimum pattern.

-- Follow-up: include stock names in the saved .txt results for recommendation cards.
-- Names come from stock_metadata; missing metadata falls back to the stock code.
-- Calculation (matches the app's revenue-growth metric):
--   Revenue = income-statement item 4101, stored in yuan.
--   Growth 2024 = (revenue 2024 - revenue 2023) / revenue 2023.
--   Growth 2025 = (revenue 2025 - revenue 2024) / revenue 2024.
--   Average growth (%) = (growth 2024 + growth 2025) / 2 * 100.
-- Require all three annual reports and revenue strictly above 100,000,000 yuan
-- in EACH year before ranking; missing years are excluded, not filled with zero.
-- Rank the unrounded arithmetic mean descending, breaking ties by stock code.
-- Display amounts and percentages with commas and two truncated decimal places:
--   TO_CHAR(TRUNC(value, 2), pattern): 12345.6789 -> 12,345.67.
-- Formatted values are text; calculations retain full precision and ranks are integers.
WITH eligible_revenue AS (
    SELECT
        revenue_2023.stock_code,
        revenue_2023.amount AS revenue_2023,
        revenue_2024.amount AS revenue_2024,
        revenue_2025.amount AS revenue_2025
    FROM income_statement_items AS revenue_2023
    JOIN income_statement_items AS revenue_2024
        ON revenue_2024.stock_code = revenue_2023.stock_code
       AND revenue_2024.reporting_date = DATE '2024-12-31'
       AND revenue_2024.item_id = 4101
    JOIN income_statement_items AS revenue_2025
        ON revenue_2025.stock_code = revenue_2023.stock_code
       AND revenue_2025.reporting_date = DATE '2025-12-31'
       AND revenue_2025.item_id = 4101
    WHERE revenue_2023.reporting_date = DATE '2023-12-31'
      AND revenue_2023.item_id = 4101
      AND revenue_2023.amount > 100000000
      AND revenue_2024.amount > 100000000
      AND revenue_2025.amount > 100000000
), annual_growth AS (
    SELECT
        eligible_revenue.*,
        (revenue_2024 - revenue_2023) / revenue_2023 AS growth_2024,
        (revenue_2025 - revenue_2024) / revenue_2024 AS growth_2025
    FROM eligible_revenue
), average_growth AS (
    SELECT
        annual_growth.*,
        (growth_2024 + growth_2025) / 2 AS average_growth_ratio
    FROM annual_growth
), ranked AS (
    SELECT
        average_growth.*,
        ROW_NUMBER() OVER (
            ORDER BY average_growth_ratio DESC, stock_code
        ) AS growth_rank
    FROM average_growth
), display_format AS (
    SELECT 'FM999,999,999,999,999,999,999,999,999,999,990.00' AS numeric_pattern
)
SELECT
    ranked.growth_rank,
    ranked.stock_code,
    COALESCE(metadata.stock_name, ranked.stock_code) AS stock_name,
    TO_CHAR(TRUNC(ranked.revenue_2023, 2), fmt.numeric_pattern) AS revenue_2023,
    TO_CHAR(TRUNC(ranked.revenue_2024, 2), fmt.numeric_pattern) AS revenue_2024,
    TO_CHAR(TRUNC(ranked.revenue_2025, 2), fmt.numeric_pattern) AS revenue_2025,
    TO_CHAR(TRUNC(ranked.growth_2024 * 100, 2), fmt.numeric_pattern) AS revenue_growth_pct_2024,
    TO_CHAR(TRUNC(ranked.growth_2025 * 100, 2), fmt.numeric_pattern) AS revenue_growth_pct_2025,
    TO_CHAR(TRUNC(ranked.average_growth_ratio * 100, 2), fmt.numeric_pattern) AS average_revenue_growth_pct
FROM ranked
LEFT JOIN stock_metadata AS metadata ON metadata.stock_code = ranked.stock_code
CROSS JOIN display_format AS fmt
WHERE ranked.growth_rank <= 10
ORDER BY ranked.growth_rank;
