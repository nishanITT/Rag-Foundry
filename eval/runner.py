"""Run golden items through an injected, host-authorized retrieval runtime."""

from time import perf_counter
from typing import Any, Callable

from eval.judge import judge_answer
from eval.scoring import retrieval_scores, score_verdict


def run_items(items, runtime: Any, scope: Any, configuration: Any, judge_client: Any,
              judge_model: str, document_alias_resolver: Callable[[str], list[str]] | None = None) -> list[dict]:
    results = []
    for item in items:
        started = perf_counter()
        result = runtime.answer(question=item.question, scope=scope, configuration=configuration)
        elapsed = perf_counter() - started
        verdict = judge_answer(judge_client, judge_model, item, result.get("answer", ""))
        scores = score_verdict(item, verdict)
        scores.update(retrieval_scores(item, result.get("retrieved_evidence", []),
                                       result.get("citations", []), document_alias_resolver))
        results.append({"item_id": item.id, "answer": result.get("answer", ""),
                        "status": result.get("status"), "citations": result.get("citations", []),
                        "evidence": result.get("retrieved_evidence", []), "verdict": verdict,
                        "latency_seconds": round(elapsed, 6), **scores})
    return results
