-- Give both sources the same columns, types and identifier format.
-- A value that cannot be converted becomes NULL and is reported by 03_quality_checks.sql.

-- Remove spaces, dashes and case: "zz-0123 45" and "ZZ012345" are the same code.
CREATE OR REPLACE MACRO clean_code(code) AS
    nullif(upper(regexp_replace(code, '[^A-Za-z0-9]', '', 'g')), '');

-- Our references are TRD- and six digits. Anything else is kept as received.
CREATE OR REPLACE MACRO clean_reference(ref) AS
    CASE WHEN regexp_full_match(clean_code(ref), '(TRD)?[0-9]{6}')
         THEN 'TRD-' || right(clean_code(ref), 6)
         ELSE nullif(trim(ref), '')
    END;

-- A plain cast would round "100.7" to 101 without a word: only whole numbers are converted.
CREATE OR REPLACE MACRO whole_number(value) AS
    CASE WHEN TRY_CAST(value AS DOUBLE) = trunc(TRY_CAST(value AS DOUBLE))
         THEN TRY_CAST(value AS BIGINT)
    END;

-- "nan" and "inf" are valid DOUBLE values, but not prices.
CREATE OR REPLACE MACRO finite_number(value) AS
    CASE WHEN isfinite(TRY_CAST(value AS DOUBLE)) THEN TRY_CAST(value AS DOUBLE) END;

-- Weekdays after start_day, up to and including end_day.
CREATE OR REPLACE MACRO business_days(start_day, end_day) AS
    len(list_filter(generate_series(start_day + 1, end_day, INTERVAL 1 DAY),
                    lambda d : isodow(d) <= 5));

CREATE OR REPLACE TABLE instruments AS
SELECT clean_code(isin) AS isin, name, currency
FROM raw_instruments;

CREATE OR REPLACE TABLE book AS
SELECT
    trade_ref,
    TRY_CAST(trade_date AS DATE)       AS trade_date,
    TRY_CAST(settlement_date AS DATE)  AS settlement_date,
    clean_code(isin)                   AS isin,
    upper(trim(side))                  AS side,
    whole_number(quantity)             AS quantity,
    finite_number(price)               AS price,
    upper(trim(currency))              AS currency
FROM raw_book;

-- The counterparty reports its own side of the trade: its sale is our purchase.
CREATE OR REPLACE TABLE statement_lines AS
SELECT
    statement_ref,
    clean_reference(client_ref)                         AS quoted_ref,
    CAST(try_strptime(deal_date, '%d/%m/%Y') AS DATE)   AS trade_date,
    CAST(try_strptime(value_date, '%d/%m/%Y') AS DATE)  AS settlement_date,
    clean_code(security_id)                             AS isin,
    CASE upper(trim(direction)) WHEN 'SELL' THEN 'BUY' WHEN 'BUY' THEN 'SELL' END AS side,
    whole_number(nominal)                               AS quantity,
    finite_number(deal_price)                           AS price,
    upper(trim(ccy))                                    AS currency
FROM raw_statement;

-- A quoted reference is trusted only if the trade it points to is plausible: same side, same day,
-- and same ISIN (or an ISIN that does not exist, in which case the ISIN is the likely mistake).
CREATE OR REPLACE TABLE trusted_references AS
SELECT s.statement_ref, b.trade_ref
FROM statement_lines s
JOIN book b ON b.trade_ref = s.quoted_ref
WHERE b.side = s.side
  AND b.trade_date = s.trade_date
  AND (b.isin = s.isin OR s.isin NOT IN (SELECT isin FROM instruments));
