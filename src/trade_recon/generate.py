"""Generate the synthetic trades, the counterparty statement and the list of injected errors.

Nothing here comes from a real market or a real company. ISIN codes start with "ZZ", a country
code that is never assigned, so they cannot point to a real security.
"""

import csv
import random
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

from trade_recon.config import Config

ROUND_LOTS = (100, 200, 250, 500, 1000, 2000, 5000)

INSTRUMENT_COLUMNS = ("isin", "name", "currency")
BOOK_COLUMNS = (
    "trade_ref", "trade_date", "settlement_date", "isin", "side", "quantity", "price", "currency",
)  # fmt: skip
STATEMENT_COLUMNS = (
    "statement_ref", "client_ref", "deal_date", "value_date", "security_id", "direction",
    "nominal", "deal_price", "ccy",
)  # fmt: skip
TRUTH_LINK_COLUMNS = ("trade_ref", "statement_ref")
TRUTH_BREAK_COLUMNS = ("break_type", "item_ref", "note")


@dataclass
class Trade:
    """One trade as it really happened."""

    trade_date: date
    settlement_date: date
    isin: str
    side: str
    quantity: int
    price: float
    currency: str
    trade_ref: str = ""
    in_book: bool = True
    copied: bool = False  # booked a second time by mistake
    fills: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class Line:
    """One line of the counterparty statement."""

    trade: Trade
    client_ref: str
    settlement_date: date
    isin: str
    quantity: int
    price: float
    currency: str
    errors: list[tuple[str, str]] = field(default_factory=list)  # errors carried by this line
    is_copy: bool = False
    statement_ref: str = ""


@dataclass
class Dataset:
    """Rows of the five generated files, in the order of the column constants above."""

    instruments: list[tuple]
    book: list[tuple]
    statement: list[tuple]
    truth_links: list[tuple]
    truth_breaks: list[tuple]


def add_business_days(day: date, count: int) -> date:
    """Move by a number of weekdays, forward or backward. Public holidays are ignored."""
    step = 1 if count > 0 else -1
    while count != 0:
        day += timedelta(days=step)
        if day.isoweekday() <= 5:
            count -= step
    return day


def isin_check_digit(body: str) -> str:
    """Check digit of an ISIN (Luhn algorithm on the letters turned into numbers)."""
    digits = "".join(str(int(char, 36)) for char in body)
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char) * (2 if position % 2 == 0 else 1)
        total += value // 10 + value % 10
    return str(-total % 10)


def make_instruments(count: int, currencies: list[str], rng: random.Random) -> list[tuple]:
    """Invent a list of equities."""
    rows = []
    for number in range(1, count + 1):
        body = f"ZZ{rng.randrange(10**9):09d}"
        name = f"Synthetic Equity {number:02d}"
        rows.append((body + isin_check_digit(body), name, rng.choice(currencies)))
    return rows


def make_trades(config: Config, instruments: list[tuple], rng: random.Random) -> list[Trade]:
    """Draw the true trades, day by day, and give each one its reference."""
    data = config.data
    level = {isin: rng.uniform(8, 400) for isin, _, _ in instruments}
    first_day = add_business_days(data.report_date, 1 - data.business_days)
    trades: list[Trade] = []
    for offset in range(data.business_days):
        day = add_business_days(first_day, offset)
        level = {isin: price * (1 + rng.gauss(0, 0.012)) for isin, price in level.items()}
        today: list[Trade] = []
        for _ in range(data.trades_per_day):
            if today and rng.random() < data.repeat_rate:
                today.append(replace(today[-1]))
                continue
            isin, _, currency = rng.choice(instruments)
            quantity = rng.choice(ROUND_LOTS) if rng.random() < 0.5 else rng.randrange(20, 5000)
            price = round(level[isin] * (1 + rng.gauss(0, 0.003)), 4)
            side = rng.choice(("BUY", "SELL"))
            settlement = add_business_days(day, 2)
            today.append(Trade(day, settlement, isin, side, quantity, price, currency))
        copies = []
        for trade in today:
            if rng.random() < data.split_rate:
                split_into_fills(trade, rng)
            trade.in_book = rng.random() >= data.error_rates["missing_in_book"]
            if trade.in_book and rng.random() < data.error_rates["duplicate_in_book"]:
                copies.append(replace(trade, copied=True))
        trades += today + copies
    for number, trade in enumerate(trades):
        if trade.in_book:
            trade.trade_ref = f"TRD-{100001 + number}"
    return trades


