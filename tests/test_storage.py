"""Unit tests for F01 (Settings), F02 (Schemas v2), and F04 (Unified SQLite Storage)."""
from __future__ import annotations

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

import models
from config import Settings
from models.schemas import (
    ABHypothesis,
    AdVariant,
    BrandKit,
    CampaignPlan,
    CriticIssue,
    CriticReport,
    FunnelStageBudget,
    MediaPromptPack,
    MessagingAngle,
    PerformanceMetrics,
    Persona,
    PlatformBudget,
    ProductBrief,
)
from storage.db import CampaignStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sample_plan(campaign_id: str = "camp_1", brand: str = "Acme", product: str = "Lamp", variants=None, score: int = 92):
    if variants is None:
        variants = [
            {"variant_id": "v1", "platform": "meta_feed", "headline": "Brighten your desk"},
            {"variant_id": "v2", "platform": "tiktok", "headline": "Glow in 1 tap"},
        ]
    return {
        "campaign_id": campaign_id,
        "brand": {"brand_name": brand},
        "product": {"product_name": product},
        "variants": variants,
        "critic": {"score": score, "passed": score >= 85},
    }


# ---------------------------------------------------------------------------
# F04: Unified Hardened SQLite Storage
# ---------------------------------------------------------------------------


def test_wal_fk_busy_timeout_and_connection_closure(tmp_path):
    store = CampaignStore(tmp_path / "storage.db")

    with store._connect() as conn:
        journal = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        migrations = conn.execute("SELECT version, name FROM schema_migrations").fetchall()
        captured_conn = conn

    assert str(journal).lower() == "wal"
    assert fk == 1
    assert timeout >= 5000
    assert [(r["version"], r["name"]) for r in migrations] == [(1, "001_unified_schema_and_fk_cascades")]

    # Connection MUST be closed after exiting context manager.
    with pytest.raises(sqlite3.ProgrammingError):
        captured_conn.execute("SELECT 1")

    # Exception inside write transaction must rollback and still close connection.
    with pytest.raises(RuntimeError, match="boom"):
        with store._connect(write=True) as conn:
            conn.execute(
                "INSERT INTO campaigns (id, brand_name, product_name, data) VALUES (?, ?, ?, ?)",
                ("rolled_back", "B", "P", "{}"),
            )
            failed_conn = conn
            raise RuntimeError("boom")

    with pytest.raises(sqlite3.ProgrammingError):
        failed_conn.execute("SELECT 1")
    assert store.get_campaign("rolled_back") is None


