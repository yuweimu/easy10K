-- Prompt:
--   Make sure home page loading does not involve any database queries.
-- Export the complete searchable stock directory once, then read its .txt
-- snapshot on the home page. This query is run only when refreshing the file.
-- Keep the existing search scope: six-digit stocks with balance-sheet data.
-- No financial calculations or ranking are performed here.
SELECT
    stocks.stock_code,
    COALESCE(metadata.stock_name, stocks.stock_code) AS stock_name
FROM (
    SELECT DISTINCT stock_code
    FROM balance_sheet_items
    WHERE stock_code ~ '^[0-9]{6}$'
) AS stocks
LEFT JOIN stock_metadata AS metadata ON metadata.stock_code = stocks.stock_code
ORDER BY stocks.stock_code;
