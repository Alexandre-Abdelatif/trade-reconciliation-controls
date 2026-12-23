"""Repeat the reconciliation on many generated datasets.

Seeds 1 to 10 were used to choose the rules and the tolerance. Seeds 201 to 220 are used only to
measure the final version, so that the published scores do not come from data used for a choice.
"""

import logging
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import duckdb

from trade_recon.config import Config, MatchingConfig
from trade_recon.evaluate import (
    Score,
    add_scores,
    baseline_scores,
    break_scores,
    evaluate,
    link_scores,
)
from trade_recon.generate import generate, write_dataset
from trade_recon.pipeline import Inputs, reconcile

log = logging.getLogger(__name__)

CHOICE_SEEDS = range(1, 11)
TEST_SEEDS = range(201, 221)
TOLERANCES = (
    ("amount", 0.0),
    ("amount", 0.001),
    ("amount", 0.005),
    ("amount", 0.01),
    ("amount", 0.05),
    ("basis points", 1.0),
    ("basis points", 2.0),
    ("basis points", 5.0),
    ("basis points", 10.0),
)
COVERAGES = (0.0, 0.35, 0.70, 1.0)


@contextmanager
def quiet_pipeline() -> Iterator[None]:
    """Hide the messages of the individual runs."""
    pipeline_log = logging.getLogger("trade_recon.pipeline")
    level = pipeline_log.level
    pipeline_log.setLevel(logging.WARNING)
    try:
        yield
    finally:
        pipeline_log.setLevel(level)


def score_run(config: Config, folder: Path) -> dict[str, list[Score]]:
    """Generate one dataset, reconcile it in memory and return its scores."""
    write_dataset(generate(config), folder)
    with duckdb.connect() as connection:
        reconcile(connection, config, Inputs.from_folder(folder), config.data.report_date)
        evaluate(connection, folder / "truth")
        return {
            "breaks": break_scores(connection),
            "links": link_scores(connection),
            "baselines": baseline_scores(connection),
        }


def pooled_scores(config: Config, seeds: range) -> dict[str, list[Score]]:
    """Run every seed and add up the counts of the runs."""
    runs = []
    for seed in seeds:
        with tempfile.TemporaryDirectory() as folder:
            seeded = replace(config, data=replace(config.data, seed=seed))
            runs.append(score_run(seeded, Path(folder)))
    pooled = {}
    for family in runs[0]:
        by_name: dict[str, list[Score]] = {}
        for run in runs:
            for score in run[family]:
                by_name.setdefault(score.name, []).append(score)
        pooled[family] = [add_scores(name, scores) for name, scores in by_name.items()]
    return pooled


def score_row(score: Score) -> dict[str, object]:
    """A score as a row of a results file."""
    return {
        "name": score.name,
        "correct": score.correct,
        "false_alarms": score.false_alarms,
        "missed": score.missed,
        "precision": f"{score.precision:.4f}",
        "recall": f"{score.recall:.4f}",
    }


def compare_tolerances(config: Config) -> list[dict[str, object]]:
    """Effect of the price tolerance on the detection of price breaks (choice seeds)."""
    rows = []
    for kind, value in TOLERANCES:
        limits = (value, 0.0) if kind == "amount" else (0.0, value)
        matching = MatchingConfig(*limits, max_fills=config.matching.max_fills)
        tested = replace(config, matching=matching)
        with quiet_pipeline():
            scores = pooled_scores(tested, CHOICE_SEEDS)["breaks"]
        price = next(score for score in scores if score.name == "price")
        rows.append({"tolerance_type": kind, "tolerance": value, **score_row(price)})
        log.info("tolerance %s %s: %s", kind, value, price)
    return rows


def measure_final_rules(config: Config) -> list[dict[str, object]]:
    """Scores of the rules on the test seeds, for several shares of quoted references."""
    rows = []
    for coverage in COVERAGES:
        tested = replace(config, data=replace(config.data, reference_coverage=coverage))
        with quiet_pipeline():
            pooled = pooled_scores(tested, TEST_SEEDS)
        for family, scores in pooled.items():
            rows += [
                {"reference_coverage": coverage, "family": family, **score_row(score)}
                for score in scores
            ]
        log.info("references quoted on %.0f%% of trades: done", coverage * 100)
    return rows
