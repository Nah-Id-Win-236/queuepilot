"""Controlled local workload, grouped ML evaluation and paired queue experiments."""

import csv
import hashlib
import heapq
import random
import shutil
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import numpy as np
from psycopg import sql
from psycopg.conninfo import make_conninfo

from .config import DISK_BUDGET, Settings, disk_usage
from .db import Store
from .prediction import Predictor, train
from .worker import Worker


def replay(samples, predictions, policy, seed=42, workers=2):
    order = list(range(len(samples)))
    random.Random(seed).shuffle(order)
    pending = [
        {
            "index": i,
            "arrival": (n // 6) * 0.15,
            "duration": samples[i]["duration_seconds"],
            "predicted": predictions[i],
        }
        for n, i in enumerate(order)
    ]
    slots = [(0.0, i) for i in range(workers)]
    heapq.heapify(slots)
    waits, completions, finished = [], [], []
    while pending:
        available, worker = heapq.heappop(slots)
        clock = max(available, min(job["arrival"] for job in pending))
        ready = [job for job in pending if job["arrival"] <= clock]

        def key(j, now=clock):
            if policy == "fifo":
                return (j["arrival"], j["index"])
            if policy == "shortest":
                return (j["predicted"], j["arrival"], j["index"])
            return (
                (0, j["arrival"], j["index"])
                if now - j["arrival"] > 60
                else (1, j["predicted"], j["arrival"], j["index"])
            )

        job = min(ready, key=key)
        pending.remove(job)
        finish = clock + job["duration"]
        waits.append(clock - job["arrival"])
        completions.append(finish - job["arrival"])
        finished.append(finish)
        heapq.heappush(slots, (finish, worker))
    return metrics(waits, completions, len(samples) / max(finished))


def metrics(waits, completions, throughput):
    return {
        "mean_wait_seconds": statistics.mean(waits),
        "p95_wait_seconds": float(np.percentile(waits, 95)),
        "max_wait_seconds": max(waits),
        "mean_completion_seconds": statistics.mean(completions),
        "p95_completion_seconds": float(np.percentile(completions, 95)),
        "throughput_jobs_per_second": throughput,
    }


def generate(path: Path, index):
    rng = random.Random(1700 + index)
    width = (3, 6, 12)[index % 3]
    rows = (200, 1500, 8000, 25000, 60000)[index % 5]
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream)
        writer.writerow([f"column_{n}" for n in range(width)])
        previous = None
        for i in range(rows):
            row = [
                str(round(rng.uniform(0, 10000), 3))
                if c % 2 == 0
                else f" category_{rng.randrange(30)} "
                for c in range(width)
            ]
            if i % 17 == 0:
                row[-1] = ""
            if i % 11 == 0 and previous:
                row = previous
            writer.writerow(row)
            previous = row
    return width


def enqueue(store, path, operation, columns, prediction=1):
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return store.submit(
        job_id=uuid4(),
        filename=path.name,
        operation=operation,
        options={"trim": operation == "clean", "deduplicate": operation == "clean"},
        input_path=path,
        input_hash=digest,
        input_bytes=len(data),
        columns_count=columns,
        request_hash=digest + operation,
        predicted_seconds=prediction,
    )[0]


