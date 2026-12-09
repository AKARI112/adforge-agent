"""brand_memory tool: persist brand profiles in a local SQLite database."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class BrandProfile:
    brand_name: str
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    forbidden_words: list[str] = field(default_factory=list)
    visual_style: str = "clean, modern, high-contrast product photography"
    language: str = "bilingual"  # ar | en | bilingual

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "BrandProfile":
        return cls(
            brand_name=data["brand_name"],
            tone=data.get("tone", "friendly and confident"),
            target_audience=data.get("target_audience", "online shoppers"),
            forbidden_words=list(data.get("forbidden_words", [])),
            visual_style=data.get(
                "visual_style", "clean, modern, high-contrast product photography"
            ),
            language=data.get("language", "bilingual"),
        )


class BrandMemory:
    """SQLite-backed store for brand identity guidelines."""

    def __init__(self, db_path: str | Path = "data/brand_memory.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS brand_profiles (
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

    def save(self, profile: BrandProfile) -> BrandProfile:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO brand_profiles
                    (brand_name, tone, target_audience, forbidden_words, visual_style, language, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(brand_name) DO UPDATE SET
                    tone=excluded.tone,
                    target_audience=excluded.target_audience,
                    forbidden_words=excluded.forbidden_words,
                    visual_style=excluded.visual_style,
                    language=excluded.language,
                    updated_at=datetime('now')
                """,
                (
                    profile.brand_name,
                    profile.tone,
                    profile.target_audience,
                    json.dumps(profile.forbidden_words, ensure_ascii=False),
                    profile.visual_style,
                    profile.language,
                ),
            )
        return profile

    def get(self, brand_name: str) -> BrandProfile | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM brand_profiles WHERE brand_name = ?", (brand_name,)
            ).fetchone()
        return self._row_to_profile(row) if row else None

    def list(self) -> list[BrandProfile]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM brand_profiles ORDER BY brand_name"
            ).fetchall()
        return [self._row_to_profile(r) for r in rows]

    def delete(self, brand_name: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM brand_profiles WHERE brand_name = ?", (brand_name,)
            )
        return cur.rowcount > 0

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> BrandProfile:
        return BrandProfile(
            brand_name=row["brand_name"],
            tone=row["tone"],
            target_audience=row["target_audience"],
            forbidden_words=json.loads(row["forbidden_words"] or "[]"),
            visual_style=row["visual_style"],
            language=row["language"],
        )
