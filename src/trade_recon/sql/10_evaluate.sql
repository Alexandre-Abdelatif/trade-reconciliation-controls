-- Compare the result with the errors that were injected. This file is only used on synthetic data
-- and is run after the reconciliation, which never reads the answers.

CREATE OR REPLACE TABLE truth_links AS
FROM read_csv(getvariable('truth_links_path'), header = true, all_varchar = true);

CREATE OR REPLACE TABLE truth_breaks AS
FROM read_csv(getvariable('truth_breaks_path'), header = true, all_varchar = true);

-- Pairs: is each trade linked to the right statement lines?
CREATE OR REPLACE TABLE link_evaluation AS
SELECT
    coalesce(f.trade_ref, t.trade_ref)         AS trade_ref,
    coalesce(f.statement_ref, t.statement_ref) AS statement_ref,
    f.rule,
    r.trade_ref IS NOT NULL                    AS has_reference,
    CASE WHEN t.trade_ref IS NULL THEN 'false alarm'
         WHEN f.trade_ref IS NULL THEN 'missed'
         ELSE 'correct' END                    AS outcome
FROM links f
FULL JOIN truth_links t ON t.trade_ref = f.trade_ref AND t.statement_ref = f.statement_ref
LEFT JOIN trusted_references r
       ON r.statement_ref = coalesce(f.statement_ref, t.statement_ref);

-- Breaks: is each injected error reported, on the right row and with the right type?
CREATE OR REPLACE TABLE break_evaluation AS
SELECT
    break_type,
    item_ref,
    CASE WHEN t.item_ref IS NULL THEN 'false alarm'
         WHEN f.item_ref IS NULL THEN 'missed'
         ELSE 'correct' END AS outcome,
    t.note                  AS injected_error,
    f.trade_ref, f.statement_refs, f.book_value, f.statement_value
FROM (SELECT DISTINCT ON (break_type, item_ref) * FROM breaks ORDER BY ALL) f
FULL JOIN (SELECT break_type, item_ref, string_agg(note, '; ') AS note
           FROM truth_breaks GROUP BY ALL) t
  USING (break_type, item_ref);
