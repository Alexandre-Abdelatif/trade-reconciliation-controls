"""Write the daily control report in Excel."""

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import duckdb
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from trade_recon.config import BREAK_TYPES, Config

TITLE = Font(name="Calibri", size=16, bold=True, color="1F3A5F")
SECTION = Font(name="Calibri", size=12, bold=True, color="1F3A5F")
HEADER = Font(name="Calibri", bold=True, color="FFFFFF")
NOTE = Font(name="Calibri", italic=True, color="595959")
BOLD = Font(name="Calibri", bold=True)
HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
THIN_LINE = Border(bottom=Side(style="thin", color="D9D9D9"))
SEVERITY_FILLS = {"High": "F8CBAD", "Medium": "FFE699", "Low": "E2EFDA"}
WHOLE, DAY, SHARE = "#,##0", "dd/mm/yyyy", "0.0%"

ACTIONS = {
    "missing_in_statement": "Ask the counterparty to confirm the trade",
    "missing_in_book": "Ask the trader whether the trade exists, then book it",
    "duplicate_in_statement": "Ask the counterparty to cancel the second line",
    "duplicate_in_book": "Check with the trader, then cancel the second booking",
    "price": "Compare with the order confirmation, correct the wrong side",
    "quantity": "Compare the fills with the order, look for a missing fill",
    "currency": "Check the currency before settlement",
    "settlement_date": "Agree on the settlement date with the counterparty",
    "identifier_wrong": "Ask the counterparty to correct the identifier",
    "identifier_format": "No action on the trade, ask for the standard format",
}

BREAKS_SQL = """
SELECT severity, break_type, amount_eur, age_days, if(settlement_due, 'yes', 'no'),
       trade_ref, statement_refs, trade_date, settlement_date, isin, side, currency,
       book_value, statement_value
FROM breaks
ORDER BY CASE severity WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
         amount_eur DESC, item_ref, break_type
"""
BREAKS_HEADERS = (
    "Severity",
    "Break",
    "Amount (EUR)",
    "Age (business days)",
    "Settlement date reached",
    "Our reference",
    "Statement line(s)",
    "Trade date",
    "Settlement date",
    "ISIN",
    "Our side",
    "Currency",
    "Internal book",
    "Statement",
    "Suggested action",
    "Status",
    "Comment",
)
COUNT_BY_SEVERITY = """
    count(*) FILTER (severity = 'High'), count(*) FILTER (severity = 'Medium'),
    count(*) FILTER (severity = 'Low'), count(*), sum(amount_eur)
"""


def label(break_type: str) -> str:
    """Readable name of a break type."""
    return break_type.replace("_", " ").capitalize()


def write_table(
    sheet: Worksheet,
    row: int,
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    formats: dict[int, str] | None = None,
) -> int:
    """Write a header and its rows from column A. Return the row after the last one."""
    for column, text in enumerate(headers, start=1):
        cell = sheet.cell(row, column, text)
        cell.font, cell.fill = HEADER, HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for offset, values in enumerate(rows, start=1):
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row + offset, column, value)
            cell.border = THIN_LINE
            if formats and column in formats:
                cell.number_format = formats[column]
    return row + len(rows) + 1


def set_widths(sheet: Worksheet, widths: Sequence[int]) -> None:
    """Set the column widths from column A."""
    for position, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(position)].width = width


