import unittest

from app.core.gemini_responses import GeminiResponsesClient
from app.core.model_clients import embedding_client, extraction_client
from app.core.settings import Settings


class ClientTests(unittest.TestCase):
    def test_groq_and_openai_selection(self):
        settings = Settings.load(environ={"EXTRACTION_MODEL": "model", "GROQ_API_KEY": "groq-key", "OPENAI_API_KEY": "openai-key"})
        groq = extraction_client(settings, lambda **kwargs: kwargs)
        self.assertIsInstance(groq, GeminiResponsesClient)
        self.assertEqual(groq._client["base_url"], "https://api.groq.com/openai/v1")
        self.assertEqual(embedding_client(settings, dict)["api_key"], "openai-key")

    def test_embedding_supports_configured_openai_compatible_endpoint(self):
        settings = Settings.load(environ={
            "EMBEDDING_MODEL": "Qwen3-Embedding-0.6B",
            "EMBEDDING_DIMENSIONS": "1024",
            "EMBEDDING_API_KEY": "local-key",
            "EMBEDDING_BASE_URL": "http://localhost:8000/v1",
        })
        client = embedding_client(settings, dict)
        self.assertEqual(client, {
            "api_key": "local-key", "base_url": "http://localhost:8000/v1",
        })

    def test_local_embedding_provider_uses_compatible_endpoint_without_secret(self):
        settings = Settings.load(environ={
            "EMBEDDING_PROVIDER": "local",
            "EMBEDDING_MODEL": "BAAI/bge-m3",
            "EMBEDDING_DIMENSIONS": "1024",
            "EMBEDDING_BASE_URL": "http://127.0.0.1:7997",
        })
        self.assertEqual(embedding_client(settings, dict), {
            "api_key": "local", "base_url": "http://127.0.0.1:7997",
        })

    def test_gemini_uses_compatible_endpoint_and_key(self):
        settings = Settings.load(environ={
            "EXTRACTION_PROVIDER": "gemini", "EXTRACTION_MODEL": "gemini-2.5-flash",
            "GEMINI_API_KEY": "gemini-key",
        })
        client = extraction_client(settings, lambda **kwargs: kwargs)
        self.assertIsInstance(client, GeminiResponsesClient)
        self.assertEqual(client._client["api_key"], "gemini-key")
        self.assertEqual(client._client["base_url"],
                         "https://generativelanguage.googleapis.com/v1beta/openai/")

    def test_cloud_provider_endpoint_can_be_configured(self):
        for provider, key_name, url_name in (
            ("groq", "GROQ_API_KEY", "GROQ_BASE_URL"),
            ("gemini", "GEMINI_API_KEY", "GEMINI_BASE_URL"),
        ):
            with self.subTest(provider=provider):
                settings = Settings.load(environ={
                    "EXTRACTION_PROVIDER": provider, "EXTRACTION_MODEL": "model",
                    key_name: "test-key", url_name: "https://example.test/v1",
                })
                self.assertEqual(extraction_client(settings, dict)._client["base_url"], "https://example.test/v1")

    def test_local_extraction_uses_configured_compatible_endpoint_without_provider_key(self):
        settings = Settings.load(environ={
            "EXTRACTION_PROVIDER": "local", "EXTRACTION_MODEL": "rag-foundry-local",
            "LOCAL_LLM_BASE_URL": "http://127.0.0.1:8080/v1",
        })
        client = extraction_client(settings, lambda **kwargs: kwargs)
        self.assertIsInstance(client, GeminiResponsesClient)
        self.assertEqual(client._client, {
            "api_key": "local", "base_url": "http://127.0.0.1:8080/v1", "timeout": 120.0,
        })

    def test_missing_configuration_fails(self):
        with self.assertRaises(ValueError):
            extraction_client(Settings.load(environ={}), dict)
        with self.assertRaises(ValueError):
            embedding_client(Settings.load(environ={"EMBEDDING_PROVIDER": "unsupported"}), dict)

