from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.local_auth import LocalAuthenticator, attach_local_auth_routes, hash_password


def test_local_auth_sign_in_and_signed_session():
    password_hash = hash_password("correct-horse")
    auth = LocalAuthenticator(
        {"manager@example.test": {"password_hash": password_hash, "role": "Platform Manager"}},
        "local-test-secret-with-at-least-32-chars",
    )

    assert auth.sign_in("manager@example.test", "incorrect") is None
    result = auth.sign_in("MANAGER@example.test", "correct-horse")
    assert result is not None
    token, principal = result
    assert principal.user_id == "manager@example.test"
    assert principal.role == "Platform Manager"
    assert auth.authenticate(f"Bearer {token}") == principal
    assert auth.authenticate(f"Bearer {token}x") is None
    assert auth.list_users() == [{"user_id": "manager@example.test", "role": "Platform Manager",
                                 "roles": ["Platform Manager"], "data_scopes": ["shared"]}]


def test_local_auth_routes_enforce_signed_in_admin_access():
    auth = LocalAuthenticator(
        {"admin": {"password_hash": hash_password("admin-password"), "role": "Admin"}},
        "local-test-secret-with-at-least-32-chars",
    )
    app = FastAPI()
    attach_local_auth_routes(app, auth)
    client = TestClient(app)

    assert client.get("/auth/me").status_code == 401
    failed = client.post("/auth/login", json={"user_id": "admin", "password": "wrong"})
    assert failed.status_code == 401
    login = client.post("/auth/login", json={"user_id": "admin", "password": "admin-password"})
    assert login.status_code == 200
    assert login.json()["role"] == "Admin"
    assert login.json()["roles"] == ["Admin"]
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/auth/me", headers=headers).json()["user_id"] == "admin"
    assert client.get("/auth/users", headers=headers).json() == {
        "users": [{"user_id": "admin", "role": "Admin", "roles": ["Admin"],
                   "data_scopes": ["confidential", "shared"]}]
    }
    created = client.post("/auth/users", headers=headers, json={
        "user_id": "analyst", "password": "correct-horse-battery", "role": "End User",
        "data_scopes": ["shared"],
    })
    assert created.status_code == 201
    login = client.post("/auth/login", json={"user_id": "analyst", "password": "correct-horse-battery"})
    assert login.status_code == 200
    changed = client.patch("/auth/users/analyst", headers=headers, json={
        "roles": ["Admin", "Platform Manager", "End User"], "data_scopes": ["shared", "confidential"],
    })
    assert changed.status_code == 200
    assert changed.json()["role"] == "Admin"
    assert changed.json()["roles"] == ["Admin", "End User", "Platform Manager"]
    assert client.get("/auth/me", headers={
        "Authorization": f"Bearer {login.json()['access_token']}"
    }).status_code == 401
    multi_login = client.post("/auth/login", json={"user_id": "analyst", "password": "correct-horse-battery"})
    assert multi_login.status_code == 200
    multi_headers = {"Authorization": f"Bearer {multi_login.json()['access_token']}"}
    assert client.get("/auth/users", headers=multi_headers).status_code == 200


def test_local_auth_requires_both_environment_settings():
    assert LocalAuthenticator.from_environment({}) is None
    try:
        LocalAuthenticator.from_environment({"LOCAL_AUTH_SECRET": "configured"})
    except ValueError as error:
        assert "configured together" in str(error)
    else:
        raise AssertionError("Partial local auth environment must be rejected")


def test_login_is_throttled_and_unknown_user_uses_password_work(monkeypatch):
    auth = LocalAuthenticator(
        {"admin": {"password_hash": hash_password("admin-password"), "role": "Admin"}},
        "local-test-secret-with-at-least-32-chars",
    )
    app = FastAPI()
    attach_local_auth_routes(app, auth)
    client = TestClient(app)
    from unittest.mock import Mock
    import hashlib
    derive = Mock(wraps=hashlib.pbkdf2_hmac)
    monkeypatch.setattr(hashlib, "pbkdf2_hmac", derive)
    for _ in range(8):
        assert client.post("/auth/login", json={"user_id": "missing", "password": "wrong"}).status_code == 401
    assert client.post("/auth/login", json={"user_id": "admin", "password": "admin-password"}).status_code == 429
    assert derive.call_count == 8
