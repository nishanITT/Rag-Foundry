from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.indexing.load.docling_reader import _chart_rows, build_converter, parse_document
from app.indexing.load.parser_router import RetryableParseError


def test_docling_paddle_backend_and_chart_mode_are_env_configured():
    captured = {}

    def converter_factory(**options):
        captured.update(options)
        return object()

    settings = {
        "DOCLING_OCR_ENGINE": "rapidocr",
        "DOCLING_OCR_BACKEND": "paddle",
        "PADDLE_OCR_LANGUAGE": "en",
        "PADDLE_OCR_DEVICE": "cpu",
        "PARSER_TIMEOUT_SECONDS": "45",
        "DOCLING_CHART_EXTRACTION": "true",
        "DOCLING_CHART_MODEL_PRESET": "granite_vision_v4",
    }
    with patch("app.indexing.load.docling_reader.find_spec", return_value=object()):
        build_converter(settings, converter_factory)

    from docling.datamodel.base_models import InputFormat

    options = captured["format_options"][InputFormat.PDF].pipeline_options
    assert options.do_ocr is True
    assert options.ocr_options.backend == "paddle"
    assert options.ocr_options.lang == ["en"]
    assert options.document_timeout == 45
    assert options.do_chart_extraction is True
    assert options.chart_extraction_options.chart2csv is True


def test_docling_fails_fast_when_paddle_runtime_is_missing():
    settings = {
        "DOCLING_OCR_ENGINE": "rapidocr",
        "DOCLING_OCR_BACKEND": "paddle",
        "PADDLE_OCR_LANGUAGE": "en",
        "PADDLE_OCR_DEVICE": "cpu",
    }
    with patch("app.indexing.load.docling_reader.find_spec", return_value=None):
        with pytest.raises(ValueError) as error:
            build_converter(settings, lambda **options: options)
    assert "PaddlePaddle runtime" in str(error.value)


def test_docling_accepts_smaller_csv_only_chart_preset():
    captured = {}

    def converter_factory(**options):
        captured.update(options)
        return object()

    settings = {
        "DOCLING_OCR_ENGINE": "disabled",
        "DOCLING_CHART_EXTRACTION": "true",
        "DOCLING_CHART_MODEL_PRESET": "granite_vision_v3_3",
    }
    build_converter(settings, converter_factory)

    from docling.datamodel.base_models import InputFormat

    options = captured["format_options"][InputFormat.PDF].pipeline_options
    assert options.chart_extraction_options.chart2csv is True
    assert options.chart_extraction_options.chart2summary is False
    assert options.chart_extraction_options.chart2code is False


def test_docling_can_build_with_chart_extraction_disabled():
    captured = {}

    def converter_factory(**options):
        captured.update(options)
        return object()

    settings = {
        "DOCLING_OCR_ENGINE": "disabled",
        "DOCLING_OCR_BACKEND": "paddle",
        "PADDLE_OCR_LANGUAGE": "en",
        "PADDLE_OCR_DEVICE": "cpu",
        "DOCLING_CHART_EXTRACTION": "false",
    }
    from docling.datamodel.base_models import InputFormat

    build_converter(settings, converter_factory)

    options = captured["format_options"][InputFormat.PDF].pipeline_options
    assert options.do_chart_extraction is False
    assert options.chart_extraction_options is not None


def test_docling_chart_table_values_keep_order_and_labels():
    grid = [
        [SimpleNamespace(text="Year"), SimpleNamespace(text="Count")],
        [SimpleNamespace(text="2024"), SimpleNamespace(text="1,250")],
    ]
    item = SimpleNamespace(meta=SimpleNamespace(tabular_chart=SimpleNamespace(
        chart_data=SimpleNamespace(grid=grid),
    )))
    assert _chart_rows(item) == (("Year", "Count"), ("2024", "1,250"))


def test_docling_returns_unresolved_chart_when_no_chart_values_exist():
    assert _chart_rows(SimpleNamespace(meta=None)) is None


def test_docling_timeout_partial_success_is_retryable_for_fallback():
    converter = SimpleNamespace(convert=lambda path: SimpleNamespace(
        status=SimpleNamespace(value="PARTIAL_SUCCESS"), has_timeout_errors=lambda: True,
    ))
    with pytest.raises(RetryableParseError, match="PARSER_TIMEOUT_SECONDS"):
        parse_document(converter, "report.pdf", "c", "d", "r")
