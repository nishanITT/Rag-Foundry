from pathlib import Path
import tempfile
import unittest

from app.core.settings import Settings


class SettingsTests(unittest.TestCase):
    def test_defaults_and_environment_override_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text('CHUNK_SIZE_CHARACTERS=100\nGROQ_API_KEY="secret"\n', encoding="utf-8")
            settings = Settings.load(path, {"CHUNK_SIZE_CHARACTERS": "512"})
        self.assertEqual(settings.chunk_size, 512)
        self.assertEqual(settings.chunk_overlap, 50)
        self.assertEqual(settings.extraction_provider, "groq")
        self.assertNotIn("secret", repr(settings))

    def test_invalid_settings(self):
        for values in (
            {"CHUNK_SIZE_CHARACTERS": "0"},
            {"CHUNK_OVERLAP_CHARACTERS": "512"},
            {"PARSER_PROVIDER": "other"},
            {"PARSER_PROVIDER": "docling", "PARSER_FALLBACK_PROVIDER": "docling"},
            {"EMBEDDING_DIMENSIONS": "0"},
            {"EMBEDDING_BATCH_SIZE": "bad"},
            {"EMBEDDING_PROVIDER": "unsupported"},
            {"EMBEDDING_PROVIDER": "local"},
            {"PARSER_TIMEOUT_SECONDS": "bad"},
            {"EXTRACTION_TIMEOUT_SECONDS": "0"},
            {"EXTRACTION_TIMEOUT_SECONDS": "nan"},
            {"PARSER_TIMEOUT_SECONDS": "inf"},
            {"ALLOW_CLOUD_PARSING": "yes"},
            {"DOCLING_CHART_EXTRACTION": "1"},
            {"DOCLING_OCR_ENGINE": "tesseract"},
            {"DOCLING_OCR_BACKEND": "other"},
            {"PADDLE_OCR_DEVICE": "metal"},
            {"RETRIEVAL_MAX_RESULTS": "0"},
            {"RETRIEVAL_CANDIDATE_LIMIT": "bad"},
            {"RETRIEVAL_MAX_TOOL_CALLS": "0"},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                Settings.load(environ=values)

    def test_local_embedding_provider_requires_compatible_endpoint(self):
        settings = Settings.load(environ={
            "EMBEDDING_PROVIDER": "local",
            "EMBEDDING_MODEL": "BAAI/bge-m3",
            "EMBEDDING_DIMENSIONS": "1024",
            "EMBEDDING_BASE_URL": "http://127.0.0.1:7997",
        })
        self.assertEqual(settings.embedding_provider, "local")
        self.assertEqual(settings.embedding_model, "BAAI/bge-m3")
        self.assertEqual(settings.embedding_dimensions, 1024)
        with self.assertRaisesRegex(ValueError, "requires EMBEDDING_DIMENSIONS=1024"):
            Settings.load(environ={
                "EMBEDDING_PROVIDER": "local",
                "EMBEDDING_MODEL": "BAAI/bge-m3",
                "EMBEDDING_DIMENSIONS": "1536",
                "EMBEDDING_BASE_URL": "http://127.0.0.1:7997",
            })

