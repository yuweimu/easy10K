-- Prompt:
--   fill the other three empty files as their file name says
-- Interpreted scope: select the 10 stocks with the highest ROE in 2025 annual
-- reports and the top 5 in 2024, merging them without duplicate stocks,
-- following the existing net-margin query's annual selection pattern.

-- Follow-up: include stock names in the saved .txt results for recommendation cards.
-- Names come from stock_metadata; missing metadata falls back to the stock code.
-- Calculation (matches the app's ROE metric; monetary inputs are in yuan):
--   Profit attributable to owners = income-statement item 560201.
--   Equity attributable to owners = balance-sheet item 3110.
--   Average equity = (prior December 31 equity + current December 31 equity) / 2.
--   ROE (%) = profit attributable to owners / average equity * 100.
-- Thus 2024 uses 2023/2024 equity, and 2025 uses 2024/2025 equity.
-- Require all inputs and positive average equity; missing inputs are not zero.
-- Rank unrounded ROE separately for each annual reporting date, descending,
-- breaking ties by stock code. Merge the two qualifying sets without duplicates.
-- Show both years' inputs and ranks when available, even if only one year qualified.
-- Display amounts and percentages with commas and two truncated decimal places:
--   TO_CHAR(TRUNC(value, 2), pattern): 12345.6789 -> 12,345.67.
-- Formatted values are text; calculations retain full precision and ranks are integers.
WITH annual_equity AS (
    SELECT
        profit.stock_code,
        profit.reporting_date,
        profit.amount AS profit_attributable_to_owners,
        prior_equity.amount AS beginning_equity,
        current_equity.amount AS ending_equity,
        (prior_equity.amount + current_equity.amount) / 2 AS average_equity
    FROM income_statement_items AS profit
    JOIN balance_sheet_items AS current_equity
        ON current_equity.stock_code = profit.stock_code
       AND current_equity.reporting_date = profit.reporting_date
       AND current_equity.item_id = 3110
    JOIN balance_sheet_items AS prior_equity
        ON prior_equity.stock_code = profit.stock_code
       AND prior_equity.reporting_date = (profit.reporting_date - INTERVAL '1 year')::date
       AND prior_equity.item_id = 3110
    WHERE profit.item_id = 560201
      AND profit.reporting_date IN (DATE '2025-12-31', DATE '2024-12-31')
      AND (prior_equity.amount + current_equity.amount) / 2 > 0
), annual_roe AS (
    SELECT
        annual_equity.*,
        profit_attributable_to_owners / average_equity AS roe_ratio
    FROM annual_equity
), ranked AS (
    SELECT
        annual_roe.*,
        ROW_NUMBER() OVER (
            PARTITION BY reporting_date
            ORDER BY roe_ratio DESC, stock_code
        ) AS annual_rank
    FROM annual_roe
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
    TO_CHAR(TRUNC(annual_2025.profit_attributable_to_owners, 2), fmt.numeric_pattern) AS parent_net_profit_2025,
    TO_CHAR(TRUNC(annual_2025.beginning_equity, 2), fmt.numeric_pattern) AS beginning_parent_equity_2025,
    TO_CHAR(TRUNC(annual_2025.ending_equity, 2), fmt.numeric_pattern) AS ending_parent_equity_2025,
    TO_CHAR(TRUNC(annual_2025.average_equity, 2), fmt.numeric_pattern) AS average_parent_equity_2025,
    TO_CHAR(TRUNC(annual_2025.roe_ratio * 100, 2), fmt.numeric_pattern) AS roe_pct_2025,
    annual_2025.annual_rank AS rank_2025,
    TO_CHAR(TRUNC(annual_2024.profit_attributable_to_owners, 2), fmt.numeric_pattern) AS parent_net_profit_2024,
    TO_CHAR(TRUNC(annual_2024.beginning_equity, 2), fmt.numeric_pattern) AS beginning_parent_equity_2024,
    TO_CHAR(TRUNC(annual_2024.ending_equity, 2), fmt.numeric_pattern) AS ending_parent_equity_2024,
    TO_CHAR(TRUNC(annual_2024.average_equity, 2), fmt.numeric_pattern) AS average_parent_equity_2024,
    TO_CHAR(TRUNC(annual_2024.roe_ratio * 100, 2), fmt.numeric_pattern) AS roe_pct_2024,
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