def split_into_fills(trade: Trade, rng: random.Random) -> None:
    """Cut a trade into 2 to 4 fills. The book keeps one line at the average price."""
    cuts = sorted(rng.sample(range(1, trade.quantity), rng.randint(1, 3)))
    sizes = [end - start for start, end in zip([0, *cuts], [*cuts, trade.quantity], strict=True)]
    trade.fills = [(size, round(trade.price * (1 + rng.gauss(0, 0.0005)), 4)) for size in sizes]
    trade.price = round(sum(size * price for size, price in trade.fills) / trade.quantity, 4)


def change_one_digit(text: str, rng: random.Random) -> str:
    """Replace one digit of an identifier by another one."""
    position = rng.choice([i for i, char in enumerate(text) if char.isdigit()])
    digit = rng.choice([d for d in "0123456789" if d != text[position]])
    return text[:position] + digit + text[position + 1 :]


def wrong_quantity(quantity: int, rng: random.Random) -> int:
    """Swap two neighbouring digits, or move the quantity by 1 to 20% when that changes nothing."""
    text = str(quantity)
    swaps = [
        int(text[:i] + text[i + 1] + text[i] + text[i + 2 :])
        for i in range(len(text) - 1)
        if text[i] != text[i + 1] and not (i == 0 and text[1] == "0")
    ]
    if swaps and rng.random() < 0.5:
        return rng.choice(swaps)
    return quantity + rng.choice((-1, 1)) * max(1, round(quantity * rng.uniform(0.01, 0.20)))


def make_lines(trade: Trade, config: Config, rng: random.Random, truth: list[tuple]) -> list[Line]:
    """Write one trade as the counterparty reports it, with errors, and record these errors."""
    data = config.data

    def hit(error: str) -> bool:
        return rng.random() < data.error_rates[error]

    if trade.in_book and hit("missing_in_statement"):
        truth.append(("missing_in_statement", trade.trade_ref, "trade not reported"))
        return []

    quoted = trade.in_book and rng.random() < data.reference_coverage
    fills = trade.fills or [(trade.quantity, trade.price)]
    lines = [
        Line(
            trade, trade.trade_ref if quoted else "", trade.settlement_date, trade.isin,
            quantity, price, trade.currency,
        )
        for quantity, price in fills
    ]  # fmt: skip

    # A trade unknown to the book has nothing to be compared with: it carries no other error.
    if trade.in_book:
        if hit("price"):
            shift = rng.choice((-1, 1)) * 10 ** rng.uniform(-4, -1.3)  # 1 to 500 basis points
            for line in lines:
                line.price = max(0.01, round(line.price * (1 + shift), 4))
            truth.append(("price", trade.trade_ref, f"price moved by {shift * 1e4:.1f} bp"))
        if hit("quantity"):
            if len(lines) > 1:
                removed = lines.pop(rng.randrange(len(lines)))
                note = f"fill of {removed.quantity} not reported"
            else:
                lines[0].quantity = wrong_quantity(trade.quantity, rng)
                note = f"quantity {trade.quantity} reported as {lines[0].quantity}"
            truth.append(("quantity", trade.trade_ref, note))
        if hit("currency"):
            other = rng.choice([code for code in config.fx_to_eur if code != trade.currency])
            for line in lines:
                line.currency = other
            truth.append(("currency", trade.trade_ref, f"{trade.currency} reported as {other}"))
        if hit("settlement_date"):
            shift_days = rng.choice((-1, 1, 2, 3))
            for line in lines:
                line.settlement_date = add_business_days(trade.settlement_date, shift_days)
            note = f"settlement moved by {shift_days:+d} business days"
            truth.append(("settlement_date", trade.trade_ref, note))
        if hit("identifier_wrong"):
            spoil_identifier(rng.choice(lines), quoted, rng)
        if hit("identifier_format"):
            reformat_identifier(rng.choice(lines), quoted, rng)

    if rng.random() < data.rounding_rate:
        for line in lines:
            line.price = round(line.price, 2)
    if hit("duplicate_in_statement"):
        original = rng.choice(lines)
        lines.append(replace(original, is_copy=True, errors=list(original.errors)))
    return lines


