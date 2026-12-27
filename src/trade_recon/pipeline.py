"""Load the files into DuckDB, run the SQL rules in order and check the control totals."""

import csv
import logging
from dataclasses import dataclass
from datetime import date
from importlib import resources
from pathlib import Path

import duckdb

from trade_recon.config import Config
from trade_recon.generate import BOOK_COLUMNS, INSTRUMENT_COLUMNS, STATEMENT_COLUMNS

log = logging.getLogger(__name__)

# Rules that keep only the best pair on both sides are run again until they add nothing.
STEPS_BEFORE = ("01_load.sql", "02_staging.sql", "03_quality_checks.sql")
MATCHING_RULES = (
    ("04_match_exact.sql", False),
    ("05_match_tolerance.sql", True),
    ("06_match_split.sql", True),
    ("07_match_difference.sql", True),
)
STEPS_AFTER = ("08_breaks.sql", "09_bridge.sql")


class InputError(ValueError):
    """An input file cannot be used."""


class ControlError(RuntimeError):
    """The result does not account for every row or every euro."""


@dataclass(frozen=True)
class Inputs:
    """The three files read by the reconciliation."""

    instruments: Path
    book: Path
    statement: Path

    @classmethod
    def from_folder(cls, folder: Path) -> "Inputs":
        """Standard file names of the `data` folder."""
        return cls(
            instruments=folder / "instruments.csv",
            book=folder / "internal_book.csv",
            statement=folder / "counterparty_statement.csv",
        )


def check_file(path: Path, columns: tuple[str, ...]) -> None:
    """Stop with a clear message if a file is absent, empty, badly shaped or has repeated keys."""
    if not path.is_file():
        raise InputError(f"{path}: file not found")
    try:
        path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        number = error.object.count(b"\n", 0, error.start) + 1
        raise InputError(f"{path}: line {number} is not in UTF-8, save the file again") from error
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle)
        header = next(rows, [])
        absent = [name for name in columns if name not in header]
        if absent:
            raise InputError(f"{path}: missing column(s) {', '.join(absent)}")
        key_position = header.index(columns[0])
        seen: set[str] = set()
        for number, row in enumerate(rows, start=2):
            if len(row) != len(header):
                raise InputError(f"{path}: line {number} has {len(row)} values, not {len(header)}")
            key = row[key_position].strip()
            if not key or key in seen:
                problem = "repeated" if key else "empty"
                raise InputError(f"{path}: line {number}, {problem} {columns[0]} {key}".rstrip())
            seen.add(key)
    if not seen:
        raise InputError(f"{path}: no data")


def run_sql(connection: duckdb.DuckDBPyConnection, name: str) -> None:
    """Execute one file of the sql folder."""
    script = resources.files("trade_recon") / "sql" / name
    connection.execute(script.read_text(encoding="utf-8"))


def count(connection: duckdb.DuckDBPyConnection, table: str) -> int:
    """Number of rows of a table or view."""
    return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def set_parameters(
    connection: duckdb.DuckDBPyConnection, config: Config, inputs: Inputs, report_date: date
) -> None:
    """Give the paths, the limits and the exchange rates to the SQL files."""
    variables = {
        "instruments_path": str(inputs.instruments),
        "book_path": str(inputs.book),
        "statement_path": str(inputs.statement),
        "report_date": report_date,
        "price_tolerance_abs": config.matching.price_tolerance_abs,
        "price_tolerance_bps": config.matching.price_tolerance_bps,
        "max_fills": config.matching.max_fills,
        "high_amount": config.severity.high_amount,
        "medium_amount": config.severity.medium_amount,
        "old_after_days": config.severity.old_after_days,
    }
    for name, value in variables.items():
        connection.execute(f"SET VARIABLE {name} = ?", [value])
    connection.execute("CREATE OR REPLACE TABLE fx_rates (currency VARCHAR, rate DOUBLE)")
    connection.executemany("INSERT INTO fx_rates VALUES (?, ?)", list(config.fx_to_eur.items()))


def check_controls(connection: duckdb.DuckDBPyConnection) -> None:
    """Every row must be matched, open or rejected, once. Every euro must be explained."""
    for source, table, key in (
        ("book", "book", "trade_ref"),
        ("statement", "statement_lines", "statement_ref"),
    ):
        lost = connection.execute(
            f"""
            WITH accounted AS (
                SELECT DISTINCT {key} AS row_ref FROM links
                UNION ALL SELECT {key} FROM unmatched_{source}
                UNION ALL SELECT row_ref FROM rejected_rows WHERE source = '{source}'
            )
            SELECT {key} FROM {table} LEFT JOIN accounted ON row_ref = {key}
            GROUP BY {key} HAVING count(row_ref) <> 1
            """
        ).fetchall()
        if lost:
            raise ControlError(f"{source}: {len(lost)} row(s) not accounted for once: {lost[:5]}")
    repeated = connection.execute(
        "SELECT statement_ref FROM links GROUP BY ALL HAVING count(*) > 1"
    ).fetchall()
    if repeated:
        raise ControlError(f"statement line(s) matched with several trades: {repeated[:5]}")
    gap = connection.execute(
        "SELECT amount_eur FROM bridge WHERE label = 'Unexplained difference'"
    ).fetchone()[0]
    if abs(gap) >= 0.01:
        raise ControlError(f"bridge between the two sources is off by EUR {gap:,.2f}")


def reconcile(
    connection: duckdb.DuckDBPyConnection, config: Config, inputs: Inputs, report_date: date
) -> None:
    """Run the whole reconciliation. The results are tables of the connection."""
    check_file(inputs.instruments, INSTRUMENT_COLUMNS)
    check_file(inputs.book, BOOK_COLUMNS)
    check_file(inputs.statement, STATEMENT_COLUMNS)
    set_parameters(connection, config, inputs, report_date)
    for name in STEPS_BEFORE:
        run_sql(connection, name)
    log.info(
        "loaded %d trades and %d statement lines, %d rejected",
        count(connection, "book"), count(connection, "statement_lines"),
        count(connection, "rejected_rows"),
    )  # fmt: skip
    for name, until_stable in MATCHING_RULES:
        before = previous = count(connection, "links")
        run_sql(connection, name)
        while until_stable and count(connection, "links") > previous:
            previous = count(connection, "links")
            run_sql(connection, name)
        log.info("%s: %d statement lines matched", name, count(connection, "links") - before)
    for name in STEPS_AFTER:
        run_sql(connection, name)
    check_controls(connection)
    log.info("%d breaks, control totals agree", count(connection, "breaks"))
