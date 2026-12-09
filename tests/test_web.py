from fastapi.testclient import TestClient

from config import Settings
from web.app import create_app


def _client(tmp_path):
    app = create_app(
        settings=Settings(llm_provider="mock"),
        db_path=tmp_path / "brand_memory.db",
        output_dir=tmp_path / "outputs",
    )
    return TestClient(app)


def test_health_and_dashboard(tmp_path):
    client = _client(tmp_path)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    root = client.get("/")
    assert root.status_code == 200
    assert "CommercePulse AI" in root.text
    assert 'dir="ltr"' in root.text  # RTL/LTR toggle present in the page


def test_brand_and_run_endpoints(tmp_path):
    client = _client(tmp_path)
    saved = client.post(
        "/api/brand",
        json={
            "brand_name": "Noor Beauty",
            "tone": "warm",
            "target_audience": "women 25-40",
            "forbidden_words": ["cheap"],
            "visual_style": "bright studio",
        },
    )
    assert saved.status_code == 200
    assert client.get("/api/brand/Noor Beauty").json()["brand"]["tone"] == "warm"
    assert client.get("/api/brands").json()["brands"][0]["brand_name"] == "Noor Beauty"
    assert client.get("/api/brand/Missing").status_code == 404

    run = client.post(
        "/api/run",
        json={
            "product_name": "Vitamin C Glow Serum",
            "description": "Brightening serum for sensitive skin.",
            "brand_name": "Noor Beauty",
            "price": 39,
            "export": True,
        },
    )
    assert run.status_code == 200
    data = run.json()
    assert data["critique"]["passed"] is True
    assert data["campaign"]["ads"]
    assert data["export"]["json_path"].endswith(".json")
    assert len(data["logs"]) == 5
