"""Draw the charts of the README."""

from pathlib import Path

import duckdb
import matplotlib.pyplot as plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from trade_recon.config import BREAK_TYPES
from trade_recon.report import label

BLUE, ORANGE, GREY = "#257de0", "#f47230", "#b8b8b8"
INK, MUTED = "#191919", "#666666"
SEVERITY_COLOURS = {"High": "#0d4f9e", "Medium": "#6aa7ea", "Low": "#c9dff7"}
STYLE = {
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "text.color": INK,
    "axes.edgecolor": GREY,
    "axes.labelcolor": MUTED,
    "xtick.color": MUTED,
    "ytick.color": INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
}


def _new_figure(title: str, subtitle: str) -> tuple[Figure, Axes]:
    """Empty chart with its title. The "Agg" backend draws files without opening a window."""
    plt.switch_backend("Agg")
    plt.rcParams.update(STYLE)
    figure, axes = plt.subplots(figsize=(8.5, 4.8), layout="constrained")
    axes.set_title(f"{title}\n", loc="left", fontsize=12, fontweight="bold")
    axes.text(0, 1.03, subtitle, transform=axes.transAxes, color=MUTED, fontsize=9)
    axes.tick_params(axis="y", length=0)
    return figure, axes


def _save(figure: Figure, path: Path) -> None:
    """Write the image without the version of matplotlib: same data, same file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=150, facecolor="white", metadata={"Software": None})
    plt.close(figure)


def draw_breaks(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Number of breaks by type, cut by severity."""
    rows = connection.execute(
        "SELECT break_type, severity, count(*) FROM breaks GROUP BY ALL"
    ).fetchall()
    counts = {(kind, severity): number for kind, severity, number in rows}
    totals = {
        kind: sum(counts.get((kind, severity), 0) for severity in SEVERITY_COLOURS)
        for kind in BREAK_TYPES
    }
    order = sorted(BREAK_TYPES, key=lambda kind: totals[kind])
    names = [label(kind) for kind in order]
    figure, axes = _new_figure(
        "Breaks found on the report date", "Number of breaks by type and severity"
    )
    left = [0] * len(order)
    for severity, colour in SEVERITY_COLOURS.items():
        widths = [counts.get((kind, severity), 0) for kind in order]
        style = {"color": colour, "edgecolor": "white", "linewidth": 1.5}
        axes.barh(names, widths, left=left, height=0.62, label=severity, **style)
        left = [start + width for start, width in zip(left, widths, strict=True)]
    for row, total in enumerate(left):
        axes.text(total + 0.7, row, str(total), va="center")
    axes.set_xlabel("Number of breaks")
    axes.legend(title="Severity", frameon=False, loc="lower right")
    _save(figure, path)


def draw_detection(rows: list[dict], coverage: float, seeds: int, path: Path) -> None:
    """Precision and recall of each break type on the test datasets."""
    scores = {
        row["name"]: (100 * float(row["precision"]), 100 * float(row["recall"]))
        for row in rows
        if row["family"] == "breaks" and row["reference_coverage"] == coverage
    }
    order = sorted(BREAK_TYPES, key=lambda kind: min(scores[kind]), reverse=True)
    precision = [scores[kind][0] for kind in order]
    recall = [scores[kind][1] for kind in order]
    positions = range(len(order))
    figure, axes = _new_figure(
        "Quality of the detection, by type of break",
        f"Pooled over {seeds} generated datasets that were not used to set the rules",
    )
    axes.hlines(positions, precision, recall, color=GREY, linewidth=2, zorder=1)
    dots = {"edgecolor": "white", "linewidth": 1.2}
    # The diamond is larger and behind, so both marks stay visible when the values are equal.
    recall_label = "Recall: share of the real breaks that are found"
    axes.scatter(
        recall, positions, s=170, color=ORANGE, marker="D", zorder=2, label=recall_label, **dots
    )
    precision_label = "Precision: share of the reported breaks that are real"
    axes.scatter(precision, positions, s=60, color=BLUE, zorder=3, label=precision_label, **dots)
    axes.set_yticks(positions, [label(kind) for kind in order])
    axes.set_xlim(max(0.0, 5 * (min(precision + recall) // 5)), 100.6)
    axes.xaxis.set_major_formatter("{x:.0f}%")
    axes.grid(axis="x", color="#ececec")
    axes.set_axisbelow(True)
    figure.legend(loc="outside lower center", frameon=False, ncols=2, fontsize=9)
    _save(figure, path)
