from pathlib import Path
import tempfile
from unittest.mock import patch

import pytest

from app.core.settings import Settings
from app.indexing.load.parser_router import RetryableParseError, parse_file
from app.models.contracts import DocumentDiagnostic, NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable


def test_retryable_fallback_preserves_identity():
    calls = []
    def primary(*args, **kwargs):
        calls.append(("primary", kwargs["timeout_seconds"]))
        raise RetryableParseError("temporary")
    def fallback(path, collection, document, revision, *, timeout_seconds):
        calls.append(("fallback", timeout_seconds))
        return ParsedDocument(collection, document, revision,
                              (NarrativeBlock("fallback", SourceLocation("fallback")),), ())
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "PARSER_FALLBACK_PROVIDER": "docling", "ALLOW_CLOUD_PARSING": "true"})
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.pdf"
        path.write_bytes(b"test")
        result = parse_file(path, "c", "d", "r", settings, {"llamaparse": primary, "docling": fallback})
    assert result.revision_id == "r"
    assert calls == [("primary", 300.0), ("fallback", 300.0)]


def test_unusable_parse_runs_configured_fallback():
    calls = []
    def primary(path, collection, document, revision, **kwargs):
        calls.append("primary")
        return ParsedDocument(collection, document, revision, (), ())
    def fallback(path, collection, document, revision, *, timeout_seconds):
        calls.append("fallback")
        return ParsedDocument(collection, document, revision,
                              (NarrativeBlock("fallback", SourceLocation("fallback")),), ())
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "PARSER_FALLBACK_PROVIDER": "docling",
                                      "ALLOW_CLOUD_PARSING": "true"})
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.pdf"
        path.write_bytes(b"test")
        result = parse_file(path, "c", "d", "r", settings, {"llamaparse": primary, "docling": fallback})
    assert result.revision_id == "r"
    assert calls == ["primary", "fallback"]


def test_parser_timeout_is_passed_to_selected_adapter():
    settings = Settings.load(environ={"PARSER_TIMEOUT_SECONDS": "45"})
    observed = []

    def parser(path, collection, document, revision, *, timeout_seconds):
        observed.append(timeout_seconds)
        return ParsedDocument(collection, document, revision,
                              (NarrativeBlock("parsed", SourceLocation("parsed")),), ())

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.pdf"
        path.write_bytes(b"test")
        parse_file(path, "c", "d", "r", settings, {"docling": parser})

    assert observed == [45.0]


def test_cloud_denial_does_not_fallback():
    calls = []
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "PARSER_FALLBACK_PROVIDER": "docling"})
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.pdf"
        path.write_bytes(b"test")
        with pytest.raises(ValueError, match="Cloud parsing is disabled"):
            parse_file(path, "c", "d", "r", settings, {"docling": lambda *args: calls.append(1)})
    assert calls == []


def test_xls_keeps_native_sheets_and_adds_only_llamaparse_chart_tables():
    native = ParsedDocument("c", "d", "r", (), (
        StructuredTable(SourceLocation("sheet-0", sheet="Results"), (("Year", "Value"), (2024, 7)), "worksheet"),
    ))
    parsed = ParsedDocument("c", "d", "r", (), (
        StructuredTable(SourceLocation("page-1-item-0", page_number=1), (("Year", "Value"), (2024, 7)), "document_table"),
        StructuredTable(SourceLocation("page-1-item-1", page_number=1), (("Year", "Count"), (2024, 3)), "chart"),
    ), (DocumentDiagnostic("unresolved_figure", "Chart was not readable", SourceLocation("page-1-item-2", page_number=1)),))
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "ALLOW_CLOUD_PARSING": "true"})
    parser_calls = []

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.xls"
        path.write_bytes(b"xls fixture")
        with patch("app.indexing.load.parser_router.load_workbook", return_value=native):
            result = parse_file(path, "c", "d", "r", settings, {
                "llamaparse": lambda *args, **kwargs: parser_calls.append(args[0]) or parsed,
            })

    assert len(parser_calls) == 1
    assert result.tables == (native.tables[0], parsed.tables[1])
    assert result.tables[1].origin == "chart"
    assert result.diagnostics == parsed.diagnostics


