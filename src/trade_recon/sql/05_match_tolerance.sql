-- Rule 2: every field is identical except the price, which differs by less than the tolerance.
-- One trade can have several candidates. A pair is kept only when each side is the best choice of
-- the other one. Python runs this file again until it adds nothing.

INSERT INTO links
WITH candidates AS (
    SELECT b.trade_ref, s.statement_ref, abs(s.price - b.price) AS price_gap
    FROM open_book b
    JOIN open_statement s
      USING (isin, side, trade_date, settlement_date, currency, quantity)
    WHERE same_reference(s.trusted_ref, b.trade_ref, b.reserved)
      AND price_agrees(s.price, b.price)
)
SELECT trade_ref, statement_ref, '2 tolerance'
FROM candidates
QUALIFY row_number() OVER (PARTITION BY trade_ref ORDER BY price_gap, statement_ref) = 1
    AND row_number() OVER (PARTITION BY statement_ref ORDER BY price_gap, trade_ref) = 1;
