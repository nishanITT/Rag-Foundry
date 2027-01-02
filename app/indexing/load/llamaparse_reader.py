"""Normalize LlamaParse structured page items into ingestion contracts."""

from typing import Any

from app.indexing.load.errors import UnusableParseError
from app.models.contracts import DocumentDiagnostic, NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable


def _numeric_cell(value: Any) -> bool:
    if type(value) in (int, float):
        return True
    if not isinstance(value, str):
        return False
    text = value.strip().replace(",", "")
    if text.startswith("-"):
        text = text[1:]
    if not text or text.count(".") > 1:
        return False
    whole, separator, fraction = text.partition(".")
    return bool(whole) and whole.isdecimal() and (not separator or fraction.isdecimal())


def _correct_shifted_headers(rows: list[list[Any]]) -> list[list[Any]]:
    """Port NITI's duplicate-colspan-header repair for numeric LlamaParse columns."""
    if len(rows) < 2:
        return rows
    header = ["" if value is None else str(value).strip() for value in rows[0]]
    data = rows[1:]
    while True:
        shifted = False
        for index in range(len(header) - 1):
            if not header[index] or header[index].casefold() != header[index + 1].casefold():
                continue
            values = [row[index + 1] for row in data
                      if index + 1 < len(row) and row[index + 1] is not None
                      and str(row[index + 1]).strip().casefold() not in {"", "null", "none", "na", "n/a", "nan", "-", "—"}]
            if not values or not all(_numeric_cell(value) for value in values):
                continue
            header[index + 1:-1] = header[index + 2:]
            header[-1] = f"{header[-1]}_shifted" if header[-1] else "col_extra"
            shifted = True
            break
        if not shifted:
            return [header, *data]


def _list_text(item: dict[str, Any]) -> list[str]:
    children = item.get("items")
    if not isinstance(children, list):
        raise ValueError("Parser list items are unavailable")
    values = []
    for child in children:
        if not isinstance(child, dict):
            raise ValueError("Invalid parser list item")
        if child.get("type") == "list":
            values.extend(_list_text(child))
        elif child.get("type") == "text" and isinstance(child.get("value"), str):
            if child["value"].strip():
                values.append(child["value"])
        else:
            raise ValueError("Unsupported parser list item")
    return values


def _is_chart_table(item: dict[str, Any]) -> bool:
    boxes = item.get("bbox")
    return isinstance(boxes, list) and any(
        isinstance(box, dict) and isinstance(box.get("image_filename"), str)
        and bool(box["image_filename"])
        for box in boxes
    )


def normalize_items(result: dict[str, Any], collection_id: str, document_id: str, revision_id: str) -> ParsedDocument:
    """Map a completed Parse response, rejecting page and table failures."""
    if not isinstance(result, dict) or result.get("job", {}).get("status") != "COMPLETED":
        raise ValueError("LlamaParse job is not complete")
    pages = result.get("items", {}).get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("LlamaParse structured page items are unavailable")
    narrative = []
    tables = []
    diagnostics: list[DocumentDiagnostic] = []
    seen_pages = set()
    for page in pages:
        number = page.get("page_number")
        if page.get("success") is not True or type(number) is not int or number < 1 or number in seen_pages:
            raise ValueError("LlamaParse returned a failed or invalid page")
        seen_pages.add(number)
        items = page.get("items")
        if not isinstance(items, list):
            raise ValueError("LlamaParse page items are unavailable")
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError("Invalid parser item")
            location = SourceLocation(f"page-{number}-item-{index}", page_number=number)
            kind = item.get("type")
            if kind in {"text", "heading", "code"}:
                value = item.get("value")
                if not isinstance(value, str):
                    raise ValueError("Parser text item is missing its value")
                if value.strip():
                    narrative.append(NarrativeBlock(value, location))
            elif kind == "list":
                for child_index, text in enumerate(_list_text(item)):
                    child_location = SourceLocation(f"page-{number}-item-{index}-list-{child_index}", page_number=number)
                    narrative.append(NarrativeBlock(text, child_location))
            elif kind == "table":
                if item.get("merged_into_page") is not None:
                    continue
                rows = item.get("rows")
                if not isinstance(rows, list) or not rows or any(not isinstance(row, list) for row in rows):
                    raise ValueError("Parser table rows are unavailable")
                if item.get("parse_concerns"):
                    diagnostics.append(DocumentDiagnostic(
                        "table_quality_concern", f"Table on page {number} has parser quality concerns", location
                    ))
                is_chart = _is_chart_table(item)
                tables.append(StructuredTable(
                    location,
                    tuple(tuple(row) for row in _correct_shifted_headers(rows)),
                    "chart" if is_chart else "document_table",
                    "Chart extracted by LlamaParse" if is_chart else None,
                    attributes={"bbox": item.get("bbox"), "parser_item_type": kind},
                ))
            elif kind == "image":
                diagnostics.append(DocumentDiagnostic(
                    "unresolved_figure", f"Unresolved figure or chart on page {number}, item {index}", location
                ))
            else:
                diagnostics.append(DocumentDiagnostic(
                    "unsupported_parse_item", f"Unsupported parser item type on page {number}: {kind}", location
                ))
    if not narrative and not tables:
        raise UnusableParseError("LlamaParse returned no usable content")
    return ParsedDocument(collection_id, document_id, revision_id, tuple(narrative), tuple(tables),
                          tuple(diagnostics))