def test_legacy_v0_campaign_store_and_brand_profiles_migration(tmp_path):
    db = tmp_path / "legacy_v0.db"
    conn = sqlite3.connect(db)
    try:
        conn.executescript(
            """
            CREATE TABLE brands (id TEXT PRIMARY KEY, name TEXT, data TEXT, created_at TEXT DEFAULT (datetime('now')));
            CREATE TABLE brand_profiles (
                brand_name TEXT PRIMARY KEY,
                tone TEXT NOT NULL,
                target_audience TEXT NOT NULL,
                forbidden_words TEXT NOT NULL DEFAULT '[]',
                visual_style TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'bilingual',
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE campaigns (
                id TEXT PRIMARY KEY, brand_name TEXT, product_name TEXT, data TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE variants (id TEXT, campaign_id TEXT, platform TEXT, data TEXT, PRIMARY KEY (id, campaign_id));
            CREATE TABLE critic_audits (
                id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id TEXT, score INTEGER, data TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE optimization_rounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id TEXT, data TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            """
        )
        conn.execute(
            "INSERT INTO brands (id, name, data) VALUES (?, ?, ?)",
            ("b1", "LegacyBrand", json.dumps({"brand_name": "LegacyBrand", "primary_color": "#123456"})),
        )
        conn.execute(
            "INSERT INTO brand_profiles (brand_name, tone, target_audience, forbidden_words, visual_style, language) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("ProfileOnlyBrand", "warm", "shoppers", '["fake"]', "clean", "en"),
        )
        conn.execute(
            "INSERT INTO campaigns (id, brand_name, product_name, data) VALUES (?, ?, ?, ?)",
            ("c_legacy", "LegacyBrand", "Mug", json.dumps({"campaign_id": "c_legacy", "variants": []})),
        )
        conn.execute(
            "INSERT INTO variants (id, campaign_id, platform, data) VALUES (?, ?, ?, ?)",
            ("v_valid", "c_legacy", "meta_feed", json.dumps({"variant_id": "v_valid"})),
        )
        # Orphan variant referencing nonexistent campaign should be pruned cleanly during FK rebuild.
        conn.execute(
            "INSERT INTO variants (id, campaign_id, platform, data) VALUES (?, ?, ?, ?)",
            ("v_orphan", "missing_campaign", "meta_feed", json.dumps({"variant_id": "v_orphan"})),
        )
        conn.execute(
            "INSERT INTO critic_audits (campaign_id, score, data) VALUES (?, ?, ?)",
            ("c_legacy", 90, json.dumps({"score": 90})),
        )
        conn.execute(
            "INSERT INTO optimization_rounds (campaign_id, data) VALUES (?, ?)",
            ("c_legacy", json.dumps({"summary": {"variants": 1}})),
        )
        conn.commit()
    finally:
        conn.close()

    store = CampaignStore(db)
    assert store.get_brand("LegacyBrand")["primary_color"] == "#123456"
    assert store.get_brand("ProfileOnlyBrand")["forbidden_claims"] == ["fake"]
    assert store.get_campaign("c_legacy") is not None
    assert len(store.get_audits("c_legacy")) == 1
    assert len(store.get_optimizations("c_legacy")) == 1

    # Verify brand_profiles dropped, orphan variant dropped, and FK cascade active!
    with store._connect() as conn:
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='brand_profiles'"
        ).fetchone() is None
        variants = conn.execute("SELECT id FROM variants").fetchall()
        assert [r["id"] for r in variants] == ["v_valid"]

    assert store.delete_campaign("c_legacy") is True
    with store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM variants WHERE campaign_id = 'c_legacy'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM critic_audits WHERE campaign_id = 'c_legacy'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM optimization_rounds WHERE campaign_id = 'c_legacy'").fetchone()[0] == 0


def test_brand_crud_upsert_dedup_and_extended_fields(tmp_path):
    store = CampaignStore(tmp_path / "brands.db")

    with pytest.raises(ValueError, match="brand_name"):
        store.save_brand({"brand_name": "   "})

    bid = store.save_brand(
        {
            "brand_name": "Oasis Skin",
            "brand_name_ar": "واحة البشرة",
            "primary_color": "#abc",
            "voice_dos": ["Be warm"],
            "compliance_rules": ["No medical claims"],
            "extended_data": {"tier": "premium"},
        }
    )
    by_id = store.get_brand(bid)
    by_name = store.get_brand("oasis skin")
    assert by_id is not None and by_name is not None
    assert by_id["id"] == by_name["id"] == bid
    assert by_id["primary_color"] == "#AABBCC"
    assert by_id["brand_name_ar"] == "واحة البشرة"
    assert by_id["voice_dos"] == ["Be warm"]
    assert by_id["compliance_rules"] == ["No medical claims"]
    assert by_id["extended_data"] == {"tier": "premium"}

    # Case-insensitive upsert must preserve id and not duplicate.
    bid2 = store.save_brand({"brand_name": "OASIS SKIN", "tone": "confident"})
    assert bid2 == bid
    assert len(store.list_brands()) == 1
    refreshed = store.get_brand(bid)
    assert refreshed["tone"] == "confident"
    assert refreshed["brand_name_ar"] == "واحة البشرة"

    assert store.delete_brand("oasis skin") is True
    assert store.delete_brand("oasis skin") is False
    assert store.get_brand(bid) is None


def test_campaign_transactional_variant_replace_and_audit_preservation(tmp_path):
    store = CampaignStore(tmp_path / "campaigns.db")

    cid = store.save_campaign(_sample_plan("c1", score=82))
    opt_id = store.save_optimization(cid, {"summary": {"variants": 2}})
    assert opt_id

    # Re-save c1 with updated variants and new critic score.
    updated_plan = _sample_plan(
        "c1",
        variants=[
            {"variant_id": "v2", "platform": "tiktok", "headline": "Updated"},
            {"variant_id": "v3", "platform": "x", "headline": "New X post"},
        ],
        score=95,
    )
    store.save_campaign(updated_plan)

    with store._connect() as conn:
        variant_ids = {
            r["id"] for r in conn.execute("SELECT id FROM variants WHERE campaign_id = ?", (cid,)).fetchall()
        }
    assert variant_ids == {"v2", "v3"}  # stale v1 removed

    # ON CONFLICT DO UPDATE must NOT cascade-delete audit or optimization history!
    audits = store.get_audits(cid)
    assert len(audits) == 2
    assert [a["score"] for a in audits] == [82, 95]

    opts = store.get_optimizations(cid)
    assert len(opts) == 1
    assert opts[0]["id"] == opt_id


