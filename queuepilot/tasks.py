"""Bounded CSV operations. Inputs are data, never executable code."""

import csv
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .config import MAX_BYTES, MAX_COLUMNS, MAX_ROWS


class InvalidInput(ValueError):
    pass


def atomic_json(path: Path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf8")
    temporary.replace(path)


def inspect_csv(path: Path):
    if path.stat().st_size > MAX_BYTES:
        raise InvalidInput("CSV exceeds the 25 MB limit.")
    csv.field_size_limit(MAX_BYTES)
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, None)
            if header and any("\x00" in cell for cell in header):
                raise InvalidInput("Binary/NUL-containing files are not supported.")
            if (
                not header
                or len(header) > MAX_COLUMNS
                or any(not x.strip() for x in header)
                or len(set(header)) != len(header)
            ):
                raise InvalidInput("Use 1-100 unique, non-empty column names.")
            rows = 0
            for row in reader:
                if not row:
                    continue
                if any("\x00" in cell for cell in row):
                    raise InvalidInput("Binary/NUL-containing files are not supported.")
                rows += 1
                if len(row) != len(header):
                    raise InvalidInput(
                        f"CSV record {rows + 1} has a different field count from its header."
                    )
                if rows > MAX_ROWS:
                    raise InvalidInput("CSV exceeds the 500,000 row limit.")
            return header, rows
    except (UnicodeError, csv.Error) as exc:
        raise InvalidInput("Use valid UTF-8 CSV with correctly quoted fields.") from exc


def process_csv(input_path: Path, operation: str, options: dict, output: Path, checkpoint=None):
    output.mkdir(parents=True, exist_ok=True)
    header, total = inspect_csv(input_path)
    if operation not in {"profile", "clean"}:
        raise InvalidInput("Unknown operation")
    seen = set()
    duplicates = changed_cells = written = processed = 0
    stats = {
        name: {
            "missing": 0,
            "numeric_count": 0,
            "mean": 0.0,
            "m2": 0.0,
            "min": None,
            "max": None,
        }
        for name in header
    }
    cleaned = (
        (output / "cleaned.csv").open("w", encoding="utf8", newline="")
        if operation == "clean"
        else None
    )
    writer = csv.writer(cleaned, lineterminator="\n") if cleaned else None
    if writer:
        writer.writerow(header)
    try:
        for frame in pd.read_csv(
            input_path, encoding="utf-8-sig", dtype=str, keep_default_na=False, chunksize=10_000
        ):
            for row in frame.itertuples(index=False, name=None):
                original = tuple(str(x) for x in row)
                transformed = (
                    tuple(x.strip() for x in original)
                    if operation == "clean" and options.get("trim")
                    else original
                )
                changed_cells += sum(a != b for a, b in zip(original, transformed, strict=True))
                key = transformed
                repeated = key in seen
                duplicates += int(repeated)
                seen.add(key)
                if writer and not (options.get("deduplicate") and repeated):
                    writer.writerow(transformed)
                    written += 1
            if operation == "profile":
                for name in header:
                    series = frame[name]
                    stat = stats[name]
                    stat["missing"] += int(series.str.strip().eq("").sum())
                    numeric = pd.to_numeric(series, errors="coerce")
                    numeric = numeric[numeric.notna() & numeric.abs().lt(float("inf"))].astype(
                        float
                    )
                    if len(numeric):
                        previous = stat["numeric_count"]
                        count = len(numeric)
                        combined = previous + count
                        values = numeric.to_numpy()
                        # Centre first, then merge central moments. E[x^2]-E[x]^2
                        # loses small variations when values have a large offset.
                        with np.errstate(over="ignore", invalid="ignore"):
                            offsets = values - values[0]
                            chunk_mean = (
                                float(values[0] + offsets.mean())
                                if np.isfinite(offsets).all()
                                else math.fsum(float(v) / count for v in values)
                            )
                            chunk_m2 = float(np.square(values - chunk_mean).sum())
                            delta = np.float64(chunk_mean) - np.float64(stat["mean"])
                            merged_m2 = (
                                stat["m2"]
                                + chunk_m2
                                + float(delta * delta * (previous / combined) * count)
                                if previous
                                else chunk_m2
                            )
                        stat["mean"] = stat["mean"] * (previous / combined) + chunk_mean * (
                            count / combined
                        )
                        stat["m2"] = merged_m2
                        stat["numeric_count"] = combined
                        low, high = float(numeric.min()), float(numeric.max())
                        stat["min"] = low if stat["min"] is None else min(low, stat["min"])
                        stat["max"] = high if stat["max"] is None else max(high, stat["max"])
            processed += len(frame)
            progress = min(99, round(100 * processed / max(1, total)))
            atomic_json(output / "progress.json", {"percent": progress})
            if checkpoint:
                checkpoint(progress)
    except (pd.errors.ParserError, UnicodeError, ValueError) as exc:
        if isinstance(exc, InvalidInput):
            raise
        raise InvalidInput(
            "CSV could not be processed. Check its field values and encoding."
        ) from exc
    finally:
        if cleaned:
            cleaned.close()
    summary = {
        "operation": operation,
        "rows": total,
        "columns": len(header),
        "duplicate_rows": duplicates,
        "options": options,
    }
    if operation == "clean":
        summary.update(
            {
                "output_rows": written,
                "removed_rows": total - written,
                "trimmed_cells": changed_cells,
            }
        )
    else:
        columns = {}
        for name, stat in stats.items():
            count = stat["numeric_count"]
            mean = stat["mean"] if count else None
            variance = max(0, stat["m2"] / count) if count and math.isfinite(stat["m2"]) else None
            columns[name] = {
                "inferred_type": "empty"
                if total == stat["missing"]
                else "numeric"
                if count == total - stat["missing"]
                else "text_or_mixed",
                "missing": stat["missing"],
                "numeric_count": count,
                "mean": mean if mean is None or math.isfinite(mean) else None,
                "std_population": math.sqrt(variance) if variance is not None else None,
                "min": stat["min"],
                "max": stat["max"],
            }
        summary["column_summary"] = columns
    atomic_json(output / "summary.json", summary)
    return summary
