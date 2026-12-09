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
