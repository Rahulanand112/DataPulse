"""Batch extraction: manifest contract, checksums, headers, malformed rows."""

import json
import shutil

import pytest
from pydantic import ValidationError

from etl.extraction.batch import BatchValidationError, extract_batch
from etl.validation.schemas import BatchManifest
from tests.fixtures.handmade import write_batch


def test_valid_fixture_batch_extracts(tmp_path):
    batch = extract_batch(write_batch(tmp_path, 1))
    assert batch.batch_id == "fixture-b001"
    assert batch.record_counts()["order_items"] == 4
    assert batch.malformed == []


def test_manifest_rejects_inconsistent_content_checksum(tmp_path):
    m = json.loads((write_batch(tmp_path, 1) / "manifest.json").read_text())
    m["content_checksum"] = "0" * 64
    with pytest.raises(ValidationError, match="content_checksum"):
        BatchManifest.model_validate(m)


def test_manifest_rejects_missing_file_entry(tmp_path):
    m = json.loads((write_batch(tmp_path, 1) / "manifest.json").read_text())
    del m["files"]["orders.csv"]
    with pytest.raises(ValidationError, match="missing"):
        BatchManifest.model_validate(m)


def test_tampered_file_fails_checksum(tmp_path):
    path = write_batch(tmp_path, 1)
    with (path / "orders.csv").open("a", encoding="utf-8") as fh:
        fh.write("O9,C1,2025-03-05T10:00:00+05:30,WEB,KA,DELIVERED,0.00,2025-03-07T10:00:00+05:30\n")
    with pytest.raises(BatchValidationError, match="sha256|checksum"):
        extract_batch(path)


def test_unexpected_header_is_rejected(tmp_path):
    path = write_batch(tmp_path, 1)
    text = (path / "customers.csv").read_text(encoding="utf-8").replace("segment", "tier", 1)
    (path / "customers.csv").write_text(text, encoding="utf-8")
    m = json.loads((path / "manifest.json").read_text())
    from etl.generator.core import content_checksum, sha256_file
    m["files"]["customers.csv"]["sha256"] = sha256_file(path / "customers.csv")
    m["content_checksum"] = content_checksum({n: f["sha256"] for n, f in m["files"].items()})
    (path / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(BatchValidationError, match="header"):
        extract_batch(path)


def test_rows_with_wrong_column_count_are_collected_not_loaded(tmp_path):
    rows = [["I1", "O1", "P1", "1", "10000.00", "1000.00", "2025-03-07T10:00:00+05:30"],
            ["I2", "O1", "P2", "2"]]  # truncated row
    path = write_batch(tmp_path, 1, {"order_items": rows})
    batch = extract_batch(path)
    assert len(batch.malformed) == 1 and batch.malformed[0].entity == "order_items"


def test_missing_manifest_is_rejected(tmp_path):
    path = write_batch(tmp_path, 1)
    (path / "manifest.json").unlink()
    with pytest.raises(BatchValidationError):
        extract_batch(path)
    shutil.rmtree(path)
