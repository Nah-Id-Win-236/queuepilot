# Contributing

Install the development dependencies and initialise the dedicated PostgreSQL database before running tests. Use synthetic or explicitly authorised, anonymised CSV data; never include credentials, personal information or proprietary datasets in examples, issues or screenshots.

Changes to queue ownership or state transitions should include regression coverage for concurrent claims and stale attempts. Do not weaken the lease-token completion guard. Changes to predictions must use only pre-execution features and retain a simple baseline and grouped test split. Report negative experiment results as well as positive ones.

Run `python -m pytest -q`, `python -m ruff check .`, `python -m ruff format --check .` and `node --check queuepilot/static/app.js`. The benchmark is a separate opt-in local check. Keep all required checks free of paid/cloud dependencies. No GitHub Actions workflow is enabled.

Explain the problem, resulting behaviour, verification and limitations in a pull request. Contributions are intended for inclusion under MIT; identify any separately licensed material and retain its notices. There is no guaranteed response or support schedule.
