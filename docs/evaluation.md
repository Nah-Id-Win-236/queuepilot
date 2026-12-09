# Evaluation: measured work and scheduling tradeoffs

The saved `examples/evaluation.json` contains one complete local run on 9 December 2026. It is a controlled, agent-authored experiment, not a production incident dataset, independent model assessment or developer-productivity study.

## Workload and prediction

Sixty generated CSV files vary in row count (200-60,000), width (3, 6 or 12 columns), numeric/text content, whitespace, missing fields and duplicate rows. Each file is profiled and cleaned in an actual isolated subprocess: **120 measured jobs**. Processing time includes subprocess startup and the worker's observation interval. The CSV work is genuine; no artificial sleep is added to make prediction or scheduling look useful.

A grouped 75/25 split assigns 45 file identities (90 jobs) to training and 15 identities (30 jobs) to testing, with **zero overlapping input hashes**. Both operations on a source file remain together. A fixed 100-tree random forest predicts log-duration from pre-execution metadata. The comparator is the training-set median duration for each operation. The test set is not used to fit or tune the predictor.

| Held-out prediction measure   | Seconds |
| ----------------------------- | ------: |
| Model mean absolute error     |  0.0392 |
| Operation-median baseline MAE |  0.1089 |

That is evidence that metadata predicted these generated workloads on this computer. It is not a universal accuracy claim. Related files still share a generator and a limited set of file sizes. Hardware, concurrent load, operating-system caches and unseen input distributions can change results.

## Simulated queue comparison

Three identical arrival-order seeds are replayed under FIFO, predicted-shortest-first and 60-second ageing, with two worker slots. Each replay uses the same held-out measured durations and arrivals across policies. Results include mean and 95th-percentile waiting/completion time, maximum waiting and throughput.

| Policy                   | Mean waiting across three replays (s) | Mean completion across three replays (s) |
| ------------------------ | ------------------------------------: | ---------------------------------------: |
| FIFO                     |                                6.3450 |                                   7.3007 |
| Predicted shortest first |                                5.9025 |                                   6.8582 |
| Shortest with ageing     |                                5.9025 |                                   6.8582 |

The shortest policies reduced mean waiting in this replay, but did not consistently improve tail completion: for example, seed 22 had a higher 95th-percentile completion under shortest-first. Throughput was similar. Ageing matched shortest-first because no job reached the 60-second threshold. Separate deterministic tests exercise long-wait ageing; this experiment does not demonstrate a fairness improvement.

Replay assumes fixed runtimes and ignores database and OS contention. It is simulation, not a live service speedup measurement.

## Actual two-worker comparison

The same six held-out jobs were queued before starting two real worker supervisors under each policy. Each policy was run once, sequentially, so cache effects, background load and fixed policy order are confounders.

| Policy                   | Mean wait (s) | P95 completion (s) | Max wait (s) | Jobs/s |
| ------------------------ | ------------: | -----------------: | -----------: | -----: |
| FIFO                     |        2.3462 |             5.2170 |       4.4610 | 1.0981 |
| Predicted shortest first |        1.0815 |             3.0905 |       2.2815 | 2.0307 |
| Shortest with ageing     |        1.0315 |             2.9811 |       1.9798 | 2.0004 |

These observations are saved for inspection, not presented as a causal or general performance gain. The large live difference compared with the modest replay difference is a reason to repeat and randomise policy order in a future study, not to advertise a “2x faster” system. FIFO remains the app default.

## Reproduction and next experiment

Run `python -m queuepilot benchmark --files 60 --output examples/evaluation.json` on an otherwise idle computer. The seed and grouped split are fixed; exact times will change. The harness uses a separate generated schema and temporary files, saves the model/report, and removes successful benchmark datasets. Failed-run files are retained locally for diagnostics and remain excluded from Git.

The next useful study would use consented real CSV workloads, more varied sizes, repeated randomised live policy order, and separate machines or collection periods. Report results that fail to improve a baseline. No external users or production throughput have been measured.
