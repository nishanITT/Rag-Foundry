"""Environment-configured local users with password-hash sign-in and sessions."""

import base64
import getpass
import hashlib
import hmac
import json
import secrets
import time
from threading import Lock
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

ROLES = frozenset({"Platform Manager", "Admin", "End User"})
ROLE_PRIORITY = ("Admin", "Platform Manager", "End User")
PASSWORD_ITERATIONS = 310_000
SESSION_TTL_SECONDS = 28_800
LOGIN_ATTEMPT_LIMIT = 8
LOGIN_WINDOW_SECONDS = 60


def _primary_role(roles: Iterable[str]) -> str:
    role_set = set(roles)
    for candidate in ROLE_PRIORITY:
        if candidate in role_set:
            return candidate
    raise ValueError("At least one valid role is required")


def _validate_roles(roles: list[str]) -> frozenset[str]:
    if (not isinstance(roles, list) or not roles
            or any(not isinstance(role, str) for role in roles)
            or not set(roles) <= ROLES):
        raise ValueError("At least one valid role is required")
    return frozenset(roles)


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    if not password:
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${_encode(salt)}${_encode(digest)}"


def _password_matches(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        iterations = int(rounds)
        if algorithm != "pbkdf2_sha256" or not 100_000 <= iterations <= 1_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _decode(salt), iterations)
        return hmac.compare_digest(actual, _decode(expected))
    except (ValueError, TypeError):
        return False


