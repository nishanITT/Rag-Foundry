"""Server-resolved document scope shared by every retrieval adapter."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RevisionScope:
    collection_id: str
    document_id: str
    revision_id: str
    data_scope: str = "shared"

    def __post_init__(self) -> None:
        if not isinstance(self.data_scope, str) or self.data_scope not in {"shared", "confidential"}:
            raise ValueError("Revision data scope must be shared or confidential")


@dataclass(frozen=True)
class RequestScope:
    principal_id: str
    workspace_id: str
    revisions: tuple[RevisionScope, ...]
    data_scope: str = "shared"

    def __post_init__(self) -> None:
        if not self.principal_id or not self.workspace_id:
            raise ValueError("Principal and workspace are required")
        if not isinstance(self.data_scope, str) or self.data_scope not in {"shared", "confidential"}:
            raise ValueError("Request data scope must be shared or confidential")
        if len(set(self.revisions)) != len(self.revisions):
            raise ValueError("Revision scope must not contain duplicates")


def restrict_scope(scope: RequestScope, requested: list[dict[str, str]] | None) -> RequestScope:
    """Intersect model-requested revision pairs with the server-owned scope."""
    if requested is None:
        return scope
    selected = set()
    for item in requested:
        if (not isinstance(item, dict) or set(item) != {"collection_id", "document_id", "revision_id"}
                or any(not isinstance(value, str) or not value for value in item.values())):
            raise ValueError("Requested document scope has an invalid shape")
        selected.add((item["collection_id"], item["document_id"], item["revision_id"]))
    if len(selected) != len(requested):
        raise ValueError("Requested document scope contains duplicates")
    permitted = {(item.collection_id, item.document_id, item.revision_id) for item in scope.revisions}
    if not selected.issubset(permitted):
        raise ValueError(
            "Requested document scope is outside the authorized request scope; "
            "retry with document_scope set to null to search all authorized documents."
        )
    return RequestScope(scope.principal_id, scope.workspace_id,
                        tuple(item for item in scope.revisions
                              if (item.collection_id, item.document_id, item.revision_id) in selected),
                        scope.data_scope)

