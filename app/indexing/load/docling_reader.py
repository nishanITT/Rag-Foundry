"""Configure Docling OCR and normalize layout, tables, and extracted charts."""

from importlib.util import find_spec
from pathlib import Path
from typing import Any, Callable, Mapping

from app.indexing.load.errors import UnusableParseError
from app.models.contracts import (
    DocumentDiagnostic,
    NarrativeBlock,
    ParsedDocument,
    SourceLocation,
    StructuredTable,
)


def _values(settings: Any) -> Mapping[str, str]:
    return settings if isinstance(settings, Mapping) else settings.values


def _flag(values: Mapping[str, str], name: str, default: bool) -> bool:
    value = values.get(name, str(default)).lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value == "true"


def build_converter(
    settings: Any,
    converter_factory: Callable[..., Any] | None = None,
) -> Any:
    """Create Docling with the configured Paddle RapidOCR and chart extraction options."""
    values = _values(settings)
    engine = values.get("DOCLING_OCR_ENGINE", "rapidocr").lower()
    backend = values.get("DOCLING_OCR_BACKEND", "paddle").lower()
    language = values.get("PADDLE_OCR_LANGUAGE", "en")
    device = values.get("PADDLE_OCR_DEVICE", "cpu").lower()
    if engine not in {"rapidocr", "disabled"}:
        raise ValueError("DOCLING_OCR_ENGINE must be rapidocr or disabled")
    if backend not in {"paddle", "onnxruntime", "openvino", "torch"}:
        raise ValueError("Unsupported Docling RapidOCR backend")
    if not language:
        raise ValueError("PADDLE_OCR_LANGUAGE is required")
    if device not in {"cpu", "cuda"}:
        raise ValueError("PADDLE_OCR_DEVICE must be cpu or cuda")
    if engine == "rapidocr" and backend == "paddle" and find_spec("paddle") is None:
        raise ValueError("Install the PaddlePaddle runtime to use the Paddle OCR backend")

    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    if converter_factory is None:
        converter_factory = DocumentConverter
    ocr_options = None
    if engine == "rapidocr":
        rapidocr_params = {"EngineConfig.paddle.use_cuda": device == "cuda"} if backend == "paddle" else {}
        ocr_options = RapidOcrOptions(backend=backend, lang=[language], rapidocr_params=rapidocr_params)

    chart_enabled = _flag(values, "DOCLING_CHART_EXTRACTION", False)
    try:
        document_timeout = float(values.get("PARSER_TIMEOUT_SECONDS", "300"))
    except ValueError as error:
        raise ValueError("PARSER_TIMEOUT_SECONDS must be a number") from error
    if document_timeout <= 0:
        raise ValueError("PARSER_TIMEOUT_SECONDS must be positive")
    chart_options = None
    if chart_enabled:
        preset = values.get("DOCLING_CHART_MODEL_PRESET", "")
        if not preset:
            raise ValueError("DOCLING_CHART_MODEL_PRESET is required when chart extraction is enabled")
        from docling.datamodel.chart_extraction_options import ChartExtractionVlmEngineOptions
        chart_options = ChartExtractionVlmEngineOptions.from_preset(preset)

    pipeline_options = PdfPipelineOptions(
        do_ocr=engine != "disabled",
        do_table_structure=True,
        do_chart_extraction=chart_enabled,
        document_timeout=document_timeout,
        **({"ocr_options": ocr_options} if ocr_options is not None else {}),
        **({"chart_extraction_options": chart_options} if chart_options is not None else {}),
    )
    return converter_factory(
        allowed_formats=[InputFormat.PDF, InputFormat.DOC, InputFormat.DOCX],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)},
    )


def _chart_rows(item: Any) -> tuple[tuple[Any, ...], ...] | None:
    annotation = getattr(getattr(item, "meta", None), "tabular_chart", None)
    chart_data = getattr(annotation, "chart_data", None)
    if chart_data is None:
        return None
    rows = tuple(tuple(cell.text for cell in row) for row in chart_data.grid)
    return rows if rows and any(any(value for value in row) for row in rows) else None


def normalize_document(document: Any, collection_id: str, document_id: str, revision_id: str) -> ParsedDocument:
    """Keep narrative, normal tables, chart values, and unresolved figures distinct."""
    from docling_core.types.doc import PictureItem, TableItem, TextItem

    narrative = []
    tables = []
    diagnostics: list[DocumentDiagnostic] = []
    for item, _ in document.iterate_items():
        provenance = getattr(item, "prov", [])
        page_number = provenance[0].page_no if provenance else None
        location = SourceLocation(item.self_ref, page_number=page_number)
        if isinstance(item, TableItem):
            rows = tuple(tuple(cell.text for cell in row) for row in item.data.grid)
            if not rows:
                raise ValueError("Docling table contains no rows")
            tables.append(StructuredTable(location, rows, "document_table"))
        elif isinstance(item, PictureItem):
            rows = _chart_rows(item)
            if rows is None:
                diagnostics.append(DocumentDiagnostic("unresolved_figure", "Unresolved picture or chart", location))
                continue
            annotation = item.meta.tabular_chart
            tables.append(StructuredTable(
                location,
                rows,
                "chart",
                annotation.title,
                {"chart_type": "tabular", "extraction_method": "docling_chart_extraction",
                 "verification_status": "unverified"},
            ))
        elif isinstance(item, TextItem) and item.text.strip():
            narrative.append(NarrativeBlock(item.text, location))
    if not narrative and not tables:
        raise UnusableParseError("Docling returned no usable document content")
    return ParsedDocument(collection_id, document_id, revision_id, tuple(narrative), tuple(tables),
                          tuple(diagnostics))


def parse_document(converter: Any, path: Path, collection_id: str, document_id: str, revision_id: str) -> ParsedDocument:
    """Convert one file using a configured Docling converter."""
    result = converter.convert(str(path))
    status = getattr(result.status, "value", str(result.status)).lower()
    if status != "success":
        has_timeout_errors = getattr(result, "has_timeout_errors", None)
        if status == "partial_success" and callable(has_timeout_errors) and has_timeout_errors():
            from app.indexing.load.errors import RetryableParseError
            raise RetryableParseError("Docling conversion exceeded PARSER_TIMEOUT_SECONDS")
        raise ValueError(f"Docling conversion failed or was incomplete: {status}")
    return normalize_document(result.document, collection_id, document_id, revision_id)