def spoil_identifier(line: Line, quoted: bool, rng: random.Random) -> None:
    """Put a typing error in the ISIN or in our reference."""
    if quoted and rng.random() < 0.5:
        line.client_ref = change_one_digit(line.client_ref, rng)
        line.errors.append(("identifier_wrong", "wrong digit in our reference"))
    else:
        line.isin = change_one_digit(line.isin, rng)
        line.errors.append(("identifier_wrong", "wrong digit in the ISIN"))


def reformat_identifier(line: Line, quoted: bool, rng: random.Random) -> None:
    """Write the ISIN or our reference in an unusual way without changing its meaning."""
    if quoted and rng.random() < 0.5:
        digits = line.client_ref[4:]
        line.client_ref = rng.choice((digits, f"trd{digits}", f"TRD {digits}", f"Trd/{digits}"))
        line.errors.append(("identifier_format", "our reference in another format"))
    else:
        code = line.isin
        line.isin = rng.choice(
            (code.lower(), f"{code[:2]} {code[2:11]} {code[11:]}", f"{code[:2]}-{code[2:]}")
        )
        line.errors.append(("identifier_format", "ISIN in another format"))


def generate(config: Config) -> Dataset:
    """Build the full dataset. The same configuration always gives the same rows."""
    rng = random.Random(config.data.seed)
    instruments = make_instruments(config.data.instruments, list(config.fx_to_eur), rng)
    trades = make_trades(config, instruments, rng)
    truth: list[tuple] = []
    lines: list[Line] = []
    for trade in trades:
        if trade.copied:
            truth.append(("duplicate_in_book", trade.trade_ref, "trade booked twice"))
        else:
            lines += make_lines(trade, config, rng, truth)

    # Statement order: by day, shuffled inside the day, copies sent after the originals.
    rng.shuffle(lines)
    lines.sort(key=lambda line: (line.trade.trade_date, line.is_copy))
    links: list[tuple] = []
    for number, line in enumerate(lines, start=1):
        line.statement_ref = f"STM-{number:06d}"
        truth += [(error, line.statement_ref, note) for error, note in line.errors]
        if line.is_copy:
            truth.append(("duplicate_in_statement", line.statement_ref, "line sent twice"))
        elif not line.trade.in_book:
            truth.append(("missing_in_book", line.statement_ref, "trade never booked"))
        else:
            links.append((line.trade.trade_ref, line.statement_ref))

    book = [
        (
            t.trade_ref, t.trade_date.isoformat(), t.settlement_date.isoformat(), t.isin, t.side,
            t.quantity, f"{t.price:.4f}", t.currency,
        )
        for t in trades
        if t.in_book
    ]  # fmt: skip
    # The counterparty writes the trade from its own point of view: our purchase is its sale.
    statement = [
        (
            line.statement_ref, line.client_ref, f"{line.trade.trade_date:%d/%m/%Y}",
            f"{line.settlement_date:%d/%m/%Y}", line.isin,
            "SELL" if line.trade.side == "BUY" else "BUY",
            line.quantity, f"{line.price:.4f}", line.currency,
        )
        for line in lines
    ]  # fmt: skip
    return Dataset(instruments, book, statement, sorted(links), sorted(truth))


def write_csv(path: Path, columns: tuple[str, ...], rows: Iterable[tuple]) -> None:
    """Write one CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def write_dataset(dataset: Dataset, folder: Path) -> None:
    """Write the inputs in `folder` and the answers in `folder/truth`."""
    write_csv(folder / "instruments.csv", INSTRUMENT_COLUMNS, dataset.instruments)
    write_csv(folder / "internal_book.csv", BOOK_COLUMNS, dataset.book)
    write_csv(folder / "counterparty_statement.csv", STATEMENT_COLUMNS, dataset.statement)
    write_csv(folder / "truth" / "links.csv", TRUTH_LINK_COLUMNS, dataset.truth_links)
    write_csv(folder / "truth" / "breaks.csv", TRUTH_BREAK_COLUMNS, dataset.truth_breaks)
