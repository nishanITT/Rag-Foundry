"""Golden benchmark item contracts, adapted from Canon's eval branch."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GoldenItem:
    id: str
    question: str
    golden_answer: str
    key_points: tuple[str, ...]
    expected_docs: tuple[str, ...] = ()
    expected_pages: tuple[str, ...] = ()
    must_not_include: tuple[str, ...] = ()
    data_present: bool = True
    grading_notes: str = ""

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.question.strip():
            raise ValueError("Golden item needs an id and question")
        if self.data_present and not self.key_points:
            raise ValueError("Answerable golden items need key points")


def parse_golden_item(value: dict[str, Any]) -> GoldenItem:
    """Parse the Canon-style JSON record and reject malformed list fields."""
    def strings(name: str) -> tuple[str, ...]:
        raw = value.get(name, [])
        if isinstance(raw, str):
            raw = [line.strip(" -*\t") for line in raw.splitlines() if line.strip(" -*\t")]
        if not isinstance(raw, list | tuple) or any(not isinstance(item, str) for item in raw):
            raise ValueError(f"{name} must be a list of strings")
        return tuple(item.strip() for item in raw if item.strip())

    data_present = value.get("data_present", True)
    if isinstance(data_present, str):
        if data_present.strip().casefold() in {"no", "false", "0", "n", "none"}:
            data_present = False
        elif data_present.strip().casefold() in {"yes", "true", "1", "y"}:
            data_present = True
        else:
            raise ValueError("data_present must express yes or no")
    if not isinstance(data_present, bool):
        raise ValueError("data_present must be boolean")
    return GoldenItem(
        id=str(value.get("id", "")), question=str(value.get("question", "")),
        golden_answer=str(value.get("golden_answer", "")), key_points=strings("answer_key_points"),
        expected_docs=strings("expected_docs"), expected_pages=strings("expected_pages"),
        must_not_include=strings("must_not_include"), data_present=data_present,
        grading_notes=str(value.get("grading_notes", "")),
    )
