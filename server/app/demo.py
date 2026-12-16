"""Public demo mode (DEMO_MODE=1). Off by default, so the staff app is unchanged.

Visitors use the PDF tools without signing in. Sign-in and Google Drive are closed, and
uploads, page counts and request rates are capped, because anyone on the internet can call it.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict, deque

import pymupdf
from fastapi import HTTPException

MAX_PAGES = int(os.environ.get("DEMO_MAX_PAGES", "40"))
MAX_REQUEST_BYTES = int(os.environ.get("DEMO_MAX_REQUEST_MB", "20")) * 1024 * 1024
PER_IP = int(os.environ.get("DEMO_REQUESTS_PER_10_MIN", "60"))
EVERYONE = int(os.environ.get("DEMO_TOTAL_PER_10_MIN", "600"))
WINDOW = 600  # seconds
SOURCE_URL = "https://github.com/daav817/pdf-edit"


def demo_mode() -> bool:
    return os.environ.get("DEMO_MODE") == "1"


def check_pages(data: bytes) -> None:
    """Refuse long documents: one 5,000-page file could keep the demo busy for everyone."""
    if not demo_mode() or not data.startswith(b"%PDF"):
        return
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            count = doc.page_count
    except Exception:
        raise HTTPException(400, "This PDF could not be read.")
    if count > MAX_PAGES:
        raise HTTPException(413, f"The demo takes PDFs up to {MAX_PAGES} pages. This one has {count}.")


class DemoLimits:
    """ASGI middleware: closes sign-in and Drive, and limits size and rate before the body is read."""

    def __init__(self, app):
        self.app = app
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.swept = 0.0

    def _wait(self, key: str, limit: int, now: float) -> int:
        q = self.hits[key]
        while q and now - q[0] > WINDOW:
            q.popleft()
        return int(WINDOW - (now - q[0])) + 1 if len(q) >= limit else 0

    def _sweep(self, now: float) -> None:
        if now - self.swept < 300:
            return
        self.swept = now
        for key in [k for k, q in self.hits.items() if not q or now - q[-1] > WINDOW]:
            del self.hits[key]

    def _refusal(self, scope) -> tuple[int, str] | None:
        path = scope["path"]
        if not path.startswith("/api/") or not demo_mode():
            return None
        if path.startswith("/api/drive") or path.startswith("/api/auth/log"):
            return 403, "This feature is switched off in the demo."
        if scope["method"] not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        headers = dict(scope["headers"])
        try:
            size = int(headers[b"content-length"])
        except (KeyError, ValueError):
            return 411, "The upload has no size."
        if size > MAX_REQUEST_BYTES:
            return 413, f"The demo takes uploads up to {MAX_REQUEST_BYTES // (1024 * 1024)} MB."
        client = scope.get("client")
        # Cloudflare sets CF-Connecting-IP itself, and visitors can only arrive through it.
        ip = headers.get(b"cf-connecting-ip", b"").decode("latin-1") or (client[0] if client else "unknown")
        now = time.monotonic()
        self._sweep(now)
        wait = self._wait(ip, PER_IP, now) or self._wait("everyone", EVERYONE, now)
        if wait:
            return 429, f"The demo is busy. Please try again in {max(1, wait // 60)} minutes."
        self.hits[ip].append(now)
        self.hits["everyone"].append(now)
        return None

    async def __call__(self, scope, receive, send):
        refusal = self._refusal(scope) if scope["type"] == "http" else None
        if not refusal:
            return await self.app(scope, receive, send)
        status, detail = refusal
        body = json.dumps({"detail": detail}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