def test_xls_does_not_call_llamaparse_without_cloud_consent():
    native = ParsedDocument("c", "d", "r", (), ())
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "ALLOW_CLOUD_PARSING": "false"})
    parser_calls = []
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.xls"
        path.write_bytes(b"xls fixture")
        with patch("app.indexing.load.parser_router.load_workbook", return_value=native):
            result = parse_file(path, "c", "d", "r", settings, {
                "llamaparse": lambda *args, **kwargs: parser_calls.append(1),
            })
    assert result is native
    assert parser_calls == []


def test_xls_chart_retry_fallback_keeps_native_worksheet_rows():
    native = ParsedDocument("c", "d", "r", (), (
        StructuredTable(SourceLocation("sheet-0", sheet="Results"), (("Year", "Value"), (2024, 7)), "worksheet"),
    ))
    chart = StructuredTable(SourceLocation("chart", page_number=1), (("Year", "Count"), (2024, 3)), "chart")
    settings = Settings.load(environ={
        "PARSER_PROVIDER": "llamaparse", "PARSER_FALLBACK_PROVIDER": "docling",
        "ALLOW_CLOUD_PARSING": "true",
    })
    calls = []
    def primary(*args, **kwargs):
        calls.append("llamaparse")
        raise RetryableParseError("temporary")
    def fallback(path, collection, document, revision, *, timeout_seconds):
        calls.append("docling")
        return ParsedDocument(collection, document, revision, (), (chart,))

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.xls"
        path.write_bytes(b"xls fixture")
        with patch("app.indexing.load.parser_router.load_workbook", return_value=native):
            result = parse_file(path, "c", "d", "r", settings, {"llamaparse": primary, "docling": fallback})

    assert calls == ["llamaparse", "docling"]
    assert result.tables == native.tables + (chart,)


def test_xls_empty_parser_result_uses_fallback_and_keeps_native_worksheet_rows():
    native = ParsedDocument("c", "d", "r", (), (
        StructuredTable(SourceLocation("sheet-0", sheet="Results"), (("Year", "Value"), (2024, 7)), "worksheet"),
    ))
    chart = StructuredTable(SourceLocation("chart", page_number=1), (("Year", "Count"), (2024, 3)), "chart")
    settings = Settings.load(environ={
        "PARSER_PROVIDER": "llamaparse", "PARSER_FALLBACK_PROVIDER": "docling",
        "ALLOW_CLOUD_PARSING": "true",
    })
    calls = []

    def primary(path, collection, document, revision, *, timeout_seconds):
        calls.append("llamaparse")
        return ParsedDocument(collection, document, revision, (), ())

    def fallback(path, collection, document, revision, *, timeout_seconds):
        calls.append("docling")
        return ParsedDocument(collection, document, revision, (), (chart,))

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.xls"
        path.write_bytes(b"xls fixture")
        with patch("app.indexing.load.parser_router.load_workbook", return_value=native):
            result = parse_file(path, "c", "d", "r", settings, {"llamaparse": primary, "docling": fallback})

    assert calls == ["llamaparse", "docling"]
    assert result.tables == native.tables + (chart,)


def test_xls_chart_provider_failure_keeps_native_worksheet_rows_and_reports_warning():
    native = ParsedDocument("c", "d", "r", (), (
        StructuredTable(SourceLocation("sheet-0", sheet="Results"), (("Year", "Value"), (2024, 7)), "worksheet"),
    ))
    settings = Settings.load(environ={"PARSER_PROVIDER": "llamaparse", "ALLOW_CLOUD_PARSING": "true"})

    def failed_provider(*args, **kwargs):
        raise RuntimeError("provider detail must not be copied into diagnostics")

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.xls"
        path.write_bytes(b"xls fixture")
        with patch("app.indexing.load.parser_router.load_workbook", return_value=native):
            result = parse_file(path, "c", "d", "r", settings, {"llamaparse": failed_provider})

    assert result.tables == native.tables
    assert result.diagnostics[-1].code == "chart_extraction_failed"
    assert "provider detail" not in result.diagnostics[-1].message

