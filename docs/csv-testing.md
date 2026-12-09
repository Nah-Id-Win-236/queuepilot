# CSV test pack and live debugging

The complete pack contains **31 CSV files**: 24 valid files and seven deliberate invalid inputs. The independent expected results and file hashes are in its `manifest.json`; a standard-library oracle computes them without calling QueuePilot's processing code.

## Included datasets

| Files                                                       | Purpose                                                                                                                                                            |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `iris.csv`                                                  | Public ML data: 150 rows, four measurements and a species label.                                                                                                   |
| `wine.csv`                                                  | Public ML data: 178 rows, 13 measurements and a class label.                                                                                                       |
| Six correctness CSVs                                        | Whitespace, duplicate rows, missing-value literals, all-missing/header-only inputs, UTF-8 BOM, Unicode, quoted commas/newlines and large-offset numeric precision. |
| `runtime_training_00.csv` through `runtime_training_11.csv` | Twelve distinct generated files, varying size, width, text/numeric mix, whitespace, missing values and duplicates.                                                 |
| `runtime_holdout_00.csv` through `runtime_holdout_03.csv`   | Four reserved generated files for first-time inference after fitting the runtime model.                                                                            |
| Seven `invalid_*.csv` files                                 | Wrong field counts, unclosed quotes, duplicate headers, invalid encoding, NUL bytes, too many columns and 500,001 rows.                                            |

QueuePilot's ML predicts **processing duration**. It does not train an Iris/Wine classifier. Their target columns are ordinary input data for profiling/cleaning. The runtime model learns from file metadata and measured job durations, not these original classification labels.

## Use and reproduce

Ready-to-upload small examples are in `examples/csv/`. Generate the complete pack locally:

```powershell
python -m scripts.prepare_test_data --output .local/test-csv
python -m scripts.check_csv_pack --folder .local/test-csv --output examples/csv-check-results.json
```

Start QueuePilot before the second command. The live check uploads public/generated data to **127.0.0.1:8770 only**, creates recognisable `check_` jobs, verifies profile and downloaded cleaning results, fits a model after the initial batch, then submits the reserved files. It leaves those test jobs and the explicitly fitted model in local history for inspection. It never removes user jobs.

Expected live outcomes are 48 successful jobs, three terminal malformed/row-limit jobs with one attempt each, and four API rejections. The check downloads summaries and cleaned CSVs and compares their values/rows to the independent oracle, rather than treating HTTP success as correctness.

Do not reuse already-processed holdout contents and call them unseen. On a later run, generate a fresh runtime pack with e.g. `--seed-offset 10000`. The checker rejects overlap between the reserved file hashes and prior successful processing history. Repeated file families still share a generator, so this is a narrow holdout, not a production-distribution study. Later explicit retraining can use completed holdout jobs; their first-inference result remains a historical measurement.

## Verified live result — 9 December 2026

The release 0.1.1 check completed **51 jobs**: 48 successes and three expected terminal invalid-input failures, plus **four expected HTTP 422 rejections** before job creation. All profile values, cleaned rows and downloaded summaries passed independent checks. The automated suite has **68 passing tests**.

Explicit retraining used 21 distinct source-file identities from the initial CSV batch and the existing demo file; the grouped internal split had 15 training files and six test files, with zero hash overlap. Internal mean absolute runtime error was 0.0290 s for the model versus 0.0225 s for the median baseline.

Four reserved generated CSVs were then first submitted for eight inference jobs. Mean absolute runtime error was **0.0115 s for the model versus 0.00108 s for the baseline**. The model did not outperform the baseline on this small workload. Subprocess startup dominates many short jobs, and these four related-generator files do not establish production accuracy. FIFO remains the default; no policy was switched automatically. The fitted artifact and recognisable `check_` jobs remain available locally for inspection.

## Bugs found and corrected

- **Numeric precision:** computing variance as `E[x²] - E[x]²` returned zero for `1000000000000, 1000000000001, 1000000000002`. The processor now centres numeric values and merges central moments across chunks. Tests cover both the three-row case and a 20,001-row, multiple-chunk case. Extremely unrepresentable second moments are reported as null; finite JSON is preserved.
- **Model lifecycle:** deleting a previously loaded model left its cached object active. Missing or malformed trusted local artifacts now clear the cache and fall back to operation-median/cold-start estimates.
- **Concurrent model saves:** training used a shared temporary filename. Unique temporary files protect atomic replacement when saves overlap, with a bounded retry for transient Windows sharing violations. The final regression run passed all 68 tests.
- **Unseen operation:** an artifact fitted only on one operation no longer applies that model blindly to a different operation; the other operation uses its baseline until represented in training.
- **Demo usefulness:** the generated UI sample now contains exact repeated records, so deduplication has an observable result as well as whitespace trimming.
- **Long queue history:** testing created over 50 jobs and exposed an unnecessarily tall queue. The table now has a bounded scroll area so job details remain accessible. The updated browser sample was checked to produce 1,500 rows from 3,000 input rows.

The earlier benchmark remains a record of release 0.1.0. The follow-up CSV checks cover release 0.1.1; do not merge their numbers into a single accuracy percentage. See `examples/csv-check-results.json` for the actual live outcome and separate runtime holdout results.

The corrected numeric result was also inspected in the browser: [precision verification screenshot](images/precision-check.jpg).

## Dataset attribution and licences

Iris: Fisher, R. (1936). _Iris_ [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C56C76. Source: https://archive.ics.uci.edu/dataset/53/iris.

Wine: Aeberhard, S. & Forina, M. (1992). _Wine_ [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5PC7J. Source: https://archive.ics.uci.edu/dataset/109/wine.

Both UCI pages list **CC BY 4.0**, linked at https://creativecommons.org/licenses/by/4.0/. These CSVs are exports of scikit-learn's bundled versions: headers were added/renamed; Iris class labels were expanded to species names; Wine labels were restored to 1-3. They may differ from historical UCI file variants. No endorsement is implied. Their dataset licence is separate from QueuePilot's MIT code licence. All other pack data is generated for this project and contains no private user data.