def test_campaign_cascade_delete(tmp_path):
    store = CampaignStore(tmp_path / "cascade.db")

    with pytest.raises(sqlite3.IntegrityError):
        store.save_optimization("nonexistent_campaign", {"summary": {}})

    cid = store.save_campaign(_sample_plan("c_del"))
    store.save_optimization(cid, {"round": 1})

    assert store.delete_campaign(cid) is True
    assert store.delete_campaign(cid) is False
    assert store.get_campaign(cid) is None

    with store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM variants WHERE campaign_id = ?", (cid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM critic_audits WHERE campaign_id = ?", (cid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM optimization_rounds WHERE campaign_id = ?", (cid,)).fetchone()[0] == 0


async def test_async_asave_and_aget_campaign_atomic(tmp_path):
    store = CampaignStore(tmp_path / "async.db")
    plan1 = _sample_plan("c_async", score=86)
    cid = await store.asave_campaign(plan1)
    assert cid == "c_async"

    loaded = await store.aget_campaign(cid)
    assert loaded is not None
    assert loaded["campaign_id"] == cid

    with store._connect() as conn:
        v_ids = {r["id"] for r in conn.execute("SELECT id FROM variants WHERE campaign_id = ?", (cid,)).fetchall()}
    assert v_ids == {"v1", "v2"}
    assert len(store.get_audits(cid)) == 1

    plan2 = _sample_plan(
        "c_async",
        variants=[{"variant_id": "v9", "platform": "google_search", "headline": "Search Ad"}],
        score=94,
    )
    await store.asave_campaign(plan2)
    with store._connect() as conn:
        v_ids = {r["id"] for r in conn.execute("SELECT id FROM variants WHERE campaign_id = ?", (cid,)).fetchall()}
    assert v_ids == {"v9"}
    assert [a["score"] for a in store.get_audits(cid)] == [86, 94]


def test_list_campaigns_pagination_filter_and_search(tmp_path):
    store = CampaignStore(tmp_path / "list.db")
    store.save_campaign(_sample_plan("c1", brand="Alpha", product="Tea 50% Off"))
    store.save_campaign(_sample_plan("c2", brand="Alpha", product="Coffee_Mug"))
    store.save_campaign(_sample_plan("c3", brand="Beta", product="قهوة عربية"))
    store.save_campaign(_sample_plan("c4", brand="Beta", product="Travel Flask"))
    store.save_campaign(_sample_plan("c5", brand="Alpha", product="Kettle"))

    page1 = store.list_campaigns(limit=2, offset=0)
    page2 = store.list_campaigns(limit=2, offset=2)
    assert [r["id"] for r in page1] == ["c5", "c4"]
    assert [r["id"] for r in page2] == ["c3", "c2"]

    beta_only = store.list_campaigns(brand_name="beta")
    assert [r["id"] for r in beta_only] == ["c4", "c3"]

    # Escaped '%' wildcard should match literal '50%', not every row.
    percent_hits = store.list_campaigns(q="50%")
    assert [r["id"] for r in percent_hits] == ["c1"]

    # Escaped '_' wildcard should match literal '_'.
    underscore_hits = store.list_campaigns(q="Coffee_")
    assert [r["id"] for r in underscore_hits] == ["c2"]

    # Arabic substring search.
    arabic_hits = store.list_campaigns(q="قهوة")
    assert [r["id"] for r in arabic_hits] == ["c3"]


def test_ping_and_unwritable_path(tmp_path):
    store = CampaignStore(tmp_path / "ping.db")
    assert store.ping() is True

    store.db_path = tmp_path  # pointing sqlite3.connect to a directory triggers OperationalError
    assert store.ping() is False


def test_concurrent_threaded_read_write_stress(tmp_path):
    store = CampaignStore(tmp_path / "stress.db")

    def worker(tid: int) -> None:
        for i in range(20):
            store.save_brand({"brand_name": f"Brand-{tid}-{i}", "tone": "bold"})
            store.save_campaign(_sample_plan(f"c-{tid}-{i}", brand=f"Brand-{tid}-{i}", product=f"Prod-{i}"))
            assert store.get_brand(f"Brand-{tid}-{i}") is not None
            store.list_campaigns(limit=5)

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(worker, tid) for tid in range(10)]
        for fut in futures:
            fut.result()

    assert len(store.list_brands()) == 200
    assert len(store.list_campaigns(limit=500)) == 200


