-- Rule 3: one trade in the book, several fills on the statement (one-to-many).
-- The fills must add up to the exact quantity and their average price must agree.

-- 3a. The fills quote our reference: add up all the lines that quote it.
INSERT INTO links
WITH fill_groups AS (
    SELECT
        trusted_ref, isin, side, trade_date, settlement_date, currency,
        sum(quantity)                         AS quantity,
        sum(quantity * price) / sum(quantity) AS average_price,
        list(statement_ref)                   AS statement_refs
    FROM open_statement
    WHERE trusted_ref IS NOT NULL
    GROUP BY ALL
    HAVING count(*) >= 2
)
SELECT b.trade_ref, unnest(f.statement_refs), '3 split'
FROM open_book b
JOIN fill_groups f USING (isin, side, trade_date, settlement_date, currency, quantity)
WHERE f.trusted_ref = b.trade_ref
  AND price_agrees(f.average_price, b.price);

-- 3b. No reference: try the combinations of open lines with the same instrument, side, dates and
-- currency, up to max_fills lines. A combination is dropped as soon as it exceeds the quantity of
-- the trade. As in rule 2, a combination is kept only if it is the best one for the trade and for
-- each of its lines, and Python runs this file again until it adds nothing.
INSERT INTO links
WITH RECURSIVE combinations AS (
    SELECT
        b.trade_ref, b.quantity AS target_quantity, b.price AS target_price,
        [s.statement_ref] AS statement_refs, s.statement_ref AS last_ref,
        s.quantity AS quantity, s.quantity * s.price AS notional
    FROM open_book b
    JOIN open_statement s USING (isin, side, trade_date, settlement_date, currency)
    WHERE NOT b.reserved AND s.trusted_ref IS NULL AND s.quantity < b.quantity
    UNION ALL
    SELECT
        c.trade_ref, c.target_quantity, c.target_price,
        list_append(c.statement_refs, s.statement_ref), s.statement_ref,
        c.quantity + s.quantity, c.notional + s.quantity * s.price
    FROM combinations c
    JOIN book b USING (trade_ref)
    JOIN open_statement s
      ON (s.isin, s.side, s.trade_date, s.settlement_date, s.currency)
       = (b.isin, b.side, b.trade_date, b.settlement_date, b.currency)
    WHERE s.trusted_ref IS NULL
      AND s.statement_ref > c.last_ref  -- each combination is built once, in order
      AND c.quantity + s.quantity <= c.target_quantity
      AND len(c.statement_refs) < getvariable('max_fills')
),
candidates AS (
    SELECT trade_ref, statement_refs, abs(notional / quantity - target_price) AS price_gap
    FROM combinations
    WHERE quantity = target_quantity
      AND price_agrees(notional / quantity, target_price)
),
ranked AS (
    SELECT
        trade_ref, statement_refs, statement_ref,
        dense_rank() OVER (
            PARTITION BY trade_ref ORDER BY price_gap, statement_refs) AS rank_for_trade,
        row_number() OVER (
            PARTITION BY statement_ref ORDER BY price_gap, trade_ref, statement_refs
        ) AS rank_for_line
    FROM (SELECT *, unnest(statement_refs) AS statement_ref FROM candidates)
)
SELECT trade_ref, unnest(statement_refs), '3 split'
FROM ranked
GROUP BY trade_ref, statement_refs
HAVING max(rank_for_trade) = 1 AND max(rank_for_line) = 1;
