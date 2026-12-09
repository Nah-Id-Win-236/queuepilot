# Two-minute live demonstration

Start the prepared installation, then open http://127.0.0.1:8770.

| Time      | Action                                                | Explain                                                                                            |
| --------- | ----------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| 0:00-0:20 | Choose the generated sample and submit a profile job  | Upload returns promptly; processing happens in independent workers.                                |
| 0:20-0:40 | Submit a cleaning job with the desired options        | The original stays intact; transformations are explicit.                                           |
| 0:40-1:00 | View a completed job and download its summary/new CSV | PostgreSQL stores job state; results are published only by the current attempt.                    |
| 1:00-1:20 | Show attempt history and explain leases               | A failed worker may cause repeated computation, but a stale attempt cannot replace the result.     |
| 1:20-1:45 | Open Experiments                                      | Distinguish actual worker measurements from replay. Compare model error against a simple baseline. |
| 1:45-2:00 | Open Field notes and describe a limitation            | Local single-user scope, generated benchmark, timing noise and no production adoption claims.      |

For a failure example, submit a CSV whose later row has more fields than its header. Submission validates the header, then the worker records a terminal structure error without repeatedly retrying invalid input. The tests provide deterministic lease-expiry and stale-result scenarios without modifying user jobs.
