"""PostgreSQL persistence for locally authenticated workspace users."""

import json
from typing import Any, Callable


def _primary_role(roles: frozenset[str]) -> str:
    for candidate in ("Admin", "Platform Manager", "End User"):
        if candidate in roles:
            return candidate
    return sorted(roles)[0]


class PostgresLocalUserStore:
    def __init__(self, connection_factory: Callable[[], Any]):
        self._connection_factory = connection_factory

    def reserve_login_attempt(self, client_hash: str, limit: int, window_seconds: int) -> bool:
        """Atomically share the login budget between backend processes."""
        with self._connection_factory() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM local_login_attempts WHERE window_start < clock_timestamp() - %s * interval '1 second'",
                (window_seconds,),
            )
            cursor.execute(
                "INSERT INTO local_login_attempts (client_hash, attempts) VALUES (%s, 1) "
                "ON CONFLICT (client_hash) DO UPDATE SET attempts = local_login_attempts.attempts + 1 "
                "WHERE local_login_attempts.attempts < %s RETURNING attempts",
                (client_hash, limit),
            )
            return cursor.fetchone() is not None

    def clear_login_attempts(self, client_hash: str) -> None:
        with self._connection_factory() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM local_login_attempts WHERE client_hash = %s", (client_hash,))

    def seed(self, users: list[Any]) -> None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                for user in users:
                    roles = frozenset(getattr(user, "roles", None) or (user.role,))
                    cursor.execute(
                        "INSERT INTO local_users "
                        "(user_id, normalized_user_id, password_hash, role, roles, shared_access, confidential_access) "
                        "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT (normalized_user_id) DO NOTHING",
                        (user.user_id, user.user_id.casefold(), user.password_hash, _primary_role(roles),
                         json.dumps(sorted(roles)), "shared" in user.data_scopes, "confidential" in user.data_scopes),
                    )

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id, password_hash, role, roles, shared_access, confidential_access "
                "FROM local_users WHERE normalized_user_id=%s", (user_id.casefold(),),
            )
            row = cursor.fetchone()
        return self._user(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id, password_hash, role, roles, shared_access, confidential_access "
                "FROM local_users ORDER BY normalized_user_id"
            )
            rows = cursor.fetchall()
        return [self._user(row) for row in rows]

    def create(self, user_id: str, password_hash: str, role: str, scopes: frozenset[str],
               roles: frozenset[str] | None = None) -> bool:
        assigned = roles or frozenset({role})
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO local_users "
                    "(user_id, normalized_user_id, password_hash, role, roles, shared_access, confidential_access) "
                    "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT (normalized_user_id) DO NOTHING",
                    (user_id, user_id.casefold(), password_hash, _primary_role(assigned),
                     json.dumps(sorted(assigned)), "shared" in scopes, "confidential" in scopes),
                )
                return cursor.rowcount == 1

    def update(self, user_id: str, role: str, scopes: frozenset[str],
               roles: frozenset[str] | None = None) -> bool:
        assigned = roles or frozenset({role})
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SELECT normalized_user_id, role, roles FROM local_users FOR UPDATE")
                users = cursor.fetchall()
                normalized_user_id = user_id.casefold()
                parsed_users = [
                    (uid, frozenset(row_roles) if isinstance(row_roles, list) and row_roles else frozenset({row_role}))
                    for uid, row_role, row_roles in users
                ]
                current_roles = next((r for uid, r in parsed_users if uid == normalized_user_id), None)
                if current_roles is None:
                    return False
                if "Admin" in current_roles and "Admin" not in assigned and not any(
                    uid != normalized_user_id and "Admin" in r for uid, r in parsed_users
                ):
                    raise ValueError("The last Admin cannot be demoted")
                cursor.execute(
                    "UPDATE local_users SET role=%s, roles=%s::jsonb, shared_access=%s, confidential_access=%s, updated_at=now() "
                    "WHERE normalized_user_id=%s",
                    (_primary_role(assigned), json.dumps(sorted(assigned)),
                     "shared" in scopes, "confidential" in scopes, normalized_user_id),
                )
                return cursor.rowcount == 1

    @staticmethod
    def _user(row: tuple[Any, ...]) -> dict[str, Any]:
        user_id, password_hash, role, raw_roles, shared, confidential = row
        if isinstance(raw_roles, str):
            try:
                raw_roles = json.loads(raw_roles)
            except ValueError:
                raw_roles = []
        roles = frozenset(item for item in (raw_roles or []) if isinstance(item, str) and item) or frozenset({role})
        return {
            "user_id": user_id,
            "password_hash": password_hash,
            "role": _primary_role(roles),
            "roles": roles,
            "data_scopes": frozenset(scope for scope, allowed in (
                ("shared", shared), ("confidential", confidential)
            ) if allowed),
        }
