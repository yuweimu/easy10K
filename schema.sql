-- Company details keyed by stock code; metadata may be filled in incrementally.
CREATE TABLE IF NOT EXISTS stock_metadata (
    stock_code VARCHAR(12) PRIMARY KEY CHECK (btrim(stock_code) <> ''),
    stock_name VARCHAR(16) NOT NULL CHECK (btrim(stock_name) <> ''),
    enrollment TEXT NOT NULL DEFAULT 'Pending'
        CHECK (enrollment IN ('Pending', 'InProgress', 'Error', 'Done')),
    company_name TEXT,
    company_homepage TEXT,
    company_profile TEXT
);

-- PostgreSQL schema for the report download, extraction, and digestion pipeline.
CREATE TABLE IF NOT EXISTS report_digestion (
    pdf_hash TEXT PRIMARY KEY CHECK (btrim(pdf_hash) <> ''),
    -- Normalized PDF metadata creation timestamp.
    pdf_creation_date TIMESTAMPTZ,
    download_url TEXT,
    local_path TEXT,
    download_report TEXT,

    digestion_stage TEXT NOT NULL DEFAULT 'FileOK'
        CHECK (digestion_stage IN (
            'FileOK',
            'FileErr',
            'DuplicateDate',
            'ExtractOK',
            'ExtractErr',
            'AuditOK',
            'AuditErr',
            'BalanceOK',
            'BalanceErr',
            'IncomeOK',
            'IncomeErr',
            'CashFlowOK',
            'CashFlowErr',
            'Deprecated'
        )),

    stock_code VARCHAR(12),
    reporting_date DATE,

    extraction_report TEXT,
    balance_sheet TEXT,
    income_statement TEXT,
    cash_flow_statement TEXT,
    extraction_audit TEXT,
    -- JSON-serialized digestion results for each financial statement.
    bs_digestion_report TEXT,
    is_digestion_report TEXT,
    cfs_digestion_report TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Drop legacy external-import columns from existing databases.
ALTER TABLE report_digestion
    DROP COLUMN IF EXISTS extraction_report_ex,
    DROP COLUMN IF EXISTS balance_sheet_ex,
    DROP COLUMN IF EXISTS income_statement_ex,
    DROP COLUMN IF EXISTS cash_flow_statement_ex;

-- Normalize legacy stages before replacing the constraint on existing databases.
UPDATE report_digestion
SET digestion_stage = CASE digestion_stage
    WHEN 'NoStatements' THEN 'ExtractErr'
    WHEN 'ManualPass' THEN 'AuditOK'
    WHEN 'ExExtractOK' THEN 'ExtractOK'
    WHEN 'ExExtractErr' THEN 'ExtractErr'
    WHEN 'ExAuditOK' THEN 'AuditOK'
    WHEN 'ExAuditErr' THEN 'AuditErr'
    WHEN 'ExBalanceOK' THEN 'BalanceOK'
    WHEN 'ExBalanceErr' THEN 'BalanceErr'
    WHEN 'ExIncomeOK' THEN 'IncomeOK'
    WHEN 'ExIncomeErr' THEN 'IncomeErr'
    WHEN 'ExCashFlowOK' THEN 'CashFlowOK'
    WHEN 'ExCashFlowErr' THEN 'CashFlowErr'
END
WHERE digestion_stage IN (
    'NoStatements', 'ManualPass', 'ExExtractOK', 'ExExtractErr', 'ExAuditOK', 'ExAuditErr',
    'ExBalanceOK', 'ExBalanceErr', 'ExIncomeOK', 'ExIncomeErr',
    'ExCashFlowOK', 'ExCashFlowErr'
);

ALTER TABLE report_digestion
    DROP CONSTRAINT IF EXISTS report_digestion_digestion_stage_check;
ALTER TABLE report_digestion
    ADD CONSTRAINT report_digestion_digestion_stage_check CHECK (digestion_stage IN (
        'FileOK', 'FileErr', 'DuplicateDate',
        'ExtractOK', 'ExtractErr',
        'AuditOK', 'AuditErr',
        'BalanceOK', 'BalanceErr',
        'IncomeOK', 'IncomeErr',
        'CashFlowOK', 'CashFlowErr',
        'Deprecated'
    ));

CREATE INDEX IF NOT EXISTS report_digestion_pdf_hash_digestion_stage_idx
    ON report_digestion (pdf_hash, digestion_stage);

CREATE INDEX IF NOT EXISTS report_digestion_stock_code_idx
    ON report_digestion (stock_code);


-- Extracted balance-sheet line items. Monetary values are stored in yuan.
CREATE TABLE IF NOT EXISTS balance_sheet_items (
    stock_code VARCHAR(12) NOT NULL,
    reporting_date DATE NOT NULL,
    item_id INTEGER NOT NULL,
    amount NUMERIC(20, 2) NOT NULL,
    CONSTRAINT balance_sheet_items_stock_date_item_key
        UNIQUE (stock_code, reporting_date, item_id)
);

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'balance_sheet_items' AND column_name = 'report_creation_time') THEN
        EXECUTE 'DELETE FROM balance_sheet_items a USING balance_sheet_items b '
                'WHERE a.stock_code = b.stock_code AND a.reporting_date = b.reporting_date '
                'AND a.item_id = b.item_id AND (a.report_creation_time > b.report_creation_time '
                'OR (a.report_creation_time = b.report_creation_time AND a.ctid > b.ctid))';
    END IF;
