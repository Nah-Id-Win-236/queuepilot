"""Create free, attributed ML CSVs and reproducible processing/runtime test cases."""

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
from pathlib import Path

from sklearn.datasets import load_iris, load_wine

ROOT = Path(__file__).resolve().parents[1]


def expectation(path):
    """Independent standard-library oracle; does not call QueuePilot's processor."""
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader)
        rows = [row for row in reader if row]
    stripped = [[value.strip() for value in row] for row in rows]
    cleaned = list(dict.fromkeys(tuple(row) for row in stripped))
    columns = {}
    for index, name in enumerate(header):
        values = [row[index] for row in rows]
        numeric = []
        for value in values:
            try:
                number = float(value)
                if math.isfinite(number):
                    numeric.append(number)
            except ValueError:
                pass
        columns[name] = {
            "missing": sum(not value.strip() for value in values),
            "numeric_count": len(numeric),
            "mean": statistics.mean(numeric) if numeric else None,
            "std_population": statistics.pstdev(numeric) if numeric else None,
        }
    return {
        "rows": len(rows),
        "columns": len(header),
        "duplicate_rows": len(rows) - len(set(tuple(row) for row in rows)),
        "clean_output_rows": len(cleaned),
        "clean_duplicate_rows": len(rows) - len(set(tuple(row) for row in stripped)),
        "trimmed_cells": sum(
            a != b
            for before, after in zip(rows, stripped, strict=True)
            for a, b in zip(before, after, strict=True)
        ),
        "column_summary": columns,
    }


def build(output: Path, seed_offset=0):
    output.mkdir(parents=True, exist_ok=True)
    cases = []

    def write(name, header, rows, family="correctness", encoding="utf8"):
        path = output / name
        with path.open("w", newline="", encoding=encoding) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        cases.append(
            {
                "file": name,
                "family": family,
                "stage": "succeeded",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "expected": expectation(path),
            }
        )

    iris = load_iris()
    write(
        "iris.csv",
        ["sepal_length_cm", "sepal_width_cm", "petal_length_cm", "petal_width_cm", "species"],
        [
            list(row) + [str(iris.target_names[target])]
            for row, target in zip(iris.data, iris.target, strict=True)
        ],
        "public_ml",
    )
    wine = load_wine()
    write(
        "wine.csv",
        list(wine.feature_names) + ["class"],
        [list(row) + [int(target) + 1] for row, target in zip(wine.data, wine.target, strict=True)],
        "public_ml",
    )
    write(
        "mixed_orders.csv",
        ["order_id", "customer", "amount", "country"],
        [
            ["1", " Test One ", "10.5", " NZ "],
            ["1", "Test One", "10.5", "NZ"],
            ["2", "Test, Two", "", "NZ"],
            ["2", "Test, Two", "", "NZ"],
            ["3", 'Test "Three"', "-2", "AU"],
            ["4", " ", "0", "NZ"],
        ],
    )
    write("precision_offset.csv", ["measurement"], [[str(10**12 + n)] for n in range(3)])
    write(
        "quoted_unicode.csv",
        ["label", "quantity"],
        [["Māori, tūī", "3"], ["line one\nline two", "5"], ['quoted "value"', "7"]],
        encoding="utf-8-sig",
    )
    write("header_only.csv", ["item", "value"], [])
    write("all_missing.csv", ["first", "second"], [["", ""], [" ", ""], ["", " "]])
    write(
        "literal_missing_names.csv",
        ["label", "value"],
        [["NA", "1"], ["N/A", "2"], ["null", "3"], ["None", "4"], ["NaN", "5"], ["", "6"]],
    )
    for family, amount, seed in [("runtime_training", 12, 3100), ("runtime_holdout", 4, 8900)]:
        for index in range(amount):
            rng = random.Random(seed + index + seed_offset)
            count = [200, 1800, 7500, 18000][index % 4]
            width = [3, 5, 9][index % 3]
            rows = []
            for row_number in range(count):
                if rows and row_number % 9 == 0:
                    rows.append(rows[-1].copy())
                else:
                    rows.append(
                        [
                            ""
                            if (row_number + col) % 23 == 0
                            else str(round(rng.uniform(-20, 200), 4))
                            if col % 2 == 0
                            else f" group_{rng.randrange(12)} "
                            for col in range(width)
                        ]
                    )
            write(f"{family}_{index:02}.csv", [f"feature_{n}" for n in range(width)], rows, family)
    invalid = [
        ("invalid_field_count.csv", b"a,b\n1,2\n3,4,5\n", "failed"),
        ("invalid_unclosed_quote.csv", b'a,b\n1,2\n"unterminated,3\n', "failed"),
        ("invalid_duplicate_headers.csv", b"a,a\n1,2\n", "api_rejected"),
        ("invalid_encoding.csv", b"a,b\n1,\xff\n", "api_rejected"),
        ("invalid_nul.csv", b"a,b\n1,\x00\n", "api_rejected"),
        (
            "invalid_column_limit.csv",
            (",".join(f"c{i}" for i in range(101)) + "\n").encode(),
            "api_rejected",
        ),
    ]
    for name, data, stage in invalid:
        (output / name).write_bytes(data)
        cases.append(
            {
                "file": name,
                "family": "negative",
                "stage": stage,
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    # This remains under the byte limit but must fail the record-count limit.
    path = output / "invalid_row_limit.csv"
    with path.open("w", encoding="utf8", newline="") as stream:
        stream.write("value\n")
        for index in range(500_001):
            stream.write(str(index) + "\n")
    cases.append(
        {
            "file": path.name,
            "family": "negative",
            "stage": "failed",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    )
    manifest = {
        "version": 1,
        "seed_offset": seed_offset,
        "scope": "Public ML datasets plus generated correctness/runtime CSVs; no private or personal data.",
        "cases": cases,
        "usage": "Process training/public/correctness files before fitting. Reserve runtime_holdout files for inference after training. QueuePilot predicts processing time; it does not classify Iris/Wine targets.",
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
    (output / "README.txt").write_text(
        "QueuePilot CSV test pack\n\n24 valid CSVs: Iris, Wine, six correctness cases, 12 runtime-training files and four reserved runtime-holdout files. Seven invalid files exercise input/processing failures. See manifest.json for independent expected results.\n\nIris: Fisher, R. (1936), UCI Machine Learning Repository, https://doi.org/10.24432/C56C76 . Wine: Aeberhard, S. & Forina, M. (1992), https://doi.org/10.24432/C5PC7J . Both UCI pages list CC BY 4.0: https://creativecommons.org/licenses/by/4.0/ . Exported from scikit-learn bundled data; headers added/renamed, Iris class labels expanded, Wine classes restored to 1-3. Other files are generated for QueuePilot. No endorsement is implied.\n\nThese CSVs test processing and runtime prediction. The original UCI target columns are not runtime-prediction labels. No paid services or downloads are needed to regenerate this pack after installing project dependencies.\n",
        encoding="utf8",
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/test-csv")
    parser.add_argument(
        "--seed-offset",
        type=int,
        default=0,
        help="Change generated runtime data for a fresh holdout on a later check",
    )
    args = parser.parse_args()
    manifest = build(args.output.resolve(), args.seed_offset)
    print(
        json.dumps(
            {
                "folder": str(args.output.resolve()),
                "csv_files": len(manifest["cases"]),
                "valid": sum(c["stage"] == "succeeded" for c in manifest["cases"]),
                "invalid": sum(c["stage"] != "succeeded" for c in manifest["cases"]),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
