"""Public demo mode: no sign-in, no Drive, and limits on what a stranger can send."""

import json

import pytest

from app import demo
from conftest import make_pdf


@pytest.fixture
def visitor(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("DEMO_MODE", "1")
    from app.main import app

    app.middleware_stack = None  # fresh counters for each test
    return TestClient(app)


def send(client, pdf, ip="203.0.113.5"):
    return client.post("/api/redact/search", files={"file": ("a.pdf", pdf, "application/pdf")},
                       data={"terms": json.dumps(["hello"])}, headers={"CF-Connecting-IP": ip})


def test_tools_work_without_sign_in(visitor):
    res = send(visitor, make_pdf([((72, 72), "hello")]))
    assert res.status_code == 200 and len(res.json()) == 1
    me = visitor.get("/api/auth/me").json()
    assert me["demo"]["source"].startswith("https://") and me["demo"]["maxPages"] == demo.MAX_PAGES


def test_sign_in_and_drive_are_closed(visitor):
    assert visitor.post("/api/auth/login", json={"email": "a@example.com", "password": "x"}).status_code == 403
    assert visitor.get("/api/drive/files").status_code == 403
    assert visitor.post("/api/drive/upload").status_code == 403


def test_long_pdfs_are_refused(visitor):
    res = send(visitor, make_pdf([((72, 72), "hello")], pages=demo.MAX_PAGES + 1))
    assert res.status_code == 413 and "pages" in res.json()["detail"]


def test_big_uploads_are_refused(visitor, monkeypatch):
    monkeypatch.setattr(demo, "MAX_REQUEST_BYTES", 500)
    assert send(visitor, make_pdf([((72, 72), "hello")])).status_code == 413


def test_rate_limit_is_per_visitor(visitor, monkeypatch):
    monkeypatch.setattr(demo, "PER_IP", 2)
    pdf = make_pdf([((72, 72), "hello")])
    assert [send(visitor, pdf).status_code for _ in range(3)] == [200, 200, 429]
    assert send(visitor, pdf, ip="203.0.113.6").status_code == 200


def test_staff_app_still_needs_sign_in(visitor, monkeypatch):
    monkeypatch.delenv("DEMO_MODE")
    assert send(visitor, make_pdf([((72, 72), "hello")])).status_code == 401
    assert "demo" not in visitor.get("/api/health").json()
