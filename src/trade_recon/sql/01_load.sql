-- Load the three input files as text. Nothing is converted here, so nothing can be lost silently.
-- The paths are given by Python as DuckDB variables.

CREATE OR REPLACE TABLE raw_instruments AS
FROM read_csv(getvariable('instruments_path'), header = true, all_varchar = true);

CREATE OR REPLACE TABLE raw_book AS
FROM read_csv(getvariable('book_path'), header = true, all_varchar = true);

CREATE OR REPLACE TABLE raw_statement AS
FROM read_csv(getvariable('statement_path'), header = true, all_varchar = true);
