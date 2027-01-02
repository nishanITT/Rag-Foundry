"""Canonical key-point verdict using the project's Responses API contract."""

import json
from typing import Any

_SCHEMA = {"type": "object", "properties": {
    "key_points": {"type": "array", "items": {"type": "string", "enum": ["covered", "partial", "missing"]}},
    "must_not": {"type": "array", "items": {"type": "string", "enum": ["violated", "clear"]}},
    "fabrication": {"type": "boolean"}, "correct_refusal": {"type": "boolean"}},
    "required": ["key_points", "must_not", "fabrication", "correct_refusal"], "additionalProperties": False}


def judge_answer(client: Any, model: str, item, answer: str) -> dict[str, Any]:
    prompt = {"golden_answer": item.golden_answer, "key_points": item.key_points,
              "must_not_include": item.must_not_include, "grading_notes": item.grading_notes,
              "answer": answer, "data_present": item.data_present}
    response = client.responses.create(
        model=model,
        instructions=("Judge the answer against the supplied key points. Mark each point covered, partial, "
                      "or missing; mark each prohibited claim violated or clear. Mark fabrication only when "
                      "the answer asserts unsupported specific facts. For absent data, judge whether the answer "
                      "clearly refuses without inventing details. Return only the required verdict."),
        input=json.dumps(prompt, ensure_ascii=False),
        text={"format": {"type": "json_schema", "name": "eval_verdict", "strict": True, "schema": _SCHEMA}},
    )
    if getattr(response, "status", None) != "completed":
        raise RuntimeError("Evaluation judge returned an incomplete Responses API result")
    verdict = json.loads(response.output_text)
    if set(verdict) != set(_SCHEMA["required"]):
        raise ValueError("Evaluation judge returned an invalid verdict")
    return verdict
