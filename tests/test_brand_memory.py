import sqlite3

from models.schemas import BrandKit
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile


def test_save_get_list_delete(tmp_path):
    memory = BrandMemory(tmp_path / "brand_memory.db")
    profile = BrandProfile(
        brand_name="Test Brand",
        tone="warm",
        target_audience="women 25-40",
        forbidden_words=["cheap"],
        visual_style="bright studio",
    )
    memory.save(profile)
    loaded = memory.get("Test Brand")
    assert loaded is not None
    assert loaded.tone == "warm"
    assert loaded.forbidden_words == ["cheap"]
    assert [b.brand_name for b in memory.list()] == ["Test Brand"]

    # Upsert updates in place.
    profile.tone = "bold"
    memory.save(profile)
    assert memory.get("Test Brand").tone == "bold"
    assert len(memory.list()) == 1

    assert memory.delete("Test Brand") is True
    assert memory.get("Test Brand") is None


def test_persistence_across_instances(tmp_path):
    db = tmp_path / "brand_memory.db"
    BrandMemory(db).save(BrandProfile(brand_name="Persisted"))
    assert BrandMemory(db).get("Persisted") is not None


def test_case_insensitive_lookup_and_upsert(tmp_path):
    memory = BrandMemory(tmp_path / "brand_memory.db")
    memory.save(BrandProfile(brand_name="Acme Store", tone="warm"))

    found = memory.get("acme store")
    assert found is not None
    assert found.tone == "warm"

    memory.save(BrandProfile(brand_name="acme store", tone="crisp"))
    assert len(memory.list()) == 1
    updated = memory.get("ACME STORE")
    assert updated is not None
    assert updated.tone == "crisp"


def test_bidirectional_sync_with_campaign_store(tmp_path):
    db = tmp_path / "unified.db"
    memory = BrandMemory(db)
    store = CampaignStore(db)

    # Save via BrandMemory -> readable in CampaignStore and valid for BrandKit(**row)
    memory.save(
        BrandProfile(
            brand_name="Glow Lab",
            tone="clean and clinical",
            target_audience="skincare buyers",
            forbidden_words=["miracle", "cure"],
            visual_style="minimal glass bottle",
            language="en",
        )
    )
    raw = store.get_brand("Glow Lab")
    assert raw is not None
    kit = BrandKit(**raw)
    assert kit.brand_name == "Glow Lab"
    assert kit.forbidden_claims == ["miracle", "cure"]
    assert kit.languages == "en"
    assert any(b["brand_name"] == "Glow Lab" for b in store.list_brands())

    # Save rich BrandKit via CampaignStore -> readable via BrandMemory
    rich_kit = BrandKit(
        brand_name="Desert Roast",
        tone="artisan and warm",
        primary_color="#3A2618",
        secondary_color="#D97706",
        accent_color="#0F766E",
        target_markets=["KSA", "UAE"],
        target_audience="specialty coffee lovers",
        languages="bilingual",
        forbidden_claims=["instant"],
        brand_name_ar="محمصة الصحراء",
        extended_data={"origin": "Riyadh"},
    )
    store.save_brand(rich_kit.model_dump())

    as_profile = memory.get("Desert Roast")
    assert as_profile is not None
    assert as_profile.forbidden_words == ["instant"]
    assert as_profile.language == "bilingual"

    # Partial update via BrandMemory.save() must preserve rich BrandKit fields!
    as_profile.tone = "bold and modern"
    memory.save(as_profile)
    refreshed = store.get_brand("Desert Roast")
    assert refreshed is not None
    assert refreshed["tone"] == "bold and modern"
    assert refreshed["primary_color"] == "#3A2618"
    assert refreshed["target_markets"] == ["KSA", "UAE"]
    assert refreshed["brand_name_ar"] == "محمصة الصحراء"
    assert refreshed["extended_data"] == {"origin": "Riyadh"}

    # Delete via BrandMemory removes from CampaignStore too
    assert memory.delete("Desert Roast") is True
    assert store.get_brand("Desert Roast") is None


def test_brand_kit_and_brand_profile_converters():
    profile = BrandProfile(
        brand_name="Noor Studio",
        tone="editorial",
        target_audience="GCC shoppers",
        forbidden_words=["cheap", "رخيص"],
        visual_style="soft daylight",
        language="ar",
    )
    kit = BrandKit.from_brand_profile(profile)
    assert kit.brand_name == "Noor Studio"
    assert kit.forbidden_claims == ["cheap", "رخيص"]
    assert kit.languages == "ar"
    assert kit.visual_style == "soft daylight"

    round_tripped = kit.to_brand_profile()
    assert isinstance(round_tripped, BrandProfile)
    assert round_tripped == profile

    kit_from_dict = BrandKit.from_brand_profile(profile.to_dict())
    assert kit_from_dict.brand_name == "Noor Studio"
    assert kit_from_dict.forbidden_claims == ["cheap", "رخيص"]


def test_legacy_brand_profiles_migration(tmp_path):
    db = tmp_path / "legacy_profiles.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            """
            CREATE TABLE brand_profiles (
                brand_name TEXT PRIMARY KEY,
                tone TEXT NOT NULL,
                target_audience TEXT NOT NULL,
                forbidden_words TEXT NOT NULL DEFAULT '[]',
                visual_style TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'bilingual',
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            INSERT INTO brand_profiles
                (brand_name, tone, target_audience, forbidden_words, visual_style, language)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("متجر العطور", "فاخر وهادئ", "محبو العطور", '["معجزة", "رخيص"]', "إضاءة دافئة", "ar"),
        )
        conn.commit()
    finally:
        conn.close()

    memory = BrandMemory(db)
    loaded = memory.get("متجر العطور")
    assert loaded is not None
    assert loaded.tone == "فاخر وهادئ"
    assert loaded.forbidden_words == ["معجزة", "رخيص"]
    assert loaded.language == "ar"

    store = CampaignStore(db)
    assert store.get_brand("متجر العطور") is not None

    conn = sqlite3.connect(db)
    try:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='brand_profiles'"
        ).fetchone()
        assert table is None
    finally:
        conn.close()


def test_arabic_brand_names(tmp_path):
    memory = BrandMemory(tmp_path / "arabic.db")
    profile = BrandProfile(
        brand_name="متجر القهوة المختصة",
        tone="ودودة وواثقة",
        target_audience="عشاق القهوة في الخليج",
        forbidden_words=["رخيص", "معجزة"],
        visual_style="تصوير دافئ وعالي التباين",
        language="ar",
    )
    memory.save(profile)
    loaded = memory.get("متجر القهوة المختصة")
    assert loaded is not None
    assert loaded.brand_name == "متجر القهوة المختصة"
    assert loaded.forbidden_words == ["رخيص", "معجزة"]
    assert len(memory.list()) == 1
    assert memory.delete("متجر القهوة المختصة") is True
    assert memory.get("متجر القهوة المختصة") is None
