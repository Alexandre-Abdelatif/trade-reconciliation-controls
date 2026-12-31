"""Reconcile an internal trade book with a counterparty statement."""

import argparse
import csv
import logging
import sys
from datetime import date
from pathlib import Path

import duckdb

from trade_recon.charts import draw_breaks, draw_detection
from trade_recon.config import Config, ConfigError, load_config
from trade_recon.evaluate import Score, baseline_scores, break_scores, evaluate, link_scores
from trade_recon.experiments import (
    TEST_SEEDS,
    compare_tolerances,
    measure_final_rules,
    score_row,
)
from trade_recon.generate import generate, write_dataset
from trade_recon.pipeline import ControlError, InputError, Inputs, reconcile
from trade_recon.report import write_report

log = logging.getLogger("trade_recon")

DATA, OUTPUT, RESULTS, DOCS = Path("data"), Path("output"), Path("results"), Path("docs")


def write_rows(path: Path, rows: list[dict]) -> None:
    """Write a list of dictionaries as a CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    log.info("wrote %s", path)


def print_scores(title: str, scores: list[Score]) -> None:
    """Print a small table of scores."""
    print(f"\n{title:<26}{'correct':>9}{'false':>7}{'missed':>8}{'precision':>11}{'recall':>8}")
    for s in scores:
        counts = f"{s.correct:>9}{s.false_alarms:>7}{s.missed:>8}"
        print(f"{s.name:<26}{counts}{s.precision:>11.1%}{s.recall:>8.1%}")


def run_reconcile(
    config: Config, inputs: Inputs, report_date: date, output: Path, synthetic: bool
) -> duckdb.DuckDBPyConnection:
    """Reconcile two files, keep the database and write the Excel report."""
    output.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(output / "reconciliation.duckdb"))
    reconcile(connection, config, inputs, report_date)
    report = output / f"control_report_{report_date.isoformat()}.xlsx"
    write_report(connection, config, report_date, report, synthetic)
    log.info("wrote %s", report)
    return connection


def run_all(config: Config) -> None:
    """Reproduce every figure and chart of the README."""
    write_dataset(generate(config), DATA)
    log.info("wrote the synthetic files in %s", DATA)
    inputs = Inputs.from_folder(DATA)
    connection = run_reconcile(config, inputs, config.data.report_date, OUTPUT, synthetic=True)
    evaluate(connection, DATA / "truth")
    families = {
        "Matched pairs": link_scores(connection),
        "Breaks": break_scores(connection),
        "Matching methods": baseline_scores(connection),
    }
    for title, scores in families.items():
        print_scores(title, scores)
    all_scores = [score_row(score) for scores in families.values() for score in scores]
    write_rows(RESULTS / "scores_main_dataset.csv", all_scores)
    errors = connection.execute(
        "SELECT * FROM break_evaluation WHERE outcome <> 'correct' ORDER BY break_type, item_ref"
    )
    names = [column[0] for column in errors.description]
    wrong_cases = [dict(zip(names, row, strict=True)) for row in errors.fetchall()]
    if wrong_cases:
        write_rows(RESULTS / "wrong_cases.csv", wrong_cases)
    draw_breaks(connection, DOCS / "breaks.png")
    connection.close()

    log.info("repeating on other datasets, this takes a few minutes")
    write_rows(RESULTS / "price_tolerance.csv", compare_tolerances(config))
    final = measure_final_rules(config)
    write_rows(RESULTS / "scores_test_datasets.csv", final)
    coverage = config.data.reference_coverage
    draw_detection(final, coverage, len(TEST_SEEDS), DOCS / "detection.png")


def parse_arguments(arguments: list[str] | None = None) -> argparse.Namespace:
    """Define the command line."""
    parser = argparse.ArgumentParser(prog="python -m trade_recon", description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("all", help="generate, reconcile, evaluate, repeat on other datasets")
    commands.add_parser("generate", help="write the synthetic files in data/")
    single = commands.add_parser("reconcile", help="reconcile two files and write the report")
    single.add_argument("--book", type=Path, required=True)
    single.add_argument("--statement", type=Path, required=True)
    single.add_argument("--instruments", type=Path, required=True)
    single.add_argument("--report-date", type=date.fromisoformat, required=True)
    single.add_argument("--output", type=Path, default=OUTPUT)
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    """Run a command. Return 0 when it succeeds, 1 with a clear message when it does not."""
    options = parse_arguments(arguments)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config(options.config)
        if options.command == "all":
            run_all(config)
        elif options.command == "generate":
            write_dataset(generate(config), DATA)
        else:
            files = Inputs(options.instruments, options.book, options.statement)
            run_reconcile(
                config, files, options.report_date, options.output, synthetic=False
            ).close()
    except (ConfigError, InputError, ControlError) as error:
        log.error("%s", error)
        return 1
    except PermissionError as error:
        log.error("%s: access denied, is it open in Excel?", error.filename)
        return 1
    except duckdb.IOException as error:
        log.error("the database cannot be opened, is another program using it? %s", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
