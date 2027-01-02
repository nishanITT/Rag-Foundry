from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from dataclasses import replace

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable
from app.indexing.json.postgres_table_store import store_tables, update_narrative_section_metadata
from app.indexing.json.table_normalizer import normalize_table


class FakeConnection:
    def __init__(self, existing=None, fail=False):
        self.commands = []
        self.existing = existing
        self.fail = fail
        self.committed = False
        self.rolled_back = False

    @contextmanager
    def transaction(self):
        try:
            yield
            self.committed = True
        except Exception:
            self.rolled_back = True
            raise

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, sql, params=None):
        self.commands.append((sql, params))
        if self.fail and sql.startswith("INSERT INTO ingestion_table_catalog"):
            raise RuntimeError("database failure")

    def executemany(self, sql, rows):
        self.commands.append((sql, rows))

    def fetchone(self):
        return self.existing


class TableStoreTests(unittest.TestCase):
    def setUp(self):
        source = StructuredTable(SourceLocation("table", page_number=1), (("Value",), (0,), (None,)), "document_table")
        self.document = ParsedDocument("collection", "document", "revision",
                                       (NarrativeBlock("A sentence from the report.", SourceLocation("block-1", 1)),),
                                       (source,))
        self.table = normalize_table(self.document, source)

    def test_rows_and_catalog_share_transaction(self):
        connection = FakeConnection()
        store_tables(connection, self.document, [self.table])
        self.assertTrue(connection.committed)
        insert = next(command for command in connection.commands if command[0].startswith("INSERT INTO \"ingested_"))
        self.assertEqual(insert[1], [(0,), (None,)])
        self.assertTrue(any('"value" BIGINT' in command[0] for command in connection.commands))
        self.assertTrue(any(command[0].startswith("INSERT INTO ingestion_table_catalog") for command in connection.commands))
        section = next(command for command in connection.commands
                       if command[0].startswith("INSERT INTO ingestion_narrative_sections"))
        self.assertEqual(section[1][0][5:7], ("block-1", "A sentence from the report."))

    def test_filterable_metadata_is_aggregated_to_source_section(self):
        connection = FakeConnection()
        chunk = SimpleNamespace(chunk_id="chunk-1", location=SourceLocation("block-1", 1))
        metadata = {"chunk-1": [
            {"field": "kind", "status": "present", "value": "manual"},
            {"field": "secret", "status": "present", "value": "hidden"},
        ]}
        update_narrative_section_metadata(connection, self.document, [chunk], metadata, {"kind"})
        update = next(command for command in connection.commands
                      if command[0].startswith("UPDATE ingestion_narrative_sections"))
        self.assertEqual(update[1], ('{"chunks": [{"kind": "manual"}]}',
                                     "collection", "document", "revision", "block-1"))

    def test_confidential_scope_is_written_to_catalog_and_sections(self):
        connection = FakeConnection()
        document = replace(self.document, data_scope="confidential")
        table = normalize_table(document, document.tables[0])
        store_tables(connection, document, [table])
        section = next(command for command in connection.commands
                       if command[0].startswith("INSERT INTO ingestion_narrative_sections"))
        catalog = next(command for command in connection.commands
                       if command[0].startswith("INSERT INTO ingestion_table_catalog"))
        self.assertEqual(section[1][0][2], "confidential")
        self.assertEqual(catalog[1][-1], "confidential")

    def test_failure_rolls_back_and_retry_replaces_own_table(self):
        failed = FakeConnection(fail=True)
        with self.assertRaises(RuntimeError):
            store_tables(failed, self.document, [self.table])
        self.assertTrue(failed.rolled_back)
        existing = ("collection", "document", "revision", self.table.postgres_name)
        retry = FakeConnection(existing=existing)
        store_tables(retry, self.document, [self.table])
        self.assertTrue(any(command[0].startswith("DROP TABLE") for command in retry.commands))

    def test_different_owner_is_rejected(self):
        connection = FakeConnection(existing=("other", "document", "revision", self.table.postgres_name))
        with self.assertRaises(ValueError):
            store_tables(connection, self.document, [self.table])
        self.assertTrue(connection.rolled_back)

