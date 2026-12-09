# QueuePilot learning milestones

## 1. HTTP requests, persistent jobs and separate workers

An upload request stores a file and a database row, then returns a job ID. It does not process the whole dataset before responding. The browser polls the API, while independent worker processes do the work. PostgreSQL preserves queue state when the API restarts.

Read `app.py` for intake and API behaviour, then `db.py` for SQL. `tasks.py` performs the actual CSV operations. The database schema distinguishes a logical job from attempts to execute it.

**Exercise:** submit the generated sample twice, with different operations. Explain which process handles the HTTP request and which process reads the entire CSV. Find the input-size and encoding checks. Why does full row validation occur in the worker?

## 2. Concurrency, leases and recovery

A database row lock lasts only for the claim transaction; it is not held throughout processing. `SKIP LOCKED` lets a second worker claim another row without waiting for the first. A lease token represents temporary ownership after the transaction ends.

Heartbeats renew that lease. An expired lease can be recovered, generating another attempt with another token. The completion transaction checks the token, running state and expiry again. Even if an old subprocess finishes later, its parent cannot publish a result over the current attempt. The system permits duplicate computation; it does not claim exactly-once execution.

**Exercise:** trace `test_expired_worker_recovery_blocks_stale_completion`. Remove no safeguards: explain why checking the token only at claim time would be insufficient. Why do output files include the attempt token?

## 3. Runtime prediction and honest evaluation

Without a trained model, estimates use an operation median from successful jobs, or a one-second cold-start default when no samples exist. This is a useful baseline. The random forest receives only metadata available before execution; actual duration and output row count are not prediction features.

Both operations on one file share its input hash. Grouping the training/test split by that hash prevents the exact same source file appearing on both sides. It does not make the generated test distribution independent of the generator, and cannot establish production accuracy.

**Exercise:** open the saved evaluation. Compare model and baseline MAE, then mean and maximum waiting time for each policy. Explain why a model can predict duration more accurately without making the queue faster. Which measurements include two real workers, and which are simulated?

## 4. Scheduling and system tradeoffs

FIFO is predictable and easy to reason about. Shortest-first may reduce average waiting, but can penalise large jobs. Ageing promotes jobs that have waited more than 60 seconds, with oldest waiting jobs selected first. Existing running work is not preempted.

Average waiting, tail completion, throughput and longest waiting describe different outcomes. Small repeated local benchmarks are noisy. The app leaves the policy decision visible rather than secretly switching to ML scheduling after a favourable test.

**Exercise:** describe the difference between an expired worker, an invalid dataset and a cancelled job. Which conditions permit automatic retries? What could change if jobs called an external payment API instead of producing files?

## Interview walkthrough

Explain the user problem, demonstrate one complete job, describe a worker crash and recovery, show a failed-input example, then discuss the benchmark and its limitations. Be explicit that this is a local single-user project built with AI assistance. Meaningful decisions include PostgreSQL over an extra broker, short claim transactions, at-least-once semantics, guarded result publication, grouped evaluation and keeping FIFO as the default.