def prepare_printing(sheet: Worksheet) -> None:
    """Landscape, one page wide, no grid."""
    sheet.sheet_view.showGridLines = False
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def add_severity_chart(sheet: Worksheet, header_row: int, last_row: int, anchor: str) -> None:
    """Stacked bars of the table 'Breaks by type and severity'."""
    chart = BarChart()
    chart.type, chart.grouping, chart.overlap = "bar", "stacked", 100
    chart.title = "Number of breaks by type and severity"
    data = Reference(sheet, min_col=2, max_col=4, min_row=header_row, max_row=last_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(Reference(sheet, min_col=1, min_row=header_row + 1, max_row=last_row))
    for series, colour in zip(chart.series, ("C0504D", "F2B134", "A6A6A6"), strict=True):
        series.graphicalProperties.solidFill = colour
    chart.x_axis.scaling.orientation = "maxMin"
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.legend.position = "b"
    chart.height, chart.width = 10.5, 19
    sheet.add_chart(chart, anchor)


def write_summary(
    sheet: Worksheet, connection: duckdb.DuckDBPyConnection, report_date: date, synthetic: bool
) -> None:
    """First sheet: the figures a manager reads."""

    def one(sql: str) -> int:
        return connection.execute(sql).fetchone()[0]

    sheet.title = "Summary"
    sheet["A1"] = "Trade reconciliation: daily control report"
    sheet["A1"].font = TITLE
    warning = " SYNTHETIC DATA: no real trade, client or counterparty." if synthetic else ""
    sheet["A2"] = f"Report date: {report_date:%d/%m/%Y}. Amounts in EUR at fixed rates.{warning}"
    sheet["A2"].font = NOTE

    trades = one("SELECT count(*) FROM book")
    clean = one(
        "SELECT count(*) FROM matched WHERE trade_ref NOT IN "
        "(SELECT trade_ref FROM breaks WHERE trade_ref IS NOT NULL)"
    )
    figures = [
        ("Trades in the internal book", trades, WHOLE),
        ("Lines on the counterparty statement", one("SELECT count(*) FROM raw_statement"), WHOLE),
        ("Trades matched without any break", clean, WHOLE),
        ("Share of the book matched without any break", clean / trades, SHARE),
        ("Breaks to investigate", one("SELECT count(*) FROM breaks"), WHOLE),
        ("of which High", one("SELECT count(*) FROM breaks WHERE severity = 'High'"), WHOLE),
        ("Rows rejected by the quality checks", one("SELECT count(*) FROM rejected_rows"), WHOLE),
    ]
    sheet["A4"] = "Key figures"
    sheet["A4"].font = SECTION
    for row, (text, value, number_format) in enumerate(figures, start=5):
        sheet.cell(row, 1, text).border = THIN_LINE
        cell = sheet.cell(row, 2, value)
        cell.number_format, cell.border, cell.font = number_format, THIN_LINE, BOLD

    sheet["A13"] = "Breaks by type and severity"
    sheet["A13"].font = SECTION
    found = connection.execute(
        f"SELECT break_type, {COUNT_BY_SEVERITY} FROM breaks GROUP BY 1"
    ).fetchall()
    by_type = {name: (0, 0, 0, 0, 0.0) for name in BREAK_TYPES}
    by_type |= {name: tuple(values) for name, *values in found}
    rows = [(label(name), *values) for name, values in by_type.items()]
    total = ("Total", *(sum(column) for column in zip(*by_type.values(), strict=True)))
    headers = ("Break", "High", "Medium", "Low", "Total", "Amount (EUR)")
    end = write_table(sheet, 14, headers, [*rows, total], {6: WHOLE})
    for column in range(1, 7):
        sheet.cell(end - 1, column).font = BOLD
    add_severity_chart(sheet, 14, 14 + len(rows), "H4")

    sheet.cell(end + 1, 1, "Age of the breaks").font = SECTION
    ages = connection.execute(
        f"SELECT age_bucket, {COUNT_BY_SEVERITY} FROM breaks GROUP BY 1 ORDER BY min(age_days)"
    ).fetchall()
    age_headers = ("Business days since the trade", *headers[1:])
    end = write_table(sheet, end + 2, age_headers, ages, {6: WHOLE})

    sheet.cell(end + 1, 1, "From the internal book to the statement").font = SECTION
    # Adding 0.0 turns the "minus zero" left by rounding into zero.
    bridge = connection.execute("SELECT label, round(amount_eur, 2) + 0.0 FROM bridge").fetchall()
    first = end + 3
    end = write_table(sheet, end + 2, ("Control total", "Value (EUR)"), bridge, {2: WHOLE})
    for row in (first, end - 2, end - 1):
        sheet.cell(row, 1).font = sheet.cell(row, 2).font = BOLD
    sheet.cell(end, 1, "The last line must be zero: every difference is explained.").font = NOTE
    set_widths(sheet, (44, 18, 10, 10, 10, 18, 3))


def write_breaks(sheet: Worksheet, connection: duckdb.DuckDBPyConnection) -> None:
    """Second sheet: the work list, most urgent first."""
    rows = [
        (row[0], label(row[1]), *row[2:], ACTIONS[row[1]], "Open", None)
        for row in connection.execute(BREAKS_SQL).fetchall()
    ]
    end = write_table(sheet, 1, BREAKS_HEADERS, rows, {3: WHOLE, 8: DAY, 9: DAY})
    last = max(end - 1, 2)
    for severity, colour in SEVERITY_FILLS.items():
        fill = PatternFill("solid", bgColor=colour)
        rule = CellIsRule(operator="equal", formula=[f'"{severity}"'], fill=fill)
        sheet.conditional_formatting.add(f"A2:A{last}", rule)
    status = DataValidation(type="list", formula1='"Open,In progress,Closed"', allow_blank=False)
    sheet.add_data_validation(status)
    status.add(f"P2:P{last}")
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(BREAKS_HEADERS))}{last}"
    sheet.row_dimensions[1].height = 32
    sheet.print_title_rows = "1:1"
    set_widths(sheet, (10, 24, 14, 11, 12, 13, 26, 12, 12, 15, 9, 10, 20, 20, 54, 12, 30))


