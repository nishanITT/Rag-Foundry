"""Prepare extracted table data and catalog identifiers."""

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any

from app.models.contracts import ParsedDocument, SourceLocation, StructuredTable


@dataclass(frozen=True)
class TableColumn:
    name: str
    source_header: str
    data_type: str = "TEXT"


@dataclass(frozen=True)
class NormalizedTable:
    table_id: str
    postgres_name: str
    origin: str
    title: str | None
    location: SourceLocation
    columns: tuple[TableColumn, ...]
    rows: tuple[tuple[Any, ...], ...]
    attributes: dict[str, Any]


def _column_name(header: str, index: int, used: set[str]) -> str:
    parts = []
    for char in header.lower():
        parts.append(char if char.isascii() and char.isalnum() else "_")
    base = "_".join(part for part in "".join(parts).split("_") if part)
    if not base:
        base = f"column_{index + 1}"
    if base[0].isdigit():
        base = "col_" + base
    base = base[:63]
    candidate = base
    suffix = 2
    while candidate in used:
        ending = f"_{suffix}"
        candidate = base[:63 - len(ending)] + ending
        suffix += 1
    used.add(candidate)
    return candidate


_MISSING_TEXT = frozenset({"", "null", "none", "na", "n/a", "nan", "-", "—"})
_SUBHEADER_VALUES = frozenset({"C", "D", "CASES", "DEATHS", "M", "F", "TOTAL", "%"})


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip().lower() in _MISSING_TEXT)


def _number(value: Any) -> int | float | None:
    if type(value) in (int, float):
        return value if not isinstance(value, float) or math.isfinite(value) else None
    if not isinstance(value, str) or _is_missing(value):
        return None
    text = value.replace(",", "").strip()
    try:
        if "." not in text and "e" not in text.lower():
            return int(text)
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _is_subheader(row: tuple[Any, ...]) -> bool:
    tokens = [str(value).strip() for value in row if not _is_missing(value)]
    if not tokens or (tokens[0] and _number(tokens[0]) is not None):
        return False
    recognized = sum(value.upper() in _SUBHEADER_VALUES for value in tokens)
    has_long_label = any(len(value) > 6 and _number(value) is None for value in tokens)
    return recognized >= 2 and not has_long_label


def _headers(rows: tuple[tuple[Any, ...], ...], width: int) -> tuple[list[str], int]:
    first = list(rows[0]) + [None] * (width - len(rows[0]))
    header_rows = 1
    if len(rows) >= 3 and _is_subheader(rows[1]):
        second = list(rows[1]) + [None] * (width - len(rows[1]))
        first = [
            " ".join(str(part).strip() for part in (upper, lower) if not _is_missing(part))
            for upper, lower in zip(first, second)
        ]
        header_rows = 2
    return ["" if value is None else str(value).strip() for value in first], header_rows


def _column_type(values: list[Any]) -> str:
    present = [value for value in values if not _is_missing(value)]
    if present and all(type(value) is bool for value in present):
        return "BOOLEAN"
    numbers = [_number(value) for value in present]
    if present and all(value is not None for value in numbers):
        if all(type(value) is int and -(2 ** 63) <= value < 2 ** 63 for value in numbers):
            return "BIGINT"
        if all(type(value) in (int, float) for value in numbers):
            return "DOUBLE PRECISION"
    return "TEXT"


def _cast(value: Any, data_type: str) -> Any:
    if _is_missing(value):
        return None
    if data_type == "BIGINT" or data_type == "DOUBLE PRECISION":
        number = _number(value)
        if number is not None:
            return number
    if data_type == "TEXT":
        return str(value).strip()
    return value


def normalize_table(document: ParsedDocument, table: StructuredTable) -> NormalizedTable:
    """Normalize NITI-style multi-row headers, missing cells and numeric values."""
    if not table.rows:
        raise ValueError("A table must contain at least a header row")
    width = max(len(row) for row in table.rows)
    if width == 0:
        raise ValueError("A table must contain at least one column")
    headers, header_rows = _headers(table.rows, width)
    used = set()
    columns = []
    for index in range(width):
        header = headers[index]
        values = [row[index] for row in table.rows[header_rows:] if index < len(row)]
        data_type = _column_type(values)
        columns.append(TableColumn(_column_name(header, index, used), header, data_type))
    rows = tuple(
        tuple(_cast(row[index] if index < len(row) else None, columns[index].data_type)
              for index in range(width))
        for row in table.rows[header_rows:]
    )
    identity = json.dumps(
        [document.collection_id, document.document_id, document.revision_id,
         table.origin, table.location.block_id], ensure_ascii=False, separators=(",", ":"),
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return NormalizedTable(digest, "ingested_" + digest[:40], table.origin, table.title,
                           table.location, tuple(columns), rows, dict(table.attributes))

