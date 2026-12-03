-- Prompt:
--   Collect all stock codes from the six recommendation .txt files, export their
--   most recent ten annual reports, and load the snapshot on the home page with
--   a random company and a "换一个" button.
--
-- Stock universe: deduplicated from the six *-companies.txt files beside this SQL.
-- The VALUES list captures those saved selections; this query does not re-screen.
-- Reporting periods: December 31 only, newest ten available dates per stock.
-- Stocks with fewer than ten annual reports retain all available annual dates.
--
-- Calculation (all source amounts are in yuan):
--   Revenue = income-statement item 4101.
--   Net profit = income-statement item 56.
--   Operating cash flow = cash-flow item 81.
--   Long-term asset purchases = cash-flow item 820201, using its stored sign.
--   Free cash flow = operating cash flow - long-term asset purchases.
--   YoY (%) = (current amount - prior-year amount) / prior-year amount * 100.
-- YoY requires the immediately preceding calendar year and a nonzero denominator.
-- Compute growth before selecting the newest ten dates, so the oldest displayed
-- report can use its prior year's data when available. Missing inputs stay NULL.
-- Names come from stock_metadata, falling back to the stock code.
-- Format only the final projection: commas and two truncated decimals.
-- Calculations retain full precision; no missing amount is filled with zero.
WITH selected_stock_codes(stock_code) AS (
    VALUES
        ('000568'),
        ('000657'),
        ('000858'),
        ('002027'),
        ('002074'),
        ('002884'),
        ('300308'),
        ('300770'),
        ('301061'),
        ('301318'),
        ('600066'),
        ('600276'),
        ('600519'),
        ('600660'),
        ('600900'),
        ('601138'),
        ('601899'),
        ('603259'),
        ('603444'),
        ('603986'),
        ('605499'),
        ('605599'),
        ('688008'),
        ('688012'),
        ('688188'),
        ('688322'),
        ('688330'),
        ('688334'),
        ('688498'),
        ('688578'),
        ('688581')
), annual_income AS (
    SELECT
        income.stock_code,
        income.reporting_date,
        MAX(income.amount) FILTER (WHERE income.item_id = 4101) AS revenue,
        MAX(income.amount) FILTER (WHERE income.item_id = 56) AS net_profit
    FROM income_statement_items AS income
    JOIN selected_stock_codes AS selected USING (stock_code)
    WHERE income.item_id IN (4101, 56)
      AND EXTRACT(MONTH FROM income.reporting_date) = 12
      AND EXTRACT(DAY FROM income.reporting_date) = 31
    GROUP BY income.stock_code, income.reporting_date
), annual_cash_flow AS (
    SELECT
        cash.stock_code,
        cash.reporting_date,
        MAX(cash.amount) FILTER (WHERE cash.item_id = 81) AS operating_cash_flow,
        MAX(cash.amount) FILTER (WHERE cash.item_id = 820201) AS long_term_asset_payments
    FROM cash_flow_statement_items AS cash
    JOIN selected_stock_codes AS selected USING (stock_code)
    WHERE cash.item_id IN (81, 820201)
      AND EXTRACT(MONTH FROM cash.reporting_date) = 12
      AND EXTRACT(DAY FROM cash.reporting_date) = 31
    GROUP BY cash.stock_code, cash.reporting_date
), annual_metrics AS (
    SELECT
        COALESCE(income.stock_code, cash.stock_code) AS stock_code,
        COALESCE(income.reporting_date, cash.reporting_date) AS reporting_date,
        income.revenue,
        income.net_profit,
        cash.operating_cash_flow,
        cash.long_term_asset_payments,
        cash.operating_cash_flow - cash.long_term_asset_payments AS free_cash_flow
    FROM annual_income AS income
    FULL JOIN annual_cash_flow AS cash USING (stock_code, reporting_date)
), annual_history AS (
    SELECT
        annual_metrics.*,
        LAG(reporting_date) OVER annual AS prior_reporting_date,
        LAG(revenue) OVER annual AS prior_revenue,
        LAG(net_profit) OVER annual AS prior_net_profit,
        LAG(operating_cash_flow) OVER annual AS prior_operating_cash_flow,
        LAG(free_cash_flow) OVER annual AS prior_free_cash_flow,
        ROW_NUMBER() OVER (
            PARTITION BY stock_code ORDER BY reporting_date DESC
        ) AS annual_report_rank
    FROM annual_metrics
    WINDOW annual AS (PARTITION BY stock_code ORDER BY reporting_date)
), annual_growth AS (
    SELECT
        annual_history.*,
        CASE WHEN prior_reporting_date = (reporting_date - INTERVAL '1 year')::date
            THEN (revenue - prior_revenue) / NULLIF(prior_revenue, 0) * 100
        END AS revenue_growth_pct,
        CASE WHEN prior_reporting_date = (reporting_date - INTERVAL '1 year')::date
            THEN (net_profit - prior_net_profit) / NULLIF(prior_net_profit, 0) * 100
        END AS net_profit_growth_pct,
        CASE WHEN prior_reporting_date = (reporting_date - INTERVAL '1 year')::date
            THEN (operating_cash_flow - prior_operating_cash_flow)
                / NULLIF(prior_operating_cash_flow, 0) * 100
        END AS operating_cash_flow_growth_pct,
        CASE WHEN prior_reporting_date = (reporting_date - INTERVAL '1 year')::date
            THEN (free_cash_flow - prior_free_cash_flow) / NULLIF(prior_free_cash_flow, 0) * 100
        END AS free_cash_flow_growth_pct
    FROM annual_history
), display_format AS (
    SELECT 'FM999,999,999,999,999,999,999,999,999,999,990.00' AS numeric_pattern
)
SELECT
    annual.stock_code,
    COALESCE(metadata.stock_name, annual.stock_code) AS stock_name,
    annual.reporting_date,
    TO_CHAR(TRUNC(annual.revenue, 2), fmt.numeric_pattern) AS revenue,
    TO_CHAR(TRUNC(annual.net_profit, 2), fmt.numeric_pattern) AS net_profit,
    TO_CHAR(TRUNC(annual.operating_cash_flow, 2), fmt.numeric_pattern) AS operating_cash_flow,
    TO_CHAR(TRUNC(annual.long_term_asset_payments, 2), fmt.numeric_pattern) AS long_term_asset_payments,
    TO_CHAR(TRUNC(annual.free_cash_flow, 2), fmt.numeric_pattern) AS free_cash_flow,
    TO_CHAR(TRUNC(annual.revenue_growth_pct, 2), fmt.numeric_pattern) AS revenue_growth_pct,
    TO_CHAR(TRUNC(annual.net_profit_growth_pct, 2), fmt.numeric_pattern) AS net_profit_growth_pct,
    TO_CHAR(TRUNC(annual.operating_cash_flow_growth_pct, 2), fmt.numeric_pattern) AS operating_cash_flow_growth_pct,
    TO_CHAR(TRUNC(annual.free_cash_flow_growth_pct, 2), fmt.numeric_pattern) AS free_cash_flow_growth_pct
FROM annual_growth AS annual
LEFT JOIN stock_metadata AS metadata ON metadata.stock_code = annual.stock_code
CROSS JOIN display_format AS fmt
WHERE annual.annual_report_rank <= 10
ORDER BY annual.stock_code, annual.reporting_date;

