-- Rule 1: every field is identical.
-- Identical trades exist, so the rows of each identical group are numbered on both sides and paired
-- first with first, second with second. A surplus row stays open and becomes a break later.

INSERT INTO links
WITH numbered_book AS (
    SELECT *, row_number() OVER (
        PARTITION BY isin, side, trade_date, settlement_date, currency, quantity, price,
                     CASE WHEN reserved THEN trade_ref END
        ORDER BY trade_ref) AS copy_number
    FROM open_book
),
numbered_statement AS (
    SELECT *, row_number() OVER (
        PARTITION BY isin, side, trade_date, settlement_date, currency, quantity, price,
                     trusted_ref
        ORDER BY statement_ref) AS copy_number
    FROM open_statement
)
SELECT b.trade_ref, s.statement_ref, '1 exact'
FROM numbered_book b
JOIN numbered_statement s
  USING (isin, side, trade_date, settlement_date, currency, quantity, price, copy_number)
WHERE same_reference(s.trusted_ref, b.trade_ref, b.reserved);
