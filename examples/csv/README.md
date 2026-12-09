# Small ready-to-upload CSVs

Upload these in QueuePilot at http://127.0.0.1:8770. Try **Profile dataset** first, then **Clean dataset** with trimming and deduplication enabled.

- `iris.csv`: 150 public ML records, four numeric features and a species column.
- `wine.csv`: 178 public ML records, 13 numeric features and a class column.
- `mixed_orders.csv`: six synthetic records; trimming/deduplication produces four rows.
- `precision_offset.csv`: three values near one trillion; population standard deviation should be about 0.81649658, not zero.
- `quoted_unicode.csv`: UTF-8 BOM, Unicode, commas, quotes and a newline inside a field.
- `header_only.csv`, `all_missing.csv`, `literal_missing_names.csv`: empty-data and missing-value semantics. Literal `NA`, `null`, etc. are retained as text.

The full generated pack additionally supplies 12 runtime-training files, four separate runtime-holdout files and seven deliberately invalid inputs. Run `python -m scripts.prepare_test_data` from the repository root to generate it, or use the prepared test ZIP supplied with this project.

**Attribution:** Iris (Fisher, 1936), https://doi.org/10.24432/C56C76; Wine (Aeberhard & Forina, 1992), https://doi.org/10.24432/C5PC7J. Both are listed by UCI under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), separate from the code's MIT licence. These are scikit-learn bundled-data exports with headers and target-label changes described in [the dataset guide](../../docs/csv-testing.md). Other data here is generated for QueuePilot. No endorsement is implied.
