from pathlib import Path
from datetime import datetime
import tempfile
import unittest

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
import xlwt

from app.indexing.spreadsheet.spreadsheet_loader import load_workbook


class SpreadsheetTests(unittest.TestCase):
    def test_empty_xls_can_be_loaded_for_remote_chart_extraction_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.xls"
            workbook = xlwt.Workbook()
            workbook.add_sheet("Chart")
            workbook.save(str(path))

            with self.assertRaises(ValueError):
                load_workbook(path, "c", "d", "r")
            document = load_workbook(path, "c", "d", "r", allow_empty=True)

        self.assertEqual(document.tables, ())

    def test_xls_sheets_and_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xls"
            workbook = xlwt.Workbook()
            sheet = workbook.add_sheet("Legacy")
            sheet.write(0, 0, "Name")
            sheet.write(0, 1, "Value")
            sheet.write(1, 0, "Count")
            sheet.write(1, 1, 0)
            workbook.save(str(path))
            document = load_workbook(path, "c", "d", "r")
        self.assertEqual(document.tables[0].location.sheet, "Legacy")
        self.assertEqual(document.tables[0].location.cell_range, "A1:B2")
        self.assertEqual(document.tables[0].rows[1], ("Count", 0.0))

    def test_xls_boolean_and_date_preserve_types(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "typed.xls"
            workbook = xlwt.Workbook()
            sheet = workbook.add_sheet("Types")
            sheet.write(0, 0, "Flag")
            sheet.write(0, 1, "Date")
            sheet.write(1, 0, True)
            sheet.write(1, 1, datetime(2024, 5, 6), xlwt.easyxf(num_format_str="YYYY-MM-DD"))
            workbook.save(str(path))
            result = load_workbook(path, "c", "d", "r")
        self.assertIs(result.tables[0].rows[1][0], True)
        self.assertEqual(result.tables[0].rows[1][1], datetime(2024, 5, 6))

    def test_xlsx_sheets_values_and_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Data"
            sheet.append(["Label", "Value"])
            sheet.append(["Zero", 0])
            sheet.append(["Missing", None])
            workbook.create_sheet("Empty")
            workbook.create_sheet("Second").append(["Header"])
            workbook.save(path)
            document = load_workbook(path, "c", "d", "r")
        self.assertEqual([table.location.sheet for table in document.tables], ["Data", "Second"])
        self.assertEqual(document.tables[0].location.cell_range, "A1:B3")
        self.assertEqual(document.tables[0].rows[1], ("Zero", 0))
        self.assertEqual(document.tables[0].rows[2], ("Missing", None))
        self.assertEqual(document.narrative, ())

    def test_formula_without_cached_value_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xlsx"
            workbook = Workbook()
            workbook.active.append(["result"])
            workbook.active.append(["=1+1"])
            workbook.save(path)
            with self.assertRaises(ValueError):
                load_workbook(path, "c", "d", "r")

    def test_xlsx_native_bar_chart_is_saved_as_a_separate_structured_table(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bar.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Results"
            sheet.append(["Region", "Count"])
            sheet.append(["North", 10])
            sheet.append(["South", 20])
            chart = BarChart()
            chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
            chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=3))
            sheet.add_chart(chart, "D2")
            workbook.save(path)
            result = load_workbook(path, "c", "d", "r")

        chart_table = next(table for table in result.tables if table.origin == "chart")
        self.assertEqual(chart_table.rows, (("Category", "Count"), ("North", 10), ("South", 20)))
        self.assertEqual(chart_table.attributes["chart_type"], "bar")
        self.assertEqual(chart_table.location.sheet, "Results")
        self.assertEqual(chart_table.attributes["source_ranges"], ["'Results'!$B$2:$B$3", "'Results'!$A$2:$A$3"])

    def test_xlsx_native_pie_chart_is_saved_to_the_postgres_input_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pie.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Program", "Share"])
            sheet.append(["A", 60])
            sheet.append(["B", 40])
            chart = PieChart()
            chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
            chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=3))
            sheet.add_chart(chart, "D2")
            workbook.save(path)
            result = load_workbook(path, "c", "d", "r")

        chart_table = next(table for table in result.tables if table.origin == "chart")
        self.assertEqual(chart_table.rows, (("Category", "Share"), ("A", 60), ("B", 40)))
        self.assertEqual(chart_table.attributes["chart_type"], "pie")

