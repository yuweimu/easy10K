-- Original prompt:
--   the sql to select top 10 stock_codes with the highest 
--   average earnings growth in 2024 and 2025 annual reports,
--   and the earning in 2023, 2024, and 2025 must all bigger
--   than 100m yuan.

-- Follow-up: include stock names in the saved .txt results for recommendation cards.
-- Names come from stock_metadata; missing metadata falls back to the stock code.
-- Calculation (matches the app's net-profit growth metric):
--   Earnings = income-statement item 56 (net profit), stored in yuan.
--   Growth 2024 = (earnings 2024 - earnings 2023) / earnings 2023.
--   Growth 2025 = (earnings 2025 - earnings 2024) / earnings 2024.
--   Average growth (%) = (growth 2024 + growth 2025) / 2 * 100.
-- Require all three annual reports and earnings strictly above 100,000,000 yuan
-- in EACH of 2023, 2024, and 2025 before ranking companies.
-- Select the top 10 by the arithmetic mean of the two unrounded growth rates;
-- break ties by stock code. Missing years are excluded, not treated as zero.
-- Display amounts and percentages as TO_CHAR(TRUNC(value, 2), pattern):
--   12345.6789 -> 12,345.67; -12345.6789 -> -12,345.67.
-- Formatting produces text only in the final output; calculations and rankings
-- retain full precision. Stock codes and integer ranks keep their original types.
WITH eligible_earnings AS (
    SELECT
        profit_2023.stock_code,
        profit_2023.amount AS earnings_2023,
        profit_2024.amount AS earnings_2024,
        profit_2025.amount AS earnings_2025
    FROM income_statement_items AS profit_2023
    JOIN income_statement_items AS profit_2024
        ON profit_2024.stock_code = profit_2023.stock_code
       AND profit_2024.reporting_date = DATE '2024-12-31'
       AND profit_2024.item_id = 56
    JOIN income_statement_items AS profit_2025
        ON profit_2025.stock_code = profit_2023.stock_code
       AND profit_2025.reporting_date = DATE '2025-12-31'
       AND profit_2025.item_id = 56
    WHERE profit_2023.reporting_date = DATE '2023-12-31'
      AND profit_2023.item_id = 56
      AND profit_2023.amount > 100000000
      AND profit_2024.amount > 100000000
      AND profit_2025.amount > 100000000
), annual_growth AS (
    SELECT
        eligible_earnings.*,
        (earnings_2024 - earnings_2023) / earnings_2023 AS growth_2024,
        (earnings_2025 - earnings_2024) / earnings_2024 AS growth_2025
    FROM eligible_earnings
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
    TO_CHAR(TRUNC(ranked.earnings_2023, 2), fmt.numeric_pattern) AS earnings_2023,
    TO_CHAR(TRUNC(ranked.earnings_2024, 2), fmt.numeric_pattern) AS earnings_2024,
    TO_CHAR(TRUNC(ranked.earnings_2025, 2), fmt.numeric_pattern) AS earnings_2025,
    TO_CHAR(TRUNC(ranked.growth_2024 * 100, 2), fmt.numeric_pattern) AS earnings_growth_pct_2024,
    TO_CHAR(TRUNC(ranked.growth_2025 * 100, 2), fmt.numeric_pattern) AS earnings_growth_pct_2025,
    TO_CHAR(TRUNC(ranked.average_growth_ratio * 100, 2), fmt.numeric_pattern) AS average_earnings_growth_pct
FROM ranked
LEFT JOIN stock_metadata AS metadata ON metadata.stock_code = ranked.stock_code
CROSS JOIN display_format AS fmt
WHERE ranked.growth_rank <= 10
ORDER BY ranked.growth_rank;
