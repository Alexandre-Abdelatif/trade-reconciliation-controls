"""Measure the reconciliation against the injected errors."""

from dataclasses import dataclass
from pathlib import Path

import duckdb

from trade_recon.config import BREAK_TYPES
from trade_recon.pipeline import run_sql


@dataclass(frozen=True)
class Score:
    """Counts behind a precision and a recall."""

    name: str
    correct: int
    false_alarms: int
    missed: int

    @property
    def precision(self) -> float:
        """Share of what was reported that is right."""
        reported = self.correct + self.false_alarms
        return self.correct / reported if reported else float("nan")

    @property
    def recall(self) -> float:
        """Share of what had to be found that was found."""
        expected = self.correct + self.missed
        return self.correct / expected if expected else float("nan")


def add_scores(name: str, scores: list[Score]) -> Score:
    """Pool several scores into one."""
    return Score(
        name,
        sum(s.correct for s in scores),
        sum(s.false_alarms for s in scores),
        sum(s.missed for s in scores),
    )


def evaluate(connection: duckdb.DuckDBPyConnection, truth_folder: Path) -> None:
    """Load the answers and compare. Must be called after `reconcile`."""
    connection.execute("SET VARIABLE truth_links_path = ?", [str(truth_folder / "links.csv")])
    connection.execute("SET VARIABLE truth_breaks_path = ?", [str(truth_folder / "breaks.csv")])
    run_sql(connection, "10_evaluate.sql")
    run_sql(connection, "11_baselines.sql")


def _scores(connection: duckdb.DuckDBPyConnection, table: str, group: str) -> dict[str, Score]:
    rows = connection.execute(
        f"""
        SELECT {group}, count(*) FILTER (outcome = 'correct'),
               count(*) FILTER (outcome = 'false alarm'), count(*) FILTER (outcome = 'missed')
        FROM {table} GROUP BY 1
        """
    ).fetchall()
    return {row[0]: Score(*row) for row in rows}


def break_scores(connection: duckdb.DuckDBPyConnection) -> list[Score]:
    """One score per break type, then all types together."""
    found = _scores(connection, "break_evaluation", "break_type")
    scores = [found.get(name, Score(name, 0, 0, 0)) for name in BREAK_TYPES]
    return [*scores, add_scores("all breaks", scores)]


def link_scores(connection: duckdb.DuckDBPyConnection) -> list[Score]:
    """Pairs with a trusted reference, without one, and all together."""
    found = _scores(
        connection, "link_evaluation",
        "if(has_reference, 'pairs with reference', 'pairs without reference')",
    )  # fmt: skip
    names = ("pairs with reference", "pairs without reference")
    scores = [found.get(name, Score(name, 0, 0, 0)) for name in names]
    return [*scores, add_scores("all pairs", scores)]


def baseline_scores(connection: duckdb.DuckDBPyConnection) -> list[Score]:
    """The two simple methods and the rules of the project."""
    rows = connection.execute(
        "SELECT method, correct, found - correct, expected - correct FROM baseline_scores"
        " ORDER BY correct"
    ).fetchall()
    return [Score(*row) for row in rows]
