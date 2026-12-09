"""Security & hardening regression tests for API auth, headers, SSE, upload limits, LFI, and XSS."""
from __future__ import annotations

from fastapi.testclient import TestClient

from config import Settings
from web.app import create_app


def test_api_key_auth_security_headers_and_cors(tmp_path):
    cfg = Settings(
        llm_provider="mock",
        api_key="super-secret-token",
        cors_origins=("https://studio.example.com",),
        max_upload_bytes=1024,
    )
    client = TestClient(create_app(settings=cfg, db_path=tmp_path / "sec.db", output_dir=tmp_path / "out"))

    # /health stays public and returns security headers
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["db"] == "ok"
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"

    # /api/* rejects unauthenticated requests
    assert client.get("/api/brands").status_code == 401
    assert client.post("/api/campaigns/create", json={"budget": 500}).status_code == 401

    # Valid X-API-Key and Bearer token succeed
    assert client.get("/api/brands", headers={"X-API-Key": "super-secret-token"}).status_code == 200
    assert (
        client.get("/api/brands", headers={"Authorization": "Bearer super-secret-token"}).status_code == 200
    )

    # Validation returns 422 (never 500) on invalid hex / URL
    bad_hex = client.post(
        "/api/campaigns/create",
        headers={"X-API-Key": "super-secret-token"},
        json={"primary_color": "not-a-hex"},
    )
    assert bad_hex.status_code == 422

    bad_url = client.post(
        "/api/campaigns/create",
        headers={"X-API-Key": "super-secret-token"},
        json={"landing_page_url": "javascript:alert(1)"},
    )
    assert bad_url.status_code == 422

    # Upload limit (413) & non-UTF8 (422) & LFI path text (422)
    oversize = client.post(
        "/api/optimize",
        headers={"X-API-Key": "super-secret-token"},
        files={"file": ("big.csv", b"a" * 2048, "text/csv")},
    )
    assert oversize.status_code == 413

    bad_utf8 = client.post(
        "/api/optimize",
        headers={"X-API-Key": "super-secret-token"},
        files={"file": ("bad.csv", b"\xff\xfe\x00\x01", "text/csv")},
    )
    assert bad_utf8.status_code == 422

    lfi = client.post(
        "/api/optimize",
        headers={"X-API-Key": "super-secret-token"},
        files={"file": ("lfi.csv", b"/etc/passwd", "text/csv")},
    )
    assert lfi.status_code == 422


def test_sse_stream_and_all_platform_exports(tmp_path):
    client = TestClient(create_app(settings=Settings(llm_provider="mock"), db_path=tmp_path / "sse.db"))
    with client.stream(
        "POST",
        "/api/campaigns/create/stream",
        json={
            "brand_name": "Noor Studio",
            "product_name": "Glow Serum",
            "platforms": ["meta_feed", "google_search", "tiktok", "snapchat", "x"],
        },
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "event: trace" in body
    assert "event: complete" in body

    campaigns = client.get("/api/campaigns").json()["campaigns"]
    assert len(campaigns) == 1
    cid = campaigns[0]["id"]

    for ep in ("meta.csv", "google.csv", "tiktok.csv", "snapchat.csv", "x.csv", "export.zip", "svg/square", "preview.html"):
        r = client.get(f"/api/campaigns/{cid}/{ep}")
        assert r.status_code == 200
        if ep.endswith((".csv", ".zip")) or ep.startswith("svg/"):
            assert "attachment;" in r.headers.get("content-disposition", "")

    # Verify UI index.html has zero raw innerHTML assignments
    html_text = client.get("/").text
    assert ".innerHTML" not in html_text
