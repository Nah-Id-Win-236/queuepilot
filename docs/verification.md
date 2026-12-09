# Release verification — 0.1.0

**Follow-up 0.1.1:** 68 tests pass, including the new CSV pack and numeric/model-lifecycle regressions. A live API check verified 48 successful jobs, three expected one-attempt invalid failures and four upload rejections, with downloaded content checked against an independent oracle. The precision and model fallback fixes, dataset attribution and fresh-file ML holdout results are recorded in [CSV testing](csv-testing.md). The historical 0.1.0 results below are retained rather than rewritten as current measurements.

Verified on Windows with Python 3.13 and PostgreSQL 17.12 on 9 December 2026.

## Automated and integration checks

- The dedicated PostgreSQL archive was downloaded through the official Windows distributor and matched its published SHA256: `6ae2465747d38647b156ad2465b16a3e463e88e4b22bd8e154333144c7b04ef4`.
- A separate cluster on `127.0.0.1:5433` was initialised, with password authentication and an application role without superuser/database/role-creation privileges. No Windows service or automatic startup was installed.
- **33 tests passed**, exercising actual PostgreSQL transactions in isolated schemas and real CSV subprocesses. Coverage includes an actual terminated worker supervisor followed by recovery, three-attempt abandonment limits, concurrent claims, stale completions, cancellation, cleanup previews and upload boundaries. Ruff lint/format and JavaScript syntax checks passed.
- A full stop/start cycle was verified, including the database, API and two workers. Demo jobs survived. Windows virtual-environment launcher descendants are recorded and checked by command line/process creation time before stopping them; stopped workers are marked offline promptly.
- An editable installation and distributable wheel were built. The test run emitted a Starlette test-client deprecation warning and a NumPy overflow warning in the deliberately extreme-number fixture; neither failed a test. Extreme summaries remain valid JSON rather than emitting infinity/NaN.
- The complete benchmark executed 120 successful jobs from 60 generated files, followed by three paired live comparisons of six jobs with two workers each. The model split has 45 training and 15 test files, with no shared hashes. See the saved evaluation and discussion for results and limits.

An initial setup hit a Windows inherited-pipe wait; subprocess output was changed to a file and interrupted provisioning was resumed safely. An initial long benchmark produced fewer successful runtime samples than expected and was discarded. Immediate per-job success checks were added; the subsequent full run completed successfully. The specific cause of the first sample discrepancy was not established, so it is not presented as a known bug with a proven root-cause fix.

## Browser checks

The live local interface showed two ready workers. A generated 3,000-row CSV was submitted for profiling and completed with a numeric/missing-value summary. A second cleaning job completed, with 3,000 whitespace changes in that particular sample. A cleaned CSV downloaded through the browser. The experiment screen displayed the saved model metrics and separately labelled real-worker and simulated scheduling tables. Field notes rendered correctly, and no browser-console errors were observed during these checks.

![Queue and successful cleaning job](images/dashboard.jpg)

![Model and scheduling evidence](images/experiments.jpg)

## Scope

This is a verified local single-user portfolio release, not a hosted multi-user service. No paid API, cloud model, hosted runner or paid hosting was used. The repository remains private until its owner chooses otherwise. The tracked-file check found no local runtime directories, database/model artifacts or token-shaped credential candidates. Local runtime credentials, datasets, trained artifacts and database files are excluded from Git and distributable source archives.
