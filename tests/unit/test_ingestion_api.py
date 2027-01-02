import hashlib
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.ingestion import create_app


def _office_open_xml(required_entry):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(required_entry, "<document/>")
    return buffer.getvalue()


class FakeRepository:
    def __init__(self):
        self.submissions = []
        self.job = {"job_id": uuid4(), "status": "queued"}
        self.decisions = []

    def submit(self, **values):
        self.submissions.append(values)
        return self.job["job_id"], True

    def get(self, collection_id, job_id):
        return self.job if job_id == self.job["job_id"] else None

    def decide_graph_schema(self, collection_id, job_id, schema, approved):
        self.decisions.append((collection_id, job_id, schema, approved))
        return job_id == self.job["job_id"]

    def get_catalog(self, collection_id, job_id):
        if job_id != self.job["job_id"]:
            return None
        return {"tables": [], "diagnostics": [{"code": "unresolved_chart"}]}


def build_client(tmp_path, authorize=None, max_bytes=1024, resolve_metadata_schema=None, allowed_scopes=None):
    repository = FakeRepository()
    app = create_app(
        repository=repository,
        upload_directory=tmp_path,
        settings_snapshot={"CHUNK_SIZE_CHARACTERS": 512, "GROQ_API_KEY": "must-not-persist"},
        authorize_collection=authorize or (lambda collection_id, authorization: authorization == "Bearer test"),
        allowed_data_scopes=allowed_scopes,
        maximum_upload_bytes=max_bytes,
        resolve_metadata_schema=resolve_metadata_schema,
    )
    return TestClient(app), repository


def test_health_route_identifies_rag_foundry_without_auth(tmp_path):
    client, _repository = build_client(tmp_path)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "rag-foundry"}


def test_shared_only_reader_cannot_list_or_open_confidential_jobs(tmp_path):
    client, repository = build_client(tmp_path, allowed_scopes=lambda _auth: ("shared",))
    repository.job["data_scope"] = "confidential"
    repository.job["original_filename"] = "private.pdf"
    repository.list_jobs = lambda _collection: [repository.job, {"data_scope": "shared", "original_filename": "public.pdf"}]
    headers = {"Authorization": "Bearer test"}
    response = client.get("/collections/policy/ingestion-jobs", headers=headers)
    assert response.status_code == 200
    assert response.json()["jobs"] == [{"data_scope": "shared", "original_filename": "public.pdf"}]
    path = f"/collections/policy/ingestion-jobs/{repository.job['job_id']}"
    assert client.get(path, headers=headers).status_code == 404
    assert client.get(path + "/catalog", headers=headers).status_code == 404


def test_upload_is_scoped_streamed_and_credentials_are_not_saved(tmp_path):
    client, repository = build_client(tmp_path)
    response = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("report.pdf", b"%PDF-1.7 body", "application/pdf")},
    )
    assert response.status_code == 202
    assert response.json()["created"] is True
    submission = repository.submissions[0]
    assert submission["collection_id"] == "policy"
    assert submission["data_scope"] == "shared"
    assert submission["source_hash"] == hashlib.sha256(b"%PDF-1.7 body").hexdigest()
    assert Path(submission["source_path"]).suffix == ".pdf"
    assert submission["settings_snapshot"] == {"CHUNK_SIZE_CHARACTERS": 512}
    assert open(submission["source_path"], "rb").read() == b"%PDF-1.7 body"


def test_upload_persists_confidential_scope_and_rejects_unknown_scope(tmp_path):
    client, repository = build_client(tmp_path)
    response = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        data={"data_scope": "confidential"},
        files={"file": ("private.pdf", b"%PDF-1.7 private", "application/pdf")},
    )
    assert response.status_code == 202
    assert repository.submissions[0]["data_scope"] == "confidential"

    invalid = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        data={"data_scope": "everything"},
        files={"file": ("invalid.pdf", b"%PDF-1.7 invalid", "application/pdf")},
    )
    assert invalid.status_code == 422


def test_confidential_upload_requires_explicit_scope_access(tmp_path):
    client, repository = build_client(tmp_path, allowed_scopes=lambda _auth: ("shared",))
    response = client.post(
        "/collections/policy/ingestion-jobs", headers={"Authorization": "Bearer test"},
        data={"data_scope": "confidential"}, files={"file": ("private.pdf", b"%PDF-1.7 private", "application/pdf")},
    )
    assert response.status_code == 403
    assert repository.submissions == []


