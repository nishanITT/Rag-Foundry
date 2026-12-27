"""Route uploaded documents to the configured parser."""

from pathlib import Path
from typing import Any, Callable

from app.core.settings import Settings
from app.indexing.load.errors import RetryableParseError, UnusableParseError
from app.indexing.spreadsheet.spreadsheet_loader import load_workbook
from app.models.contracts import DocumentDiagnostic, NarrativeBlock, ParsedDocument, SourceLocation


def _run_parser(path: Path, collection_id: str, document_id: str, revision_id: str,
                settings: Settings, parsers: dict[str, Callable[..., ParsedDocument]],
                provider: str) -> ParsedDocument:
    if provider == "llamaparse" and settings.values.get("ALLOW_CLOUD_PARSING", "false").lower() != "true":
        raise ValueError("Cloud parsing is disabled")
    if provider not in parsers:
        raise ValueError(f"Parser adapter is unavailable: {provider}")
    timeout_seconds = float(settings.values.get("PARSER_TIMEOUT_SECONDS", "300"))
    document = parsers[provider](
        path, collection_id, document_id, revision_id, timeout_seconds=timeout_seconds
    )
    if (document.collection_id, document.document_id, document.revision_id) != (collection_id, document_id, revision_id):
        raise ValueError("Parser returned a different document identity")
    if not document.narrative and not document.tables:
        raise UnusableParseError("Parser returned no usable content")
    return document


def _run_with_fallback(path: Path, collection_id: str, document_id: str, revision_id: str,
                       settings: Settings, parsers: dict[str, Callable[..., ParsedDocument]]) -> ParsedDocument:
    try:
        return _run_parser(path, collection_id, document_id, revision_id, settings, parsers,
                           settings.parser_provider)
    except (RetryableParseError, UnusableParseError):
        if not settings.parser_fallback_provider:
            raise
        return _run_parser(path, collection_id, document_id, revision_id, settings, parsers,
                           settings.parser_fallback_provider)


def _failed_xls_chart_diagnostic(collection_id: str, document_id: str, revision_id: str,
                                 workbook: ParsedDocument) -> ParsedDocument:
    return ParsedDocument(
        collection_id, document_id, revision_id, (), workbook.tables,
        workbook.diagnostics + (DocumentDiagnostic(
            "chart_extraction_failed",
            "Legacy workbook chart extraction failed; worksheet data was preserved",
        ),),
    )


def _parse_xls_with_cloud_charts(path: Path, collection_id: str, document_id: str, revision_id: str,
                                 settings: Settings, parsers: dict[str, Callable[..., ParsedDocument]],
                                 workbook: ParsedDocument) -> ParsedDocument:
    try:
        parsed = _run_with_fallback(path, collection_id, document_id, revision_id, settings, parsers)
    except Exception:
        return _failed_xls_chart_diagnostic(collection_id, document_id, revision_id, workbook)
    chart_tables = tuple(table for table in parsed.tables if table.origin == "chart")
    return ParsedDocument(
        collection_id, document_id, revision_id, (), workbook.tables + chart_tables,
        workbook.diagnostics + tuple(
            diagnostic for diagnostic in parsed.diagnostics if diagnostic.code == "unresolved_figure"
        ),
    )


def parse_file(path: Path, collection_id: str, document_id: str, revision_id: str,
               settings: Settings, parsers: dict[str, Callable[..., ParsedDocument]]) -> ParsedDocument:
    """Route a file through a native workbook loader or configured parser."""
    path = Path(path)
    if not path.is_file():
        raise ValueError("Uploaded file does not exist")
    extension = path.suffix.lower()
    if extension == ".xlsx":
        return load_workbook(path, collection_id, document_id, revision_id)
    if extension not in {".pdf", ".doc", ".docx", ".xls"}:
        raise ValueError("Unsupported document format")
    if extension != ".xls":
        return _run_with_fallback(path, collection_id, document_id, revision_id, settings, parsers)

    cloud_charts_allowed = (settings.parser_provider == "llamaparse"
                            and settings.values.get("ALLOW_CLOUD_PARSING", "false").lower() == "true")
    workbook = load_workbook(path, collection_id, document_id, revision_id, allow_empty=cloud_charts_allowed)
    if not cloud_charts_allowed:
        return workbook
    return _parse_xls_with_cloud_charts(
        path, collection_id, document_id, revision_id, settings, parsers, workbook
    )

