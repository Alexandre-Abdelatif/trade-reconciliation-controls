-- Two simple ways to match the files, used as a point of comparison for the rules.

CREATE OR REPLACE TABLE baseline_links AS
-- A: join on the reference as it is written
SELECT 'Reference only' AS method, b.trade_ref, s.statement_ref
FROM raw_book b JOIN raw_statement s ON s.client_ref = b.trade_ref
UNION ALL
-- B: join on every field, as a lookup in a spreadsheet would do
SELECT 'All fields identical', b.trade_ref, s.statement_ref
FROM book b
JOIN raw_book rb USING (trade_ref)
JOIN raw_statement rs ON rs.security_id = rb.isin
JOIN statement_lines s
  ON s.statement_ref = rs.statement_ref
 AND (s.side, s.trade_date, s.settlement_date, s.quantity, s.price, s.currency)
   = (b.side, b.trade_date, b.settlement_date, b.quantity, b.price, b.currency);

CREATE OR REPLACE TABLE baseline_scores AS
WITH methods AS (
    SELECT * FROM baseline_links
    UNION ALL
    SELECT 'Rules of this project', trade_ref, statement_ref FROM links
)
SELECT
    m.method,
    count(*)                                               AS found,
    count(t.trade_ref)                                     AS correct,
    (SELECT count(*) FROM truth_links)                     AS expected
FROM methods m
LEFT JOIN truth_links t USING (trade_ref, statement_ref)
GROUP BY m.method;
