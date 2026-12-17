"""Per-request MCP scopes.

The MCP transport is an ASGI app, so this middleware resolves the credential
(API key or OAuth access token) once, publishes its scopes in a context
variable, and answers unauthenticated requests with the discovery header that
OAuth-capable MCP clients expect.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from .config import Settings
from .db import Database
from .security import hash_api_key

_scopes: ContextVar[frozenset[str]] = ContextVar("mihp_scopes", default=frozenset())
_binding: ContextVar[str | None] = ContextVar("mihp_desktop_binding", default=None)


def current_scopes() -> frozenset[str]:
    return _scopes.get()


@contextmanager
def desktop_grant(binding: str, *, sync: bool) -> Iterator[None]:
    scopes = _scopes.set(frozenset({"read", "sync"} if sync else {"read"}))
    account = _binding.set(binding)
    try:
        yield
    finally:
        _binding.reset(account)
        _scopes.reset(scopes)


def check_binding(credentials: dict | None) -> None:
    # A rebind can happen while the MCP SDK is reading the request body.
    expected = _binding.get()
    if expected is not None and (not credentials or credentials.get("_binding_id") != expected):
        raise ValueError("账号已变更，请在桌面端重新创建 MCP 密钥。")


def _headers(scope: dict) -> dict[str, str]:
    return {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}


def _credential(scope: dict) -> str | None:
    headers = _headers(scope)
    if headers.get("x-api-key"):
        return headers["x-api-key"].strip()
    authorization = headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _issuer(scope: dict, settings: Settings) -> str:
    if settings.public_url:
        return settings.public_url
    headers = _headers(scope)
    proto = headers.get("x-forwarded-proto", "").split(",")[0].strip()
    scheme = proto or scope.get("scheme", "http")
    host = headers.get("x-forwarded-host") or headers.get("host") or ""
    return f"{scheme}://{host}" if host else f"{scheme}://localhost"


class McpAuthMiddleware:
    """Validates the credential when auth is enabled, then forwards to the MCP app."""

    def __init__(self, app, settings: Settings, db: Database, oauth):
        self.app = app
        self.settings = settings
        self.db = db
        self.oauth = oauth

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # The MCP ASGI app exposes exactly one route ("/"), while Starlette may
        # hand a mounted sub-app "/mcp" or "/mcp/" depending on the version.
        # Pin the path so both spellings reach the handler.
        if scope.get("path") != "/":
            scope = dict(scope)
            scope["path"] = "/"
            scope["raw_path"] = b"/"

        raw = _credential(scope)
        scopes = frozenset({"read", "sync", "admin"}) if not self.settings.require_auth else frozenset()
        if raw:
            row = self.db.find_api_key(hash_api_key(raw))
            if row is not None:
                scopes = frozenset(
                    item.strip() for item in str(row["scopes"]).split(",") if item.strip()
                )
            else:
                verified = self.oauth.verify_access_token(raw)
                scopes = verified["scopes"] if verified else frozenset()

        if self.settings.require_auth and not scopes:
            body = b'{"error":"unauthorized","error_description":"provide an API key or an OAuth access token"}'
            metadata = f"{_issuer(scope, self.settings)}/.well-known/oauth-protected-resource"
            challenge = (
                f'Bearer resource_metadata="{metadata}", '
                f'resource="{_issuer(scope, self.settings)}/mcp", scope="read sync"'
            )
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", challenge.encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        reset = _scopes.set(scopes)
        try:
            await self.app(scope, receive, send)
        finally:
            _scopes.reset(reset)
