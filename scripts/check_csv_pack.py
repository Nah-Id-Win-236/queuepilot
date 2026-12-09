"""Submit the test pack through the real local HTTP API, verify results and fit ML."""

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
import time
from pathlib import Path
from uuid import uuid4

import httpx

from queuepilot.config import Settings
from queuepilot.db import Store
from queuepilot.prediction import Predictor


def check_profile(summary, expected):
    for field in ("rows", "columns", "duplicate_rows"):
        assert summary[field] == expected[field], (field, summary[field], expected[field])
    for name, oracle in expected["column_summary"].items():
        actual = summary["column_summary"][name]
        for field in ("missing", "numeric_count"):
            assert actual[field] == oracle[field], (name, field)
        for field in ("mean", "std_population"):
            assert (
                actual[field] is None
                if oracle[field] is None
                else actual[field] is not None
                and math.isclose(actual[field], oracle[field], rel_tol=1e-9, abs_tol=1e-9)
            ), (name, field, actual[field], oracle[field])


def check(folder: Path):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    settings = Settings.load()
    store = Store(settings)
    run_id = uuid4().hex[:12]
    report = {
        "scope": "Live loopback API check on public/controlled CSVs, with two local workers. Not a general model-accuracy study.",
        "csv_files": len(manifest["cases"]),
        "run_id": run_id,
        "api_rejections": [],
        "jobs": [],
        "external_holdout": [],
    }
    with httpx.Client(base_url="http://127.0.0.1:8770", timeout=30, trust_env=False) as client:
        health = client.get("/api/health")
        health.raise_for_status()
        assert health.json()["version"] == "0.1.1", (
            "Restart QueuePilot to load the bug-fix release first."
        )

        def submit_cases(cases):
            pending = []
            for case in cases:
                path = folder / case["file"]
                content = path.read_bytes()
                assert hashlib.sha256(content).hexdigest() == case["sha256"], case["file"]
                operations = ("profile", "clean") if case["stage"] == "succeeded" else ("profile",)
                for operation in operations:
                    response = client.post(
                        "/api/jobs",
                        files={"file": ("check_" + case["file"], content, "text/csv")},
                        data={"operation": operation, "trim": "true", "deduplicate": "true"},
                        headers={"Idempotency-Key": f"{run_id}-{case['file']}-{operation}"},
                    )
                    if case["stage"] == "api_rejected":
                        assert response.status_code == 422, (case["file"], response.status_code)
                        report["api_rejections"].append(
                            {"file": case["file"], "status": response.status_code}
                        )
                    else:
                        response.raise_for_status()
                        pending.append((case, operation, response.json()))
            return pending

        def wait_and_verify(pending):
            remaining = {item[2]["id"]: item for item in pending}
            deadline = time.monotonic() + 180
            while remaining:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        "CSV check did not finish within its bounded three-minute wait."
                    )
                for identifier, (case, operation, submitted) in list(remaining.items()):
                    response = client.get(f"/api/jobs/{identifier}")
                    response.raise_for_status()
                    job = response.json()
                    if job["state"] in {"queued", "running"}:
                        continue
                    assert job["state"] == case["stage"], (
                        case["file"],
                        operation,
                        job["state"],
                        job.get("error"),
                    )
                    if case["stage"] == "failed":
                        assert job["attempts"] == 1, (case["file"], "invalid input was retried")
                    else:
                        expected = case["expected"]
                        summary = job["summary"]
                        download = client.get(f"/api/jobs/{identifier}/results/summary.json")
                        download.raise_for_status()
                        assert download.json() == summary
                        if operation == "profile":
                            check_profile(summary, expected)
                        else:
                            assert summary["output_rows"] == expected["clean_output_rows"]
                            assert summary["trimmed_cells"] == expected["trimmed_cells"]
                            assert summary["duplicate_rows"] == expected["clean_duplicate_rows"]
                            cleaned = client.get(f"/api/jobs/{identifier}/results/cleaned.csv")
                            cleaned.raise_for_status()
                            with (folder / case["file"]).open(
                                encoding="utf-8-sig", newline=""
                            ) as source:
                                reader = csv.reader(source)
                                header = next(reader)
                                oracle_rows = list(
                                    dict.fromkeys(
                                        tuple(v.strip() for v in row) for row in reader if row
                                    )
                                )
                            assert list(csv.reader(io.StringIO(cleaned.text))) == [header] + [
                                list(row) for row in oracle_rows
                            ], case["file"]
                    row = {
                        "file": case["file"],
                        "family": case["family"],
                        "operation": operation,
                        "state": job["state"],
                        "attempts": job["attempts"],
                        "duration_seconds": job["duration_seconds"],
                        "predicted_seconds": submitted["predicted_seconds"],
                        "prediction_source": submitted["prediction_source"],
                    }
                    report["jobs"].append(row)
                    remaining.pop(identifier)
                time.sleep(0.15)

        initial = [c for c in manifest["cases"] if c["family"] != "runtime_holdout"]
        wait_and_verify(submit_cases(initial))
        source_hashes = {s["input_hash"] for s in store.samples()}
        holdout = [c for c in manifest["cases"] if c["family"] == "runtime_holdout"]
        assert not source_hashes & {c["sha256"] for c in holdout}, (
            "Held-out files were already processed; generate a fresh isolated check environment to repeat this study."
        )
        response = client.post("/api/model/train")
        response.raise_for_status()
        report["training_metrics"] = response.json()
        assert report["training_metrics"]["group_overlap"] == 0
        artifact = Predictor(settings.root).load()
        baseline = artifact["baseline"]
        pending = submit_cases(holdout)
        wait_and_verify(pending)
        for row in report["jobs"]:
            if row["family"] == "runtime_holdout":
                assert row["prediction_source"] == "random_forest"
                row = dict(row)
                row["baseline_seconds"] = baseline[row["operation"]]
                report["external_holdout"].append(row)
        report["external_holdout_metrics"] = {
            "files": len(holdout),
            "jobs": len(report["external_holdout"]),
            "model_mae_seconds": statistics.mean(
                abs(r["predicted_seconds"] - r["duration_seconds"])
                for r in report["external_holdout"]
            ),
            "baseline_mae_seconds": statistics.mean(
                abs(r["baseline_seconds"] - r["duration_seconds"])
                for r in report["external_holdout"]
            ),
            "source_hash_overlap_before_fit": 0,
            "note": "Four generated files first submitted after explicit training; their later samples are now eligible for future retraining. Small, related-generator holdout, not production accuracy.",
        }
        report["counts"] = {
            "api_rejected": len(report["api_rejections"]),
            "succeeded": sum(j["state"] == "succeeded" for j in report["jobs"]),
            "terminal_invalid_failures": sum(j["state"] == "failed" for j in report["jobs"]),
            "verified_jobs": len(report["jobs"]),
        }
        assert report["counts"] == {
            "api_rejected": 4,
            "succeeded": 48,
            "terminal_invalid_failures": 3,
            "verified_jobs": 51,
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("examples/csv-check-results.json"))
    args = parser.parse_args()
    report = check(args.folder.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(
        json.dumps(
            {k: report[k] for k in ("counts", "training_metrics", "external_holdout_metrics")},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
