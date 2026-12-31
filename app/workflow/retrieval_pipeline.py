"""Single-agent LangGraph retrieval loop over a code-owned tool registry."""

import json
from dataclasses import asdict, is_dataclass
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.retrieval.registry import ToolRegistry
from app.retrieval.scope import RequestScope


_ANSWER_FORMAT = {"format": {"type": "json_schema", "name": "grounded_answer", "strict": True,
    "schema": {"type": "object", "properties": {
        "answer": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "string"}},
        "status": {"type": "string", "enum": ["complete", "partial", "insufficient", "unavailable"]}},
        "required": ["answer", "citations", "status"], "additionalProperties": False}}}


class RetrievalState(TypedDict, total=False):
    question: str
    scope: RequestScope
    messages: list[dict[str, Any]]
    pending_outputs: list[dict[str, Any]]
    previous_response_id: str
    evidence_ids: list[str]
    retrieved_evidence: list[dict[str, Any]]
    answer: str
    citations: list[str]
    status: str
    tool_calls: int
    tools_called: list[str]
    error: str


def _evidence_records(value: Any, inherited_scope: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Collect bounded, JSON-safe source records from typed retrieval outputs."""
    records = []
    if isinstance(value, dict):
        own_scope = value.get("scope") if isinstance(value.get("scope"), dict) else inherited_scope
        identifier = value.get("evidence_id") or value.get("chunk_id") or value.get("section_id") or value.get("table_id")
        if isinstance(identifier, str) and identifier:
            src = value.get("source", {})
            if not isinstance(src, dict):
                src = {}
            else:
                src = dict(src)
            if isinstance(value.get("filename"), str) and "filename" not in src:
                src["filename"] = value["filename"]
            if isinstance(value.get("title"), str) and "title" not in src:
                src["title"] = value["title"]
            records.append({
                "evidence_id": identifier,
                "document_id": value.get("document_id") or (own_scope.get("document_id") if own_scope else None),
                "collection_id": value.get("collection_id") or (own_scope.get("collection_id") if own_scope else None),
                "revision_id": value.get("revision_id") or (own_scope.get("revision_id") if own_scope else None),
                "source": src,
            })
            return records
        for key, item in value.items():
            if key == "source":
                continue
            records.extend(_evidence_records(item, own_scope))
    elif isinstance(value, (list, tuple)):
        for item in value:
            records.extend(_evidence_records(item, inherited_scope))
    return records


def build_retrieval_graph(responses_client: Any, model: str, registry: ToolRegistry,
                          system_prompt: str, max_tool_calls: int = 4,
                          serialize_result: Callable[[Any], Any] | None = None,
                          on_event: Callable[[dict[str, Any]], None] | None = None) -> Any:
    """Build one bounded Responses API agent; tools are invoked only by registry."""
    if not model or not system_prompt.strip() or max_tool_calls <= 0:
        raise ValueError("A model, system prompt, and positive tool-call budget are required")

    def emit(event: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)
    def serialize(value: Any) -> Any:
        if serialize_result is not None:
            return serialize_result(value)
        if is_dataclass(value):
            return asdict(value)
        if isinstance(value, (list, tuple)):
            return [serialize(item) for item in value]
        if isinstance(value, dict):
            return {key: serialize(item) for key, item in value.items()}
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"Unsupported tool result type: {type(value).__name__}")

    def _evidence_records_for_list_docs(value: Any, inherited_scope: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Also record document-level references returned by list_documents."""
        del inherited_scope
        if not isinstance(value, dict) or not isinstance(value.get("documents"), list):
            return []
        records = []
        for doc in value["documents"]:
            if isinstance(doc, dict) and isinstance(doc.get("document_id"), str) and doc.get("document_id"):
                records.append({
                    "evidence_id": doc["document_id"],
                    "document_id": doc["document_id"],
                    "collection_id": doc.get("collection_id"),
                    "revision_id": doc.get("revision_id"),
                    "source": {"filename": doc["filename"]} if isinstance(doc.get("filename"), str) else {},
                })
        return records

    def collect_evidence_ids(value: Any) -> list[str]:
        if isinstance(value, dict):
            found = []
            for key in ("evidence_id", "chunk_id", "section_id", "table_id"):
                item = value.get(key)
                if isinstance(item, str) and item:
                    found.append(item)
            for item in value.values():
                found.extend(collect_evidence_ids(item))
            return found
        if isinstance(value, (list, tuple)):
            return [identifier for item in value for identifier in collect_evidence_ids(item)]
        return []

    answer_instructions = (
        system_prompt + "\n\nWhen you are ready to answer, return only a JSON object with keys "
        '"answer" (string), "citations" (array of exact evidence IDs), and "status" '
        '("complete", "partial", "insufficient", or "unavailable"). '
        "Call tools as needed before returning this object."
    )

    def agent(state: RetrievalState) -> dict[str, Any]:
        tools = [{"type": "function", "name": item.name, "description": item.description,
                  "parameters": item.input_schema, "strict": True}
                 for item in registry.definitions()] if state.get("tool_calls", 0) < max_tool_calls else []
        request_kwargs: dict[str, Any] = {
            "model": model,
            "instructions": answer_instructions,
            "input": state.get("pending_outputs", state["messages"]),
            "previous_response_id": state.get("previous_response_id"),
            "tools": tools,
            "tool_choice": "auto" if tools else "none",
        }
        # Providers such as Groq reject JSON schema mode on the same request as tool calling.
        if not tools:
            request_kwargs["text"] = _ANSWER_FORMAT
        response = responses_client.responses.create(**request_kwargs)
        calls = [item for item in response.output if item.type == "function_call"]
        if getattr(response, "status", None) != "completed":
            raise RuntimeError("Retrieval model returned an incomplete Responses API result")
        results = []
        retrieved_evidence = list(state.get("retrieved_evidence", []))
        evidence_ids = list(state.get("evidence_ids", []))
        tools_called = list(state.get("tools_called", []))
        executed = 0
        for call in calls:
            if state.get("tool_calls", 0) + executed >= max_tool_calls:
                output = {"ok": False, "error": "Tool-call budget reached"}
            else:
                emit({"type": "tool_start", "tool": call.name})
                tools_called.append(call.name)
                try:
                    result = registry.invoke(call.name, json.loads(call.arguments), state["scope"])
                    serialized = serialize(result)
                    evidence_ids.extend(collect_evidence_ids(serialized))
                    retrieved_evidence.extend(_evidence_records(serialized))
                    if call.name == "list_documents":
                        list_records = _evidence_records_for_list_docs(serialized)
                        retrieved_evidence.extend(list_records)
                        evidence_ids.extend(r["evidence_id"] for r in list_records)
                    output = {"ok": True, "result": serialized}
                except (ValueError, TypeError, KeyError) as exc:
                    output = {"ok": False, "error": str(exc)}
                except Exception:
                    # Provider and store failures are data-source availability,
                    # not model-visible exception details or authorization scope.
                    output = {"ok": False, "error": "Tool execution failed; this source is unavailable."}
                emit({"type": "tool_end", "tool": call.name, "ok": bool(output.get("ok"))})
                executed += 1
            results.append({"type": "function_call_output", "call_id": call.call_id,
                            "output": json.dumps(output, ensure_ascii=False, default=serialize)})
        if calls:
            return {"pending_outputs": results,
                    "previous_response_id": response.id,
                    "tool_calls": state.get("tool_calls", 0) + executed,
                    "tools_called": tools_called,
                    "evidence_ids": list(dict.fromkeys(evidence_ids)),
                    "retrieved_evidence": retrieved_evidence}
        emit({"type": "status", "message": "Drafting final answer…"})
        output_text = response.output_text
        if tools:
            try:
                parsed_candidate = json.loads(output_text)
                valid_direct = (
                    isinstance(parsed_candidate, dict)
                    and set(parsed_candidate) == {"answer", "citations", "status"}
                )
            except (TypeError, ValueError):
                valid_direct = False
            if not valid_direct:
                formatted = responses_client.responses.create(
                    model=model,
                    instructions=(
                        "Return ONLY a valid JSON object with exact keys "
                        '"answer" (string), "citations" (array of exact ID strings copied verbatim from Authorized evidence IDs), '
                        'and "status" (one of "complete", "partial", "insufficient", "unavailable"). '
                        "Do not change the facts of the draft answer. "
                        "NEVER put filenames, titles, or text labels in citations — copy ONLY exact strings from Authorized evidence IDs."
                    ),
                    input=[{
                        "role": "user",
                        "content": (
                            f"Question: {state.get('question', '')}\n\n"
                            f"Draft answer:\n{output_text or ''}\n\n"
                            f"Authorized evidence IDs:\n{json.dumps(evidence_ids)}"
                        ),
                    }],
                    tools=[],
                    tool_choice="none",
                    text={"format": {"type": "json_object"}},
                )
                if getattr(formatted, "status", None) != "completed":
                    raise RuntimeError("Retrieval model returned an incomplete Responses API result")
                output_text = formatted.output_text
        try:
            answer = json.loads(output_text)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Retrieval answer did not match the structured answer contract") from exc
        if (not isinstance(answer, dict) or set(answer) != {"answer", "citations", "status"}
                or not isinstance(answer["answer"], str) or not isinstance(answer["citations"], list)
                or any(not isinstance(item, str) for item in answer["citations"])
                or answer["status"] not in {"complete", "partial", "insufficient", "unavailable"}):
            raise RuntimeError("Retrieval answer did not match the structured answer contract")
        permitted = set(evidence_ids)
        retrieved_records = list(state.get("retrieved_evidence", []))
        # Map known document IDs / table titles / filenames from retrieved records to their canonical evidence ID
        # so valid citations referencing a retrieved table or document name are resolved instead of discarded.
        alias_map: dict[str, str] = {}
        for rec in retrieved_records:
            if not isinstance(rec, dict):
                continue
            eid = rec.get("evidence_id")
            if not isinstance(eid, str) or eid not in permitted:
                continue
            for key in ("document_id",):
                val = rec.get(key)
                if isinstance(val, str) and val:
                    alias_map.setdefault(val, eid)
            src = rec.get("source") if isinstance(rec.get("source"), dict) else {}
            for key in ("filename", "title", "table_title"):
                val = src.get(key)
                if isinstance(val, str) and val:
                    alias_map.setdefault(val.lower(), eid)
        resolved_citations: list[str] = []
        had_unverified = False
        for item in answer["citations"]:
            if item in permitted:
                resolved_citations.append(item)
            elif item in alias_map:
                resolved_citations.append(alias_map[item])
            elif item.lower() in alias_map:
                resolved_citations.append(alias_map[item.lower()])
            else:
                had_unverified = True
                print(f"[retrieval] dropped unverified citation: {item!r}", flush=True)
        resolved_citations = list(dict.fromkeys(resolved_citations))
        if had_unverified:
            if resolved_citations:
                answer = {
                    "answer": answer["answer"],
                    "citations": resolved_citations,
                    "status": answer["status"],
                }
            else:
                answer = {"answer": "I could not verify the cited sources for this answer.",
                          "citations": [], "status": "insufficient"}
        elif evidence_ids and answer["status"] == "complete" and not resolved_citations:
            answer = {"answer": "I could not verify the answer against cited evidence.",
                      "citations": [], "status": "insufficient"}
        else:
            answer = {**answer, "citations": resolved_citations}
        return {"answer": answer["answer"], "citations": answer["citations"], "status": answer["status"],
                "retrieved_evidence": list(state.get("retrieved_evidence", [])),
                "tools_called": tools_called,
                "pending_outputs": []}

    graph = StateGraph(RetrievalState)
    graph.add_node("agent", agent)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges(
        "agent", lambda state: "agent" if state.get("pending_outputs")
        else END,
        {"agent": "agent", END: END},
    )
    return graph.compile()
