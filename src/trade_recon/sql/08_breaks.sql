-- Turn the result of the matching into a list of breaks, with the amount, the age and a severity.

-- One row per matched trade, fills added up.
CREATE OR REPLACE TABLE matched AS
SELECT
    b.*,
    count(*)                                  AS line_count,
    string_agg(s.statement_ref, ', ' ORDER BY s.statement_ref) AS statement_refs,
    any_value(l.rule)                         AS rule,
    sum(s.quantity)                           AS statement_quantity,
    sum(s.quantity * s.price)                 AS statement_notional,
    sum(s.quantity * s.price) / sum(s.quantity) AS statement_price,
    sum(s.quantity * s.price * f.rate)        AS statement_notional_eur,
    string_agg(DISTINCT s.currency, ', ')     AS statement_currency,
    string_agg(DISTINCT s.settlement_date::VARCHAR, ', ') AS statement_settlement_date
FROM links l
JOIN book b USING (trade_ref)
JOIN statement_lines s ON s.statement_ref = l.statement_ref
JOIN fx_rates f ON f.currency = s.currency
GROUP BY ALL;

-- Rows left open on each side. A row identical to another one that is matched is a duplicate,
-- not a missing trade.
CREATE OR REPLACE TABLE unmatched_book AS
SELECT o.*, EXISTS (
    FROM links l JOIN book m USING (trade_ref)
    WHERE (m.isin, m.side, m.trade_date, m.settlement_date, m.quantity, m.price, m.currency)
        = (o.isin, o.side, o.trade_date, o.settlement_date, o.quantity, o.price, o.currency)
) AS is_duplicate
FROM open_book o;

CREATE OR REPLACE TABLE unmatched_statement AS
SELECT o.*, EXISTS (
    FROM links l JOIN statement_lines m USING (statement_ref)
    WHERE (m.isin, m.side, m.trade_date, m.settlement_date, m.quantity, m.price, m.currency)
        = (o.isin, o.side, o.trade_date, o.settlement_date, o.quantity, o.price, o.currency)
      AND m.quoted_ref IS NOT DISTINCT FROM o.quoted_ref
) AS is_duplicate
FROM open_statement o;

-- item_ref is the row to correct: our trade, or the statement line. "amount" is in the currency
-- of the trade: the value at stake if nobody corrects the break.
CREATE OR REPLACE TABLE raw_breaks AS
-- Whole trade on one side only
SELECT if(is_duplicate, 'duplicate_in_book', 'missing_in_statement') AS break_type,
       trade_ref AS item_ref, trade_ref, NULL AS statement_refs, trade_date, settlement_date,
       isin, side, currency, quantity || ' at ' || price AS book_value, '' AS statement_value,
       quantity * price AS amount
FROM unmatched_book
UNION ALL
SELECT if(is_duplicate, 'duplicate_in_statement', 'missing_in_book'),
       statement_ref, NULL, statement_ref, trade_date, settlement_date,
       isin, side, currency, '', quantity || ' at ' || price, quantity * price
FROM unmatched_statement
UNION ALL
-- Fields that differ on a matched trade
SELECT 'quantity', trade_ref, trade_ref, statement_refs, trade_date, settlement_date,
       isin, side, currency, quantity::VARCHAR, statement_quantity::VARCHAR,
       abs(statement_quantity - quantity) * price
FROM matched
WHERE statement_quantity <> quantity
UNION ALL
-- When a fill is missing, the average price of the others says nothing: only the quantity is wrong.
SELECT 'price', trade_ref, trade_ref, statement_refs, trade_date, settlement_date,
       isin, side, currency, price::VARCHAR, round(statement_price, 4)::VARCHAR,
       abs(statement_price - price) * quantity
FROM matched
WHERE NOT price_agrees(statement_price, price)
  AND NOT (rule = '4 with difference' AND line_count > 1 AND statement_quantity <> quantity)
UNION ALL
SELECT 'currency', trade_ref, trade_ref, statement_refs, trade_date, settlement_date,
       isin, side, currency, currency, statement_currency, quantity * price
FROM matched
WHERE statement_currency <> currency
UNION ALL
SELECT 'settlement_date', trade_ref, trade_ref, statement_refs, trade_date, settlement_date,
       isin, side, currency, settlement_date::VARCHAR, statement_settlement_date,
       quantity * price
FROM matched
WHERE statement_settlement_date <> settlement_date::VARCHAR
UNION ALL
-- Identifiers, taken from the data quality checks
SELECT if(q.check_id IN ('Q07', 'Q11'), 'identifier_wrong', 'identifier_format'),
       s.statement_ref, l.trade_ref, s.statement_ref, s.trade_date, s.settlement_date,
       s.isin, s.side, s.currency,
       if(q.check_id IN ('Q07', 'Q09'), b.isin, b.trade_ref),
       if(q.check_id IN ('Q07', 'Q09'), r.security_id, r.client_ref),
       if(q.check_id = 'Q07', s.quantity * s.price, 0)
FROM quality_results q
JOIN statement_lines s ON s.statement_ref = q.row_ref
JOIN raw_statement r ON r.statement_ref = s.statement_ref
LEFT JOIN links l ON l.statement_ref = s.statement_ref
LEFT JOIN book b ON b.trade_ref = l.trade_ref
WHERE q.source = 'statement' AND q.check_id IN ('Q07', 'Q09', 'Q10', 'Q11')
  AND q.row_ref NOT IN (SELECT row_ref FROM rejected_rows WHERE source = 'statement');

-- Severity
--   High:   a large amount, or a break that can make the settlement fail and whose settlement date
--           is already reached.
--   Medium: a medium amount, or a break that has been open for too long.
--   Low:    the rest. A break with no amount is always Low: a reference to correct, for example.
CREATE OR REPLACE TABLE breaks AS
WITH valued AS (
    SELECT b.*,
           round(b.amount * f.rate, 2) AS amount_eur,
           business_days(b.trade_date, getvariable('report_date')) AS age_days,
           b.settlement_date <= getvariable('report_date') AS settlement_due
    FROM raw_breaks b JOIN fx_rates f USING (currency)
)
SELECT
    CASE
        WHEN amount_eur = 0 THEN 'Low'
        WHEN amount_eur >= getvariable('high_amount') THEN 'High'
        WHEN settlement_due AND amount_eur >= getvariable('medium_amount')
             AND break_type IN ('missing_in_statement', 'missing_in_book', 'quantity', 'currency')
            THEN 'High'
        WHEN amount_eur >= getvariable('medium_amount') THEN 'Medium'
        WHEN age_days > getvariable('old_after_days') THEN 'Medium'
        ELSE 'Low'
    END AS severity,
    CASE WHEN age_days <= 1 THEN '0-1 day'
         WHEN age_days <= getvariable('old_after_days')
            THEN '2-' || getvariable('old_after_days') || ' days'
         ELSE 'over ' || getvariable('old_after_days') || ' days'
    END AS age_bucket,
    valued.* EXCLUDE (amount)
FROM valued;
