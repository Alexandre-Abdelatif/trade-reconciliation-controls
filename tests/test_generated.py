"""The generator, the evaluation and the report on a generated dataset."""

import csv
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from trade_recon.config import BREAK_TYPES, Config
from trade_recon.evaluate import break_scores, link_scores
from trade_recon.generate import add_business_days, generate, isin_check_digit
from trade_recon.report import write_report


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_isin_check_digit_on_a_published_example():
    # US0378331005 is the example used in most descriptions of the ISIN standard.
    assert isin_check_digit("US037833100") == "5"


def test_business_days_skip_the_weekend():
    assert add_business_days(date(2026, 11, 27), 2) == date(2026, 12, 1)
    assert add_business_days(date(2026, 11, 30), -1) == date(2026, 11, 27)


def test_same_seed_gives_the_same_data(config: Config):
    small = replace(config, data=replace(config.data, business_days=2))
    other = replace(small, data=replace(small.data, seed=1))
    assert generate(small) == generate(small)
    assert generate(small) != generate(other)


def test_without_injected_error_there_is_no_break_to_find(config: Config):
    no_error = dict.fromkeys(BREAK_TYPES, 0.0)
    clean = generate(replace(config, data=replace(config.data, error_rates=no_error)))
    assert clean.truth_breaks == []
    assert sum(row[5] for row in clean.book) == sum(row[6] for row in clean.statement)


def test_bridge_ends_equal_the_totals_of_the_files(generated, config: Config):
    """Independent check: the totals are computed again from the CSV files, without SQL."""
    connection, folder = generated
    rates = {code: Decimal(str(rate)) for code, rate in config.fx_to_eur.items()}
    book = sum(
        Decimal(r["quantity"]) * Decimal(r["price"]) * rates[r["currency"]]
        for r in read_rows(folder / "internal_book.csv")
    )
    statement = sum(
        Decimal(r["nominal"]) * Decimal(r["deal_price"]) * rates[r["ccy"]]
        for r in read_rows(folder / "counterparty_statement.csv")
    )
    bridge = dict(connection.execute("SELECT label, amount_eur FROM bridge").fetchall())
    assert bridge["Internal book"] == pytest.approx(float(book), abs=0.01)
    assert bridge["Counterparty statement"] == pytest.approx(float(statement), abs=0.01)


def test_scores_equal_a_count_made_with_sets(generated):
    """Independent check: precision and recall are counted again without SQL."""
    connection, folder = generated
    truth = {(r["trade_ref"], r["statement_ref"]) for r in read_rows(folder / "truth/links.csv")}
    found = set(connection.execute("SELECT trade_ref, statement_ref FROM links").fetchall())
    score = link_scores(connection)[-1]
    assert score.correct == len(found & truth)
    assert score.precision == pytest.approx(len(found & truth) / len(found))
    assert score.recall == pytest.approx(len(found & truth) / len(truth))

    truth = {(r["break_type"], r["item_ref"]) for r in read_rows(folder / "truth/breaks.csv")}
    found = set(connection.execute("SELECT break_type, item_ref FROM breaks").fetchall())
    score = break_scores(connection)[-1]
    assert (score.correct, score.false_alarms, score.missed) == (
        len(found & truth),
        len(found - truth),
        len(truth - found),
    )


def test_most_injected_errors_are_found(generated):
    """Guard against a silent regression of the rules. The exact scores are in results/."""
    connection, _ = generated
    assert link_scores(connection)[-1].recall > 0.97
    assert break_scores(connection)[-1].recall > 0.90
    assert break_scores(connection)[-1].precision > 0.85


def test_report_holds_every_break_and_a_zero_gap(generated, config: Config, tmp_path: Path):
    connection, _ = generated
    path = tmp_path / "report.xlsx"
    write_report(connection, config, date(2026, 11, 30), path, synthetic=True)
    workbook = load_workbook(path)
    assert workbook.sheetnames == ["Summary", "Breaks", "Data quality", "Rules"]
    expected = connection.execute("SELECT count(*) FROM breaks").fetchone()[0]
    assert workbook["Breaks"].max_row == expected + 1
    summary = {row[0]: row[1] for row in workbook["Summary"].iter_rows(values_only=True)}
    assert summary["Breaks to investigate"] == expected
    assert summary["Unexplained difference"] == 0
    assert "SYNTHETIC DATA" in workbook["Summary"]["A2"].value
