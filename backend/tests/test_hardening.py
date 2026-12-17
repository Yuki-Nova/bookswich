"""Phase 5 security & concurrency regression tests for bookswich backend."""
from pathlib import Path
import io
import zipfile


def _setup(tmp_path, monkeypatch):
    from app.config import settings
    from app.db import init_db

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    init_db()
    return settings


def test_auth_status_and_cookie_and_docs_protection(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import auth as auth_svc

    settings = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "web_password", "")
    monkeypatch.setattr(settings, "api_token", "")
    auth_svc.clear_login_fails("testclient")

    with TestClient(app) as c:
        r0 = c.get("/api/auth/status")
        assert r0.status_code == 200
        assert r0.json() == {"auth_required": False, "password_configured": False}
        assert c.get("/openapi.json").status_code == 200

        monkeypatch.setattr(settings, "web_password", "pw123")
        r1 = c.get("/api/auth/status")
        assert r1.status_code == 200
        assert r1.json() == {"auth_required": True, "password_configured": True}
        assert c.get("/openapi.json").status_code == 401

        r_bad = c.post("/api/auth/login", json={"password": "wrong"})
        assert r_bad.status_code == 401

        r_ok = c.post("/api/auth/login", json={"password": "pw123"})
        assert r_ok.status_code == 200
        assert "bookswich_session" in r_ok.cookies
        # Cookie authenticates subsequent requests without X-Auth-Token header
        assert c.get("/api/health").status_code == 200
        assert c.get("/openapi.json").status_code == 200


def test_login_rate_limiter_blocks_after_threshold(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import auth as auth_svc

    settings = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "web_password", "pw123")
    auth_svc.clear_login_fails("testclient")

    with TestClient(app) as c:
        for _ in range(15):
            assert c.post("/api/auth/login", json={"password": "nope"}).status_code == 401
        r_blocked = c.post("/api/auth/login", json={"password": "pw123"})
        assert r_blocked.status_code == 429

    auth_svc.clear_login_fails("testclient")


def test_book_rebuild_and_concurrent_parse_guard(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.db import get_conn
    from app.main import app

    settings = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "web_password", "")
    monkeypatch.setattr(settings, "api_token", "")
    settings.ensure_dirs()

    pdf_file = settings.raw_dir / "b1.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    md_dir = settings.md_dir / "b1_测试教材"
    md_dir.mkdir(parents=True, exist_ok=True)
    (md_dir / "batch_01_p1-10.md").write_text("# 第一章 导论\n\n正文内容\n", encoding="utf-8")

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO books (id, title, page_count, raw_path, parse_status) "
            "VALUES (1, '测试教材', 10, ?, 'parsed')",
            (str(pdf_file),),
        )

    with TestClient(app) as c:
        r_rebuild = c.post("/api/books/1/rebuild")
        assert r_rebuild.status_code == 200
        assert r_rebuild.json()["status"] == "ok"

        with get_conn() as conn:
            row = conn.execute("SELECT parse_status FROM books WHERE id=1").fetchone()
            assert row["parse_status"] == "structure_ok"

        # Mark parsing -> start_parse returns 409 conflict
        with get_conn() as conn:
            conn.execute("UPDATE books SET parse_status='parsing' WHERE id=1")
        assert c.post("/api/books/1/parse").status_code == 409
        assert c.post("/api/books/1/rebuild").status_code == 409


def test_export_oss_failure_raises_502_not_silent_200(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.db import get_conn
    from app.main import app

    settings = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "web_password", "")
    monkeypatch.setattr(settings, "api_token", "")
    monkeypatch.setattr(settings, "oss_access_key_id", "id")
    monkeypatch.setattr(settings, "oss_access_key_secret", "sec")
    monkeypatch.setattr(settings, "oss_bucket", "bucket")
    settings.ensure_dirs()

    md_dir = settings.md_dir / "b1_测试书"
    (md_dir / "images").mkdir(parents=True, exist_ok=True)
    (md_dir / "images" / "a.jpg").write_bytes(b"img")
    (md_dir / "batch_01_p1-5.md").write_text("# 第一章\n![](images/a.jpg)\n", encoding="utf-8")

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO books (id, title, page_count, parse_status) VALUES (1, '测试书', 5, 'parsed')"
        )

    class FailUploader:
        def upload_many(self, items):
            return {}, [k for k, _ in items]

    monkeypatch.setattr("app.services.oss_images.OssImageUploader", FailUploader)

    with TestClient(app) as c:
        r = c.get("/api/books/1/export?format=raw&images=oss")
        assert r.status_code == 502
