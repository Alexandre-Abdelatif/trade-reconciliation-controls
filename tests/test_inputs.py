"""Bad configuration, bad files and bad rows."""

from pathlib import Path

import duckdb
import pytest
from conftest import Runner, book_row, line

from trade_recon import __main__ as command_line
from trade_recon.__main__ import main
from trade_recon.config import ConfigError, load_config
from trade_recon.pipeline import ControlError, InputError, check_controls, check_file

CONFIG_TEXT = (Path(__file__).parents[1] / "config.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("split_rate = 0.08", "split_rate = 1.8", "split_rate"),
        ("max_fills = 5", "max_fills = 1", "max_fills"),
        ("high_amount = 500000", "high_amount = 5", "medium_amount"),
        ("price_tolerance_abs", "price_tolerence_abs", "unknown or missing parameter"),
        ("2026-11-30", "2026-11-29", "weekday"),
        ("[matching]", "[matching", "not a valid TOML file"),
    ],
)
def test_wrong_configuration_is_refused(tmp_path: Path, old: str, new: str, message: str):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG_TEXT.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "missing column"),
        ("key\n1\n", "missing column"),
        ("key,value\n", "no data"),
        ("key,value\n1,a\n1,b\n", "line 3, repeated key 1"),
        ("key,value\n,a\n", "line 2, empty key"),
        ("key,value\n1,a,b\n", "line 2 has 3 values, not 2"),
    ],
)
def test_wrong_file_is_refused(tmp_path: Path, content: str, message: str):
    path = tmp_path / "file.csv"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(InputError, match=message):
        check_file(path, ("key", "value"))


def test_file_in_another_encoding_is_refused(tmp_path: Path):
    path = tmp_path / "file.csv"
    path.write_bytes("key,value\n1,a\n2,société\n".encode("cp1252"))
    with pytest.raises(InputError, match="line 3 is not in UTF-8"):
        check_file(path, ("key", "value"))


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"deal_date": "2026-11-27"}, "Q01"),  # wrong date format
        ({"nominal": "1 00"}, "Q02"),
        ({"deal_price": "-50"}, "Q02"),
        ({"nominal": "100.7"}, "Q02"),  # must not be rounded to 101
        ({"deal_price": "nan"}, "Q02"),
        ({"deal_price": "inf"}, "Q02"),
        ({"direction": "B"}, "Q03"),
        ({"ccy": "JPY"}, "Q04"),
        ({"deal_date": "01/12/2026"}, "Q05"),  # after the report date
    ],
)
def test_unusable_row_is_rejected_and_reported(run: Runner, change: dict, check: str):
    result = run([book_row("TRD-000001")], [line("S1", **change)])
    failed = result.execute(
        "SELECT check_id FROM quality_results JOIN quality_checks USING (check_id) WHERE blocking"
    ).fetchall()
    assert failed == [(check,)]
    assert result.execute("SELECT count(*) FROM links").fetchone() == (0,)


def test_control_totals_detect_a_lost_row(run: Runner):
    result = run([book_row("TRD-000001")], [line("S1")])
    result.execute("DELETE FROM links")
    with pytest.raises(ControlError, match="not accounted for once"):
        check_controls(result)


def test_command_line_reports_a_missing_file(tmp_path: Path, monkeypatch, caplog):
    monkeypatch.chdir(Path(__file__).parents[1])
    arguments = ["reconcile", "--report-date", "2026-11-30", "--output", str(tmp_path)]
    for name in ("book", "statement", "instruments"):
        arguments += [f"--{name}", str(tmp_path / f"{name}.csv")]
    assert main(arguments) == 1
    assert "file not found" in caplog.text


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PermissionError(13, "Permission denied", "report.xlsx"), "report.xlsx: access denied"),
        (duckdb.IOException("file is already open"), "is another program using it"),
    ],
)
def test_command_line_reports_a_file_in_use(monkeypatch, caplog, error: Exception, message: str):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.chdir(Path(__file__).parents[1])
    monkeypatch.setattr(command_line, "run_reconcile", fail)
    arguments = ["reconcile", "--report-date", "2026-11-30"]
    for name in ("book", "statement", "instruments"):
        arguments += [f"--{name}", f"{name}.csv"]
    assert main(arguments) == 1
    assert message in caplog.text
