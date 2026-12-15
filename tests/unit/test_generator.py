"""Synthetic data generation: reproducibility, labelling and declared defects."""

import json

from etl.generator import generate
from etl.generator.core import FILE_COLUMNS


def _manifests(paths):
    return [json.loads((p / "manifest.json").read_text()) for p in paths]


def test_same_seed_produces_identical_batches(tmp_path):
    a = _manifests(generate("small", 7, tmp_path / "a"))
    b = _manifests(generate("small", 7, tmp_path / "b"))
    assert [m["content_checksum"] for m in a] == [m["content_checksum"] for m in b]


def test_different_seed_produces_different_data(tmp_path):
    a = _manifests(generate("small", 7, tmp_path / "a"))
    b = _manifests(generate("small", 8, tmp_path / "b"))
    assert a[0]["content_checksum"] != b[0]["content_checksum"]


def test_three_sequential_batches_marked_synthetic_in_inr(generated_small):
    ms = _manifests(generated_small)
    assert [m["sequence_no"] for m in ms] == [1, 2, 3]
    assert all(m["synthetic"] and "SYNTHETIC" in m["description"] for m in ms)
    assert {m["currency"] for m in ms} == {"INR"}
    assert ms[0]["extracted_at"] < ms[1]["extracted_at"] < ms[2]["extracted_at"]


def test_only_batch_three_declares_quality_defects(generated_small):
    ms = _manifests(generated_small)
    assert ms[0]["expected_rejections"] == {} and ms[1]["expected_rejections"] == {}
    declared = {cat for ent in ms[2]["expected_rejections"].values() for cat in ent}
    # the defect classes the specification asks for
    assert {"DUPLICATE", "INVALID_DATE", "MISSING_FOREIGN_KEY", "INVALID_QUANTITY", "NEGATIVE_AMOUNT",
            "UNSUPPORTED_VALUE", "MALFORMED_NUMERIC", "MISSING_REQUIRED_FIELD"} <= declared


def test_csv_headers_match_contract(generated_small):
    for name, cols in FILE_COLUMNS.items():
        header = (generated_small[0] / f"{name}.csv").read_text(encoding="utf-8").splitlines()[0]
        assert header.split(",") == cols
