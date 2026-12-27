import unittest

from app.retrieval.domain_knowledge import (
    build_domain_knowledge_handler,
    lookup_domain_knowledge,
    validate_domain_knowledge,
)


class DomainKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.configuration = {
            "version": "1",
            "terms": [{"term": "Canon Production Printing", "definition": "CPP domain.",
                       "aliases": ["CPP", "Canon production printer"]}],
        }

    def test_alias_lookup_returns_definition(self):
        terms = validate_domain_knowledge(self.configuration)
        self.assertEqual(lookup_domain_knowledge(terms, "CPP")[0]["term"], "Canon Production Printing")

    def test_handler_uses_published_terms_and_rejects_unknown_arguments(self):
        handler = build_domain_knowledge_handler(self.configuration)
        self.assertTrue(handler(None, {"query": "production printer"}))
        with self.assertRaises(ValueError):
            handler(None, {"query": "CPP", "workspace_id": "untrusted"})

    def test_invalid_or_duplicate_entries_are_rejected(self):
        invalid = {"version": "1", "terms": [{"term": "X", "definition": "x", "aliases": []},
                                                  {"term": "x", "definition": "y", "aliases": []}]}
        with self.assertRaises(ValueError):
            validate_domain_knowledge(invalid)


if __name__ == "__main__":
    unittest.main()