def write_quality(sheet: Worksheet, connection: duckdb.DuckDBPyConnection) -> None:
    """Third sheet: result of each data quality check, then the rows concerned."""
    checks = connection.execute(
        """
        SELECT check_id, description, if(blocking, 'row rejected', 'warning'),
               count(row_ref) FILTER (source = 'book'),
               count(row_ref) FILTER (source = 'statement')
        FROM quality_checks LEFT JOIN quality_results USING (check_id)
        GROUP BY ALL ORDER BY check_id
        """
    ).fetchall()
    headers = ("Check", "What is checked", "Effect", "Internal book", "Statement")
    end = write_table(sheet, 1, headers, checks)
    sheet.cell(end, 1, "Q12 is only counted, its rows are not listed below.").font = NOTE
    details = connection.execute(
        """
        SELECT check_id, description, source, row_ref
        FROM quality_results JOIN quality_checks USING (check_id)
        WHERE check_id <> 'Q12' ORDER BY check_id, source, row_ref
        """
    ).fetchall()
    sheet.cell(end + 2, 1, "Rows concerned").font = SECTION
    write_table(sheet, end + 3, ("Check", "What is checked", "Source", "Row"), details)
    set_widths(sheet, (9, 58, 15, 14, 12))


def write_rules(sheet: Worksheet, connection: duckdb.DuckDBPyConnection, config: Config) -> None:
    """Last sheet: how the trades were matched and what the words mean."""
    counts = connection.execute(
        "SELECT rule, count(DISTINCT trade_ref), count(*) FROM links GROUP BY 1 ORDER BY 1"
    ).fetchall()
    end = write_table(sheet, 1, ("Matching rule", "Trades", "Statement lines"), counts)
    matching, severity = config.matching, config.severity
    notes = [
        "1 exact: all the fields are identical.",
        f"2 tolerance: only the price differs, by {matching.price_tolerance_abs} or less "
        f"(or {matching.price_tolerance_bps} basis points if larger).",
        "3 split: several statement lines add up to one trade.",
        "4 with difference: the same trade, but at least one field is different. This is a break.",
        f"High: {severity.high_amount:,.0f} EUR or more; or {severity.medium_amount:,.0f} EUR or "
        "more with the settlement date reached, for a missing trade, a quantity or a currency.",
        f"Medium: {severity.medium_amount:,.0f} EUR or more, or older than "
        f"{severity.old_after_days} business days.",
        "Low: the other breaks, and those without any amount at stake.",
        "Amount: value of the trade, or only the difference for a price or a quantity.",
        "A trade with two errors appears twice in the list of breaks.",
    ]
    for row, note in enumerate(notes, start=end + 1):
        sheet.cell(row, 1, note)
    set_widths(sheet, (24, 12, 16))


def write_report(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    report_date: date,
    path: Path,
    synthetic: bool,
) -> None:
    """Create the workbook from the result tables."""
    workbook = Workbook()
    write_summary(workbook.active, connection, report_date, synthetic)
    write_breaks(workbook.create_sheet("Breaks"), connection)
    write_quality(workbook.create_sheet("Data quality"), connection)
    write_rules(workbook.create_sheet("Rules"), connection, config)
    for sheet in workbook.worksheets:
        prepare_printing(sheet)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
