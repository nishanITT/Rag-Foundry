from pathlib import Path

from app.core.settings import Settings
from app.services import runtime_factory


def test_parse_source_restores_original_extension_for_legacy_upload_paths(tmp_path, monkeypatch):
    source = tmp_path / "content-hash"
    source.write_bytes(b"sample document")
    observed = {}

    def parse_file(path, *_args):
        path = Path(path)
        observed["path"] = path
        observed["content"] = path.read_bytes()
        return "parsed"

    monkeypatch.setattr(runtime_factory, "parse_file", parse_file)

    parsed = runtime_factory._parse_source(
        str(source), "sample.docx", "workspace", "document", "revision",
        Settings.load(environ={}), {},
    )

    assert parsed == "parsed"
    assert observed["path"].suffix == ".docx"
    assert observed["content"] == b"sample document"
    assert not observed["path"].exists()
