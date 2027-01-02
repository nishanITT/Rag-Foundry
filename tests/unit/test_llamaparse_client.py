from pathlib import Path
import tempfile

import httpx
import pytest

from app.indexing.load.llamaparse_client import LlamaParseClient


def test_submit_and_resume_existing_job():
    calls = []
    def handle(request):
        calls.append((request.method, request.url.path, request.url.query, request.extensions["timeout"]))
        assert request.headers["authorization"] == "Bearer test-key"
        if request.method == "POST":
            assert b'"specialized_chart_parsing": "efficient"' in request.content
            assert b'"images_to_save": ["layout"]' in request.content
            return httpx.Response(200, json={"id": "job-1", "status": "PENDING"})
        return httpx.Response(200, json={"job": {"id": "job-1", "status": "COMPLETED"}})
    client = LlamaParseClient(httpx.Client(transport=httpx.MockTransport(handle)), "test-key", "agentic", "version", "efficient", timeout_seconds=45)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "file.pdf"
        path.write_bytes(b"pdf")
        job_id = client.submit(path)
    assert job_id == "job-1"
    assert client.get(job_id)["job"]["status"] == "COMPLETED"
    assert calls[0][0:2] == ("POST", "/api/v2/parse/upload")
    assert calls[1][0:2] == ("GET", "/api/v2/parse/job-1")
    assert b"expand=items" in calls[1][2]
    assert all(timeout["read"] == 45 for *_, timeout in calls)


@pytest.mark.parametrize("status, pending", [("PENDING", True), ("RUNNING", True), ("COMPLETED", False)])
def test_poll_states(status, pending):
    def handle(request):
        return httpx.Response(200, json={"job": {"id": "job-1", "status": status}})
    client = LlamaParseClient(httpx.Client(transport=httpx.MockTransport(handle)), "key", "agentic", "version", "efficient")
    assert (client.completed_result("job-1") is None) is pending


@pytest.mark.parametrize("status", ["FAILED", "CANCELLED", "UNKNOWN"])
def test_poll_rejects_unsuccessful_jobs(status):
    def handle(request):
        return httpx.Response(200, json={"job": {"id": "job-1", "status": status}})
    client = LlamaParseClient(httpx.Client(transport=httpx.MockTransport(handle)), "key", "agentic", "version", "efficient")
    with pytest.raises(RuntimeError):
        client.completed_result("job-1")

