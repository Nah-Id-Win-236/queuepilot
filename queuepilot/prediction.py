"""Only pre-execution metadata is used to predict runtime."""

import json
import math
import os
import pickle
import time
from pathlib import Path
from uuid import uuid4

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import GroupShuffleSplit


def features(row):
    options = row.get("options", row)
    return [
        math.log1p(row["input_bytes"]),
        row["columns_count"],
        int(row["operation"] == "clean"),
        int(options.get("trim", False)),
        int(options.get("deduplicate", False)),
    ]


def train(samples):
    groups = [s["input_hash"] for s in samples]
    if len(set(groups)) < 10:
        raise ValueError("At least 10 distinct successful input files are required for training.")
    train_indices, test_indices = next(
        GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42).split(samples, groups=groups)
    )
    training = [samples[i] for i in train_indices]
    test = [samples[i] for i in test_indices]
    baseline = {
        op: float(np.median([s["duration_seconds"] for s in training if s["operation"] == op]))
        for op in ("profile", "clean")
        if any(s["operation"] == op for s in training)
    }
    model = RandomForestRegressor(n_estimators=100, min_samples_leaf=2, random_state=42, n_jobs=1)
    model.fit([features(s) for s in training], np.log1p([s["duration_seconds"] for s in training]))
    predicted = np.maximum(0.05, np.expm1(model.predict([features(s) for s in test])))
    baseline_predictions = [baseline.get(s["operation"], 1) for s in test]
    truth = [s["duration_seconds"] for s in test]
    metrics = {
        "training_samples": len(training),
        "test_samples": len(test),
        "training_files": len({s["input_hash"] for s in training}),
        "test_files": len({s["input_hash"] for s in test}),
        "model_mae_seconds": float(mean_absolute_error(truth, predicted)),
        "baseline_mae_seconds": float(mean_absolute_error(truth, baseline_predictions)),
        "features": ["log_input_bytes", "columns_count", "operation", "trim", "deduplicate"],
        "group_overlap": len(
            set(s["input_hash"] for s in training) & set(s["input_hash"] for s in test)
        ),
    }
    artifact = {"model": model, "baseline": baseline, "metrics": metrics}
    return artifact, training, test, predicted.tolist(), baseline_predictions


class Predictor:
    def __init__(self, root: Path):
        self.path = root / "models" / "runtime.pkl"
        self.stamp = None
        self.artifact = None

    def load(self):
        try:
            stamp = self.path.stat().st_mtime_ns
            if self.stamp != stamp:
                # Only trusted, locally trained artifacts are supported, never uploads.
                with self.path.open("rb") as stream:
                    artifact = pickle.load(stream)
                if (
                    not isinstance(artifact, dict)
                    or not hasattr(artifact.get("model"), "predict")
                    or not isinstance(artifact.get("metrics"), dict)
                    or not isinstance(artifact.get("baseline"), dict)
                ):
                    raise ValueError("Invalid local model artifact")
                self.artifact, self.stamp = artifact, stamp
        except (
            OSError,
            EOFError,
            pickle.UnpicklingError,
            ValueError,
            AttributeError,
            ImportError,
            TypeError,
        ):
            self.artifact, self.stamp = None, None
        return self.artifact

    def predict(self, row, samples=()):
        artifact = self.load()
        if artifact and row["operation"] in artifact["baseline"]:
            prediction = float(np.expm1(artifact["model"].predict([features(row)])[0]))
            return max(0.05, prediction), "random_forest"
        relevant = [s["duration_seconds"] for s in samples if s["operation"] == row["operation"]]
        return max(
            0.05, float(np.median(relevant))
        ) if relevant else 1.0, "operation_median" if relevant else "cold_start_default"

    def save(self, artifact):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            with temporary.open("wb") as stream:
                pickle.dump(artifact, stream)
            # Windows may briefly deny replacement while another process opens
            # the old artifact. Keep the old model intact and retry for <= 0.55 s.
            for attempt in range(11):
                try:
                    os.replace(temporary, self.path)
                    break
                except PermissionError:
                    if attempt == 10:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            temporary.unlink(missing_ok=True)
        self.stamp = None
        (self.path.parent / "metrics.json").write_text(json.dumps(artifact["metrics"], indent=2))
