-- Rule 4: the same trade on both sides, but at least one field is different.
-- These pairs are the ones that explain a break: "same trade, wrong price" is more useful to the
-- person who investigates than "one trade missing here, one trade missing there".

-- 4a. The line quotes our reference: that is enough. Lines that repeat another line of the same
-- trade are left open, because they are duplicates and not extra fills.
INSERT INTO links
SELECT b.trade_ref, s.statement_ref, '4 with difference'
FROM open_book b
JOIN open_statement s ON s.trusted_ref = b.trade_ref
QUALIFY row_number() OVER (
    PARTITION BY b.trade_ref, s.isin, s.settlement_date, s.currency, s.quantity, s.price
    ORDER BY s.statement_ref) = 1;

-- 4b. No reference: compare the content. Side and trade date must be equal, and the evidence is
-- ranked from strong to weak. The best pair on both sides is kept, as in rule 2.
INSERT INTO links
WITH candidates AS (
    SELECT
        b.trade_ref,
        s.statement_ref,
        abs(s.price - b.price) AS price_gap,
        CASE
            WHEN s.isin = b.isin AND s.quantity = b.quantity
                THEN 1  -- price, currency or settlement date differs
            WHEN s.quantity = b.quantity AND price_agrees(s.price, b.price)
                 AND s.isin NOT IN (SELECT isin FROM instruments)
                THEN 2  -- wrong ISIN
            WHEN s.isin = b.isin AND price_agrees(s.price, b.price)
                 AND s.currency = b.currency AND s.settlement_date = b.settlement_date
                THEN 3  -- quantity differs
        END AS evidence
    FROM open_book b
    JOIN open_statement s USING (side, trade_date)
    WHERE s.trusted_ref IS NULL AND NOT b.reserved
)
SELECT trade_ref, statement_ref, '4 with difference'
FROM candidates
WHERE evidence IS NOT NULL
QUALIFY row_number() OVER (
            PARTITION BY trade_ref ORDER BY evidence, price_gap, statement_ref) = 1
    AND row_number() OVER (
            PARTITION BY statement_ref ORDER BY evidence, price_gap, trade_ref) = 1;
