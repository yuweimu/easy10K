-- Prompt:
--   the sql to select top 10 stock_codes with the highest
--   free-cash-flow ratio in 2025 annual reports, and top 5
--   in 2024 annual reports, merging them together.

-- Follow-up: include stock names in the saved .txt results for recommendation cards.
-- Names come from stock_metadata; missing metadata falls back to the stock code.
-- Calculation (matches the ratio-analysis page; monetary inputs are in yuan):
--   Operating cash flow = cash-flow item 81.
--   Long-term asset payments = cash-flow item 820201, using its stored sign.
--   Revenue = income-statement item 4101.
--   Free cash flow = operating cash flow - long-term asset payments.
--   Free cash flow ratio (%) = free cash flow / revenue * 100.
-- Require all three inputs and positive revenue; do not fill missing inputs with zero.
-- Rank unrounded ratios separately for each December 31 reporting date.
-- Break ties by stock code to select at most 10 stocks for 2025 and 5 for 2024.
-- Merge both selections without duplicate stocks, showing each year's calculation
-- and rank when available, even if the stock qualified in only the other year.
-- Display amounts and percentages as TO_CHAR(TRUNC(value, 2), pattern):
--   12345.6789 -> 12,345.67; -12345.6789 -> -12,345.67.
-- Formatting produces text only in the final output; calculations and ranks retain
-- full precision. Stock codes and integer ranks keep their original types.
WITH annual_free_cash_flow AS (
    SELECT
        operating_cash.stock_code,
        operating_cash.reporting_date,
        operating_cash.amount AS operating_cash_flow,
        asset_payments.amount AS long_term_asset_payments,
        revenue.amount AS revenue,
        operating_cash.amount - asset_payments.amount AS free_cash_flow,
        (operating_cash.amount - asset_payments.amount)
            / revenue.amount AS free_cash_flow_ratio
    FROM cash_flow_statement_items AS operating_cash
    JOIN cash_flow_statement_items AS asset_payments
        ON asset_payments.stock_code = operating_cash.stock_code
       AND asset_payments.reporting_date = operating_cash.reporting_date
       AND asset_payments.item_id = 820201
    JOIN income_statement_items AS revenue
        ON revenue.stock_code = operating_cash.stock_code
       AND revenue.reporting_date = operating_cash.reporting_date
       AND revenue.item_id = 4101
    WHERE operating_cash.item_id = 81
      AND operating_cash.reporting_date IN (DATE '2025-12-31', DATE '2024-12-31')
      AND revenue.amount > 0
), ranked AS (
    SELECT
        annual_free_cash_flow.*,
        ROW_NUMBER() OVER (
            PARTITION BY reporting_date
            ORDER BY free_cash_flow_ratio DESC, stock_code
        ) AS annual_rank
    FROM annual_free_cash_flow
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
    TO_CHAR(TRUNC(annual_2025.operating_cash_flow, 2), fmt.numeric_pattern) AS operating_cash_flow_2025,
    TO_CHAR(TRUNC(annual_2025.long_term_asset_payments, 2), fmt.numeric_pattern) AS long_term_asset_payments_2025,
    TO_CHAR(TRUNC(annual_2025.revenue, 2), fmt.numeric_pattern) AS revenue_2025,
    TO_CHAR(TRUNC(annual_2025.free_cash_flow, 2), fmt.numeric_pattern) AS free_cash_flow_2025,
    TO_CHAR(TRUNC(annual_2025.free_cash_flow_ratio * 100, 2), fmt.numeric_pattern) AS free_cash_flow_ratio_pct_2025,
    annual_2025.annual_rank AS rank_2025,
    TO_CHAR(TRUNC(annual_2024.operating_cash_flow, 2), fmt.numeric_pattern) AS operating_cash_flow_2024,
    TO_CHAR(TRUNC(annual_2024.long_term_asset_payments, 2), fmt.numeric_pattern) AS long_term_asset_payments_2024,
    TO_CHAR(TRUNC(annual_2024.revenue, 2), fmt.numeric_pattern) AS revenue_2024,
    TO_CHAR(TRUNC(annual_2024.free_cash_flow, 2), fmt.numeric_pattern) AS free_cash_flow_2024,
    TO_CHAR(TRUNC(annual_2024.free_cash_flow_ratio * 100, 2), fmt.numeric_pattern) AS free_cash_flow_ratio_pct_2024,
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
