"""Submit and retrieve LlamaParse jobs using the v2 REST API."""

import json
from pathlib import Path
from typing import Any


class LlamaParseClient:
    def __init__(
        self, client: Any, api_key: str, tier: str, version: str,
        chart_mode: str, timeout_seconds: float = 120,
    ):
        if not all((api_key, tier, version, chart_mode)):
            raise ValueError("LlamaParse key, tier, version and chart mode are required")
        if timeout_seconds <= 0:
            raise ValueError("Parser timeout must be positive")
        self._client = client
        self._timeout_seconds = timeout_seconds
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._configuration = {"tier": tier, "version": version,
                               "processing_options": {"specialized_chart_parsing": chart_mode},
                               "output_options": {"images_to_save": ["layout"]}}

    def submit(self, path: Path) -> str:
        """Submit once and return the job ID for durable storage by the caller."""
        path = Path(path)
        with path.open("rb") as source:
            response = self._client.post(
                "https://api.cloud.llamaindex.ai/api/v2/parse/upload",
                headers=self._headers,
                data={"configuration": json.dumps(self._configuration)},
                files={"file": (path.name, source, "application/octet-stream")},
                timeout=self._timeout_seconds,
            )
        response.raise_for_status()
        job_id = response.json().get("id")
        if not isinstance(job_id, str) or not job_id:
            raise RuntimeError("LlamaParse did not return a job ID")
        return job_id

    def get(self, job_id: str) -> dict[str, Any]:
        """Retrieve an existing job and its structured items when available."""
        if not job_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in job_id):
            raise ValueError("Invalid LlamaParse job ID")
        response = self._client.get(
            f"https://api.cloud.llamaindex.ai/api/v2/parse/{job_id}",
            headers=self._headers, params={"expand": "items"},
            timeout=self._timeout_seconds,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("job"), dict):
            raise RuntimeError("LlamaParse returned an invalid job response")
        return result

    def completed_result(self, job_id: str) -> dict[str, Any] | None:
        """Poll once, leaving retry scheduling and job ID persistence to the caller."""
        result = self.get(job_id)
        job = result["job"]
        if job.get("id") != job_id:
            raise RuntimeError("LlamaParse returned an unexpected job ID")
        status = job.get("status")
        if status in {"PENDING", "RUNNING"}:
            return None
        if status == "COMPLETED":
            return result
        if status in {"FAILED", "CANCELLED"}:
            raise RuntimeError(f"LlamaParse job ended with status {status}")
        raise RuntimeError("LlamaParse returned an unknown job status")