def benchmark(settings, files=60):
    if not 20 <= files <= 120:
        raise ValueError("Use 20-120 files for the bounded local benchmark.")
    parent = Store(settings)
    schema = "qp_bench_" + uuid4().hex
    root = settings.root / "benchmark-data" / schema
    root.mkdir(parents=True)
    with parent.connect() as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    active = Settings(root, make_conninfo(settings.dsn, options=f"-c search_path={schema}"))
    store = Store(active)
    store.initialize()
    paths = {}
    completed = False
    try:
        worker = Worker(active)
        for index in range(files):
            if disk_usage(settings.root) > DISK_BUDGET - 100 * 1024**2:
                raise ValueError(
                    "Local data budget reached; benchmark stopped without deleting user runs."
                )
            path = root / "inputs" / f"sample-{index:03}.csv"
            columns = generate(path, index)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            paths[digest] = (path, columns)
            for operation in ("profile", "clean"):
                submitted = enqueue(store, path, operation, columns)
                worker.run_one()
                finished = store.get(submitted["id"])
                if finished["state"] != "succeeded":
                    raise RuntimeError(
                        f"Benchmark {index}/{operation}: {finished['state']}: {finished['error']}. Inspect {root}."
                    )
            if (index + 1) % 10 == 0:
                print(
                    f"Measured {2 * (index + 1)} jobs from {index + 1} distinct CSV files",
                    flush=True,
                )
        samples = store.samples()
        if len(samples) != files * 2:
            raise RuntimeError(
                "Not every benchmark job succeeded. Inspect the benchmark's local logs."
            )
        artifact, training, test, predictions, baseline_predictions = train(samples)
        Predictor(settings.root).save(artifact)
        replays = [
            {
                "seed": seed,
                "policy": policy,
                **replay(
                    test, predictions if policy != "fifo" else baseline_predictions, policy, seed
                ),
            }
            for seed in (11, 22, 33)
            for policy in ("fifo", "shortest", "ageing")
        ]
        live = []
        # Pair the same six held-out jobs across policies; two actual child-process workers.
        selected = sorted(test, key=lambda s: (s["input_bytes"], s["operation"]))[
            :: max(1, len(test) // 6)
        ][:6]
        prediction_by_id = {
            str(row["job_id"]): prediction
            for row, prediction in zip(test, predictions, strict=True)
        }
        for policy in ("fifo", "shortest", "ageing"):
            with store.connect() as db:
                db.execute("TRUNCATE jobs CASCADE")
            store.policy(policy)
            for item in reversed(selected):
                path, columns = paths[item["input_hash"]]
                enqueue(
                    store, path, item["operation"], columns, prediction_by_id[str(item["job_id"])]
                )
            started = time.perf_counter()

            def drain():
                process = Worker(active)
                while process.run_one():
                    pass

            with ThreadPoolExecutor(max_workers=2) as executor:
                list(executor.map(lambda _: drain(), range(2)))
            elapsed = time.perf_counter() - started
            jobs = store.list()
            assert len(jobs) == len(selected) and all(j["state"] == "succeeded" for j in jobs)
            live.append(
                {
                    "policy": policy,
                    "jobs": len(jobs),
                    "workers": 2,
                    "elapsed_seconds": elapsed,
                    **metrics(
                        [(j["started_at"] - j["queued_at"]).total_seconds() for j in jobs],
                        [(j["completed_at"] - j["queued_at"]).total_seconds() for j in jobs],
                        len(jobs) / elapsed,
                    ),
                }
            )
        report = {
            "scope": "Generated local CSV workloads; actual subprocess processing times. Agent-authored benchmark, not production evidence or an independent productivity study.",
            "model": "RandomForestRegressor, 100 trees, seed 42, grouped 75/25 input-hash split",
            "metrics": artifact["metrics"],
            "measured_jobs": len(samples),
            "distinct_files": files,
            "replays": replays,
            "live": live,
            "ageing_threshold_seconds": 60,
            "limitations": [
                "Replay holds each measured duration fixed and omits database/OS contention.",
                "Live comparisons use six identical held-out jobs once per policy, with sequential policy order; cache and timing noise can affect results.",
                "Runtime includes child-process startup and processing on this computer; predictions may not generalise to another computer or user dataset.",
                "Source file identity is split before fitting. Generated files share a generator, so this is not a production distribution.",
                "The 60-second ageing threshold may not trigger on these short batches; fairness behaviour is separately tested with long-wait synthetic schedules.",
            ],
            "samples": [
                {
                    k: s[k]
                    for k in (
                        "input_hash",
                        "operation",
                        "input_bytes",
                        "columns_count",
                        "trim",
                        "deduplicate",
                        "duration_seconds",
                    )
                }
                for s in samples
            ],
        }
        completed = True
        return report
    finally:
        with parent.connect() as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        # Remove only this generated, UUID-named benchmark directory after resolving containment.
        if (
            completed
            and root.resolve().is_relative_to((settings.root / "benchmark-data").resolve())
            and root.name == schema
        ):
            shutil.rmtree(root)
