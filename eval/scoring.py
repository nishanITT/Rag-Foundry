"""Deterministic Canon key-point and retrieval metrics."""

from statistics import mean, median
from typing import Any

VIOLATION_PENALTY = 0.25


def score_verdict(item, verdict: dict[str, Any]) -> dict[str, Any]:
    marks = verdict.get("key_points", [])
    if not isinstance(marks, list):
        raise ValueError("Judge key_points must be a list")
    coverage = sum({"covered": 1.0, "partial": 0.5}.get(mark, 0.0)
                   for mark in marks[:len(item.key_points)]) / max(1, len(item.key_points))
    violations = sum(mark == "violated" for mark in verdict.get("must_not", []))
    fabrication = bool(verdict.get("fabrication"))
    if item.data_present:
        correctness = max(0.0, coverage - VIOLATION_PENALTY * violations)
        negative_ok = None
    else:
        negative_ok = bool(verdict.get("correct_refusal")) and not fabrication
        correctness = float(negative_ok)
    return {"correctness": correctness, "key_point_coverage": coverage if item.data_present else None,
            "must_not_violations": violations, "negative_ok": negative_ok, "fabrication": fabrication}


def retrieval_scores(item, evidence: list[dict[str, Any]], citations: list[str],
                    document_alias_resolver=None) -> dict[str, Any]:
    found_docs = {row.get("document_id") for row in evidence if row.get("document_id")}
    expected = set(item.expected_docs)
    if document_alias_resolver is not None:
        found_docs = {alias for document_id in found_docs
                      for alias in (document_alias_resolver(document_id) or [document_id])}
    recall = round(len(found_docs & expected) / len(expected), 4) if expected else None
    precision = round(len(found_docs & expected) / len(found_docs), 4) if found_docs else None
    expected_pages = set(item.expected_pages)
    found_pages = {str((row.get("source") or {}).get("page_number")) for row in evidence
                   if (row.get("source") or {}).get("page_number") is not None}
    page_recall = round(len(found_pages & expected_pages) / len(expected_pages), 4) if expected_pages else None
    page_precision = round(len(found_pages & expected_pages) / len(found_pages), 4) if found_pages else None
    return {"doc_recall": recall, "doc_precision": precision,
            "page_recall": page_recall, "page_precision": page_precision,
            "has_citation": bool(citations)}


def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = ("correctness", "key_point_coverage", "must_not_violations", "doc_recall",
               "doc_precision", "page_recall", "page_precision")
    latencies = [row["latency_seconds"] for row in items if row.get("latency_seconds") is not None]
    return {name: round(sum(row[name] for row in items if row.get(name) is not None) /
                        max(1, sum(row.get(name) is not None for row in items)), 4)
            for name in metrics} | {
                "items": len(items),
                "has_citation": sum(bool(row.get("has_citation")) for row in items),
                "latency_mean_seconds": round(mean(latencies), 4) if latencies else None,
                "latency_median_seconds": round(median(latencies), 4) if latencies else None,
            }
