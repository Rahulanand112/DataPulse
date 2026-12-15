"""Raw ingestion: register the batch manifest and COPY every CSV row verbatim into raw.*."""

from __future__ import annotations

import json

import psycopg
from psycopg import sql

from etl.extraction.batch import ExtractedBatch


def register_manifest(conn: psycopg.Connection, batch: ExtractedBatch) -> None:
    m = batch.manifest
    conn.execute(
        """
        INSERT INTO ops.batch_manifest
            (batch_id, profile, sequence_no, source_uri, content_checksum, file_checksums,
             record_counts, extracted_at, status, ingested_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'INGESTED', now())
        """,
        (
            m.batch_id, m.profile, m.sequence_no, str(batch.path.as_posix()), m.content_checksum,
            json.dumps({n: f.sha256 for n, f in m.files.items()}),
            json.dumps(batch.record_counts()), m.extracted_at,
        ),
    )


def copy_raw(conn: psycopg.Connection, batch: ExtractedBatch, run_id: int) -> dict[str, int]:
    """COPY rows into raw tables (fast bulk path). Returns rows copied per entity."""
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        for entity, ef in batch.entities.items():
            # Table and column names come from the fixed file contract, quoted as identifiers.
            stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier("raw", entity),
                sql.SQL(", ").join(map(sql.Identifier, ["batch_id", "source_file", "source_row_number", *ef.columns])),
            )
            with cur.copy(stmt) as copy:
                for line_no, values in ef.rows:
                    copy.write_row((batch.batch_id, ef.filename, line_no, *values))
            counts[entity] = len(ef.rows)
        for m in batch.malformed:
            cur.execute(
                """
                INSERT INTO ops.rejected_record
                    (batch_id, run_id, source_entity, source_record_id, source_row_number,
                     error_category, reason, original_record)
                VALUES (%s, %s, %s, %s, %s, 'MALFORMED_ROW', %s, %s)
                """,
                (
                    batch.batch_id, run_id, m.entity, (m.fields[0] if m.fields else None), m.line_number,
                    f"expected {len(batch.entities[m.entity].columns)} columns, found {len(m.fields)}",
                    json.dumps({"fields": m.fields}),
                ),
            )
    return counts
