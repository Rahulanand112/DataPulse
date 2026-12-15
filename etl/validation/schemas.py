"""Explicit schema contracts for source batches (Pydantic)."""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt, model_validator

from etl.generator.core import FILE_COLUMNS, content_checksum

REQUIRED_FILES = {f"{name}.csv" for name in FILE_COLUMNS}
EXPECTED_HEADERS: dict[str, list[str]] = {f"{name}.csv": cols for name, cols in FILE_COLUMNS.items()}


class FileEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows: int = Field(ge=0)


class BatchManifest(BaseModel):
    """manifest.json shipped with every batch."""

    model_config = ConfigDict(extra="allow")

    batch_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,63}$")
    sequence_no: PositiveInt
    profile: str = Field(min_length=1, max_length=32)
    synthetic: bool
    extracted_at: AwareDatetime
    files: dict[str, FileEntry]
    content_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_rejections: dict[str, dict[str, int]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> BatchManifest:
        missing = REQUIRED_FILES - self.files.keys()
        unexpected = self.files.keys() - REQUIRED_FILES
        if missing or unexpected:
            raise ValueError(f"manifest files mismatch: missing={sorted(missing)} unexpected={sorted(unexpected)}")
        computed = content_checksum({n: f.sha256 for n, f in self.files.items()})
        if computed != self.content_checksum:
            raise ValueError("manifest content_checksum does not match its file checksums")
        return self