def _valid_password_hash(encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        return (algorithm == "pbkdf2_sha256" and 100_000 <= int(rounds) <= 1_000_000
                and len(_decode(salt)) == 16 and len(_decode(expected)) == 32)
    except (AttributeError, TypeError, ValueError):
        return False


@dataclass(frozen=True)
class LocalPrincipal:
    user_id: str
    role: str
    data_scopes: frozenset[str]
    expires_at: int
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not self.roles:
            object.__setattr__(self, "roles", frozenset({self.role}))

    def has_role(self, role: str) -> bool:
        return role in self.roles


@dataclass(frozen=True)
class _ConfiguredUser:
    user_id: str
    password_hash: str
    role: str
    data_scopes: frozenset[str]
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not self.roles:
            object.__setattr__(self, "roles", frozenset({self.role}))


class LocalAuthenticator:
    """Authenticate users configured as PBKDF2 hashes in local environment settings."""

    def __init__(self, users: Mapping[str, Any], secret: str, ttl_seconds: int = SESSION_TTL_SECONDS):
        if len(secret) < 32:
            raise ValueError("LOCAL_AUTH_SECRET must contain at least 32 characters")
        if not users or ttl_seconds <= 0:
            raise ValueError("Local authentication needs users and a positive session lifetime")
        self._secret = secret.encode("utf-8")
        self._ttl_seconds = ttl_seconds
        self._user_store: Any | None = None
        self._dummy_password_hash = hash_password(secrets.token_urlsafe(32))
        self._failed_logins: dict[str, tuple[int, int]] = {}
        self._login_lock = Lock()
        self._users: dict[str, _ConfiguredUser] = {}
        allowed_keys = {
            frozenset({"password_hash", "role"}),
            frozenset({"password_hash", "role", "data_scopes"}),
            frozenset({"password_hash", "roles"}),
            frozenset({"password_hash", "roles", "data_scopes"}),
            frozenset({"password_hash", "role", "roles"}),
            frozenset({"password_hash", "role", "roles", "data_scopes"}),
        }
        for user_id, record in users.items():
            if not isinstance(user_id, str) or not user_id or user_id != user_id.strip():
                raise ValueError("Local user IDs must be nonempty strings without surrounding whitespace")
            if not isinstance(record, dict) or frozenset(record) not in allowed_keys:
                raise ValueError("Each local user needs password_hash and role/roles, with optional data_scopes")
            password_hash = record["password_hash"]
            if not isinstance(password_hash, str) or not _valid_password_hash(password_hash):
                raise ValueError(f"Local user {user_id} has an invalid password hash")
            if "roles" in record:
                assigned_roles = _validate_roles(record["roles"])
                role = _primary_role(assigned_roles)
                if "role" in record and (not isinstance(record["role"], str) or record["role"] not in ROLES):
                    raise ValueError(f"Local user {user_id} has an unsupported role")
            else:
                role = record["role"]
                if not isinstance(role, str) or role not in ROLES:
                    raise ValueError(f"Local user {user_id} has an unsupported role")
                assigned_roles = frozenset({role})
            scopes = record.get(
                "data_scopes",
                ["shared", "confidential"] if "Admin" in assigned_roles else ["shared"],
            )
            if (not isinstance(scopes, list) or not scopes
                    or any(not isinstance(scope, str) for scope in scopes)
                    or len(scopes) != len(set(scopes))
                    or not set(scopes) <= {"shared", "confidential"}):
                raise ValueError(f"Local user {user_id} has invalid data scopes")
            key = user_id.casefold()
            if key in self._users:
                raise ValueError("Local user IDs must be unique ignoring case")
            self._users[key] = _ConfiguredUser(
                user_id, password_hash, role, frozenset(scopes), assigned_roles
            )

    @classmethod
    def from_environment(cls, values: Mapping[str, str]) -> "LocalAuthenticator | None":
        raw_users = values.get("LOCAL_AUTH_USERS_JSON", "").strip()
        secret = values.get("LOCAL_AUTH_SECRET", "").strip()
        if not raw_users and not secret:
            return None
        if not raw_users or not secret:
            raise ValueError("LOCAL_AUTH_USERS_JSON and LOCAL_AUTH_SECRET must be configured together")
        try:
            users = json.loads(raw_users)
        except json.JSONDecodeError as error:
            raise ValueError("LOCAL_AUTH_USERS_JSON must be valid JSON") from error
        if not isinstance(users, dict):
            raise ValueError("LOCAL_AUTH_USERS_JSON must be an object keyed by user ID")
        return cls(users, secret)

    def _issue(self, user_id: str, role: str, data_scopes: frozenset[str],
               roles: frozenset[str] | None = None) -> tuple[str, int]:
        assigned_roles = roles or frozenset({role})
        expires_at = int(time.time()) + self._ttl_seconds
        payload = _encode(json.dumps({"sub": user_id, "role": role,
                                     "roles": sorted(assigned_roles),
                                     "data_scopes": sorted(data_scopes), "exp": expires_at},
                                     separators=(",", ":")).encode("utf-8"))
        signature = _encode(hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).digest())
        return f"{payload}.{signature}", expires_at

    def bind_user_store(self, store: Any) -> None:
        store.seed(list(self._users.values()))
        self._user_store = store

    def _lookup(self, key: str) -> _ConfiguredUser | None:
        if self._user_store is None:
            return self._users.get(key)
        record = self._user_store.get(key)
        if record is None:
            return None
        raw_roles = record.get("roles")
        assigned_roles = frozenset(raw_roles) if raw_roles else frozenset({record["role"]})
        primary = _primary_role(assigned_roles)
        return _ConfiguredUser(record["user_id"], record["password_hash"],
                               primary, record["data_scopes"], assigned_roles)

    def sign_in(self, user_id: str, password: str, client_id: str = "local") -> tuple[str, LocalPrincipal] | None:
        now = int(time.time())
        client_hash = hashlib.sha256(client_id.encode("utf-8")).hexdigest()
        if self._user_store is not None:
            permitted = self._user_store.reserve_login_attempt(client_hash, LOGIN_ATTEMPT_LIMIT, LOGIN_WINDOW_SECONDS)
        else:
            with self._login_lock:
                self._failed_logins = {key: value for key, value in self._failed_logins.items()
                                       if now - value[1] < LOGIN_WINDOW_SECONDS}
                attempts, window_start = self._failed_logins.get(client_hash, (0, now))
                permitted = attempts < LOGIN_ATTEMPT_LIMIT
                if permitted:
                    self._failed_logins[client_hash] = (attempts + 1, window_start)
        if not permitted:
            raise HTTPException(status_code=429, detail="Too many sign-in attempts; try again later")
        key = user_id.casefold()
        record = self._lookup(key)
        matches = _password_matches(password, record.password_hash if record is not None else self._dummy_password_hash)
        if record is None or not matches:
            return None
        if self._user_store is not None:
            self._user_store.clear_login_attempts(client_hash)
        else:
            with self._login_lock:
                self._failed_logins.pop(client_hash, None)
        token, expires_at = self._issue(
            record.user_id, record.role, record.data_scopes, record.roles
        )
        return token, LocalPrincipal(
            record.user_id, record.role, record.data_scopes, expires_at, record.roles
        )

    def authenticate(self, authorization: str | None) -> LocalPrincipal | None:
        if not authorization:
            return None
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not token:
            return None
        payload, separator, signature = token.partition(".")
        if not separator or not signature:
            return None
        try:
            expected = _encode(hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).digest())
        except UnicodeEncodeError:
            return None
        if not hmac.compare_digest(signature, expected):
            return None
        try:
            claims = json.loads(_decode(payload))
            user_id = claims["sub"]
            role = claims["role"]
            raw_roles = claims.get("roles")
            if raw_roles is None:
                token_roles = frozenset({role})
            elif isinstance(raw_roles, list) and all(isinstance(r, str) for r in raw_roles):
                token_roles = frozenset(raw_roles)
            else:
                return None
            data_scopes = frozenset(claims["data_scopes"])
            expires_at = claims["exp"]
            if (not isinstance(user_id, str) or type(expires_at) is not int
                    or expires_at <= int(time.time())):
                return None
            configured = self._lookup(user_id.casefold())
            if configured is None or (
                configured.user_id,
                configured.role,
                configured.roles,
                configured.data_scopes,
            ) != (user_id, role, token_roles, data_scopes):
                return None
            return LocalPrincipal(user_id, role, data_scopes, expires_at, token_roles)
        except (KeyError, TypeError, ValueError, UnicodeDecodeError):
            return None

    def list_users(self) -> list[dict[str, Any]]:
        if self._user_store is not None:
            users = []
            for user in self._user_store.list():
                assigned_roles = user.get("roles") or frozenset({user["role"]})
                users.append({
                    "user_id": user["user_id"],
                    "role": _primary_role(assigned_roles),
                    "roles": sorted(assigned_roles),
                    "data_scopes": sorted(user["data_scopes"]),
                })
        else:
            users = [{
                "user_id": user.user_id,
                "role": user.role,
                "roles": sorted(user.roles),
                "data_scopes": sorted(user.data_scopes),
            } for user in self._users.values()]
        return sorted(users, key=lambda user: user["user_id"].casefold())

    def create_user(self, user_id: str, password: str, role: str | None,
                    data_scopes: list[str], roles: list[str] | None = None) -> bool:
        if not user_id or user_id != user_id.strip():
            raise ValueError("User ID or role is invalid")
        assigned_roles = _resolve_roles(role, roles)
        primary = _primary_role(assigned_roles)
        scopes = _validate_scopes(data_scopes)
        if self._user_store is not None:
            return self._user_store.create(
                user_id, hash_password(password), primary, scopes, roles=assigned_roles
            )
        key = user_id.casefold()
        if key in self._users:
            return False
        self._users[key] = _ConfiguredUser(
            user_id, hash_password(password), primary, scopes, assigned_roles
        )
        return True

    def update_user(self, user_id: str, role: str | None, data_scopes: list[str],
                    roles: list[str] | None = None) -> bool:
        assigned_roles = _resolve_roles(role, roles)
        primary = _primary_role(assigned_roles)
        scopes = _validate_scopes(data_scopes)
        if self._user_store is not None:
            return self._user_store.update(
                user_id, primary, scopes, roles=assigned_roles
            )
        current = self._lookup(user_id.casefold())
        if current is None:
            return False
        users = self.list_users()
        if "Admin" in current.roles and "Admin" not in assigned_roles and not any(
            "Admin" in user["roles"] and user["user_id"].casefold() != user_id.casefold()
            for user in users
        ):
            raise ValueError("The last Admin cannot be demoted")
        self._users[user_id.casefold()] = _ConfiguredUser(
            current.user_id, current.password_hash, primary, scopes, assigned_roles
        )
        return True


