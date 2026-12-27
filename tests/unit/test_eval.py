import pytest

from eval.compare import compare_runs, paired_bootstrap_ci, validate_run_compatibility
from eval.models import parse_golden_item
from eval.scoring import retrieval_scores, score_verdict, summarize


def item(**overrides):
    value = {"id": "q1", "question": "What is the result?", "golden_answer": "42",
             "answer_key_points": ["states 42", "gives source"], "expected_docs": ["doc-a"],
             "expected_pages": ["3"]}
    value.update(overrides)
    return parse_golden_item(value)


def test_canon_key_point_weights_and_must_not_penalty():
    result = score_verdict(item(), {"key_points": ["covered", "partial"],
                                    "must_not": ["violated"], "fabrication": False,
                                    "correct_refusal": False})
    assert result["key_point_coverage"] == 0.75
    assert result["correctness"] == 0.5


def test_absent_data_requires_clean_refusal():
    absent = item(data_present=False, answer_key_points=[])
    assert score_verdict(absent, {"key_points": [], "must_not": [], "fabrication": False,
                                  "correct_refusal": True})["correctness"] == 1.0
    assert score_verdict(absent, {"key_points": [], "must_not": [], "fabrication": True,
                                  "correct_refusal": True})["correctness"] == 0.0


def test_retrieval_metrics_use_actual_evidence_not_only_citations():
    metrics = retrieval_scores(item(), [{"document_id": "doc-a", "source": {"page_number": 3}}], [])
    assert metrics == {"doc_recall": 1.0, "doc_precision": 1.0, "page_recall": 1.0,
                       "page_precision": 1.0, "has_citation": False}


def test_paired_comparison_rejects_unpaired_items_and_is_deterministic():
    rows = [{"item_id": "a", "correctness": 0.5, "latency_seconds": 2.0}]
    other = [{"item_id": "a", "correctness": 1.0, "latency_seconds": 1.0}]
    assert compare_runs(rows, other)["mean_delta"] == 0.5
    assert paired_bootstrap_ci([0.5, 0.25]) == paired_bootstrap_ci([0.5, 0.25])
    with pytest.raises(ValueError, match="same item ids"):
        compare_runs(rows, [])


def test_summary_omits_unavailable_metrics_from_denominator():
    result = summarize([{"correctness": 1.0, "doc_recall": None, "has_citation": True}])
    assert result["correctness"] == 1.0
    assert result["doc_recall"] == 0
    assert result["has_citation"] == 1


def test_comparison_requires_matching_run_identity():
    identity = {"dataset_hash": "d", "config_version": "c", "corpus_version": "p",
                "index_version": "i", "judge_model": "j"}
    validate_run_compatibility(identity, dict(identity))
    with pytest.raises(ValueError, match="incompatible"):
        validate_run_compatibility(identity, identity | {"index_version": "new-index"})


def test_comparison_rejects_runs_with_unrecorded_identity():
    identity = {"dataset_hash": "d", "config_version": "c", "corpus_version": "p",
                "index_version": None, "judge_model": "j"}
    with pytest.raises(ValueError, match="missing"):
        validate_run_compatibility(identity, identity)
