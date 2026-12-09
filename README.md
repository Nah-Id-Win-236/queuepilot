# QueuePilot

**Keep your data moving.** A local CSV-processing service with a PostgreSQL job queue, recoverable workers and a measured machine-learning scheduling experiment.

Submit a dataset, follow its attempts and download a result. Two independent workers process jobs while the API stays available. FIFO is the default; predicted-shortest-first and a 60-second ageing policy are available for comparison. Runtime prediction is conventional, locally trained ML, with no language model, paid API or cloud fallback.

## Run the prepared installation

On the computer where this project was prepared, use the supplied local launcher or run `python -m queuepilot start` from an installed environment. The default UI is **http://127.0.0.1:8770**. PostgreSQL uses a dedicated loopback instance on port 5433; no Windows service or automatic startup is installed.

## Set up a fresh installation

Python 3.11+ and PostgreSQL 17+ are required. On Windows, download the binary ZIP linked by the [official PostgreSQL Windows page](https://www.postgresql.org/download/windows/) and extract it. Downloads and ordinary local use require no paid service.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m queuepilot init --pg-bin "C:\path\to\pgsql\bin"
.\.venv\Scripts\python.exe -m queuepilot start
```

Alternatively, `./Start-QueuePilot.ps1 -PostgresBin "C:\path\to\pgsql\bin"` sets up the Python environment and starts the app. It does not silently download PostgreSQL. On later runs, omit `-PostgresBin`.

On macOS/Linux, use the equivalent virtual-environment Python and installed PostgreSQL binary directory. The Windows setup is the verified platform. Do not bind the API or database to public interfaces.

```powershell
python -m queuepilot doctor
python -m queuepilot stop
```

Preview old-result cleanup with `python -m queuepilot prune --older-than-days 7`. Add `--apply` only when you intend to remove those completed jobs and their input/result files. Queued and running jobs are excluded. The trained model is retained.

`stop` verifies recorded process command lines, stops QueuePilot's API/workers and shuts down only its configured database cluster. Other PostgreSQL installations are left alone. User datasets are retained.

## Useful CSV operations

For ready-to-upload datasets, open [the CSV examples](examples/csv/README.md). The [CSV test guide](docs/csv-testing.md) covers the complete 31-file pack, real Iris/Wine attribution, generated runtime-training/holdout files, independent expected results and live app checks.

- **Profile:** row/column counts, duplicate rows, missing values, inferred numeric/mixed/empty columns, and numeric summaries in JSON. Empty and whitespace-only strings count as missing; literal strings such as `NA` are preserved. Numeric summaries use finite numeric values and floating-point arithmetic.
- **Clean:** independently select trimming surrounding whitespace and removing exact duplicate rows. Deduplication follows trimming when both are selected. A new CSV and JSON change summary are produced; the original is preserved. No imputation, arbitrary code, external URL fetching or silent type conversion.
- UTF-8/BOM CSV, up to 25 MB, 100 unique non-empty column names and 500,000 records. Quoted multiline fields are supported. Headers are validated at submission; full structural validation occurs in the worker, and malformed files fail without automatic retries.
- Progress is approximate and updated in processing chunks; small jobs may finish before an intermediate progress value is displayed. Result downloads are available only after a successful, current attempt.

The dashboard's generated sample is synthetic. Uploaded filenames and dataset contents remain local. Inspect data and downloaded CSVs before sharing them or opening untrusted content in spreadsheet software.

## Reliability model

Jobs and attempts live in PostgreSQL. A worker claims a queued row in a short `FOR UPDATE SKIP LOCKED` transaction and receives a fresh lease token. Heartbeats extend that lease every five seconds; a lease expires after 30 seconds without renewal. Workers recover expired attempts before claiming new work.

Processing is **at least once**, not exactly once. A crash can cause duplicate computation. Output is written into a separate directory per attempt; the database accepts completion only from the current, unexpired lease. A stale worker cannot replace a newer result. Final JSON files are replaced atomically.

Transient processing failures and abandoned leases are retried up to three total attempts. Invalid CSVs and five-minute timeouts are terminal. A manual retry explicitly grants another three-attempt allowance. Cancellation is cooperative at supervisor heartbeat intervals; the current child process is terminated and partial outputs remain unpublished.

Jobs survive API and worker restarts. Stale worker records may remain visible as offline; these are history, not live capacity. There is no claim of automatic host reboot recovery: restart the local launcher yourself.

## ML and reproducible evaluation

```powershell
python -m queuepilot benchmark --files 60 --output examples/evaluation.json
python -m queuepilot train
```

The benchmark generates 60 distinct CSV files, executes both profile and clean operations in real child processes, and uses their measured durations. It trains a 100-tree random forest on pre-execution metadata: byte size, header column count, operation and selected options. The target includes subprocess startup and processing overhead on this computer.

The 75/25 split is grouped by input hash before fitting; both operations on one source file stay together. Prediction is evaluated against a median-runtime baseline per operation. A trained benchmark model is saved locally; user jobs can be used for explicit retraining once 10 distinct successful input files are available. Model files are trusted local artifacts, never accepted through the upload API.

The evaluation includes nine discrete-event replays (three arrival-order seeds, three policies) with two worker slots, and a smaller paired comparison using two actual workers. Replays hold measured durations fixed and omit contention; they are labelled separately from live execution. The same six held-out jobs are used once for each live policy. The 60-second ageing threshold may not trigger in these short batches; long-wait behaviour is tested separately.

See [saved results](examples/evaluation.json), [evaluation discussion](docs/evaluation.md) and [learning milestones](docs/learning.md). Synthetic workload results are not production accuracy or a promise of faster queues. A lower prediction error need not produce better scheduling. FIFO remains the default regardless of benchmark results.

The initial 0.1.0 benchmark measured 120 jobs, with held-out mean absolute prediction error of 0.0392 seconds for the model and 0.1089 seconds for the operation-median baseline. Small live scheduling measurements are noisy; see the evaluation discussion rather than treating them as a general speedup claim. A separate 0.1.1 CSV-pack holdout favoured the simple baseline (0.00108 s MAE versus 0.0115 s for the model on eight jobs). Both results are retained; no general improvement is claimed.

Benchmark SQL tables are isolated in a generated schema, and its temporary datasets are removed afterwards. The local model and report remain. Do not run a benchmark while relying on latency measurements from other work on the same computer.

## API and architecture

An offline reference is at `/docs`; `/openapi.json` provides the complete schema.

```mermaid
flowchart LR
    UI[Local browser or API client] --> A[Upload and metadata validation]
    A --> Q[PostgreSQL jobs and attempts]
    Q --> W[Two workers: transactional claims and leases]
    W --> P[Isolated CSV subprocesses]
    P --> R[Attempt-specific artifacts]
    R --> G[Current-lease completion guard]
    G --> Q
    Q --> UI
    G --> D[Measured successful runtimes]
    D --> M[Grouped local ML training]
    M --> E[Metadata-only duration prediction]
    E --> Q
```

Core routes: `POST /api/jobs` (multipart CSV/options; optional `Idempotency-Key`), `GET /api/jobs`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/cancel`, `POST /api/jobs/{id}/retry`, and `GET /api/jobs/{id}/results/{summary.json|cleaned.csv}`. Worker, scheduling, model and saved-experiment endpoints support the dashboard. Same-key/different-input submissions return 409.

![QueuePilot working dashboard](docs/images/dashboard.jpg)

## Checks

Initialize and start the dedicated database first. Tests create and drop only UUID-named test schemas and their own generated files; user jobs are not truncated.

```powershell
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
node --check queuepilot/static/app.js
```

The current release has **68 passing tests**, plus a completed 51-job live CSV-pack check. Tests exercise independently checked public/generated CSVs, numeric stability across chunks, model removal/corruption/concurrent saves, simultaneous claims, an actual worker-supervisor crash, abandoned leases, rejected stale completions, retries, cancellation, subprocess timeout, API downloads, grouped training and scheduling logic. See [release verification](docs/verification.md) and [the CSV test report](docs/csv-testing.md) for results and limits.

## Cost, storage and limits

- No paid APIs, hosting, account trials, subscriptions, telemetry integration or GitHub Actions workflows. All processing, model training and evaluation run locally. Normal electricity, internet and storage use still apply.
- `.local/` contains plaintext datasets, database files, runtime connection credentials, logs and models. It is excluded from Git. Do not share it. Change its location using `QUEUEPILOT_HOME`; use `QUEUEPILOT_DSN` only for a dedicated database you control.
- Job inputs, attempt artifacts, models and active benchmark data have a 2 GB admission allowance. Space is reserved for queued/running outputs. PostgreSQL's own storage and logs are separate overhead, so this is not a whole-disk quota. Old results are retained until you explicitly prune them.
- Local single-user application: no authentication, tenancy, encryption-at-rest or internet deployment. Loopback and request boundaries are not a replacement for access control on a public server.
- Workers poll; there is no distributed broker, execution sandbox for hostile code, production orchestration or guaranteed service level. CSV processing never executes uploaded code.

## Portfolio and licensing

Built with Codex assistance. See [the walkthrough](docs/learning.md), [two-minute demo](docs/demo.md) and [draft CV entry](docs/cv-entry.md). Understand and explain the implementation and its limitations rather than claiming unaided authorship or real-world adoption.

MIT licensed; see [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md). Source, fixtures and documentation can be reviewed independently of any local model or database.
