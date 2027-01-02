import pytest

from app.services.local_user_store import PostgresLocalUserStore


class Cursor:
    def __init__(self, users):
        self.users = users
        self.statements = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters))
        if statement.startswith("UPDATE local_users"):
            self.rowcount = 1

    def fetchall(self):
        return self.users


class Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def transaction(self):
        return self

    def cursor(self):
        return self._cursor


def store_with_users(users):
    cursor = Cursor(users)
    connection = Connection(cursor)
    return PostgresLocalUserStore(lambda: connection), cursor


def test_admin_demotion_locks_user_rows_before_update():
    store, cursor = store_with_users([
        ("admin", "Admin", ["Admin"]),
        ("backup", "Admin", ["Admin", "Platform Manager"]),
    ])

    assert store.update("admin", "End User", frozenset({"shared"}))

    assert cursor.statements[0][0] == "SELECT normalized_user_id, role, roles FROM local_users FOR UPDATE"
    assert cursor.statements[1][0].startswith("UPDATE local_users")


def test_last_admin_demotion_is_rejected_without_update():
    store, cursor = store_with_users([
        ("admin", "Admin", ["Admin"]),
        ("manager", "Platform Manager", ["Platform Manager"]),
    ])

    with pytest.raises(ValueError, match="last Admin"):
        store.update("admin", "End User", frozenset({"shared"}))

    assert len(cursor.statements) == 1


def test_user_update_returns_false_when_user_does_not_exist():
    store, cursor = store_with_users([("admin", "Admin", ["Admin"])])

    assert not store.update("missing", "End User", frozenset({"shared"}))

    assert len(cursor.statements) == 1