END $$;
ALTER TABLE balance_sheet_items DROP COLUMN IF EXISTS report_creation_time CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'balance_sheet_items'::regclass
                   AND conname = 'balance_sheet_items_stock_date_item_key') THEN
        ALTER TABLE balance_sheet_items ADD CONSTRAINT balance_sheet_items_stock_date_item_key
            UNIQUE (stock_code, reporting_date, item_id);
    END IF;
END $$;

-- Monetary statement values are normalized to yuan; EPS remains yuan per share.
CREATE TABLE IF NOT EXISTS income_statement_items (
    stock_code VARCHAR(12) NOT NULL,
    reporting_date DATE NOT NULL,
    item_id INTEGER NOT NULL,
    amount NUMERIC(28, 8) NOT NULL,
    CONSTRAINT income_statement_items_stock_date_item_key
        UNIQUE (stock_code, reporting_date, item_id)
);

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'income_statement_items' AND column_name = 'report_creation_time') THEN
        EXECUTE 'DELETE FROM income_statement_items a USING income_statement_items b '
                'WHERE a.stock_code = b.stock_code AND a.reporting_date = b.reporting_date '
                'AND a.item_id = b.item_id AND (a.report_creation_time > b.report_creation_time '
                'OR (a.report_creation_time = b.report_creation_time AND a.ctid > b.ctid))';
    END IF;
END $$;
ALTER TABLE income_statement_items DROP COLUMN IF EXISTS report_creation_time CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'income_statement_items'::regclass
                   AND conname = 'income_statement_items_stock_date_item_key') THEN
        ALTER TABLE income_statement_items ADD CONSTRAINT income_statement_items_stock_date_item_key
            UNIQUE (stock_code, reporting_date, item_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS cash_flow_statement_items (
    stock_code VARCHAR(12) NOT NULL,
    reporting_date DATE NOT NULL,
    item_id INTEGER NOT NULL,
    amount NUMERIC(28, 8) NOT NULL,
    CONSTRAINT cash_flow_statement_items_stock_date_item_key
        UNIQUE (stock_code, reporting_date, item_id)
);

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'cash_flow_statement_items' AND column_name = 'report_creation_time') THEN
        EXECUTE 'DELETE FROM cash_flow_statement_items a USING cash_flow_statement_items b '
                'WHERE a.stock_code = b.stock_code AND a.reporting_date = b.reporting_date '
                'AND a.item_id = b.item_id AND (a.report_creation_time > b.report_creation_time '
                'OR (a.report_creation_time = b.report_creation_time AND a.ctid > b.ctid))';
    END IF;
END $$;
ALTER TABLE cash_flow_statement_items DROP COLUMN IF EXISTS report_creation_time CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'cash_flow_statement_items'::regclass
                   AND conname = 'cash_flow_statement_items_stock_date_item_key') THEN
        ALTER TABLE cash_flow_statement_items ADD CONSTRAINT cash_flow_statement_items_stock_date_item_key
            UNIQUE (stock_code, reporting_date, item_id);
    END IF;
END $$;