def test_conftest_isolation_no_repo_db_pollution(tmp_path):
    assert Path(os.environ["BRAND_MEMORY_DB"]).resolve().parent == tmp_path.resolve()
    assert Path(os.environ["ADFORGE_DB_PATH"]).resolve().parent == tmp_path.resolve()
    assert Path(os.environ["OUTPUTS_DIR"]).resolve().parent == tmp_path.resolve()
    assert Path(os.environ["BRAND_MEMORY_DB"]).resolve() != (REPO_ROOT / "data" / "brand_memory.db").resolve()


# ---------------------------------------------------------------------------
# F01: Settings & Env Parity
# ---------------------------------------------------------------------------


def test_settings_env_aliases_and_defaults(monkeypatch):
    for key in (
        "LLM_PROVIDER",
        "ADFORGE_PROVIDER",
        "BRAND_MEMORY_DB",
        "ADFORGE_DB_PATH",
        "PORT",
        "CORS_ORIGINS",
        "LLM_FALLBACK_PROVIDER",
        "OUTPUTS_DIR",
        "HOST",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("ADFORGE_DB_PATH", "/tmp/alias.db")
    monkeypatch.setenv("ADFORGE_PROVIDER", "OLLAMA")
    monkeypatch.setenv("PORT", "   ")
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example.com, https://b.example.com , ")

    s = Settings.from_env()
    assert s.brand_memory_db == "/tmp/alias.db"
    assert s.llm_provider == "ollama"
    assert s.port == 8000
    assert s.cors_origins == ("https://a.example.com", "https://b.example.com")

    # BRAND_MEMORY_DB and LLM_PROVIDER take precedence over aliases.
    monkeypatch.setenv("BRAND_MEMORY_DB", "/tmp/primary.db")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    s2 = Settings.from_env()
    assert s2.brand_memory_db == "/tmp/primary.db"
    assert s2.llm_provider == "mock"


def test_settings_operational_and_security_env_vars(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "45.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "4")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "NONE")
    monkeypatch.setenv("LLM_MAX_TOKENS", "8192")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.25")
    monkeypatch.setenv("CRITIC_PASS_THRESHOLD", "90")
    monkeypatch.setenv("ADFORGE_API_KEY", "secret-token-123")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "65536")

    s = Settings.from_env()
    assert s.llm_timeout_seconds == 45.5
    assert s.llm_max_retries == 4
    assert s.llm_fallback_provider == "none"
    assert s.llm_max_tokens == 8192
    assert s.llm_temperature == 0.25
    assert s.critic_pass_threshold == 90
    assert s.api_key == "secret-token-123"
    assert s.max_upload_bytes == 65536


@pytest.mark.parametrize(
    ("env_var", "bad_val"),
    [
        ("PORT", "abc"),
        ("PORT", "0"),
        ("PORT", "70000"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "-5"),
        ("LLM_TIMEOUT_SECONDS", "nan"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_RETRIES", "11"),
        ("LLM_MAX_TOKENS", "0"),
        ("LLM_TEMPERATURE", "2.5"),
        ("CRITIC_PASS_THRESHOLD", "101"),
        ("MAX_UPLOAD_BYTES", "0"),
    ],
)
def test_settings_invalid_env_raises(monkeypatch, env_var, bad_val):
    monkeypatch.setenv(env_var, bad_val)
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_direct_init_validation():
    with pytest.raises(ValueError):
        Settings(port=0)
    with pytest.raises(ValueError):
        Settings(llm_timeout_seconds=float("nan"))
    with pytest.raises(ValueError):
        Settings(critic_pass_threshold=150)


# ---------------------------------------------------------------------------
# F02: Unified Bilingual Schemas (v2)
# ---------------------------------------------------------------------------


def test_brandkit_from_real_bilingual_template():
    template_path = REPO_ROOT / "examples" / "brand_kit_bilingual.json"
    raw = json.loads(template_path.read_text(encoding="utf-8"))
    kit = BrandKit.from_template_dict(raw)

    # INV-2 placeholders preserved; placeholder colors & currency safely fall back.
    assert "(اسم متجرك)" in kit.brand_name
    assert kit.brand_name_ar == "(اسم متجرك بالعربية)"
    assert kit.brand_name_en == "(Your store name in English)"
    assert kit.primary_color == "#111827"
    assert kit.secondary_color == "#F59E0B"
    assert kit.accent_color == "#2563EB"
    assert kit.default_currency == "USD"
    assert len(kit.brand_values) >= 6
    assert len(kit.voice_dos) >= 4
    assert len(kit.voice_donts) >= 4
    assert len(kit.example_phrases_en) >= 1
    assert len(kit.example_phrases_ar) >= 1
    assert len(kit.compliance_rules) >= 4
    assert len(kit.target_markets) == 2
    assert "messaging" in kit.extended_data
    assert "channels" in kit.extended_data
    assert "operations" in kit.extended_data

    # Real 3-letter currency and valid colors in nested template are picked up cleanly.
    customized = json.loads(json.dumps(raw))
    customized["visual_identity"]["colors"]["primary"] = "#0f172a"
    customized["visual_identity"]["colors"]["secondary"] = "#f59"
    customized["operations"]["currency"] = "sar"
    customized["identity"]["market_en"] = "KSA, UAE"
    kit2 = BrandKit.from_template_dict(customized)
    assert kit2.primary_color == "#0F172A"
    assert kit2.secondary_color == "#FF5599"
    assert kit2.default_currency == "SAR"
    assert "KSA" in kit2.target_markets and "UAE" in kit2.target_markets


def test_brandkit_hex_normalization_and_validation():
    kit = BrandKit(primary_color="#abc", secondary_color=" #f5a ", accent_color="#1234ef")
    assert kit.primary_color == "#AABBCC"
    assert kit.secondary_color == "#FF55AA"
    assert kit.accent_color == "#1234EF"

    with pytest.raises(ValidationError):
        BrandKit(primary_color="not-hex")

    with pytest.raises(ValidationError):
        BrandKit(website_url="javascript:alert(1)")

    kit_with_url = BrandKit(website_url="store.example.com")
    assert kit_with_url.website_url == "https://store.example.com"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "//evil.example.com/path",
        "not-a-domain",
        "https://example.com/has space",
    ],
)
def test_product_brief_rejects_unsafe_urls(bad_url):
    with pytest.raises(ValidationError):
        ProductBrief(product_name="Lamp", landing_page_url=bad_url)


