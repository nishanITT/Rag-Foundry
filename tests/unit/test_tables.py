import unittest

from app.models.contracts import ParsedDocument, SourceLocation, StructuredTable
from app.indexing.json.table_normalizer import normalize_table


class TableTests(unittest.TestCase):
    def test_headers_values_and_identity(self):
        table = StructuredTable(SourceLocation("t1", page_number=3),
                                (("Year", "Year", "", "2024"), (0, None, "-", ""), (1,)),
                                "document_table")
        document = ParsedDocument("c", "d", "r", (), (table,))
        result = normalize_table(document, table)
        self.assertEqual([column.name for column in result.columns], ["year", "year_2", "column_3", "col_2024"])
        self.assertEqual(result.rows, ((0, None, None, None), (1, None, None, None)))
        self.assertEqual(result.location.page_number, 3)
        self.assertEqual(result, normalize_table(document, table))
        new_document = ParsedDocument("c", "d", "other", (), (table,))
        self.assertNotEqual(result.table_id, normalize_table(new_document, table).table_id)

    def test_invalid_empty_table(self):
        table = StructuredTable(SourceLocation("t"), (), "worksheet")
        with self.assertRaises(ValueError):
            normalize_table(ParsedDocument("c", "d", "r", (), (table,)), table)

    def test_column_types_are_inferred_without_losing_mixed_values(self):
        table = StructuredTable(SourceLocation("t"), (("Number", "Flag", "Mixed"), (1, True, 3), (2, False, "unknown")), "worksheet")
        result = normalize_table(ParsedDocument("c", "d", "r", (), (table,)), table)
        self.assertEqual([column.data_type for column in result.columns], ["BIGINT", "BOOLEAN", "TEXT"])

    def test_multirow_year_headers_are_combined_and_numeric_cells_are_cast(self):
        table = StructuredTable(
            SourceLocation("wide-table", page_number=7),
            (("State", "2023", "2023", "2024", "2024"),
             (None, "Cases", "Deaths", "Cases", "Deaths"),
             ("North", "1,200", "0", "1,500", "2"),
             ("South", "-", "3", "4", "5")),
            "document_table",
        )
        result = normalize_table(ParsedDocument("c", "d", "r", (), (table,)), table)

        self.assertEqual(
            [column.name for column in result.columns],
            ["state", "col_2023_cases", "col_2023_deaths", "col_2024_cases", "col_2024_deaths"],
        )
        self.assertEqual(
            [column.data_type for column in result.columns],
            ["TEXT", "BIGINT", "BIGINT", "BIGINT", "BIGINT"],
        )
        self.assertEqual(result.rows, (("North", 1200, 0, 1500, 2), ("South", None, 3, 4, 5)))

    def test_numeric_strings_with_mixed_text_remain_text_without_losing_zero(self):
        table = StructuredTable(SourceLocation("mixed"), (("Measure",), ("0",), ("unknown",)), "worksheet")
        result = normalize_table(ParsedDocument("c", "d", "r", (), (table,)), table)

        self.assertEqual(result.columns[0].data_type, "TEXT")
        self.assertEqual(result.rows, (("0",), ("unknown",)))

