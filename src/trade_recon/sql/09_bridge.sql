-- Control total: start from the value of the book, add the effect of every break, and arrive at the
-- value of the statement. If a trade were lost or counted twice, the two ends would not meet.
-- All amounts are gross (purchases and sales added) and converted to EUR.

CREATE OR REPLACE TABLE bridge AS
WITH trade_effects AS (
    -- The difference of a matched trade is cut in three parts that add up exactly:
    -- first the price moves, then the quantity, then the currency.
    SELECT
        price_agrees(m.statement_price, m.price)                        AS tolerated,
        m.quantity * (m.statement_price - m.price) * fb.rate            AS price_effect,
        (m.statement_quantity - m.quantity) * m.statement_price * fb.rate AS quantity_effect,
        m.statement_notional_eur - m.statement_notional * fb.rate       AS currency_effect
    FROM matched m
    JOIN fx_rates fb ON fb.currency = m.currency
),
accepted_book AS (
    SELECT quantity * price * rate AS value FROM book JOIN fx_rates USING (currency)
    WHERE trade_ref NOT IN (SELECT row_ref FROM rejected_rows WHERE source = 'book')
),
accepted_statement AS (
    SELECT quantity * price * rate AS value FROM statement_lines JOIN fx_rates USING (currency)
    WHERE statement_ref NOT IN (SELECT row_ref FROM rejected_rows WHERE source = 'statement')
),
steps AS (
    SELECT 1 AS step, 'Internal book' AS label, sum(value) AS amount_eur FROM accepted_book
    UNION ALL
    SELECT 2, 'Trades missing in the statement', -sum(quantity * price * rate)
    FROM unmatched_book JOIN fx_rates USING (currency) WHERE NOT is_duplicate
    UNION ALL
    SELECT 3, 'Trades booked twice', -sum(quantity * price * rate)
    FROM unmatched_book JOIN fx_rates USING (currency) WHERE is_duplicate
    UNION ALL
    SELECT 4, 'Trades missing in the book', sum(quantity * price * rate)
    FROM unmatched_statement JOIN fx_rates USING (currency) WHERE NOT is_duplicate
    UNION ALL
    SELECT 5, 'Lines sent twice', sum(quantity * price * rate)
    FROM unmatched_statement JOIN fx_rates USING (currency) WHERE is_duplicate
    UNION ALL
    SELECT 6, 'Quantity differences', sum(quantity_effect) FROM trade_effects
    UNION ALL
    SELECT 7, 'Currency differences', sum(currency_effect) FROM trade_effects
    UNION ALL
    SELECT 8, 'Price differences above the tolerance', sum(price_effect)
    FROM trade_effects WHERE NOT tolerated
    UNION ALL
    SELECT 9, 'Price differences accepted (rounding)', sum(price_effect)
    FROM trade_effects WHERE tolerated
    UNION ALL
    SELECT 10, 'Counterparty statement', sum(value) FROM accepted_statement
)
SELECT step, label, coalesce(amount_eur, 0) AS amount_eur FROM steps
UNION ALL
SELECT 11, 'Unexplained difference',
       coalesce(sum(amount_eur) FILTER (step = 10), 0)
       - coalesce(sum(amount_eur) FILTER (step < 10), 0)
FROM steps
ORDER BY step;