def test_upload_uses_published_metadata_schema_when_request_omits_one(tmp_path):
    schema = {"version": 1, "fields": []}
    client, repository = build_client(tmp_path, resolve_metadata_schema=lambda _collection_id: schema)
    response = client.post(
        "/collections/workspace/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("report.pdf", b"%PDF-1.7 body", "application/pdf")},
    )
    assert response.status_code == 202
    assert repository.submissions[0]["metadata_schema"] == schema


def test_upload_accepts_all_five_supported_document_formats(tmp_path):
    client, repository = build_client(tmp_path)
    files = {
        "report.pdf": b"%PDF-1.7 body",
        "report.doc": bytes.fromhex("D0CF11E0A1B11AE1") + b"legacy doc",
        "report.docx": _office_open_xml("word/document.xml"),
        "report.xls": bytes.fromhex("D0CF11E0A1B11AE1") + b"legacy xls",
        "report.xlsx": _office_open_xml("xl/workbook.xml"),
    }

    responses = [client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": (filename, content, "application/octet-stream")},
    ) for filename, content in files.items()]

    assert [response.status_code for response in responses] == [202] * len(files)
    assert len(repository.submissions) == len(files)
    assert {Path(item["source_path"]).read_bytes() for item in repository.submissions} == set(files.values())


def test_upload_accepts_and_validates_graph_schema_json(tmp_path):
    client, repository = build_client(tmp_path)
    schema_path = Path(__file__).resolve().parents[2] / "config" / "graph-schema.example.json"
    graph_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    response = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("report.pdf", b"%PDF-1.7 body", "application/pdf")},
        data={"graph_schema": json.dumps(graph_schema)},
    )

    assert response.status_code == 202
    assert repository.submissions[0]["graph_schema"] == graph_schema

    invalid_response = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("other.pdf", b"%PDF-1.7 body", "application/pdf")},
        data={"graph_schema": json.dumps({"version": 2})},
    )
    assert invalid_response.status_code == 422
    assert len(repository.submissions) == 1


def test_upload_rejects_unauthorized_invalid_and_oversized_files(tmp_path):
    client, repository = build_client(tmp_path, max_bytes=8)
    denied = client.post(
        "/collections/policy/ingestion-jobs",
        files={"file": ("report.pdf", b"%PDF-1.7", "application/pdf")},
    )
    assert denied.status_code == 404
    wrong_signature = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("report.pdf", b"garbage", "application/pdf")},
    )
    assert wrong_signature.status_code == 415
    oversized = client.post(
        "/collections/policy/ingestion-jobs",
        headers={"Authorization": "Bearer test"},
        files={"file": ("report.pdf", b"too large", "application/pdf")},
    )
    assert oversized.status_code == 413
    assert repository.submissions == []
    assert list(tmp_path.iterdir()) == []


def test_status_is_scoped_and_graph_decisions_are_validated(tmp_path):
    client, repository = build_client(tmp_path)
    job_id = str(repository.job["job_id"])
    status_response = client.get(
        f"/collections/policy/ingestion-jobs/{job_id}",
        headers={"Authorization": "Bearer test"},
    )
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "queued"
    catalog_response = client.get(
        f"/collections/policy/ingestion-jobs/{job_id}/catalog",
        headers={"Authorization": "Bearer test"},
    )
    assert catalog_response.status_code == 200
    assert catalog_response.json()["diagnostics"][0]["code"] == "unresolved_chart"

    invalid = client.post(
        f"/collections/policy/ingestion-jobs/{job_id}/graph-schema-decision",
        headers={"Authorization": "Bearer test"},
        json={"approved": True, "graph_schema": {"version": 1}},
    )
    assert invalid.status_code == 422
    rejected = client.post(
        f"/collections/policy/ingestion-jobs/{job_id}/graph-schema-decision",
        headers={"Authorization": "Bearer test"},
        json={"approved": False},
    )
    assert rejected.status_code == 200
    assert repository.decisions[0] == ("policy", repository.job["job_id"], {"rejected": True}, False)
