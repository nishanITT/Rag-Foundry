"""Read Excel worksheets and native chart ranges as structured PostgreSQL inputs."""

from pathlib import Path
from typing import Any

from openpyxl.utils.cell import range_boundaries

from app.models.contracts import DocumentDiagnostic, ParsedDocument, SourceLocation, StructuredTable


def _column_letter(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _range_values(workbook: Any, formula: str | None) -> tuple[list[Any], str] | None:
    if not formula or "!" not in formula:
        return None
    sheet_name, cell_range = formula.rsplit("!", 1)
    if sheet_name.startswith("'") and sheet_name.endswith("'"):
        sheet_name = sheet_name[1:-1].replace("''", "'")
    cell_range = cell_range.replace("$", "")
    try:
        sheet = workbook[sheet_name]
        min_col, min_row, max_col, max_row = range_boundaries(cell_range)
    except (KeyError, TypeError, ValueError):
        return None
    if min_col is None or min_row is None or max_col is None or max_row is None:
        return None
    if min_col != max_col and min_row != max_row:
        return None
    if min_col == max_col:
        values = [sheet.cell(row, min_col).value for row in range(min_row, max_row + 1)]
    else:
        values = [sheet.cell(min_row, column).value for column in range(min_col, max_col + 1)]
    return values, formula


def _series_title(series: Any, workbook: Any, index: int) -> str:
    title = getattr(series, "tx", None)
    if title is not None:
        value = getattr(title, "v", None)
        if value:
            return str(value)
        reference = getattr(title, "strRef", None)
        resolved = _range_values(workbook, getattr(reference, "f", None))
        if resolved and resolved[0] and resolved[0][0] is not None:
            return str(resolved[0][0])
    return f"Series {index + 1}"


def _series_values(reference: Any, workbook: Any) -> tuple[list[Any], str] | None:
    if reference is None:
        return None
    for reference_name in ("numRef", "strRef"):
        source = getattr(reference, reference_name, None)
        if source is not None:
            resolved = _range_values(workbook, getattr(source, "f", None))
            if resolved is not None:
                return resolved
    return None


def _chart_table(chart: Any, workbook: Any, sheet: Any, sheet_index: int, chart_index: int) -> StructuredTable | None:
    categories = None
    series_columns = []
    source_ranges = []
    for series_index, series in enumerate(chart.series):
        values = _series_values(getattr(series, "val", None), workbook)
        if values is None:
            return None
        value_items, value_range = values
        source_ranges.append(value_range)
        series_columns.append((_series_title(series, workbook, series_index), value_items))
        category = _series_values(getattr(series, "cat", None), workbook)
        if category is not None:
            source_ranges.append(category[1])
            if categories is None:
                categories = category[0]
            elif categories != category[0]:
                return None
    if not series_columns:
        return None
    row_count = len(series_columns[0][1])
    if row_count == 0 or any(len(values) != row_count for _, values in series_columns):
        return None
    if categories is not None and len(categories) != row_count:
        return None
    if categories is None:
        categories = list(range(1, row_count + 1))
    anchor = chart.anchor
    anchor_cell = getattr(anchor, "_from", None)
    cell_range = None
    if anchor_cell is not None:
        cell_range = f"{_column_letter(anchor_cell.col + 1)}{anchor_cell.row + 1}"
    chart_type = type(chart).__name__.replace("Chart", "").lower()
    rows = [("Category", *(name for name, _ in series_columns))]
    rows.extend((categories[index], *(values[index] for _, values in series_columns))
                for index in range(row_count))
    location = SourceLocation(f"chart-{sheet_index}-{chart_index}", sheet=sheet.title, cell_range=cell_range)
    return StructuredTable(
        location,
        tuple(tuple(row) for row in rows),
        "chart",
        f"{chart_type.title()} chart {chart_index + 1} on {sheet.title}",
        {"chart_type": chart_type, "source_ranges": source_ranges},
    )


def _load_xlsx(path: Path, collection_id: str, document_id: str, revision_id: str) -> ParsedDocument:
    from openpyxl import load_workbook as open_xlsx

    workbook = open_xlsx(path, data_only=False, read_only=False, keep_links=False)
    cached = open_xlsx(path, data_only=True, read_only=False, keep_links=False)
    tables = []
    diagnostics: list[DocumentDiagnostic] = []
    try:
        for index, sheet in enumerate(workbook.worksheets):
            rows = []
            for row in sheet.iter_rows():
                values = []
                for cell in row:
                    value = cell.value
                    if cell.data_type == "f":
                        value = cached[sheet.title][cell.coordinate].value
                        if value is None:
                            raise ValueError(f"Formula has no cached value at {sheet.title}!{cell.coordinate}")
                    values.append(value)
                rows.append(tuple(values))
            if any(any(value is not None for value in row) for row in rows):
                location = SourceLocation(f"sheet-{index}", sheet=sheet.title,
                                          cell_range=f"A1:{_column_letter(sheet.max_column)}{sheet.max_row}")
                tables.append(StructuredTable(location, tuple(rows), "worksheet", sheet.title))
            for chart_index, chart in enumerate(sheet._charts):
                chart_table = _chart_table(chart, workbook, sheet, index, chart_index)
                if chart_table is None:
                    anchor = getattr(chart.anchor, "_from", None)
                    cell_range = (f"{_column_letter(anchor.col + 1)}{anchor.row + 1}" if anchor else None)
                    location = SourceLocation(f"chart-{index}-{chart_index}", sheet=sheet.title,
                                              cell_range=cell_range)
                    diagnostics.append(DocumentDiagnostic(
                        "unresolved_chart", f"Could not resolve chart {chart_index + 1} to workbook cell ranges", location
                    ))
                else:
                    tables.append(chart_table)
    finally:
        workbook.close()
        cached.close()
    return ParsedDocument(collection_id, document_id, revision_id, (), tuple(tables), tuple(diagnostics))


def _load_xls(path: Path, collection_id: str, document_id: str, revision_id: str) -> ParsedDocument:
    import xlrd

    workbook = xlrd.open_workbook(str(path), on_demand=True)
    tables = []
    try:
        for index in range(workbook.nsheets):
            sheet = workbook.sheet_by_index(index)
            rows = []
            for row in range(sheet.nrows):
                values = []
                for cell in sheet.row(row):
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        value = None
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(cell.value, workbook.datemode)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        raise ValueError(f"Worksheet {sheet.name} contains an Excel error cell")
                    else:
                        value = cell.value
                    values.append(value)
                rows.append(tuple(values))
            if rows and sheet.ncols:
                location = SourceLocation(f"sheet-{index}", sheet=sheet.name,
                                          cell_range=f"A1:{_column_letter(sheet.ncols)}{sheet.nrows}")
                tables.append(StructuredTable(location, tuple(rows), "worksheet", sheet.name))
    finally:
        workbook.release_resources()
    return ParsedDocument(collection_id, document_id, revision_id, (), tuple(tables))


def load_workbook(path: Path, collection_id: str, document_id: str, revision_id: str,
                  *, allow_empty: bool = False) -> ParsedDocument:
    """Load worksheet rows and supported native chart data without executing formulas."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        document = _load_xlsx(path, collection_id, document_id, revision_id)
    elif suffix == ".xls":
        document = _load_xls(path, collection_id, document_id, revision_id)
    else:
        raise ValueError("Supported workbook formats are .xlsx and .xls")
    if not allow_empty and not document.tables and not document.diagnostics:
        raise ValueError("Workbook contains no nonempty worksheets or charts")
    if not allow_empty and not document.tables:
        raise ValueError("Workbook contains no extractable worksheet or chart data")
    return document
