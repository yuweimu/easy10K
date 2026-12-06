-- Prompt: Select every stock's code, name, and stage from stock_metadata.
-- The stage is stored in the enrollment column.
SELECT
    stock_code,
    stock_name,
    enrollment AS stage
FROM stock_metadata
ORDER BY stock_code;
