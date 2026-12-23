# Methodology

## Data

`src/trade_recon/generate.py` draws 100 trades a day over 20 business days on 40 invented equities.
ISIN codes start with `ZZ`, which is not assigned to any country, so they cannot be real securities.
The generator reproduces situations that make a reconciliation difficult even without any error:

- the counterparty quotes our reference for 70% of the trades only;
- 8% of the trades are reported as 2 to 4 fills at different prices;
- 25% of the trades have a price rounded to two decimals on the statement;
- 3% of the trades repeat the previous one, with the same quantity and price;
- the statement has other column names, another date format, and the opposite side (our purchase is
  their sale).

Then errors are injected, each with its own probability, so a trade can carry several of them:
missing on one side, sent or booked twice, wrong price, quantity, currency or settlement date, wrong
digit in an identifier, identifier in another format. They are saved in `data/truth`, which only the
evaluation reads.

## Matching

The rules go from strict to loose, and a row that is matched leaves the list. A loose rule therefore
cannot take a row that a strict rule can explain.

**References.** A quoted reference is used only if the trade it points to is plausible (same side,
same day, same ISIN). A wrong digit often gives the reference of another real trade. When a trade is
quoted by a trusted reference, only the lines that quote it can be matched with it.

**One best partner.** In rules 2, 3 and 4, a pair is kept only if each side is the best choice of
the other one. The rule is run again until it adds nothing. A plain join would create several pairs
for the same trade: on the example dataset, a join on all the fields gives 111 wrong pairs.

**Split trades.** Without a reference, the rule tries the combinations of up to 5 open lines with
the same instrument, side, dates and currency. The quantity must be exact and the average price must
agree.

**Differences.** Rule 4 links the same trade despite a difference. "Same trade, wrong price" tells
the reader what to correct, while two missing trades would not.

## Choices and rejected alternatives

| Choice | Alternative tried or considered | Reason |
|---|---|---|
| Price tolerance of 0.005 | 0, 0.001, 0.01, 0.05, and 1 to 10 basis points | See the table below |
| Combinations of lines for split trades | Add up all the open lines of the same group | On the 10 choice datasets, false "missing in book" went from 169 to 80 |
| Ordered rules in SQL | One similarity score with weights | Weights are hard to justify to an auditor. A rule can be read and challenged |
| DuckDB | SQLite | Real date type, window functions with `QUALIFY`, lists for the combinations, still one local file |
| Two amounts for the severity | A statistical score | The team must be able to check the severity by hand |

Price tolerance, 10 choice datasets, 391 injected price errors
([results/price_tolerance.csv](../results/price_tolerance.csv)):

| Tolerance | Errors found | Missed | False alarms |
|---|---|---|---|
| 0 | 378 | 13 | 5,391 |
| **0.005 (half a cent)** | **372** | **19** | **5** |
| 0.01 (one cent) | 360 | 31 | 5 |
| 1 basis point | 376 | 15 | 229 |
| 2 basis points | 336 | 55 | 63 |
| 5 basis points | 272 | 119 | 4 |

A rounding difference has a fixed size in currency, not in proportion to the price. This is why a
tolerance in basis points is too strict for cheap shares and too loose for expensive ones. This
result depends on the generator, where rounding is the only legitimate price difference. With
average prices computed differently on each side, the comparison should be made again.

## Severity

- **High**: EUR 500,000 or more. Or EUR 50,000 or more when the settlement date is reached and the
  break can block the settlement (missing trade, quantity, currency).
- **Medium**: EUR 50,000 or more, or older than 5 business days.
- **Low**: the rest, and every break with no amount at stake.

The limits are assumptions. The median trade is worth about EUR 300,000, and I set them so that
roughly a third of the breaks are High. With EUR 100,000 and 10,000, half of the list was
High, which gives no priority. The amount is the full value of the trade, or only the difference for
a price or a quantity. Amounts are added per break: a trade with two breaks counts twice.

## Evaluation

- Example dataset: seed 2026. Seeds 1 to 10 were used to write the rules and choose the tolerance.
- Test: seeds 201 to 220, run on the final rules. An earlier version was measured on seeds 101 to 120.
  Its precision was 60.5% on "missing in book", which led to the present rule for split trades. These
  seeds were then dropped and replaced by new ones.
- A break is right only if both the type and the row are right. When an identifier is wrong on a
  line that is sent twice, both lines are expected.
- Counts of the 20 datasets are added before computing precision and recall.

Effect of the share of trades quoted with our reference, 20 test datasets
([results/scores_test_datasets.csv](../results/scores_test_datasets.csv)):

| Trades quoted | Pairs: precision | Pairs: recall | Breaks: precision | Breaks: recall | False alarms per dataset |
|---|---|---|---|---|---|
| 0% | 98.0% | 96.5% | 84.3% | 93.8% | 53 |
| 35% | 99.0% | 98.1% | 89.2% | 95.5% | 35 |
| 70% | 99.8% | 99.3% | 94.1% | 97.6% | 18 |
| 100% | 100.0% | 99.9% | 98.4% | 99.3% | 5 |

## Checks made on the result

1. The program stops if a row is lost or counted twice, or if the bridge from the book to the
   statement leaves one cent unexplained.
2. A test adds up the CSV files again with Python decimals and compares both ends of the bridge.
3. A test counts precision and recall again with Python sets.
4. Small cases are computed by hand in `tests/test_matching.py`: bridge, amounts, ages, severity.

The bridge proves that nothing is lost. It does not prove that the pairs are right: a wrong pair also
balances. Only the comparison with the injected errors shows that.
