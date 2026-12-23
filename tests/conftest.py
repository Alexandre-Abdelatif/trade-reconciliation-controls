"""Helpers shared by the tests: small files written by hand, and one generated dataset."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import pytest

from trade_recon.config import Config, load_config
from trade_recon.evaluate import evaluate
from trade_recon.generate import (
    BOOK_COLUMNS,
    INSTRUMENT_COLUMNS,
    STATEMENT_COLUMNS,
    generate,
    write_csv,
    write_dataset,
)
from trade_recon.pipeline import Inputs, reconcile

REPORT_DATE = date(2026, 11, 30)  # a Monday
INSTRUMENTS = [("ZZ0000000001", "Equity A", "EUR"), ("ZZ0000000002", "Equity B", "USD")]

Runner = Callable[[list[tuple], list[tuple]], duckdb.DuckDBPyConnection]


def book_row(ref: str, **changes: object) -> tuple:
    """A purchase of 100 at 50.0000 EUR on Friday 27 November, with some fields changed."""
    row = {
        "trade_ref": ref,
        "trade_date": "2026-11-27",
        "settlement_date": "2026-12-01",
        "isin": "ZZ0000000001",
        "side": "BUY",
        "quantity": 100,
        "price": "50.0000",
        "currency": "EUR",
    }
    return tuple((row | changes).values())


def line(ref: str, **changes: object) -> tuple:
    """The same trade as the counterparty reports it, without our reference."""
    row = {
        "statement_ref": ref,
        "client_ref": "",
        "deal_date": "27/11/2026",
        "value_date": "01/12/2026",
        "security_id": "ZZ0000000001",
        "direction": "SELL",
        "nominal": 100,
        "deal_price": "50.0000",
        "ccy": "EUR",
    }
    return tuple((row | changes).values())


@pytest.fixture(scope="session")
def config() -> Config:
    """The configuration of the repository."""
    return load_config(Path(__file__).parents[1] / "config.toml")


@pytest.fixture
def run(tmp_path: Path, config: Config) -> Iterator[Runner]:
    """Reconcile rows written in a test."""
    connection = duckdb.connect()

    def runner(book: list[tuple], statement: list[tuple]) -> duckdb.DuckDBPyConnection:
        write_csv(tmp_path / "instruments.csv", INSTRUMENT_COLUMNS, INSTRUMENTS)
        write_csv(tmp_path / "internal_book.csv", BOOK_COLUMNS, book)
        write_csv(tmp_path / "counterparty_statement.csv", STATEMENT_COLUMNS, statement)
        reconcile(connection, config, Inputs.from_folder(tmp_path), REPORT_DATE)
        return connection

    yield runner
    connection.close()


@pytest.fixture(scope="session")
def generated(
    tmp_path_factory: pytest.TempPathFactory, config: Config
) -> Iterator[tuple[duckdb.DuckDBPyConnection, Path]]:
    """A small generated dataset, reconciled and evaluated."""
    folder = tmp_path_factory.mktemp("generated")
    small = replace(config, data=replace(config.data, business_days=5, seed=7))
    write_dataset(generate(small), folder)
    connection = duckdb.connect()
    reconcile(connection, small, Inputs.from_folder(folder), small.data.report_date)
    evaluate(connection, folder / "truth")
    yield connection, folder
    connection.close()
