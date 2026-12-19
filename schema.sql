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
            'FileOCR',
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

-- CREATE TABLE's inline CHECK gets this same generated name on a fresh
-- database. Drop it first so the explicit constraint below is safe both on
-- fresh databases and when this schema is reapplied for migrations.
ALTER TABLE report_digestion
    DROP CONSTRAINT IF EXISTS report_digestion_digestion_stage_check;

ALTER TABLE report_digestion
    ADD CONSTRAINT report_digestion_digestion_stage_check CHECK (digestion_stage IN (
        'FileOK', 'FileErr', 'FileOCR', 'DuplicateDate',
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
    item_id TEXT NOT NULL,
    md_line INT NOT NULL DEFAULT 0,
    md_item_name TEXT,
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
    item_id TEXT NOT NULL,
    md_line INT NOT NULL DEFAULT 0,
    md_item_name TEXT,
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
    item_id TEXT NOT NULL,
    md_line INT NOT NULL DEFAULT 0,
    md_item_name TEXT,
    amount NUMERIC(28, 8) NOT NULL,
    CONSTRAINT cash_flow_statement_items_stock_date_item_key
        UNIQUE (stock_code, reporting_date, item_id)
);

-- Older databases may not yet have Markdown source positions.
ALTER TABLE balance_sheet_items
    ADD COLUMN IF NOT EXISTS md_line INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS md_item_name TEXT;
ALTER TABLE income_statement_items
    ADD COLUMN IF NOT EXISTS md_line INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS md_item_name TEXT;
ALTER TABLE cash_flow_statement_items
    ADD COLUMN IF NOT EXISTS md_line INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS md_item_name TEXT;

-- Item IDs are opaque identifiers, not numbers; store them as text.
DO $$
DECLARE item_table TEXT;
BEGIN
    FOREACH item_table IN ARRAY ARRAY['balance_sheet_items', 'income_statement_items', 'cash_flow_statement_items']
    LOOP
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = item_table
              AND column_name = 'item_id' AND data_type <> 'text'
        ) THEN
            EXECUTE format('ALTER TABLE %I ALTER COLUMN item_id TYPE TEXT USING item_id::text', item_table);
        END IF;
    END LOOP;
END $$;

-- Canonical item IDs use named roots and dotted two-digit hierarchy segments (Asset.01.01).
-- Convert existing undotted IDs in place; amounts and other identifiers are untouched.
DO $$
DECLARE item_table TEXT;
BEGIN
    FOREACH item_table IN ARRAY ARRAY['balance_sheet_items', 'income_statement_items', 'cash_flow_statement_items']
    LOOP
        EXECUTE format($migration$
            UPDATE %I AS item
            SET item_id = (
                SELECT string_agg(substr(item.item_id, position, 2), '.' ORDER BY position)
                FROM generate_series(1, length(item.item_id), 2) AS positions(position)
            )
            WHERE item.item_id ~ '^[0-9]{4,}$'
              AND (length(item.item_id) - 2) %% 2 = 0
        $migration$, item_table);
        EXECUTE format(
            'UPDATE %I SET item_id = ''Asset'' || substr(item_id, 3) '
            'WHERE item_id = ''11'' OR item_id LIKE ''11.%%''',
            item_table
        );
        EXECUTE format($migration$
            UPDATE %I
            SET item_id = CASE
                WHEN item_id = '21' OR item_id LIKE '21.%%' THEN 'Liability' || substr(item_id, 3)
                WHEN item_id = '31' OR item_id LIKE '31.%%' THEN 'Equity' || substr(item_id, 3)
                WHEN item_id = '41' OR item_id LIKE '41.%%' THEN 'TotalRevenue' || substr(item_id, 3)
            END
            WHERE item_id = '21' OR item_id LIKE '21.%%'
               OR item_id = '31' OR item_id LIKE '31.%%'
               OR item_id = '41' OR item_id LIKE '41.%%'
        $migration$, item_table);
        EXECUTE format($migration$
            UPDATE %I
            SET item_id = CASE
                WHEN item_id ~ '^Asset(\.|$)' THEN 'bs.' || item_id
                WHEN item_id ~ '^Liability(\.|$)' THEN 'bs.' || item_id
                WHEN item_id ~ '^Equity(\.|$)' THEN 'bs.' || item_id
                WHEN item_id ~ '^TotalRevenue(\.|$)' THEN 'is.' || item_id
                WHEN item_id ~ '^(4[2-9]|5[0-9]|60)(\.|$)' THEN 'is.' || item_id
                WHEN item_id ~ '^8[1-7](\.|$)' THEN 'cf.' || item_id
            END
            WHERE item_id ~ '^(Asset|Liability|Equity|TotalRevenue)(\.|$)'
               OR item_id ~ '^(4[2-9]|5[0-9]|60)(\.|$)'
               OR item_id ~ '^8[1-7](\.|$)'
        $migration$, item_table);
        EXECUTE format($migration$
            UPDATE %I
            SET item_id = CASE
                WHEN item_id ~ '^cf\.81(\.|$)' THEN 'cf.operating' || substr(item_id, 6)
                WHEN item_id ~ '^cf\.82(\.|$)' THEN 'cf.investing' || substr(item_id, 6)
                WHEN item_id ~ '^cf\.83(\.|$)' THEN 'cf.financing' || substr(item_id, 6)
            END
            WHERE item_id ~ '^cf\.8[1-3](\.|$)'
        $migration$, item_table);
        EXECUTE format($migration$
            UPDATE %I
            SET item_id = CASE
                WHEN item_id ~ '^is\.42(\.|$)' THEN 'is.TotalCosts' || substr(item_id, 6)
                WHEN item_id ~ '^is\.56(\.|$)' THEN 'is.NetProfit' || substr(item_id, 6)
                WHEN item_id ~ '^is\.57(\.|$)' THEN 'is.OCI' || substr(item_id, 6)
                WHEN item_id ~ '^is\.58(\.|$)' THEN 'is.TCI' || substr(item_id, 6)
                WHEN item_id ~ '^is\.59(\.|$)' THEN 'is.EPS' || substr(item_id, 6)
            END
            WHERE item_id ~ '^is\.(42|56|57|58|59)(\.|$)'
        $migration$, item_table);
    END LOOP;
END $$;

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
