# Changelog

## 0.1.1 — 9 December 2026

- Add an attributed Iris/Wine and generated CSV test pack, independent expected results, and a live API/ML holdout checker.
- Fix loss of variance precision for large-offset numeric columns, including multi-chunk processing.
- Fall back safely when a trusted local model is missing/corrupt or lacks the requested operation.
- Use unique temporary model files and bounded Windows sharing-violation retries for concurrent saves.
- Make the built-in sample exercise actual row deduplication.
- Keep long queue histories inside a scrollable table so job details remain accessible.
- Version UI asset URLs so an older browser cache does not hide release fixes.
- Add regression coverage for these behaviours and valid/invalid CSV cases.

## 0.1.0 — 9 December 2026

- Initial local PostgreSQL job queue, CSV profiling/cleaning, recoverable workers, dashboard and runtime scheduling experiment.
