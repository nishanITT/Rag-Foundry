import unittest

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable
from app.indexing.chunking.chunker import chunk_document, split_text


class ChunkTests(unittest.TestCase):
    def test_unicode_offsets_and_overlap(self):
        text = "अभि😀defgh"
        spans = split_text(text, size=4, overlap=1)
        self.assertEqual([(span.start, span.end) for span in spans], [(0, 4), (3, 7), (6, 9)])
        self.assertTrue(all(span.text == text[span.start:span.end] for span in spans))

    def test_empty_and_exact_length(self):
        self.assertEqual(split_text(""), [])
        self.assertEqual(len(split_text("a" * 512)), 1)

    def test_invalid_configuration(self):
        for size, overlap in [(0, 0), (4, -1), (4, 4)]:
            with self.subTest(size=size, overlap=overlap):
                with self.assertRaises(ValueError):
                    split_text("text", size, overlap)

    def test_document_chunks_keep_source_and_exclude_tables(self):
        location = SourceLocation("paragraph-1", page_number=2)
        document = ParsedDocument("collection", "document", "revision", (
            NarrativeBlock("Narrative text", location),
        ), (StructuredTable(SourceLocation("table-1", page_number=2), (("secret table",),), "document_table"),))
        chunks = chunk_document(document, size=8, overlap=2)
        self.assertEqual(chunks, chunk_document(document, size=8, overlap=2))
        self.assertTrue(all(chunk.location == location for chunk in chunks))
        self.assertTrue(all("secret table" not in chunk.text for chunk in chunks))
        self.assertEqual(len({chunk.chunk_id for chunk in chunks}), len(chunks))
        revised = ParsedDocument("collection", "document", "other", document.narrative, document.tables)
        self.assertNotEqual(chunks[0].chunk_id, chunk_document(revised, size=8, overlap=2)[0].chunk_id)

    def test_table_only_document_has_no_chunks(self):
        table = StructuredTable(SourceLocation("sheet", sheet="Sheet1"), ((1,),), "worksheet")
        self.assertEqual(chunk_document(ParsedDocument("c", "d", "r", (), (table,))), [])

    def test_merges_small_adjacent_blocks_on_same_page(self):
        document = ParsedDocument("c", "d", "r", (
            NarrativeBlock("Heading", SourceLocation("b1", page_number=1)),
            NarrativeBlock("Short paragraph.", SourceLocation("b2", page_number=1)),
            NarrativeBlock("Next page text.", SourceLocation("b3", page_number=2)),
        ), ())
        chunks = chunk_document(document, size=200, overlap=20, merge_blocks=True)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].text, "Heading\n\nShort paragraph.")
        self.assertEqual(chunks[0].location.page_number, 1)
        self.assertEqual(chunks[1].text, "Next page text.")
        self.assertEqual(chunks[1].location.page_number, 2)

