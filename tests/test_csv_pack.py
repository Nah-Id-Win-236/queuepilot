import csv
import math

import pytest

from queuepilot.tasks import InvalidInput, process_csv
from scripts.prepare_test_data import build

VALID = (
    [
        "iris",
        "wine",
        "mixed_orders",
        "precision_offset",
        "quoted_unicode",
        "header_only",
        "all_missing",
        "literal_missing_names",
    ]
    + [f"runtime_training_{i:02}" for i in range(12)]
    + [f"runtime_holdout_{i:02}" for i in range(4)]
)
INVALID = [
    "invalid_field_count",
    "invalid_unclosed_quote",
    "invalid_duplicate_headers",
    "invalid_encoding",
    "invalid_nul",
    "invalid_column_limit",
    "invalid_row_limit",
]


@pytest.fixture(scope="module")
def csv_pack(tmp_path_factory):
    root = tmp_path_factory.mktemp("csv-pack")
    manifest = build(root)
    return root, {c["file"]: c for c in manifest["cases"]}


@pytest.mark.parametrize("name", VALID)
def test_csv_pack_matches_independent_oracle(csv_pack, tmp_path, name):
    root, manifest = csv_pack
    path = root / f"{name}.csv"
    expected = manifest[path.name]["expected"]
    profile = process_csv(path, "profile", {}, tmp_path / "profile")
    assert profile["rows"] == expected["rows"]
    assert profile["columns"] == expected["columns"]
    assert profile["duplicate_rows"] == expected["duplicate_rows"]
    for key, oracle in expected["column_summary"].items():
        actual = profile["column_summary"][key]
        assert actual["missing"] == oracle["missing"]
        assert actual["numeric_count"] == oracle["numeric_count"]
        for metric in ("mean", "std_population"):
            if oracle[metric] is None:
                assert actual[metric] is None
            else:
                assert math.isclose(actual[metric], oracle[metric], rel_tol=1e-9, abs_tol=1e-9), (
                    name,
                    key,
                    metric,
                    actual[metric],
                    oracle[metric],
                )
    cleaned = process_csv(path, "clean", {"trim": True, "deduplicate": True}, tmp_path / "clean")
    assert cleaned["output_rows"] == expected["clean_output_rows"]
    assert cleaned["trimmed_cells"] == expected["trimmed_cells"]
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        header = next(reader)
        rows = list(dict.fromkeys(tuple(cell.strip() for cell in row) for row in reader if row))
    with (tmp_path / "clean/cleaned.csv").open(encoding="utf8", newline="") as source:
        output = list(csv.reader(source))
    assert output == [header] + [list(row) for row in rows]


@pytest.mark.parametrize("name", INVALID)
def test_negative_pack_is_terminal_invalid_input(csv_pack, tmp_path, name):
    root, _ = csv_pack
    with pytest.raises(InvalidInput):
        process_csv(root / f"{name}.csv", "profile", {}, tmp_path / "result")


def test_large_offset_variance_across_chunks(tmp_path):
    import statistics

    values = [10**12 + i for i in range(20_001)]
    path = tmp_path / "offset.csv"
    path.write_text("measurement\n" + "\n".join(str(v) for v in values))
    actual = process_csv(path, "profile", {}, tmp_path / "result")["column_summary"]["measurement"]
    assert actual["mean"] == pytest.approx(statistics.mean(values))
    assert actual["std_population"] == pytest.approx(statistics.pstdev(values), rel=1e-9)
