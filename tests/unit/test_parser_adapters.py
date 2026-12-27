from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.core.settings import Settings
from app.indexing.load.parser_adapters import build_parser_adapters
from app.indexing.load.parser_router import RetryableParseError


def test_llamaparse_adapter_rejects_cloud_without_consent():
    settings = Settings.load(environ={"ALLOW_CLOUD_PARSING": "false"})
    adapters = build_parser_adapters(settings, {"docling": lambda *args, **kwargs: None})
    with pytest.raises(ValueError, match="Cloud parsing is disabled"):
        adapters["llamaparse"](Path("unused.pdf"), "c", "d", "r", timeout_seconds=1)


def test_docling_converter_is_created_only_when_docling_is_selected():
    settings = Settings.load(environ={"DOCLING_OCR_ENGINE": "rapidocr"})
    with patch("app.indexing.load.parser_adapters.build_converter") as build_converter:
        adapters = build_parser_adapters(settings)
        build_converter.assert_not_called()
        assert set(adapters) == {"docling", "llamaparse"}

        build_converter.return_value = object()
        with patch("app.indexing.load.parser_adapters.parse_document") as parse_document:
            adapters["docling"](Path("source.pdf"), "c", "d", "r", timeout_seconds=10)
            build_converter.assert_called_once_with(settings)
            parse_document.assert_called_once()


def test_llamaparse_adapter_polls_only_until_deadline():
    values = {
        "ALLOW_CLOUD_PARSING": "true", "LLAMA_CLOUD_API_KEY": "key",
        "LLAMA_PARSE_TIER": "agentic", "LLAMA_PARSE_VERSION": "v1",
        "LLAMA_PARSE_CHART_MODE": "efficient", "PARSER_TIMEOUT_SECONDS": "2",
    }
    settings = Settings.load(environ=values)
    class FakeClient:
        calls = 0
        def __init__(self, *args, **kwargs):
            pass
        def submit(self, path):
            return "job"
        def completed_result(self, job_id):
            self.calls += 1
            return None

    with patch("app.indexing.load.parser_adapters.LlamaParseClient", FakeClient), \
         patch("app.indexing.load.parser_adapters.time.monotonic", side_effect=[0, 0, 2]), \
         patch("app.indexing.load.parser_adapters.time.sleep") as sleep, \
         patch("httpx.Client") as http_client:
        adapters = build_parser_adapters(settings)
        with pytest.raises(RetryableParseError, match="PARSER_TIMEOUT_SECONDS"):
            adapters["llamaparse"](Path("unused.pdf"), "c", "d", "r", timeout_seconds=2)
    sleep.assert_called_once_with(1.0)
    http_client.return_value.close.assert_called_once()


def test_llamaparse_adapter_resumes_saved_remote_job_after_restart():
    settings = Settings.load(environ={
        "ALLOW_CLOUD_PARSING": "true", "LLAMA_CLOUD_API_KEY": "key",
        "LLAMA_PARSE_TIER": "agentic", "LLAMA_PARSE_VERSION": "v1",
        "LLAMA_PARSE_CHART_MODE": "efficient",
    })
    class Repository:
        remote_id = None
        saved = None
        def get_parser_job(self, job_id, parser, worker_id):
            assert (job_id, parser) == ("ingestion-1", "llamaparse")
            return self.remote_id
        def save_parser_job(self, job_id, parser, remote_id, worker_id):
            self.saved = (job_id, parser, remote_id, worker_id)
            self.remote_id = remote_id

    submissions = []
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        def submit(self, path):
            submissions.append(path)
            return "remote-1"
        def completed_result(self, job_id):
            assert job_id == "remote-1"
            return {"job": {"status": "COMPLETED"}, "items": {"pages": [
                {"page_number": 1, "success": True, "items": [{"type": "text", "value": "ok"}]}
            ]}}

    repository = Repository()
    with patch("app.indexing.load.parser_adapters.LlamaParseClient", FakeClient), \
         patch("httpx.Client"):
        for worker_id in ("worker-1", "worker-2"):
            adapters = build_parser_adapters(
                settings, repository=repository, ingestion_job_id="ingestion-1", worker_id=worker_id
            )
            result = adapters["llamaparse"](Path("source.pdf"), "c", "d", "r", timeout_seconds=10)
            assert result.narrative[0].text == "ok"

    assert repository.saved == ("ingestion-1", "llamaparse", "remote-1", "worker-1")
    assert len(submissions) == 1
