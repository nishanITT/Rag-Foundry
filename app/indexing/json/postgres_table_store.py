"""Transactional storage of normalized tables and their catalog entries."""

import json
import hashlib
from dataclasses import asdict
from typing import Any

from app.models.contracts import ParsedDocument
from app.indexing.json.table_normalizer import NormalizedTable


def _identifier(value: str) -> str:
    if not value or len(value.encode("utf-8")) > 63 or not value.isascii():
        raise ValueError("Invalid PostgreSQL identifier")
    if not (value[0].isalpha() or value[0] == "_"):
        raise ValueError("Invalid PostgreSQL identifier")
    if any(not (char.isalnum() or char == "_") for char in value):
        raise ValueError("Invalid PostgreSQL identifier")
    return '"' + value + '"'


def delete_revision_tables(connection: Any, collection_id: str,
                           document_id: str, revision_id: str) -> None:
    """Drop catalog tables and narrative sections for one inactive revision."""
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT active_revision_id FROM ingestion_documents "
                "WHERE collection_id = %s AND document_id = %s FOR UPDATE",
                (collection_id, document_id),
            )
            active = cursor.fetchone()
            if active is not None and str(active[0]) == str(revision_id):
                raise ValueError("Cannot clean the active document revision")
            cursor.execute(
                "SELECT postgres_name FROM ingestion_table_catalog "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s FOR UPDATE",
                (collection_id, document_id, revision_id),
            )
            names = [row[0] for row in cursor.fetchall()]
            for name in names:
                cursor.execute("DROP TABLE IF EXISTS " + _identifier(name))
            cursor.execute(
                "DELETE FROM ingestion_table_catalog "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s",
                (collection_id, document_id, revision_id),
            )
            cursor.execute(
                "DELETE FROM ingestion_diagnostic_catalog "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s",
                (collection_id, document_id, revision_id),
            )
            cursor.execute(
                "DELETE FROM ingestion_narrative_sections "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s",
                (collection_id, document_id, revision_id),
            )


