"""On-demand lookup in a published, frontend-managed domain glossary."""

from typing import Any


def validate_domain_knowledge(data: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Validate the small JSON contract used by the domain lookup tool."""
    if not isinstance(data, dict) or set(data) != {"version", "terms"}:
        raise ValueError("Domain knowledge needs version and terms fields")
    if not isinstance(data["version"], str) or not data["version"].strip():
        raise ValueError("Domain knowledge version is required")
    if not isinstance(data["terms"], list):
        raise ValueError("Domain knowledge terms must be a list")
    terms = []
    seen = set()
    for term in data["terms"]:
        if not isinstance(term, dict) or set(term) != {"term", "definition", "aliases"}:
            raise ValueError("Each domain term needs term, definition, and aliases")
        name, definition, aliases = term["term"], term["definition"], term["aliases"]
        if (not isinstance(name, str) or not name.strip() or not isinstance(definition, str)
                or not definition.strip() or not isinstance(aliases, list)
                or any(not isinstance(alias, str) or not alias.strip() for alias in aliases)):
            raise ValueError("Domain term fields have invalid values")
        key = name.casefold()
        if key in seen:
            raise ValueError("Domain terms must be unique")
        seen.add(key)
        terms.append({"term": name, "definition": definition, "aliases": tuple(aliases)})
    return tuple(terms)


def lookup_domain_knowledge(terms: tuple[dict[str, Any], ...], query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Return deterministic exact or literal substring matches, bounded by limit."""
    if not query.strip() or limit <= 0:
        raise ValueError("Domain lookup requires a query and positive limit")
    needle = query.casefold()
    matches = []
    for item in terms:
        labels = (item["term"], *item["aliases"])
        matched = [label for label in labels if needle == label.casefold() or needle in label.casefold()]
        if matched:
            matches.append({
                "evidence_id": f"domain:{item['term']}",
                "term": item["term"],
                "definition": item["definition"],
                "matched_aliases": matched,
            })
    return matches[:limit]


def build_domain_knowledge_handler(configuration: dict[str, Any]):
    """Bind validated published JSON to a registry-compatible tool handler."""
    terms = validate_domain_knowledge(configuration)

    def lookup(scope, arguments):
        del scope
        if set(arguments) - {"query", "limit"} or "query" not in arguments:
            raise ValueError("Domain lookup accepts query and optional limit")
        query, limit = arguments["query"], arguments.get("limit", 5)
        if not isinstance(query, str) or type(limit) is not int:
            raise ValueError("Domain lookup query or limit is invalid")
        return lookup_domain_knowledge(terms, query, limit)

    return lookup
