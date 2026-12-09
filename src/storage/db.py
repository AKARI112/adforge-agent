"""Unified, hardened SQLite persistence for brands, campaigns, variants, audits, and optimizations.

Sync API uses stdlib sqlite3 with explicit connection closing, WAL mode, foreign key cascades,
busy_timeout, and BEGIN IMMEDIATE write transactions. Async API uses aiosqlite.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_HEX3_RE = re.compile(r"^#[0-9A-Fa-f]{3}$")
_VALID_LANGUAGES = frozenset({"en", "ar", "bilingual"})

_BRAND_DEFAULTS: dict[str, Any] = {
    "tone": "friendly and confident",
    "target_audience": "online shoppers",
    "forbidden_claims": [],
    "visual_style": "clean, modern, high-contrast product photography",
    "primary_color": "#111827",
    "secondary_color": "#F59E0B",
    "accent_color": "#2563EB",
    "languages": "bilingual",
    "target_markets": [],
    "website_url": "",
}

_CANONICAL_BRAND_COLUMNS: dict[str, tuple[str, str]] = {
    "tone": ("TEXT", "'friendly and confident'"),
    "target_audience": ("TEXT", "'online shoppers'"),
    "forbidden_claims": ("TEXT", "'[]'"),
    "visual_style": ("TEXT", "'clean, modern, high-contrast product photography'"),
    "primary_color": ("TEXT", "'#111827'"),
    "secondary_color": ("TEXT", "'#F59E0B'"),
    "accent_color": ("TEXT", "'#2563EB'"),
    "languages": ("TEXT", "'bilingual'"),
    "target_markets": ("TEXT", "'[]'"),
    "website_url": ("TEXT", "''"),
    "extended_json": ("TEXT", "'{}'"),
    "created_at": ("TEXT", "''"),
    "updated_at": ("TEXT", "''"),
}

_RESERVED_BRAND_KEYS = frozenset(
    {
        "id",
        "brand_name",
        "tone",
        "target_audience",
        "forbidden_claims",
        "forbidden_words",
        "visual_style",
        "primary_color",
        "secondary_color",
        "accent_color",
        "languages",
        "language",
        "target_markets",
        "website_url",
        "created_at",
        "updated_at",
    }
)

_CREATE_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

_CREATE_BRANDS_SQL = """
CREATE TABLE IF NOT EXISTS brands (
    id TEXT PRIMARY KEY,
    brand_name TEXT NOT NULL UNIQUE,
    tone TEXT NOT NULL DEFAULT 'friendly and confident',
    target_audience TEXT NOT NULL DEFAULT 'online shoppers',
    forbidden_claims TEXT NOT NULL DEFAULT '[]',
    visual_style TEXT NOT NULL DEFAULT 'clean, modern, high-contrast product photography',
    primary_color TEXT NOT NULL DEFAULT '#111827',
    secondary_color TEXT NOT NULL DEFAULT '#F59E0B',
    accent_color TEXT NOT NULL DEFAULT '#2563EB',
    languages TEXT NOT NULL DEFAULT 'bilingual',
    target_markets TEXT NOT NULL DEFAULT '[]',
    website_url TEXT NOT NULL DEFAULT '',
    extended_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

_CREATE_CAMPAIGNS_SQL = """
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    brand_name TEXT NOT NULL DEFAULT '',
    product_name TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

_CREATE_VARIANTS_SQL = """
CREATE TABLE IF NOT EXISTS variants (
    id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL,
    PRIMARY KEY (id, campaign_id),
    FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE
)
"""

_CREATE_CRITIC_AUDITS_SQL = """
CREATE TABLE IF NOT EXISTS critic_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE
)
"""

_CREATE_OPTIMIZATIONS_SQL = """
CREATE TABLE IF NOT EXISTS optimization_rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE
)
"""

_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_brands_name ON brands(brand_name)",
    "CREATE INDEX IF NOT EXISTS idx_brands_name_lower ON brands(LOWER(brand_name))",
    "CREATE INDEX IF NOT EXISTS idx_campaigns_created_at ON campaigns(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_campaigns_brand_name ON campaigns(brand_name)",
    "CREATE INDEX IF NOT EXISTS idx_variants_campaign_id ON variants(campaign_id)",
    "CREATE INDEX IF NOT EXISTS idx_critic_audits_campaign_id ON critic_audits(campaign_id)",
    "CREATE INDEX IF NOT EXISTS idx_optimization_rounds_campaign_id ON optimization_rounds(campaign_id)",
)


def _safe_hex(value: Any, default: str) -> str:
    if not isinstance(value, str):
        return default
    cleaned = value.strip()
    if _HEX3_RE.match(cleaned):
        cleaned = "#" + "".join(ch * 2 for ch in cleaned[1:])
    if _HEX_RE.match(cleaned):
        return cleaned.upper()
    return default


def _safe_lang(value: Any, default: str = "bilingual") -> str:
    text = str(value or "").strip().lower()
    return text if text in _VALID_LANGUAGES else default


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return fallback
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except Exception:
        return fallback


def _to_str_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        parsed = _safe_json_loads(value, [])
        if isinstance(parsed, list):
            return [str(x) for x in parsed if str(x).strip()]
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(x) for x in value if str(x).strip()]
    return []


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_input_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return dict(obj.model_dump())
    if hasattr(obj, "to_dict"):
        return dict(obj.to_dict())
    raise TypeError(f"Expected dict or model with model_dump()/to_dict(), got {type(obj).__name__}")


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _has_campaign_cascade_fk(conn: sqlite3.Connection, table_name: str) -> bool:
    rows = conn.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
    for row in rows:
        if row["table"] == "campaigns" and str(row["on_delete"]).upper() == "CASCADE":
            return True
    return False


class CampaignStore:
    """Unified SQLite store for brands, campaigns, variants, critic audits, and optimizations."""

    def __init__(self, db_path: str | Path = "data/brand_memory.db") -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            if write:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            else:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(_CREATE_MIGRATIONS_SQL)

            applied = {
                int(row["version"])
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }

            if 1 not in applied:
                conn.execute("PRAGMA foreign_keys=OFF;")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    self._apply_migration_v1(conn)
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_migrations (version, name) VALUES (?, ?)",
                        (1, "001_unified_schema_and_fk_cascades"),
                    )
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                finally:
                    conn.execute("PRAGMA foreign_keys=ON;")
            else:
                conn.execute("PRAGMA foreign_keys=ON;")

            if _table_exists(conn, "brand_profiles"):
                conn.execute("BEGIN IMMEDIATE")
                try:
                    self._migrate_legacy_brand_profiles(conn)
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        finally:
            conn.close()

    def _apply_migration_v1(self, conn: sqlite3.Connection) -> None:
        # 1. Campaigns table
        if not _table_exists(conn, "campaigns"):
            conn.execute(_CREATE_CAMPAIGNS_SQL)
        else:
            cols = _table_columns(conn, "campaigns")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE campaigns ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
                conn.execute(
                    "UPDATE campaigns SET updated_at = COALESCE(created_at, datetime('now')) "
                    "WHERE updated_at = ''"
                )

        # 2. Brands table (handle fresh, legacy v0 (id, name, data), or partial canonical)
        if not _table_exists(conn, "brands"):
            conn.execute(_CREATE_BRANDS_SQL)
        else:
            cols = _table_columns(conn, "brands")
            if "brand_name" not in cols:
                legacy_rows = conn.execute(
                    "SELECT id, name, data, created_at FROM brands ORDER BY created_at DESC, rowid DESC"
                ).fetchall()
                conn.execute("ALTER TABLE brands RENAME TO _brands_legacy_v0")
                conn.execute(_CREATE_BRANDS_SQL)
                seen_lower: set[str] = set()
                for row in legacy_rows:
                    parsed = _safe_json_loads(row["data"], {})
                    brand_name = str(parsed.get("brand_name") or row["name"] or "").strip()
                    if not brand_name:
                        continue
                    key = brand_name.lower()
                    if key in seen_lower:
                        continue
                    seen_lower.add(key)
                    brand_id = str(row["id"] or uuid.uuid4().hex[:12])
                    created_at = str(row["created_at"] or "")
                    extended = {k: v for k, v in parsed.items() if k not in _RESERVED_BRAND_KEYS}
                    conn.execute(
                        """
                        INSERT INTO brands (
                            id, brand_name, tone, target_audience, forbidden_claims,
                            visual_style, primary_color, secondary_color, accent_color,
                            languages, target_markets, website_url, extended_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(NULLIF(?, ''), datetime('now')),
                                  COALESCE(NULLIF(?, ''), datetime('now')))
                        """,
                        (
                            brand_id,
                            brand_name,
                            str(parsed.get("tone") or _BRAND_DEFAULTS["tone"]),
                            str(parsed.get("target_audience") or _BRAND_DEFAULTS["target_audience"]),
                            json.dumps(
                                _to_str_list(
                                    parsed.get("forbidden_claims")
                                    if "forbidden_claims" in parsed
                                    else parsed.get("forbidden_words")
                                ),
                                ensure_ascii=False,
                            ),
                            str(parsed.get("visual_style") or _BRAND_DEFAULTS["visual_style"]),
                            _safe_hex(parsed.get("primary_color"), _BRAND_DEFAULTS["primary_color"]),
                            _safe_hex(parsed.get("secondary_color"), _BRAND_DEFAULTS["secondary_color"]),
                            _safe_hex(parsed.get("accent_color"), _BRAND_DEFAULTS["accent_color"]),
                            _safe_lang(parsed.get("languages") or parsed.get("language")),
                            json.dumps(_to_str_list(parsed.get("target_markets")), ensure_ascii=False),
                            str(parsed.get("website_url") or ""),
                            json.dumps(extended, ensure_ascii=False),
                            created_at,
                            created_at,
                        ),
                    )
                conn.execute("DROP TABLE _brands_legacy_v0")
            else:
                for col_name, (col_type, default_sql) in _CANONICAL_BRAND_COLUMNS.items():
                    if col_name not in cols:
                        conn.execute(
                            f"ALTER TABLE brands ADD COLUMN {col_name} {col_type} NOT NULL DEFAULT {default_sql}"
                        )
                if "created_at" not in cols:
                    conn.execute("UPDATE brands SET created_at = datetime('now') WHERE created_at = ''")
                if "updated_at" not in cols:
                    conn.execute(
                        "UPDATE brands SET updated_at = COALESCE(NULLIF(created_at, ''), datetime('now')) "
                        "WHERE updated_at = ''"
                    )

        # 3. Variants table (rebuild if missing FK cascade)
        if not _table_exists(conn, "variants"):
            conn.execute(_CREATE_VARIANTS_SQL)
        elif not _has_campaign_cascade_fk(conn, "variants"):
            conn.execute("ALTER TABLE variants RENAME TO _variants_legacy_v0")
            conn.execute(_CREATE_VARIANTS_SQL)
            conn.execute(
                """
                INSERT OR IGNORE INTO variants (id, campaign_id, platform, data)
                SELECT COALESCE(id, ''), campaign_id, COALESCE(platform, ''), COALESCE(data, '{}')
                FROM _variants_legacy_v0
                WHERE campaign_id IN (SELECT id FROM campaigns)
                """
            )
            conn.execute("DROP TABLE _variants_legacy_v0")

        # 4. Critic audits table (rebuild if missing FK cascade)
        if not _table_exists(conn, "critic_audits"):
            conn.execute(_CREATE_CRITIC_AUDITS_SQL)
        elif not _has_campaign_cascade_fk(conn, "critic_audits"):
            conn.execute("ALTER TABLE critic_audits RENAME TO _critic_audits_legacy_v0")
            conn.execute(_CREATE_CRITIC_AUDITS_SQL)
            conn.execute(
                """
                INSERT INTO critic_audits (id, campaign_id, score, data, created_at)
                SELECT id, campaign_id, COALESCE(score, 0), COALESCE(data, '{}'),
                       COALESCE(created_at, datetime('now'))
                FROM _critic_audits_legacy_v0
                WHERE campaign_id IN (SELECT id FROM campaigns)
                """
            )
            conn.execute("DROP TABLE _critic_audits_legacy_v0")

        # 5. Optimization rounds table (rebuild if missing FK cascade)
        if not _table_exists(conn, "optimization_rounds"):
            conn.execute(_CREATE_OPTIMIZATIONS_SQL)
        elif not _has_campaign_cascade_fk(conn, "optimization_rounds"):
            conn.execute("ALTER TABLE optimization_rounds RENAME TO _optimization_rounds_legacy_v0")
            conn.execute(_CREATE_OPTIMIZATIONS_SQL)
            conn.execute(
                """
                INSERT INTO optimization_rounds (id, campaign_id, data, created_at)
                SELECT id, campaign_id, COALESCE(data, '{}'), COALESCE(created_at, datetime('now'))
                FROM _optimization_rounds_legacy_v0
                WHERE campaign_id IN (SELECT id FROM campaigns)
                """
            )
            conn.execute("DROP TABLE _optimization_rounds_legacy_v0")

        # 6. Indexes
        for stmt in _INDEX_STATEMENTS:
            conn.execute(stmt)

    def _migrate_legacy_brand_profiles(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute("SELECT * FROM brand_profiles").fetchall()
        for row in rows:
            brand_name = str(row["brand_name"] or "").strip()
            if not brand_name:
                continue
            existing = conn.execute(
                "SELECT id FROM brands WHERE brand_name = ? OR LOWER(brand_name) = LOWER(?) LIMIT 1",
                (brand_name, brand_name),
            ).fetchone()
            if existing is not None:
                continue
            forbidden = _to_str_list(row["forbidden_words"])
            updated_at = str(row["updated_at"] or "")
            conn.execute(
                """
                INSERT INTO brands (
                    id, brand_name, tone, target_audience, forbidden_claims,
                    visual_style, primary_color, secondary_color, accent_color,
                    languages, target_markets, website_url, extended_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '', '{}',
                          COALESCE(NULLIF(?, ''), datetime('now')),
                          COALESCE(NULLIF(?, ''), datetime('now')))
                """,
                (
                    uuid.uuid4().hex[:12],
                    brand_name,
                    str(row["tone"] or _BRAND_DEFAULTS["tone"]),
                    str(row["target_audience"] or _BRAND_DEFAULTS["target_audience"]),
                    json.dumps(forbidden, ensure_ascii=False),
                    str(row["visual_style"] or _BRAND_DEFAULTS["visual_style"]),
                    _BRAND_DEFAULTS["primary_color"],
                    _BRAND_DEFAULTS["secondary_color"],
                    _BRAND_DEFAULTS["accent_color"],
                    _safe_lang(row["language"]),
                    updated_at,
                    updated_at,
                ),
            )
        conn.execute("DROP TABLE brand_profiles")

    @staticmethod
    def _row_to_brand_dict(row: sqlite3.Row) -> dict[str, Any]:
        extended = _safe_json_loads(row["extended_json"], {})
        result = dict(extended)
        result.update(
            {
                "id": row["id"],
                "brand_name": row["brand_name"],
                "tone": row["tone"] or _BRAND_DEFAULTS["tone"],
                "target_audience": row["target_audience"] or _BRAND_DEFAULTS["target_audience"],
                "forbidden_claims": _to_str_list(row["forbidden_claims"]),
                "visual_style": row["visual_style"] or _BRAND_DEFAULTS["visual_style"],
                "primary_color": _safe_hex(row["primary_color"], _BRAND_DEFAULTS["primary_color"]),
                "secondary_color": _safe_hex(row["secondary_color"], _BRAND_DEFAULTS["secondary_color"]),
                "accent_color": _safe_hex(row["accent_color"], _BRAND_DEFAULTS["accent_color"]),
                "languages": _safe_lang(row["languages"]),
                "target_markets": _to_str_list(row["target_markets"]),
                "website_url": row["website_url"] or "",
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
        return result

    def save_brand(self, brand: dict[str, Any]) -> str:
        payload = _normalize_input_dict(brand)
        brand_name = str(payload.get("brand_name") or "").strip()
        if not brand_name:
            raise ValueError("brand_name must not be empty")

        with self._connect(write=True) as conn:
            existing: sqlite3.Row | None = None
            incoming_id = str(payload.get("id") or "").strip()
            if incoming_id:
                existing = conn.execute("SELECT * FROM brands WHERE id = ? LIMIT 1", (incoming_id,)).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT * FROM brands WHERE brand_name = ? LIMIT 1",
                    (brand_name,),
                ).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT * FROM brands WHERE LOWER(brand_name) = LOWER(?) LIMIT 1",
                    (brand_name,),
                ).fetchone()

            if existing is not None:
                brand_id = str(existing["id"])
                prev = self._row_to_brand_dict(existing)
                prev_extended = _safe_json_loads(existing["extended_json"], {})
            else:
                brand_id = incoming_id or uuid.uuid4().hex[:12]
                prev = dict(_BRAND_DEFAULTS)
                prev_extended = {}

            def pick_str(key: str) -> str:
                if key in payload and payload[key] is not None:
                    return str(payload[key])
                return str(prev[key])

            def pick_color(key: str) -> str:
                if key in payload and payload[key] is not None:
                    return _safe_hex(payload[key], str(prev[key]))
                return _safe_hex(prev[key], str(_BRAND_DEFAULTS[key]))

            if "forbidden_claims" in payload and payload["forbidden_claims"] is not None:
                forbidden_claims = _to_str_list(payload["forbidden_claims"])
            elif "forbidden_words" in payload and payload["forbidden_words"] is not None:
                forbidden_claims = _to_str_list(payload["forbidden_words"])
            else:
                forbidden_claims = _to_str_list(prev["forbidden_claims"])

            if "languages" in payload and payload["languages"] is not None:
                languages = _safe_lang(payload["languages"], str(prev["languages"]))
            elif "language" in payload and payload["language"] is not None:
                languages = _safe_lang(payload["language"], str(prev["languages"]))
            else:
                languages = _safe_lang(prev["languages"])

            if "target_markets" in payload and payload["target_markets"] is not None:
                target_markets = _to_str_list(payload["target_markets"])
            else:
                target_markets = _to_str_list(prev["target_markets"])

            extended = dict(prev_extended)
            for k, v in payload.items():
                if k not in _RESERVED_BRAND_KEYS:
                    extended[k] = v

            if existing is not None:
                conn.execute(
                    """
                    UPDATE brands SET
                        brand_name = ?,
                        tone = ?,
                        target_audience = ?,
                        forbidden_claims = ?,
                        visual_style = ?,
                        primary_color = ?,
                        secondary_color = ?,
                        accent_color = ?,
                        languages = ?,
                        target_markets = ?,
                        website_url = ?,
                        extended_json = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        brand_name,
                        pick_str("tone"),
                        pick_str("target_audience"),
                        json.dumps(forbidden_claims, ensure_ascii=False),
                        pick_str("visual_style"),
                        pick_color("primary_color"),
                        pick_color("secondary_color"),
                        pick_color("accent_color"),
                        languages,
                        json.dumps(target_markets, ensure_ascii=False),
                        pick_str("website_url"),
                        json.dumps(extended, ensure_ascii=False),
                        brand_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO brands (
                        id, brand_name, tone, target_audience, forbidden_claims,
                        visual_style, primary_color, secondary_color, accent_color,
                        languages, target_markets, website_url, extended_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                    """,
                    (
                        brand_id,
                        brand_name,
                        pick_str("tone"),
                        pick_str("target_audience"),
                        json.dumps(forbidden_claims, ensure_ascii=False),
                        pick_str("visual_style"),
                        pick_color("primary_color"),
                        pick_color("secondary_color"),
                        pick_color("accent_color"),
                        languages,
                        json.dumps(target_markets, ensure_ascii=False),
                        pick_str("website_url"),
                        json.dumps(extended, ensure_ascii=False),
                    ),
                )
        return brand_id

    def get_brand(self, name_or_id: str) -> dict[str, Any] | None:
        key = str(name_or_id or "").strip()
        if not key:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM brands WHERE id = ? OR brand_name = ? LIMIT 1",
                (key, key),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM brands WHERE LOWER(brand_name) = LOWER(?) LIMIT 1",
                    (key,),
                ).fetchone()
        return self._row_to_brand_dict(row) if row is not None else None

    def list_brands(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM brands ORDER BY brand_name ASC").fetchall()
        return [self._row_to_brand_dict(row) for row in rows]

    def delete_brand(self, name_or_id: str) -> bool:
        key = str(name_or_id or "").strip()
        if not key:
            return False
        with self._connect(write=True) as conn:
            cur = conn.execute(
                "DELETE FROM brands WHERE id = ? OR brand_name = ?",
                (key, key),
            )
            if cur.rowcount == 0:
                cur = conn.execute(
                    "DELETE FROM brands WHERE LOWER(brand_name) = LOWER(?)",
                    (key,),
                )
            return cur.rowcount > 0

    def save_campaign(self, plan: dict[str, Any]) -> str:
        plan_dict = _normalize_input_dict(plan)
        campaign_id = str(plan_dict.get("campaign_id") or uuid.uuid4().hex[:12])
        plan_dict["campaign_id"] = campaign_id
        if isinstance(plan, dict):
            plan["campaign_id"] = campaign_id

        brand_name = str((plan_dict.get("brand") or {}).get("brand_name", ""))
        product_name = str((plan_dict.get("product") or {}).get("product_name", ""))
        plan_json = json.dumps(plan_dict, ensure_ascii=False)
        variants = plan_dict.get("variants") or []
        critic = plan_dict.get("critic") or {}

        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO campaigns (id, brand_name, product_name, data, created_at, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    brand_name = excluded.brand_name,
                    product_name = excluded.product_name,
                    data = excluded.data,
                    updated_at = datetime('now')
                """,
                (campaign_id, brand_name, product_name, plan_json),
            )
            conn.execute("DELETE FROM variants WHERE campaign_id = ?", (campaign_id,))
            for variant in variants:
                v_dict = _normalize_input_dict(variant)
                conn.execute(
                    "INSERT OR REPLACE INTO variants (id, campaign_id, platform, data) VALUES (?, ?, ?, ?)",
                    (
                        str(v_dict.get("variant_id", "")),
                        campaign_id,
                        str(v_dict.get("platform", "")),
                        json.dumps(v_dict, ensure_ascii=False),
                    ),
                )
            conn.execute(
                "INSERT INTO critic_audits (campaign_id, score, data) VALUES (?, ?, ?)",
                (
                    campaign_id,
                    int(critic.get("score", 0) or 0),
                    json.dumps(critic, ensure_ascii=False),
                ),
            )
        return campaign_id

    async def asave_campaign(self, plan: dict[str, Any]) -> str:
        import aiosqlite

        plan_dict = _normalize_input_dict(plan)
        campaign_id = str(plan_dict.get("campaign_id") or uuid.uuid4().hex[:12])
        plan_dict["campaign_id"] = campaign_id
        if isinstance(plan, dict):
            plan["campaign_id"] = campaign_id

        brand_name = str((plan_dict.get("brand") or {}).get("brand_name", ""))
        product_name = str((plan_dict.get("product") or {}).get("product_name", ""))
        plan_json = json.dumps(plan_dict, ensure_ascii=False)
        variants = plan_dict.get("variants") or []
        critic = plan_dict.get("critic") or {}

        async with aiosqlite.connect(self.db_path, timeout=5.0, isolation_level=None) as db:
            await db.execute("PRAGMA busy_timeout=5000;")
            await db.execute("PRAGMA foreign_keys=ON;")
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    INSERT INTO campaigns (id, brand_name, product_name, data, created_at, updated_at)
                    VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
                    ON CONFLICT(id) DO UPDATE SET
                        brand_name = excluded.brand_name,
                        product_name = excluded.product_name,
                        data = excluded.data,
                        updated_at = datetime('now')
                    """,
                    (campaign_id, brand_name, product_name, plan_json),
                )
                await db.execute("DELETE FROM variants WHERE campaign_id = ?", (campaign_id,))
                for variant in variants:
                    v_dict = _normalize_input_dict(variant)
                    await db.execute(
                        "INSERT OR REPLACE INTO variants (id, campaign_id, platform, data) VALUES (?, ?, ?, ?)",
                        (
                            str(v_dict.get("variant_id", "")),
                            campaign_id,
                            str(v_dict.get("platform", "")),
                            json.dumps(v_dict, ensure_ascii=False),
                        ),
                    )
                await db.execute(
                    "INSERT INTO critic_audits (campaign_id, score, data) VALUES (?, ?, ?)",
                    (
                        campaign_id,
                        int(critic.get("score", 0) or 0),
                        json.dumps(critic, ensure_ascii=False),
                    ),
                )
                await db.execute("COMMIT")
            except BaseException:
                await db.execute("ROLLBACK")
                raise
        return campaign_id

    def get_campaign(self, campaign_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT data FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
        return json.loads(row["data"]) if row is not None else None

    async def aget_campaign(self, campaign_id: str) -> dict[str, Any] | None:
        import aiosqlite

        async with aiosqlite.connect(self.db_path, timeout=5.0) as db:
            await db.execute("PRAGMA busy_timeout=5000;")
            async with db.execute("SELECT data FROM campaigns WHERE id = ?", (campaign_id,)) as cur:
                row = await cur.fetchone()
        return json.loads(row[0]) if row is not None else None

    def list_campaigns(
        self,
        limit: int = 20,
        offset: int = 0,
        brand_name: str | None = None,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if brand_name is not None and brand_name.strip():
            clauses.append("LOWER(brand_name) = LOWER(?)")
            params.append(brand_name.strip())

        if q is not None and q.strip():
            pattern = f"%{_escape_like(q.strip().lower())}%"
            clauses.append(
                "(LOWER(id) LIKE ? ESCAPE '\\' OR LOWER(brand_name) LIKE ? ESCAPE '\\' "
                "OR LOWER(product_name) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT id, brand_name, product_name, created_at, updated_at FROM campaigns "
            f"{where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        )
        params.extend([max(0, int(limit)), max(0, int(offset))])

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["campaign_id"] = item["id"]
            results.append(item)
        return results

    def delete_campaign(self, campaign_id: str) -> bool:
        with self._connect(write=True) as conn:
            cur = conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
            return cur.rowcount > 0

    def save_audit(self, campaign_id: str, critic: dict[str, Any]) -> int:
        with self._connect(write=True) as conn:
            cur = conn.execute(
                "INSERT INTO critic_audits (campaign_id, score, data) VALUES (?, ?, ?)",
                (
                    campaign_id,
                    int(critic.get("score", 0) or 0),
                    json.dumps(critic, ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid or 0)

    def get_audits(self, campaign_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, campaign_id, score, data, created_at FROM critic_audits "
                "WHERE campaign_id = ? ORDER BY id ASC",
                (campaign_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "campaign_id": row["campaign_id"],
                "score": row["score"],
                "data": json.loads(row["data"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def save_optimization(self, campaign_id: str, data: dict[str, Any]) -> str:
        with self._connect(write=True) as conn:
            cur = conn.execute(
                "INSERT INTO optimization_rounds (campaign_id, data) VALUES (?, ?)",
                (campaign_id, json.dumps(data, ensure_ascii=False)),
            )
            return str(cur.lastrowid)

    def get_optimizations(self, campaign_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, campaign_id, data, created_at FROM optimization_rounds "
                "WHERE campaign_id = ? ORDER BY id ASC",
                (campaign_id,),
            ).fetchall()
        return [
            {
                "id": str(row["id"]),
                "campaign_id": row["campaign_id"],
                "data": json.loads(row["data"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def ping(self) -> bool:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT 1").fetchone()
            return row is not None and row[0] == 1
        except (sqlite3.Error, OSError):
            return False
