# Trade reconciliation and data controls

[![tests](https://github.com/Alexandre-Abdelatif/trade-reconciliation-controls/actions/workflows/tests.yml/badge.svg)](https://github.com/Alexandre-Abdelatif/trade-reconciliation-controls/actions/workflows/tests.yml)

**Question.** A trading desk keeps its own list of trades. The counterparty sends a statement of the
same trades. Which trades disagree, why, and which ones must be corrected first?

This project compares the two files with SQL rules, classifies each difference (a "break") and
writes the Excel report that an operations or middle-office team would open in the morning.

**All the data is synthetic.** It is generated in this repository with a fixed seed. Errors are
injected on purpose and recorded, so the quality of the detection can be measured.

## Answer

On the example dataset (1,989 trades and 2,310 statement lines over 20 business days):

- The two totals look close: EUR 922.2 million against EUR 920.3 million, a gap of 0.2%. Behind this
  gap there are **292 breaks, worth EUR 75.4 million**. Comparing totals is not a control.
- 88.7% of the trades match without any break.
- **89 breaks are ranked High. They are 30% of the list and 85% of the amount.** They come first.

![Breaks by type and severity](docs/breaks.png)

The rules were then tested on 20 other generated datasets that were not used to write them:

| 20 test datasets | Precision | Recall |
|---|---|---|
| Pairs: trade linked to the right statement lines | 99.8% | 99.3% |
| Breaks: right row and right type | 94.1% | 97.6% |
| Breaks, without the easy "identifier format" type | 92.6% | 97.0% |

Precision is the share of what is reported that is right. Recall is the share of what exists that
is found. For comparison, a join on the trade reference finds 68.5% of the pairs, and a join on
all the fields finds 55.1%.

![Precision and recall by type of break](docs/detection.png)

### What I would recommend to the team

1. **Work on the 89 High breaks first**, then on the oldest of the others: 212 of the 292 breaks
   are more than 5 business days old.
2. **Ask the counterparty to quote our trade reference on every line.** In the
   tests, false alarms fall from 18 per dataset when 70% of the trades are quoted to 5 when all of
   them are.
3. **Accept price differences up to half a cent, and no more.** This covers rounding to two
   decimals. A tolerance of 5 basis points, for example, would miss 30% of the wrong prices
   instead of 5%.

### What it gets wrong

I looked at the errors on the 10 datasets used to write the rules.

- **False "missing in book" (the weakest result, 75.8% precision on the test datasets).** 71 cases
  out of 80 come from the same situation: a trade reported in several fills, with an error, and
  with a fill that has no usable reference. The fills no longer agree with the trade in
  quantity, average price or date, so they are shown as unknown lines.
- **Identical trades.** Two trades can have the same instrument, side, day, quantity and price.
  62 of the 68 wrong pairs are swaps between such twins. If neither twin has an error, the report
  does not change. But a twin that is not reported can be called "booked twice" instead of "missing".
- **Small price errors.** An error smaller than the tolerance cannot be told from rounding.
- **Two errors on one trade without a reference.** If the quantity and the settlement date are both
  wrong, there is not enough evidence to link the two sides. The trade is reported as missing twice.

The wrong cases of the example dataset are in [results/wrong_cases.csv](results/wrong_cases.csv).

## The report

[docs/example_report.xlsx](docs/example_report.xlsx) has four sheets: a summary with the control
total, the breaks to investigate (sorted by severity, with a suggested action, a status list and a
comment column), the data quality checks, and the rules.

## How to run it

Python 3.12 or later.

```
python -m venv .venv
.venv\Scripts\activate            (Windows)   or   source .venv/bin/activate
pip install -r requirements.txt -e .
python -m trade_recon all
```

The last command takes two to five minutes. It generates the data, reconciles it, writes the report
in `output/` and reproduces every figure and chart above in `results/` and `docs/`.

To reconcile two files of your own with the same columns:

```
python -m trade_recon reconcile --book data/internal_book.csv --statement data/counterparty_statement.csv --instruments data/instruments.csv --report-date 2026-11-30
```

Tests: `pytest`. Every parameter is in [config.toml](config.toml).

## How it works

Python checks the files, gives the parameters to DuckDB and runs the SQL files in order:

| File in `src/trade_recon/sql` | Role |
|---|---|
| `01_load`, `02_staging` | Load as text, then same columns, types and identifier format on both sides |
| `03_quality_checks` | 12 checks. Five of them reject the row, the others are warnings |
| `04_match_exact` | Rule 1: all the fields are equal |
| `05_match_tolerance` | Rule 2: only the price differs, within the tolerance |
| `06_match_split` | Rule 3: several statement lines add up to one trade (one-to-many) |
| `07_match_difference` | Rule 4: same trade, but one field or more differs |
| `08_breaks` | Type, amount in EUR, age and severity of each break |
| `09_bridge` | Control total from the book to the statement |
| `10_evaluate`, `11_baselines` | Comparison with the injected errors, after the reconciliation |

Two controls stop the program if they fail. Every row must be matched, open or rejected, exactly
once. And the value of the book, plus the effect of each break, must give the value of the
statement to the cent. The tests compute the two totals and the scores again without SQL.

The reconciliation never reads the list of injected errors. A trade is only compared with
information available on the report date.

The choices, and the alternatives I rejected, are in [docs/methodology.md](docs/methodology.md).

## Limits and next steps

- The same person wrote the errors and the rules. On real files the scores would be lower, because
  real errors are less regular. The method for measuring them would be the same.
- Exchange rates are fixed, only weekends are skipped (no public holidays), and there is one
  counterparty and one type of product (equities).
- The report is a picture of one day. The next step is to keep the breaks of each day in the
  database, to separate new, open and closed breaks.
- Another step is to propose a trade for the fills that do not add up, as a suggestion to confirm
  by hand.

## Résumé en français

Ce projet rapproche le registre interne des opérations et le relevé d'une contrepartie.
Des règles SQL (DuckDB) relient les lignes : égalité, tolérance de prix, puis opérations découpées.
Chaque écart est classé par type, montant, ancienneté et gravité, dans un rapport Excel automatique.
Les données sont synthétiques et les erreurs injectées sont connues, ce qui permet de mesurer la détection.
Sur 20 jeux de test, 97,6 % des écarts sont trouvés et 94,1 % des écarts signalés sont réels.
