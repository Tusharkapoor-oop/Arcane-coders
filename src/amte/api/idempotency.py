"""ASGI middleware implementing Idempotency-Key reservation, replay and conflict checks.

Runs inside the security and body-size middleware, so the caller is already
authenticated (``scope["state"]["principal"]``) and the request body is bounded.
Idempotency records are scoped per tenant; a key replays the stored 2xx response
for 24 h and returns 409 when reused for a different method/path/body.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any

from amte.store import Store

logger = logging.getLogger(__name__)
IDEMPOTENCY_HEADER = b"idempotency-key"
REPLAYED_HEADER = b"idempotency-replayed"
_KEY_RE = re.compile(r"^[A-Za-z0-9_.:\-]{8,255}$")
_TTL_SECONDS = 24 * 3600
_MAX_CAPTURE_BYTES = 1024 * 1024
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
_REPLAY_HEADER_NAMES = {"content-type", "location", "retry-after"}


def _fingerprint(method: str, path: str, query: str, body: bytes) -> str:
    digest = hashlib.sha256()
    for part in (method.upper().encode("ascii"), path.encode("utf-8"), query.encode("utf-8"), body):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


async def _send_json(
    send: Any, status: int, detail: str, extra_headers: list[tuple[bytes, bytes]] | None = None
) -> None:
    payload = json.dumps({"detail": detail}).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


async def _read_body(receive: Any) -> bytes:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return b""
        chunk = message.get("body", b"")
        if chunk:
            chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


class IdempotencyMiddleware:
    """Store and replay responses for requests carrying an ``Idempotency-Key`` header."""

    def __init__(self, app, store: Store) -> None:
        self.app = app
        self.store = store

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("method") not in _MUTATING:
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if not (path == "/api" or path.startswith("/api/")):
            await self.app(scope, receive, send)
            return
        raw_key = None
        for name, value in scope.get("headers", []):
            if name.lower() == IDEMPOTENCY_HEADER:
                raw_key = value
                break
        if raw_key is None:
            await self.app(scope, receive, send)
            return
        key = raw_key.decode("utf-8", "replace").strip()
        if not _KEY_RE.match(key):
            await _send_json(send, 400, "invalid Idempotency-Key header (8-255 chars: A-Z a-z 0-9 _ . : -)")
            return
        principal = (scope.get("state") or {}).get("principal")
        tenant_id = getattr(principal, "tenant_id", None)
        if not isinstance(tenant_id, str) or not tenant_id:
            await self.app(scope, receive, send)
            return

        body = await _read_body(receive)
        query = bytes(scope.get("query_string", b"")).decode("latin-1")
        fingerprint = _fingerprint(str(scope.get("method") or ""), path, query, body)
        try:
            outcome, record = self.store.reserve_idempotency(
                tenant_id=tenant_id,
                key=key,
                method=str(scope.get("method") or ""),
                path=path,
                request_hash=fingerprint,
                now_epoch=time.time(),
                ttl_seconds=_TTL_SECONDS,
            )
        except Exception:  # noqa: BLE001 - refuse to run unguarded when the store is down
            logger.exception("idempotency store unavailable for key %s", key)
            await _send_json(send, 503, "idempotency store temporarily unavailable")
            return
        if outcome == "conflict":
            await _send_json(send, 409, "Idempotency-Key was already used for a different request")
            return
        if outcome == "in_progress":
            await _send_json(
                send, 409, "a request with this Idempotency-Key is already in progress",
                [(b"retry-after", b"1")],
            )
            return
        if outcome == "replay" and record is not None:
            await self._replay(send, record)
            return

        delivered = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        status_code: int | None = None
        captured_headers: dict[str, str] = {}
        chunks: list[bytes] = []
        captured_bytes = 0
        too_large = False

        async def capture_send(message: dict[str, Any]) -> None:
            nonlocal status_code, captured_bytes, too_large
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                for name, value in message.get("headers", []):
                    lower = name.decode("latin-1").lower()
                    if lower in _REPLAY_HEADER_NAMES:
                        captured_headers[lower] = value.decode("latin-1")
            elif message["type"] == "http.response.body" and not too_large:
                chunk = message.get("body", b"")
                if chunk:
                    captured_bytes += len(chunk)
                    if captured_bytes > _MAX_CAPTURE_BYTES:
                        too_large = True
                        chunks.clear()
                    else:
                        chunks.append(chunk)
            await send(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        except BaseException:
            self._release(tenant_id, key)
            raise
        if status_code is not None and 200 <= status_code < 300 and not too_large:
            try:
                self.store.complete_idempotency(
                    tenant_id=tenant_id,
                    key=key,
                    status_code=status_code,
                    response_body=b"".join(chunks),
                    response_headers=captured_headers,
                )
            except Exception:  # noqa: BLE001 - response already sent; log and move on
                logger.exception("could not store idempotent response for key %s", key)
        else:
            self._release(tenant_id, key)

    def _release(self, tenant_id: str, key: str) -> None:
        try:
            self.store.release_idempotency(tenant_id=tenant_id, key=key)
        except Exception:  # noqa: BLE001 - cleanup is best effort
            logger.exception("could not release idempotency reservation %s", key)

    @staticmethod
    async def _replay(send: Any, record: dict[str, Any]) -> None:
        stored = record.get("headers")
        headers: list[tuple[bytes, bytes]] = []
        if isinstance(stored, dict):
            for name, value in stored.items():
                if str(name).lower() == "content-length":
                    continue
                headers.append(
                    (str(name).encode("latin-1"), str(value).encode("latin-1"))
                )
        if not any(name.lower() == b"content-type" for name, _ in headers):
            headers.append((b"content-type", b"application/json"))
        payload: bytes = record.get("body") or b""
        headers.append((b"content-length", str(len(payload)).encode("ascii")))
        headers.append((REPLAYED_HEADER, b"true"))
        await send({"type": "http.response.start", "status": int(record["status"]), "headers": headers})
        await send({"type": "http.response.body", "body": payload})
