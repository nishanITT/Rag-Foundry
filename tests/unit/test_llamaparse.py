import unittest

from app.indexing.chunking.chunker import chunk_document
from app.indexing.load.llamaparse_reader import normalize_items


class LlamaParseTests(unittest.TestCase):
    def test_nested_lists_preserve_text_and_page(self):
        response = {"job": {"status": "COMPLETED"}, "items": {"pages": [
            {"page_number": 2, "success": True, "items": [{"type": "list", "items": [
                {"type": "text", "value": "First"},
                {"type": "list", "items": [{"type": "text", "value": "Nested"}]},
            ]}]},
        ]}}
        document = normalize_items(response, "c", "d", "r")
        self.assertEqual([block.text for block in document.narrative], ["First", "Nested"])
        self.assertTrue(all(block.location.page_number == 2 for block in document.narrative))

    def test_table_and_text_are_separate(self):
        response = {"job": {"status": "COMPLETED"}, "items": {"pages": [
            {"page_number": 1, "success": True, "items": [
                {"type": "heading", "value": "Report"},
                {"type": "table", "rows": [["Name", "Count"], ["secret", 2]]},
                {"type": "text", "value": "Narrative"},
            ]},
        ]}}
        document = normalize_items(response, "c", "d", "r")
        self.assertEqual(document.tables[0].rows[1], ("secret", 2))
        self.assertEqual(document.tables[0].location.page_number, 1)
        self.assertEqual([chunk.text for chunk in chunk_document(document)], ["Report", "Narrative"])

    def test_chart_table_is_marked_by_its_layout_image_provenance(self):
        response = {"job": {"status": "COMPLETED"}, "items": {"pages": [
            {"page_number": 1, "success": True, "items": [
                {"type": "table", "rows": [["Year", "Value"], ["2024", 7]],
                 "bbox": [{"x": 1, "y": 2, "w": 3, "h": 4, "image_filename": "chart.png"}]},
                {"type": "table", "rows": [["Year", "Budget"], ["2024", 9]],
                 "bbox": [{"x": 5, "y": 6, "w": 7, "h": 8}]},
            ]},
        ]}}

        document = normalize_items(response, "c", "d", "r")

        self.assertEqual([table.origin for table in document.tables], ["chart", "document_table"])

    def test_failed_pages_fail_but_chart_figures_and_table_concerns_are_reported(self):
        page = {"page_number": 1, "success": False}
        with self.assertRaises(ValueError):
            normalize_items({"job": {"status": "COMPLETED"}, "items": {"pages": [page]}}, "c", "d", "r")
        page = {"page_number": 1, "success": True, "items": [
            {"type": "image"},
            {"type": "table", "rows": [["a"]], "parse_concerns": [{"type": "bad"}]},
        ]}
        document = normalize_items({"job": {"status": "COMPLETED"}, "items": {"pages": [page]}}, "c", "d", "r")
        self.assertEqual(len(document.tables), 1)
        self.assertEqual(len(document.diagnostics), 2)

    def test_niti_shifted_header_repair_and_parser_merged_continuation(self):
        response = {"job": {"status": "COMPLETED"}, "items": {"pages": [
            {"page_number": 1, "success": True, "items": [
                {"type": "table", "rows": [["Year", "Cases", "Cases", "Deaths"],
                                             [2024, 100, 20, 5]]},
            ]},
            {"page_number": 2, "success": True, "items": [
                {"type": "table", "merged_into_page": 1,
                 "rows": [["Year", "Cases", "Cases", "Deaths"], [2025, 110, 22, 6]]},
            ]},
        ]}}

        document = normalize_items(response, "c", "d", "r")

        self.assertEqual(len(document.tables), 1)
        self.assertEqual(document.tables[0].rows[0], ("Year", "Cases", "Deaths", "Deaths_shifted"))
        self.assertEqual(document.tables[0].rows[1], (2024, 100, 20, 5))

