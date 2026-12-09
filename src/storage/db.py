"""SQLite persistence for brands, campaigns, variants, audits, optimizations.

Sync API uses stdlib sqlite3; async API uses aiosqlite. Brand memory
(tools.brand_memory) keeps working on the same database file.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS brands (
    id TEXT PRIMARY KEY, name TEXT, data TEXT, created_at TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY, brand_name TEXT, product_name TEXT, data TEXT,
    created_at TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS variants (
    id TEXT, campaign_id TEXT, platform TEXT, data TEXT,
    PRIMARY KEY (id, campaign_id));
CREATE TABLE IF NOT EXISTS critic_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id TEXT, score INTEGER, data TEXT,
    created_at TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS optimization_rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id TEXT, data TEXT,
    created_at TEXT DEFAULT (datetime('now')));
"""


class CampaignStore:
    def __init__(self, db_path: str | Path = "data/brand_memory.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def save_brand(self, brand: dict) -> str:
        brand_id = uuid.uuid4().hex[:12]
        with self._connect() as conn:
            conn.execute("INSERT INTO brands (id, name, data) VALUES (?, ?, ?)",
                         (brand_id, brand.get("brand_name", ""),
                          json.dumps(brand, ensure_ascii=False)))
        return brand_id

    def get_brand(self, brand_id_or_name: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT data FROM brands WHERE id = ? OR name = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (brand_id_or_name, brand_id_or_name)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_campaign(self, plan: dict) -> str:
        campaign_id = plan.get("campaign_id") or uuid.uuid4().hex[:12]
        plan["campaign_id"] = campaign_id
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO campaigns (id, brand_name, product_name, data) "
                "VALUES (?, ?, ?, ?)",
                (campaign_id, (plan.get("brand") or {}).get("brand_name", ""),
                 (plan.get("product") or {}).get("product_name", ""),
                 json.dumps(plan, ensure_ascii=False)))
            for v in plan.get("variants", []):
                conn.execute(
                    "INSERT OR REPLACE INTO variants (id, campaign_id, platform, data) "
                    "VALUES (?, ?, ?, ?)",
                    (v.get("variant_id", ""), campaign_id, v.get("platform", ""),
                     json.dumps(v, ensure_ascii=False)))
            critic = plan.get("critic") or {}
            conn.execute(
                "INSERT INTO critic_audits (campaign_id, score, data) VALUES (?, ?, ?)",
                (campaign_id, critic.get("score", 0),
                 json.dumps(critic, ensure_ascii=False)))
        return campaign_id

    def get_campaign(self, campaign_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT data FROM campaigns WHERE id = ?",
                               (campaign_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def list_campaigns(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, brand_name, product_name, created_at FROM campaigns "
                "ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def save_optimization(self, campaign_id: str, data: dict) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO optimization_rounds (campaign_id, data) VALUES (?, ?)",
                (campaign_id, json.dumps(data, ensure_ascii=False)))

    async def asave_campaign(self, plan: dict) -> str:
        import aiosqlite

        campaign_id = plan.get("campaign_id") or uuid.uuid4().hex[:12]
        plan["campaign_id"] = campaign_id
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA)
            await db.execute(
                "INSERT OR REPLACE INTO campaigns (id, brand_name, product_name, data) "
                "VALUES (?, ?, ?, ?)",
                (campaign_id, (plan.get("brand") or {}).get("brand_name", ""),
                 (plan.get("product") or {}).get("product_name", ""),
                 json.dumps(plan, ensure_ascii=False)))
            await db.commit()
        return campaign_id

    async def aget_campaign(self, campaign_id: str) -> dict | None:
        import aiosqlite

        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT data FROM campaigns WHERE id = ?",
                                  (campaign_id,)) as cur:
                row = await cur.fetchone()
        return json.loads(row[0]) if row else None
