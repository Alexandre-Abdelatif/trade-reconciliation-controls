"""Each rule on a few rows whose answer is known."""

import pytest
from conftest import Runner, book_row, line


def links(connection) -> set[tuple]:
    return set(connection.execute("SELECT trade_ref, statement_ref, rule FROM links").fetchall())


def breaks(connection) -> set[tuple]:
    return set(connection.execute("SELECT break_type, item_ref FROM breaks").fetchall())


def test_identical_rows_match_exactly(run: Runner):
    result = run([book_row("TRD-000001")], [line("S1")])
    assert links(result) == {("TRD-000001", "S1", "1 exact")}
    assert breaks(result) == set()


def test_two_identical_trades_are_paired_once_each(run: Runner):
    result = run([book_row("TRD-000001"), book_row("TRD-000002")], [line("S1"), line("S2")])
    assert links(result) == {("TRD-000001", "S1", "1 exact"), ("TRD-000002", "S2", "1 exact")}


@pytest.mark.parametrize(
    ("price", "rule", "expected"),
    [
        ("50.0050", "2 tolerance", set()),  # exactly the tolerance
        ("50.0051", "4 with difference", {("price", "TRD-000001")}),
        ("49.9949", "4 with difference", {("price", "TRD-000001")}),
    ],
)
def test_price_tolerance_limit(run: Runner, price: str, rule: str, expected: set):
    result = run([book_row("TRD-000001")], [line("S1", deal_price=price)])
    assert links(result) == {("TRD-000001", "S1", rule)}
    assert breaks(result) == expected


def test_fills_are_added_up(run: Runner):
    fills = [
        line("S1", nominal=60, deal_price="50.0200"),
        line("S2", nominal=40, deal_price="49.9700"),  # average: 50.0000
    ]
    result = run([book_row("TRD-000001")], fills)
    assert links(result) == {("TRD-000001", "S1", "3 split"), ("TRD-000001", "S2", "3 split")}
    assert breaks(result) == set()


def test_two_split_trades_of_the_same_day_are_separated(run: Runner):
    book = [book_row("TRD-000001", quantity=100), book_row("TRD-000002", quantity=70)]
    fills = [
        line("S1", nominal=61),
        line("S2", nominal=39),
        line("S3", nominal=33),
        line("S4", nominal=37),
    ]
    found = {(trade, ref) for trade, ref, _ in links(run(book, fills))}
    assert found == {
        ("TRD-000001", "S1"),
        ("TRD-000001", "S2"),
        ("TRD-000002", "S3"),
        ("TRD-000002", "S4"),
    }


def test_missing_fill_is_a_quantity_break_only(run: Runner):
    fills = [
        line("S1", client_ref="TRD-000001", nominal=30, deal_price="50.1000"),
        line("S2", client_ref="TRD-000001", nominal=20, deal_price="50.2000"),
    ]
    assert breaks(run([book_row("TRD-000001")], fills)) == {("quantity", "TRD-000001")}


def test_unmatched_rows_are_missing_trades(run: Runner):
    result = run([book_row("TRD-000001")], [line("S1", security_id="ZZ0000000002", nominal=7)])
    assert breaks(result) == {("missing_in_statement", "TRD-000001"), ("missing_in_book", "S1")}


def test_a_purchase_never_matches_a_purchase(run: Runner):
    # The counterparty must report the opposite side.
    result = run([book_row("TRD-000001")], [line("S1", direction="BUY")])
    assert links(result) == set()


def test_duplicates_are_not_missing_trades(run: Runner):
    twice_sent = [line("S1", client_ref="TRD-000001"), line("S2", client_ref="TRD-000001")]
    twice_booked = [
        book_row("TRD-000001"),
        book_row("TRD-000002", quantity=8),
        book_row("TRD-000003", quantity=8),
    ]
    result = run(twice_booked, [*twice_sent, line("S3", nominal=8)])
    assert breaks(result) == {("duplicate_in_statement", "S2"), ("duplicate_in_book", "TRD-000003")}


def test_currency_and_settlement_date_breaks(run: Runner):
    result = run([book_row("TRD-000001")], [line("S1", ccy="USD", value_date="02/12/2026")])
    assert breaks(result) == {("currency", "TRD-000001"), ("settlement_date", "TRD-000001")}


@pytest.mark.parametrize("written", ["trd000001", "TRD 000001", "000001"])
def test_reference_format_does_not_prevent_the_match(run: Runner, written: str):
    result = run([book_row("TRD-000001")], [line("S1", client_ref=written, deal_price="51.0")])
    assert breaks(result) == {("identifier_format", "S1"), ("price", "TRD-000001")}


