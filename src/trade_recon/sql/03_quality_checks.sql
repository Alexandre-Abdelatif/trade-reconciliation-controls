-- Data quality checks on each source, before any matching.
-- "blocking" checks reject the row: it is listed in the report but cannot be matched.

CREATE OR REPLACE TABLE quality_checks (
    check_id VARCHAR, blocking BOOLEAN, description VARCHAR
);
INSERT INTO quality_checks VALUES
    ('Q01', true,  'Trade date or settlement date missing or unreadable'),
    ('Q02', true,  'Quantity or price missing, unreadable or not positive'),
    ('Q03', true,  'Side is not BUY or SELL'),
    ('Q04', true,  'Currency missing or without a rate to EUR'),
    ('Q05', true,  'Trade date after the report date'),
    ('Q06', false, 'Settlement date before the trade date'),
    ('Q07', false, 'ISIN not in the instrument list'),
    ('Q08', false, 'Currency different from the currency of the instrument'),
    ('Q09', false, 'ISIN written in another format'),
    ('Q10', false, 'Our reference written in another format'),
    ('Q11', false, 'Our reference is quoted but does not fit any trade'),
    ('Q12', false, 'Our reference is not quoted');

CREATE OR REPLACE TABLE quality_results AS
WITH both_sources AS (
    SELECT 'book' AS source, b.trade_ref AS row_ref, r.isin AS raw_isin, b.*
        EXCLUDE (trade_ref)
    FROM book b JOIN raw_book r USING (trade_ref)
    UNION ALL
    SELECT 'statement', s.statement_ref, r.security_id, s.* EXCLUDE (statement_ref, quoted_ref)
    FROM statement_lines s JOIN raw_statement r USING (statement_ref)
)
SELECT 'Q01' AS check_id, source, row_ref FROM both_sources
WHERE trade_date IS NULL OR settlement_date IS NULL
UNION ALL
SELECT 'Q02', source, row_ref FROM both_sources
WHERE quantity IS NULL OR quantity <= 0 OR price IS NULL OR price <= 0
UNION ALL
SELECT 'Q03', source, row_ref FROM both_sources
WHERE side IS NULL OR side NOT IN ('BUY', 'SELL')
UNION ALL
SELECT 'Q04', source, row_ref FROM both_sources
WHERE currency IS NULL OR currency NOT IN (SELECT currency FROM fx_rates)
UNION ALL
SELECT 'Q05', source, row_ref FROM both_sources
WHERE trade_date > getvariable('report_date')
UNION ALL
SELECT 'Q06', source, row_ref FROM both_sources
WHERE settlement_date < trade_date
UNION ALL
SELECT 'Q07', source, row_ref FROM both_sources
WHERE isin IS NULL OR isin NOT IN (SELECT isin FROM instruments)
UNION ALL
SELECT 'Q08', source, row_ref FROM both_sources JOIN instruments i USING (isin)
WHERE both_sources.currency <> i.currency
UNION ALL
SELECT 'Q09', source, row_ref FROM both_sources
WHERE raw_isin <> isin
UNION ALL
SELECT 'Q10', 'statement', s.statement_ref
FROM statement_lines s JOIN raw_statement r USING (statement_ref)
WHERE r.client_ref <> s.quoted_ref
UNION ALL
SELECT 'Q11', 'statement', statement_ref FROM statement_lines
WHERE quoted_ref IS NOT NULL
  AND statement_ref NOT IN (SELECT statement_ref FROM trusted_references)
UNION ALL
SELECT 'Q12', 'statement', statement_ref FROM statement_lines
WHERE quoted_ref IS NULL;

CREATE OR REPLACE VIEW rejected_rows AS
SELECT DISTINCT source, row_ref
FROM quality_results JOIN quality_checks USING (check_id)
WHERE blocking;

-- What the matching rules work on -----------------------------------------------------------

-- The result of the matching: one row per pair. A split trade has several rows.
CREATE OR REPLACE TABLE links (trade_ref VARCHAR, statement_ref VARCHAR, rule VARCHAR);

-- Trades not matched yet. "reserved" means that a statement line quotes this trade with a
-- trusted reference: only the lines that quote it may be matched with it.
CREATE OR REPLACE VIEW open_book AS
SELECT b.*, b.trade_ref IN (SELECT trade_ref FROM trusted_references) AS reserved
FROM book b
WHERE b.trade_ref NOT IN (SELECT trade_ref FROM links)
  AND b.trade_ref NOT IN (SELECT row_ref FROM rejected_rows WHERE source = 'book');

-- Statement lines not matched yet. trusted_ref is NULL when the line has to be matched on its
-- content only.
CREATE OR REPLACE VIEW open_statement AS
SELECT s.*, t.trade_ref AS trusted_ref
FROM statement_lines s
LEFT JOIN trusted_references t USING (statement_ref)
WHERE s.statement_ref NOT IN (SELECT statement_ref FROM links)
  AND s.statement_ref NOT IN (SELECT row_ref FROM rejected_rows WHERE source = 'statement');

-- A line may be matched with a trade if it quotes it, or if neither of them has a reference.
CREATE OR REPLACE MACRO same_reference(trusted_ref, trade_ref, reserved) AS
    CASE WHEN trusted_ref IS NOT NULL THEN trusted_ref = trade_ref ELSE NOT reserved END;

-- Largest price difference that is accepted without a break.
CREATE OR REPLACE MACRO price_agrees(statement_price, book_price) AS
    abs(statement_price - book_price) <= 0.0000001 + greatest(
        getvariable('price_tolerance_abs'),
        book_price * getvariable('price_tolerance_bps') / 10000);