def test_product_brief_valid_urls_and_numeric_bounds():
    brief = ProductBrief(
        product_name="Lamp",
        price=99.0,
        discount_percent=20,
        monthly_budget=1500.0,
        landing_page_url="example.com/p",
        category="home",
        target_cpa=15.0,
        target_roas=3.5,
        guarantee="30-day return",
        shipping_offer="Free express shipping",
        social_proof="4.9/5 from 2,000 buyers",
    )
    assert brief.landing_page_url == "https://example.com/p"

    with pytest.raises(ValidationError):
        ProductBrief(price=-1.0)
    with pytest.raises(ValidationError):
        ProductBrief(discount_percent=96.0)
    with pytest.raises(ValidationError):
        ProductBrief(monthly_budget=-10.0)


def test_typed_submodels_and_legacy_campaign_plan_compatibility():
    # Platform includes "x".
    v_x = AdVariant(
        variant_id="x_en_1",
        platform="x",
        headline="Ship faster today",
        media_prompt=MediaPromptPack(image_prompt={"style": "clean"}, language="en"),
        funnel_stage="BOF",
        hashtags=["#launch"],
    )
    assert v_x.platform == "x"

    # ABHypothesis symmetrically syncs legacy keys (test/a/b/metric) and v2 keys.
    h_legacy = ABHypothesis(test="hook", a="Pain", b="Offer", metric="ROAS")
    assert h_legacy.variable == "hook"
    assert h_legacy.variant_a == "Pain"
    assert h_legacy.variant_b == "Offer"
    assert h_legacy.primary_metric == "ROAS"

    h_v2 = ABHypothesis(variable="cta", variant_a="Buy", variant_b="Shop", primary_metric="CPA")
    assert h_v2.test == "cta"
    assert h_v2.a == "Buy"
    assert h_v2.b == "Shop"
    assert h_v2.metric == "CPA"

    # CampaignPlan validates both legacy strategist dicts and typed v2 objects.
    plan = CampaignPlan(
        personas=[{"name": "Primary", "description": "Buyers", "markets": ["KSA"], "objective": "conversions"}],
        angles=[{"angle": "offer", "message_en": "Save 20%", "message_ar": "وفر 20%"}],
        ab_hypotheses=[{"test": "hook", "a": "A", "b": "B", "metric": "CTR"}],
        funnel_budget_split={"TOF": {"percent": 50, "amount": 750.0}},
        variants=[v_x],
        critic=CriticReport(
            score=92,
            passed=True,
            issues=[CriticIssue(severity="warning", category="length", variant_id="x_en_1", message="Tight")],
            variant_scores={"x_en_1": 92},
            rubric={"compliance": 100},
            blockers_count=0,
        ),
        platform_budget_split=[PlatformBudget(platform="x", percent=100.0, monthly_amount=1500.0, daily_amount=50.0)],
    )
    dumped = plan.model_dump()
    assert dumped["schema_version"] == "2.0"
    assert dumped["funnel_budget_split"]["TOF"]["percent"] == 50
    assert dumped["ab_hypotheses"][0]["test"] == "hook"
    assert dumped["ab_hypotheses"][0]["variable"] == "hook"
    assert isinstance(plan.personas[0], Persona)
    assert isinstance(plan.angles[0], MessagingAngle)
    assert isinstance(plan.funnel_budget_split["TOF"], FunnelStageBudget)

    # Package re-exports check.
    for sym in (
        "Platform",
        "Persona",
        "MessagingAngle",
        "ABHypothesis",
        "FunnelStageBudget",
        "PlatformBudget",
        "MediaPromptPack",
        "CriticIssue",
    ):
        assert hasattr(models, sym)