def store_tables(connection: Any, document: ParsedDocument, tables: list[NormalizedTable]) -> None:
    """Stage tables, narrative sections and catalog records for one revision.

    The catalog table must already exist. A retry replaces only the same revision's
    deterministic table contents, under a transaction-scoped advisory lock.
    """
    ids = [table.table_id for table in tables]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate table identifiers")
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM ingestion_narrative_sections "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s",
                (document.collection_id, document.document_id, document.revision_id),
            )
            sections = []
            for block in document.narrative:
                identity = json.dumps(
                    [document.collection_id, document.document_id, document.revision_id, block.location.block_id],
                    ensure_ascii=False, separators=(",", ":"),
                )
                section_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
                sections.append((section_id, document.collection_id, document.data_scope, document.document_id,
                                 document.revision_id, block.location.block_id, block.text,
                                 json.dumps(asdict(block.location), ensure_ascii=False)))
            if sections:
                cursor.executemany(
                    "INSERT INTO ingestion_narrative_sections "
                    "(section_id, collection_id, data_scope, document_id, revision_id, block_id, text, source) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)", sections,
                )
            for table in tables:
                table_name = _identifier(table.postgres_name)
                columns = [_identifier(column.name) for column in table.columns]
                if not columns or len(columns) != len(set(columns)):
                    raise ValueError("Table columns must be unique and nonempty")
                if any(len(row) != len(columns) for row in table.rows):
                    raise ValueError("Table row width must match its columns")
                cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (table.table_id,))
                cursor.execute(
                    "SELECT collection_id, document_id, revision_id, postgres_name "
                    "FROM ingestion_table_catalog WHERE table_id = %s FOR UPDATE", (table.table_id,),
                )
                existing = cursor.fetchone()
                identity = (document.collection_id, document.document_id, document.revision_id, table.postgres_name)
                if existing is not None and tuple(existing) != identity:
                    raise ValueError("Table identifier belongs to another document revision")
                if existing is not None:
                    cursor.execute(f"DROP TABLE {table_name}")
                allowed_types = {"TEXT", "BIGINT", "DOUBLE PRECISION", "BOOLEAN"}
                if any(column.data_type not in allowed_types for column in table.columns):
                    raise ValueError("Unsupported PostgreSQL column type")
                definitions = ", ".join(f"{name} {column.data_type}"
                                        for name, column in zip(columns, table.columns))
                cursor.execute(f"CREATE TABLE {table_name} ({definitions})")
                if table.rows:
                    placeholders = ", ".join(["%s"] * len(columns))
                    rows = [tuple(str(value) if value is not None and column.data_type == "TEXT" else value
                                  for value, column in zip(row, table.columns)) for row in table.rows]
                    cursor.executemany(f"INSERT INTO {table_name} VALUES ({placeholders})", rows)
                metadata = json.dumps({"columns": [asdict(column) for column in table.columns],
                                       "location": asdict(table.location), "attributes": table.attributes},
                                      ensure_ascii=False)
                sample_row = ({"values": dict(zip((column.name for column in table.columns), table.rows[0], strict=True)),
                               "location": asdict(table.location)} if table.rows else None)
                cursor.execute(
                    "INSERT INTO ingestion_table_catalog "
                    "(table_id, collection_id, document_id, revision_id, postgres_name, origin, title, row_count, metadata, sample_row, description_status, data_scope) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s) "
                    "ON CONFLICT (table_id) DO UPDATE SET origin=EXCLUDED.origin, title=EXCLUDED.title, "
                    "row_count=EXCLUDED.row_count, metadata=EXCLUDED.metadata, sample_row=EXCLUDED.sample_row, "
                    "description_status=CASE WHEN EXCLUDED.row_count=0 THEN 'empty' ELSE 'pending' END, "
                    "generated_description=NULL",
                    (table.table_id, *identity[:3], table.postgres_name, table.origin, table.title, len(table.rows),
                     metadata, json.dumps(sample_row, ensure_ascii=False) if sample_row is not None else None,
                     "pending" if table.rows else "empty", document.data_scope),
                )
            for diagnostic in document.diagnostics:
                diagnostic_identity = json.dumps(
                    [document.collection_id, document.document_id, document.revision_id,
                     diagnostic.code, diagnostic.message, asdict(diagnostic.location) if diagnostic.location else None],
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                diagnostic_id = hashlib.sha256(diagnostic_identity.encode("utf-8")).hexdigest()
                metadata = json.dumps(
                    {"location": asdict(diagnostic.location) if diagnostic.location else None},
                    ensure_ascii=False,
                )
                cursor.execute(
                    "INSERT INTO ingestion_diagnostic_catalog "
                    "(diagnostic_id, collection_id, document_id, revision_id, code, message, metadata, data_scope) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "
                    "ON CONFLICT (diagnostic_id) DO UPDATE SET message = EXCLUDED.message, metadata = EXCLUDED.metadata",
                    (diagnostic_id, document.collection_id, document.document_id, document.revision_id,
                     diagnostic.code, diagnostic.message, metadata, document.data_scope),
                )


def update_narrative_section_metadata(connection: Any, document: ParsedDocument,
                                      chunks: list[Any], metadata: dict[str, list[dict[str, Any]]],
                                      filterable_fields: set[str]) -> None:
    """Aggregate validated filterable chunk metadata onto its source section."""
    sections: dict[str, list[dict[str, Any]]] = {}
    for chunk in chunks:
        block_id = chunk.location.block_id
        if not block_id:
            continue
        values: dict[str, Any] = {}
        for result in metadata.get(chunk.chunk_id, []):
            name = result.get("field")
            value = result.get("value")
            if name not in filterable_fields or result.get("status") != "present":
                continue
            if isinstance(value, list):
                if all(type(item) in {str, int, float, bool} for item in value):
                    values[name] = value
            elif type(value) in {str, int, float, bool}:
                values[name] = value
        if values:
            sections.setdefault(block_id, []).append(values)
    with connection.transaction(), connection.cursor() as cursor:
        for block_id, values in sections.items():
            cursor.execute(
                "UPDATE ingestion_narrative_sections SET metadata=%s::jsonb "
                "WHERE collection_id=%s AND document_id=%s AND revision_id=%s AND block_id=%s",
                (json.dumps({"chunks": values}, ensure_ascii=False), document.collection_id,
                 document.document_id, document.revision_id, block_id),
            )


def update_table_descriptions(connection: Any, descriptions: dict[str, str], status: str) -> None:
    """Persist generated table descriptions or an explicit generation failure."""
    if status not in {"complete", "failed"}:
        raise ValueError("Unsupported table description status")
    with connection.transaction(), connection.cursor() as cursor:
        for table_id, description in descriptions.items():
            cursor.execute(
                "UPDATE ingestion_table_catalog SET generated_description=%s, description_status=%s "
                "WHERE table_id=%s",
                (description if status == "complete" else None, status, table_id),
            )