def _resolve_roles(role: str | None, roles: list[str] | None) -> frozenset[str]:
    if roles is not None:
        return _validate_roles(roles)
    if role is None or role not in ROLES:
        raise ValueError("User role is invalid")
    return frozenset({role})


def _validate_scopes(data_scopes: list[str]) -> frozenset[str]:
    if (not isinstance(data_scopes, list) or not data_scopes
            or any(not isinstance(scope, str) for scope in data_scopes)
            or len(data_scopes) != len(set(data_scopes))
            or not set(data_scopes) <= {"shared", "confidential"}):
        raise ValueError("At least one valid data scope is required")
    return frozenset(data_scopes)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=4096)


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=12, max_length=4096)
    role: str | None = None
    roles: list[str] | None = None
    data_scopes: list[str] = Field(min_length=1)


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    roles: list[str] | None = None
    data_scopes: list[str] = Field(min_length=1)


def attach_local_auth_routes(app: FastAPI, auth: LocalAuthenticator) -> None:
    @app.post("/auth/login")
    def login(payload: LoginRequest, request: Request) -> dict[str, Any]:
        client_id = request.client.host if request.client is not None else "local"
        result = auth.sign_in(payload.user_id, payload.password, client_id)
        if result is None:
            raise HTTPException(status_code=401, detail="User ID or password is incorrect",
                                headers={"WWW-Authenticate": "Bearer"})
        token, principal = result
        return {"access_token": token, "token_type": "bearer", "user_id": principal.user_id,
                "role": principal.role, "roles": sorted(principal.roles),
                "data_scopes": sorted(principal.data_scopes),
                "expires_at": principal.expires_at}

    @app.get("/auth/me")
    def me(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        principal = auth.authenticate(authorization)
        if principal is None:
            raise HTTPException(status_code=401, detail="Sign in is required",
                                headers={"WWW-Authenticate": "Bearer"})
        return {"user_id": principal.user_id, "role": principal.role,
                "roles": sorted(principal.roles),
                "data_scopes": sorted(principal.data_scopes), "expires_at": principal.expires_at}

    def require_admin(authorization: str | None) -> None:
        principal = auth.authenticate(authorization)
        if principal is None:
            raise HTTPException(status_code=401, detail="Sign in is required",
                                headers={"WWW-Authenticate": "Bearer"})
        if not principal.has_role("Admin"):
            raise HTTPException(status_code=403, detail="Admin role is required")

    @app.get("/auth/users")
    def users(authorization: str | None = Header(default=None)) -> dict[str, list[dict[str, Any]]]:
        require_admin(authorization)
        return {"users": auth.list_users()}

    @app.post("/auth/users", status_code=201)
    def create_user(request: UserCreateRequest,
                    authorization: str | None = Header(default=None)) -> dict[str, Any]:
        require_admin(authorization)
        try:
            assigned_roles = _resolve_roles(request.role, request.roles)
            created = auth.create_user(
                request.user_id, request.password, request.role,
                request.data_scopes, roles=sorted(assigned_roles),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not created:
            raise HTTPException(status_code=409, detail="User ID already exists")
        return {"user_id": request.user_id, "role": _primary_role(assigned_roles),
                "roles": sorted(assigned_roles), "data_scopes": request.data_scopes}

    @app.patch("/auth/users/{user_id}")
    def update_user(user_id: str, request: UserUpdateRequest,
                    authorization: str | None = Header(default=None)) -> dict[str, Any]:
        require_admin(authorization)
        try:
            assigned_roles = _resolve_roles(request.role, request.roles)
            updated = auth.update_user(
                user_id, request.role, request.data_scopes, roles=sorted(assigned_roles),
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if not updated:
            raise HTTPException(status_code=404, detail="User not found")
        return {"user_id": user_id, "role": _primary_role(assigned_roles),
                "roles": sorted(assigned_roles), "data_scopes": request.data_scopes}


if __name__ == "__main__":
    first = getpass.getpass("Password to hash: ")
    confirmation = getpass.getpass("Confirm password: ")
    if first != confirmation:
        raise SystemExit("Passwords did not match")
    print(hash_password(first))
