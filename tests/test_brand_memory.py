from tools.brand_memory import BrandMemory, BrandProfile


def test_save_get_list_delete(tmp_path):
    memory = BrandMemory(tmp_path / "brand_memory.db")
    profile = BrandProfile(
        brand_name="Noor Beauty",
        tone="warm",
        target_audience="women 25-40",
        forbidden_words=["cheap"],
        visual_style="bright studio",
    )
    memory.save(profile)
    loaded = memory.get("Noor Beauty")
    assert loaded is not None
    assert loaded.tone == "warm"
    assert loaded.forbidden_words == ["cheap"]
    assert [b.brand_name for b in memory.list()] == ["Noor Beauty"]

    # Upsert updates in place.
    profile.tone = "bold"
    memory.save(profile)
    assert memory.get("Noor Beauty").tone == "bold"
    assert len(memory.list()) == 1

    assert memory.delete("Noor Beauty") is True
    assert memory.get("Noor Beauty") is None


def test_persistence_across_instances(tmp_path):
    db = tmp_path / "brand_memory.db"
    BrandMemory(db).save(BrandProfile(brand_name="Persisted"))
    assert BrandMemory(db).get("Persisted") is not None
