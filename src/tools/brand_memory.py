"""brand_memory tool: backward-compatible BrandProfile adapter over CampaignStore."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from storage.db import CampaignStore


@dataclass
class BrandProfile:
    brand_name: str
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    forbidden_words: list[str] = field(default_factory=list)
    visual_style: str = "clean, modern, high-contrast product photography"
    language: str = "bilingual"  # ar | en | bilingual

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BrandProfile":
        forbidden = data.get("forbidden_words")
        if forbidden is None:
            forbidden = data.get("forbidden_claims", [])
        language = data.get("language") or data.get("languages") or "bilingual"
        return cls(
            brand_name=data["brand_name"],
            tone=data.get("tone", "friendly and confident"),
            target_audience=data.get("target_audience", "online shoppers"),
            forbidden_words=list(forbidden or []),
            visual_style=data.get(
                "visual_style", "clean, modern, high-contrast product photography"
            ),
            language=language,
        )


class BrandMemory:
    """SQLite-backed store for brand identity guidelines backed by unified CampaignStore."""

    def __init__(self, db_path: str | Path = "data/brand_memory.db") -> None:
        self.db_path = Path(db_path)
        self._store = CampaignStore(self.db_path)

    def save(self, profile: BrandProfile) -> BrandProfile:
        self._store.save_brand(
            {
                "brand_name": profile.brand_name,
                "tone": profile.tone,
                "target_audience": profile.target_audience,
                "forbidden_claims": list(profile.forbidden_words),
                "visual_style": profile.visual_style,
                "languages": profile.language,
            }
        )
        return profile

    def get(self, brand_name: str) -> BrandProfile | None:
        row = self._store.get_brand(brand_name)
        return BrandProfile.from_dict(row) if row is not None else None

    def list(self) -> list[BrandProfile]:
        return [BrandProfile.from_dict(row) for row in self._store.list_brands()]

    def delete(self, brand_name: str) -> bool:
        return self._store.delete_brand(brand_name)