def test_wrong_isin_is_matched_on_the_other_fields(run: Runner):
    result = run([book_row("TRD-000001")], [line("S1", security_id="ZZ0000000009")])
    assert breaks(result) == {("identifier_wrong", "S1")}


def test_reference_of_another_trade_is_not_trusted(run: Runner):
    book = [book_row("TRD-000001"), book_row("TRD-000002", isin="ZZ0000000002", quantity=5)]
    result = run(book, [line("S1", client_ref="TRD-000002")])
    assert links(result) == {("TRD-000001", "S1", "1 exact")}
    assert ("identifier_wrong", "S1") in breaks(result)


def test_reference_decides_between_two_identical_trades(run: Runner):
    # Only the second trade is reported, twice. The first one must stay unmatched.
    book = [book_row("TRD-000001"), book_row("TRD-000002")]
    lines = [line("S1", client_ref="TRD-000002"), line("S2", client_ref="TRD-000002")]
    result = run(book, lines)
    assert links(result) == {("TRD-000002", "S1", "1 exact")}
    assert ("duplicate_in_statement", "S2") in breaks(result)


def test_severity_amount_and_age_computed_by_hand(run: Runner):
    # 200 USD of difference at 0.90 is 180 EUR. 27 November is one business day before the 30th.
    # The second trade is worth 20,000 x 50 = 1,000,000 EUR. The third is worth 60,000 EUR: it is
    # High only because its settlement date (the 24th) is already reached.
    usd = {"isin": "ZZ0000000002", "currency": "USD"}
    old = {"trade_date": "2026-11-20", "settlement_date": "2026-11-24", "quantity": 1200}
    book = [
        book_row("TRD-000001", **usd),
        book_row("TRD-000002", quantity=20000),
        book_row("TRD-000003", **old),
    ]
    statement = [line("S1", security_id="ZZ0000000002", ccy="USD", deal_price="52.0000")]
    rows = run(book, statement).execute(
        "SELECT item_ref, severity, amount_eur, age_days FROM breaks ORDER BY item_ref"
    )
    assert rows.fetchall() == [
        ("TRD-000001", "Low", 180.0, 1),
        ("TRD-000002", "High", 1_000_000.0, 1),
        ("TRD-000003", "High", 60_000.0, 6),
    ]


def test_bridge_computed_by_hand(run: Runner):
    # Book: 100 x 50 + 10 x 20 + 3 x 50 = 5,350.  Statement: 90 x 51 + 4 x 50 = 4,790.
    # The quoted trade differs by price, 100 x 1 = 100, and quantity, -10 x 51 = -510.
    book = [
        book_row("TRD-000001"),
        book_row("TRD-000002", quantity=10, price="20.0000"),
        book_row("TRD-000003", quantity=3),
    ]
    statement = [
        line("S1", client_ref="TRD-000001", nominal=90, deal_price="51.0000"),
        line("S2", nominal=4, value_date="03/12/2026"),
    ]
    bridge = dict(run(book, statement).execute("SELECT label, amount_eur FROM bridge").fetchall())
    assert bridge["Internal book"] == pytest.approx(5350)
    assert bridge["Trades missing in the statement"] == pytest.approx(-350)
    assert bridge["Trades missing in the book"] == pytest.approx(200)
    assert bridge["Price differences above the tolerance"] == pytest.approx(100)
    assert bridge["Quantity differences"] == pytest.approx(-510)
    assert bridge["Counterparty statement"] == pytest.approx(4790)
    assert bridge["Unexplained difference"] == pytest.approx(0)


def test_same_line_without_the_reference_is_not_called_a_duplicate(run: Runner):
    # It can be a second genuine trade that nobody booked.
    lines = [line("S1", client_ref="TRD-000001"), line("S2")]
    assert breaks(run([book_row("TRD-000001")], lines)) == {("missing_in_book", "S2")}


def test_fills_that_do_not_reach_the_quantity_are_not_a_split(run: Runner):
    fills = [line("S1", nominal=60), line("S2", nominal=37)]
    rules = {rule for _, _, rule in links(run([book_row("TRD-000001")], fills))}
    assert "3 split" not in rules


def test_quoted_trade_is_kept_for_the_line_that_quotes_it(run: Runner):
    # The line that quotes the trade is rejected (JPY has no rate). The other line looks similar,
    # but taking it instead would hide the problem.
    lines = [line("S1", client_ref="TRD-000001", ccy="JPY"), line("S2", deal_price="51.0")]
    assert links(run([book_row("TRD-000001")], lines)) == set()
