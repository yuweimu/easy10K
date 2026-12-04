-- Prompt:
--   fill the other three empty files as their file name says
-- Interpreted scope: select the 10 stocks with the lowest liabilities-to-assets
-- ratio in 2025 annual reports and the lowest 5 in 2024, merging them without
-- duplicate stocks, following the existing net-margin annual selection pattern.

-- Follow-up: include stock names in the saved .txt results for recommendation cards.
-- Names come from stock_metadata; missing metadata falls back to the stock code.
-- Calculation (matches the app's liabilities-to-assets metric):
--   Total liabilities = balance-sheet item 21, stored in yuan.
--   Total assets = balance-sheet item 11, stored in yuan.
--   Debt ratio (%) = total liabilities / total assets * 100.
-- Require both inputs and positive total assets; missing inputs are not zero.
-- Rank unrounded ratios separately for each December 31 reporting date,
-- ASCENDING so the least-indebted companies rank first; break ties by stock code.
-- Merge both qualifying sets without duplicates and show both years' calculations
-- and ranks when available, even if the stock qualified in only the other year.
-- Display amounts and percentages with commas and two truncated decimal places:
--   TO_CHAR(TRUNC(value, 2), pattern): 12345.6789 -> 12,345.67.
-- Formatted values are text; calculations retain full precision and ranks are integers.
WITH annual_debt AS (
    SELECT
        liabilities.stock_code,
        liabilities.reporting_date,
        liabilities.amount AS total_liabilities,
        assets.amount AS total_assets,
        liabilities.amount / assets.amount AS debt_ratio
    FROM balance_sheet_items AS liabilities
    JOIN balance_sheet_items AS assets
        ON assets.stock_code = liabilities.stock_code
       AND assets.reporting_date = liabilities.reporting_date
       AND assets.item_id = 11
    WHERE liabilities.item_id = 21
      AND liabilities.reporting_date IN (DATE '2025-12-31', DATE '2024-12-31')
      AND assets.amount > 0
), ranked AS (
    SELECT
        annual_debt.*,
        ROW_NUMBER() OVER (
            PARTITION BY reporting_date
            ORDER BY debt_ratio ASC, stock_code
        ) AS annual_rank
    FROM annual_debt
), selected_stock_codes AS (
    SELECT DISTINCT stock_code
    FROM ranked
    WHERE (reporting_date = DATE '2025-12-31' AND annual_rank <= 10)
       OR (reporting_date = DATE '2024-12-31' AND annual_rank <= 5)
), display_format AS (
    SELECT 'FM999,999,999,999,999,999,999,999,999,999,990.00' AS numeric_pattern
)
SELECT
    selected.stock_code,
    COALESCE(metadata.stock_name, selected.stock_code) AS stock_name,
    TO_CHAR(TRUNC(annual_2025.total_liabilities, 2), fmt.numeric_pattern) AS total_liabilities_2025,
    TO_CHAR(TRUNC(annual_2025.total_assets, 2), fmt.numeric_pattern) AS total_assets_2025,
    TO_CHAR(TRUNC(annual_2025.debt_ratio * 100, 2), fmt.numeric_pattern) AS debt_ratio_pct_2025,
    annual_2025.annual_rank AS rank_2025,
    TO_CHAR(TRUNC(annual_2024.total_liabilities, 2), fmt.numeric_pattern) AS total_liabilities_2024,
    TO_CHAR(TRUNC(annual_2024.total_assets, 2), fmt.numeric_pattern) AS total_assets_2024,
    TO_CHAR(TRUNC(annual_2024.debt_ratio * 100, 2), fmt.numeric_pattern) AS debt_ratio_pct_2024,
    annual_2024.annual_rank AS rank_2024
FROM selected_stock_codes AS selected
LEFT JOIN stock_metadata AS metadata ON metadata.stock_code = selected.stock_code
CROSS JOIN display_format AS fmt
LEFT JOIN ranked AS annual_2025
    ON annual_2025.stock_code = selected.stock_code
   AND annual_2025.reporting_date = DATE '2025-12-31'
LEFT JOIN ranked AS annual_2024
    ON annual_2024.stock_code = selected.stock_code
   AND annual_2024.reporting_date = DATE '2024-12-31'
ORDER BY selected.stock_code;