def test_performance_metrics_compute_and_validation():
    # Winner -> scale
    winner = PerformanceMetrics(
        variant_id="w", impressions=10000, clicks=300, spend=100, conversions=20, revenue=600
    ).compute()
    assert winner.classification == "winner"
    assert winner.action == "scale"
    assert winner.sample_sufficient is True
    assert winner.ctr == 0.03
    assert winner.cvr == round(20 / 300, 6)
    assert winner.cpm == 10.0
    assert winner.aov == 30.0

    # High-ROAS search winner (roas >= 3.75 with ctr >= 0.01)
    search_winner = PerformanceMetrics(
        variant_id="sw", impressions=5000, clicks=75, spend=100, conversions=10, revenue=500
    ).compute()
    assert search_winner.classification == "winner"
    assert search_winner.action == "scale"

    # Fatigued -> refresh
    fatigued = PerformanceMetrics(
        variant_id="f", impressions=20000, clicks=100, spend=100, conversions=2, revenue=50
    ).compute()
    assert fatigued.classification == "fatigued"
    assert fatigued.action == "refresh"

    # Low sample -> learning / gather_data
    learning = PerformanceMetrics(
        variant_id="l", impressions=120, clicks=4, spend=5, conversions=0, revenue=0
    ).compute()
    assert learning.sample_sufficient is False
    assert learning.classification == "learning"
    assert learning.action == "gather_data"

    # Underperforming hold vs pause
    hold = PerformanceMetrics(
        variant_id="h", impressions=2000, clicks=40, spend=100, conversions=5, revenue=240
    ).compute()
    assert hold.classification == "underperforming"
    assert hold.action == "hold"

    pause = PerformanceMetrics(
        variant_id="p", impressions=2000, clicks=25, spend=100, conversions=1, revenue=30
    ).compute()
    assert pause.classification == "underperforming"
    assert pause.action == "pause"

    # Attribution skew clamps CTR at 1.0
    skewed = PerformanceMetrics(variant_id="s", impressions=10, clicks=25, spend=10).compute()
    assert skewed.ctr == 1.0

    # Negative values rejected
    with pytest.raises(ValidationError):
        PerformanceMetrics(variant_id="neg", impressions=-1)
    with pytest.raises(ValidationError):
        PerformanceMetrics(variant_id="neg2", spend=-5.0)
