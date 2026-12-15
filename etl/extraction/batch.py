"""Extract: read a batch directory, verify it against its manifest, parse CSV rows.

File-level problems (missing file, wrong header, checksum mismatch) reject the WHOLE batch:
loading half a batch would break reconciliation. Row-level problems with the physical CSV
structure (wrong number of columns) are kept as MALFORMED_ROW rejects; all other row-level
validation happens later in SQL.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from etl.generator.core import FILE_ORDER, sha256_file
from etl.validation.schemas import EXPECTED_HEADERS, BatchManifest


class BatchValidationError(ValueError):
    """The batch as a whole is unusable (file-level contract violation)."""


@dataclass
class MalformedRow:
    entity: str
    line_number: int
    fields: list[str]


@dataclass
class EntityFile:
    entity: str
    filename: str
    columns: list[str]
    rows: list[tuple[int, list[str]]]  # (source_row_number, values)


@dataclass
class ExtractedBatch:
    path: Path
    manifest: BatchManifest
    entities: dict[str, EntityFile] = field(default_factory=dict)
    malformed: list[MalformedRow] = field(default_factory=list)

    @property
    def batch_id(self) -> str:
        return self.manifest.batch_id

    def record_counts(self) -> dict[str, int]:
        counts = {e: len(f.rows) for e, f in self.entities.items()}
        for m in self.malformed:
            counts[m.entity] = counts.get(m.entity, 0) + 1
        return counts


def read_manifest(batch_dir: Path) -> BatchManifest:
    path = batch_dir / "manifest.json"
    if not path.is_file():
        raise BatchValidationError(f"manifest.json not found in {batch_dir}")
    try:
        return BatchManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise BatchValidationError(f"invalid manifest: {exc}") from exc


def extract_batch(batch_dir: Path | str) -> ExtractedBatch:
    batch_dir = Path(batch_dir)
    if not batch_dir.is_dir():
        raise BatchValidationError(f"batch directory not found: {batch_dir}")
    manifest = read_manifest(batch_dir)
    batch = ExtractedBatch(path=batch_dir, manifest=manifest)
    for entity in FILE_ORDER:
        filename = f"{entity}.csv"
        fp = batch_dir / filename
        if not fp.is_file():
            raise BatchValidationError(f"missing file {filename}")
        actual = sha256_file(fp)
        if actual != manifest.files[filename].sha256:
            raise BatchValidationError(f"checksum mismatch for {filename}: file was modified after extraction")
        expected_header = EXPECTED_HEADERS[filename]
        rows: list[tuple[int, list[str]]] = []
        with fp.open(newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header != expected_header:
                raise BatchValidationError(f"{filename}: header {header} does not match contract {expected_header}")
            for line_no, values in enumerate(reader, start=2):
                if len(values) != len(expected_header):
                    batch.malformed.append(MalformedRow(entity, line_no, values))
                else:
                    rows.append((line_no, values))
        if len(rows) + sum(1 for m in batch.malformed if m.entity == entity) != manifest.files[filename].rows:
            raise BatchValidationError(f"{filename}: row count differs from manifest")
        batch.entities[entity] = EntityFile(entity, filename, expected_header, rows)
    return batch
