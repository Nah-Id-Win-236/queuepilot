import csv
import json

import pytest

from queuepilot import tasks
from queuepilot.tasks import InvalidInput, inspect_csv, process_csv


def test_profile_counts_missing_duplicates_and_numeric_summary(tmp_path):
    path = tmp_path / "source.csv"
    path.write_text("name,amount\nAlice,10\nBob,20\nAlice,10\nCarl,\n")
    result = process_csv(path, "profile", {}, tmp_path / "result")
    assert result["rows"] == 4
    assert result["duplicate_rows"] == 1
    amount = result["column_summary"]["amount"]
    assert amount["missing"] == 1
    assert amount["mean"] == pytest.approx(40 / 3)
    assert amount["inferred_type"] == "numeric"


def test_clean_is_explicit_and_preserves_original(tmp_path):
    path = tmp_path / "source.csv"
    original = "name,amount\n Alice ,10\nAlice,10\nBob,\n"
    path.write_text(original)
    unchanged = process_csv(path, "clean", {}, tmp_path / "unchanged")
    assert unchanged["output_rows"] == 3
    cleaned = process_csv(path, "clean", {"trim": True, "deduplicate": True}, tmp_path / "cleaned")
    assert cleaned["output_rows"] == 2
    assert cleaned["trimmed_cells"] == 1
    assert path.read_text() == original
    assert list(csv.reader((tmp_path / "cleaned/cleaned.csv").open())) == [
        ["name", "amount"],
        ["Alice", "10"],
        ["Bob", ""],
    ]


@pytest.mark.parametrize(
    "content", ["", "a,a\n1,2", ",b\n1,2", "a,b\n1", 'a,b\n"unclosed,2', "a,b\n1,2,3"]
)
def test_malformed_csv_rejected(tmp_path, content):
    path = tmp_path / "bad.csv"
    path.write_text(content)
    with pytest.raises(InvalidInput):
        inspect_csv(path)


def test_limits_and_encoding(tmp_path, monkeypatch):
    path = tmp_path / "bad.csv"
    path.write_bytes(b"a\n\xff")
    with pytest.raises(InvalidInput):
        inspect_csv(path)
    path.write_text("a\n1\n2\n3")
    monkeypatch.setattr(tasks, "MAX_ROWS", 2)
    with pytest.raises(InvalidInput, match="row limit"):
        inspect_csv(path)
    monkeypatch.setattr(tasks, "MAX_BYTES", 2)
    with pytest.raises(InvalidInput, match="25 MB"):
        inspect_csv(path)


def test_bom_quoted_multiline_header_only_and_extreme_values(tmp_path):
    path = tmp_path / "source.csv"
    path.write_text('name,value\n"Alice\nSmith",1e308\nBob,1e308\n', encoding="utf-8-sig")
    summary = process_csv(path, "profile", {}, tmp_path / "result")
    assert summary["rows"] == 2
    json.loads((tmp_path / "result/summary.json").read_text())
    path.write_text("name,value\n")
    assert process_csv(path, "profile", {}, tmp_path / "empty")["rows"] == 0
