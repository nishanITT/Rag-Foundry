"""Load a versioned golden set from JSONL or an Excel workbook."""

import hashlib
import json
from pathlib import Path

from eval.models import GoldenItem, parse_golden_item


def load_dataset(path: Path) -> tuple[list[GoldenItem], str]:
    if path.suffix.casefold() == ".jsonl":
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        digest_bytes = path.read_bytes()
    elif path.suffix.casefold() in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        headers = [str(value).strip() if value is not None else "" for value in next(rows)]
        if not {"id", "question"}.issubset(headers):
            raise ValueError("Dataset workbook needs id and question columns")
        records = [dict(zip(headers, row)) for row in rows]
        digest_bytes = path.read_bytes()
        workbook.close()
    else:
        raise ValueError("Dataset must be JSONL, XLSX, or XLSM")
    items = [parse_golden_item(item) for item in records]
    if not items or len({item.id for item in items}) != len(items):
        raise ValueError("Dataset must contain unique, non-empty items")
    return items, hashlib.sha256(digest_bytes).hexdigest()
