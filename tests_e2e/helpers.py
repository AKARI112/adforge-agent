"""Pure-stdlib collection-safe helpers for the AdForge E2E test suite.

This module intentionally avoids importing any third-party packages or `src/`
modules at import time so pytest collection always succeeds with zero side
effects while implementation milestones run in parallel.
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import inspect
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
EXAMPLES_DIR = REPO_ROOT / "examples"

ALL_PLATFORMS: tuple[str, ...] = (
    "meta_feed",
    "meta_reels",
    "tiktok",
    "snapchat",
    "google_search",
    "x",
)
ALL_SVG_TEMPLATES: tuple[str, ...] = (
    "bold_gradient",
    "editorial_split",
    "offer_spotlight",
    "minimal_card",
)
ALL_SVG_SIZES: tuple[str, ...] = ("square", "story", "landscape")

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_FORMULA_PREFIX_RE = re.compile(r"^[\t\r\n]*\s*[=+\-@]")


def ensure_src_on_path() -> None:
    """Ensure REPO_ROOT and SRC_DIR are available on sys.path."""
    for entry in (str(REPO_ROOT), str(SRC_DIR)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def import_public(module_name: str) -> ModuleType:
    """Lazily import a public src module; fail with AssertionError if missing."""
    ensure_src_on_path()
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name or (exc.name and module_name.startswith(f"{exc.name}.")):
            raise AssertionError(f"Missing public contract module '{module_name}': {exc}") from exc
        raise


def require_attr(module_name: str, attr_name: str) -> Any:
    """Lazily resolve a public contract symbol without failing pytest collection."""
    mod = import_public(module_name)
    if not hasattr(mod, attr_name):
        raise AssertionError(f"Missing public contract symbol '{module_name}.{attr_name}'")
    return getattr(mod, attr_name)


def parse_cli_json(stdout: str) -> Any:
    """Strip ANSI escape codes and parse JSON payload emitted by CLI commands."""
    clean = _ANSI_RE.sub("", stdout).strip()
    if not clean:
        raise AssertionError("CLI stdout was empty; expected JSON output.")
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        candidates: list[tuple[int, str, str]] = []
        for opener, closer in (("{", "}"), ("[", "]")):
            idx = clean.find(opener)
            if idx != -1:
                candidates.append((idx, opener, closer))
        candidates.sort(key=lambda item: item[0])
        for start, _, closer in candidates:
            end = clean.rfind(closer)
            if end > start:
                try:
                    return json.loads(clean[start : end + 1])
                except json.JSONDecodeError:
                    continue
        raise AssertionError(f"Failed to parse JSON from CLI stdout:\n{clean[:500]}")


def _extract_manifest_checksums(manifest: Any) -> dict[str, str]:
    """Normalize supported manifest.json layouts into {filename: sha256_hex}."""
    checksums: dict[str, str] = {}
    if isinstance(manifest, dict):
        files_node = manifest.get("files") or manifest.get("checksums") or manifest.get("artifacts")
        if isinstance(files_node, dict):
            for fname, val in files_node.items():
                if isinstance(val, str):
                    checksums[str(fname)] = val
                elif isinstance(val, dict):
                    digest = val.get("sha256") or val.get("checksum") or val.get("hash")
                    if isinstance(digest, str):
                        checksums[str(fname)] = digest
        elif isinstance(files_node, list):
            for entry in files_node:
                if not isinstance(entry, dict):
                    continue
                fname = entry.get("path") or entry.get("file") or entry.get("name") or entry.get("filename")
                digest = entry.get("sha256") or entry.get("checksum") or entry.get("hash")
                if isinstance(fname, str) and isinstance(digest, str):
                    checksums[fname] = digest
        else:
            for k, v in manifest.items():
                if isinstance(v, str) and _SHA256_RE.match(v):
                    checksums[str(k)] = v
    elif isinstance(manifest, list):
        for entry in manifest:
            if isinstance(entry, dict):
                fname = entry.get("path") or entry.get("file") or entry.get("name")
                digest = entry.get("sha256") or entry.get("checksum") or entry.get("hash")
                if isinstance(fname, str) and isinstance(digest, str):
                    checksums[fname] = digest
    return checksums


def verify_zip_manifest(zip_bytes: bytes) -> tuple[list[str], dict[str, str]]:
    """Open ZIP bytes, parse manifest.json, and verify every SHA-256 digest."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = zf.namelist()
        assert "manifest.json" in names, f"ZIP missing manifest.json; members={names}"
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        checksums = _extract_manifest_checksums(manifest)
        assert checksums, f"manifest.json contained no SHA-256 file checksums: {manifest}"
        for member, expected in checksums.items():
            assert member in names, f"manifest.json references missing ZIP member '{member}'"
            assert _SHA256_RE.match(expected), f"Invalid SHA-256 hex for '{member}': {expected!r}"
            actual = hashlib.sha256(zf.read(member)).hexdigest()
            assert actual.lower() == expected.lower(), (
                f"SHA-256 mismatch for '{member}': expected {expected}, got {actual}"
            )
    return names, checksums


def assert_csv_formula_safe(
    raw_csv: str,
    dangerous_markers: Sequence[str] = (),
    *,
    require_bom: bool = True,
) -> list[list[str]]:
    """Verify UTF-8 BOM (optional) and spreadsheet formula neutralization across CSV cells."""
    if require_bom:
        assert raw_csv.startswith("\ufeff"), "CSV must start with UTF-8 BOM (\\ufeff) for Excel Arabic compatibility"
    body = raw_csv.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(body)))
    assert len(rows) >= 2, f"Expected header + at least 1 data row in CSV, got {len(rows)} rows"

    data_rows = rows[1:]
    matched_markers: set[str] = set()
    for r_idx, row in enumerate(data_rows, start=1):
        for c_idx, cell in enumerate(row):
            if not cell:
                continue
            for marker in dangerous_markers:
                if marker and marker in cell:
                    matched_markers.add(marker)
                    assert cell.startswith("'"), (
                        f"Cell [{r_idx},{c_idx}] carrying marker {marker!r} is NOT neutralized with leading quote: {cell!r}"
                    )
            if cell[0] in ("=", "@", "\t", "\r") or _FORMULA_PREFIX_RE.match(cell):
                # Allow signed pure numbers like -10 only if no marker matched; reject formula expressions.
                if not re.fullmatch(r"-\d+(\.\d+)?", cell):
                    raise AssertionError(
                        f"Unescaped spreadsheet formula cell at [{r_idx},{c_idx}]: {cell!r}"
                    )
    return rows


def parse_svg_xml(svg_text: str) -> ET.Element:
    """Parse SVG text strictly as XML and verify the root element is <svg>."""
    assert isinstance(svg_text, str) and svg_text.strip(), "SVG content must be a non-empty string"
    root = ET.fromstring(svg_text)
    assert root.tag.endswith("svg"), f"Expected <svg> root tag, got {root.tag!r}"
    return root


def inspect_create_app_kwargs(
    create_app: Callable[..., Any],
    settings: Any,
    db_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Build kwargs accepted by create_app's signature without passing unsupported args."""
    sig = inspect.signature(create_app)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    candidate = {
        "settings": settings,
        "db_path": db_path,
        "output_dir": output_dir,
    }
    if accepts_var_kw:
        return candidate
    return {k: v for k, v in candidate.items() if k in params}


def has_arabic(text: str) -> bool:
    """Return True if text contains any Arabic Unicode block character."""
    return bool(_ARABIC_RE.search(text or ""))


def parse_sse_events(body: str) -> list[dict[str, Any]]:
    """Parse Server-Sent Events (SSE) payload into a list of {event, data, json} dicts."""
    events: list[dict[str, Any]] = []
    cur_event: str | None = None
    cur_data: list[str] = []

    def _flush() -> None:
        nonlocal cur_event, cur_data
        if cur_event is None and not cur_data:
            return
        raw_data = "\n".join(cur_data).strip()
        parsed: Any = None
        if raw_data:
            try:
                parsed = json.loads(raw_data)
            except json.JSONDecodeError:
                parsed = None
        events.append({"event": cur_event or "message", "data": raw_data, "json": parsed})
        cur_event = None
        cur_data = []

    for line in body.splitlines():
        if not line.strip():
            _flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            cur_data.append(line.split(":", 1)[1].strip())
    _flush()
    return events


def check_svg_landscape_no_overlap(svg_text: str, canvas_height: float = 628.0) -> None:
    """Verify landscape SVG text and CTA rect coordinates stay in-bounds without vertical collision."""
    root = parse_svg_xml(svg_text)
    height_attr = root.attrib.get("height", "")
    if height_attr:
        numeric_h = float(re.sub(r"[^0-9.]", "", height_attr))
        assert numeric_h == canvas_height, f"Expected landscape height {canvas_height}, got {numeric_h}"

    text_blocks: list[tuple[str, float, float]] = []
    cta_rects: list[tuple[float, float]] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "text":
            y_str = elem.attrib.get("y")
            if y_str is None:
                continue
            y_top = float(y_str)
            font_size = float(re.sub(r"[^0-9.]", "", elem.attrib.get("font-size", "24")) or 24.0)
            tspans = [child for child in elem if child.tag.split("}")[-1] == "tspan"]
            dy_total = 0.0
            for idx, tsp in enumerate(tspans):
                dy_raw = tsp.attrib.get("dy")
                if dy_raw is not None:
                    dy_val = float(re.sub(r"[^0-9.-]", "", dy_raw) or 0.0)
                    if idx > 0 or dy_val > 0:
                        dy_total += dy_val
            y_bottom = y_top + dy_total
            full_text = "".join(elem.itertext()).strip()
            assert 0.0 <= y_top <= canvas_height, f"Text {full_text!r} y_top={y_top} outside [0, {canvas_height}]"
            assert 0.0 <= y_bottom <= canvas_height, (
                f"Text {full_text!r} y_bottom={y_bottom} outside [0, {canvas_height}]"
            )
            if full_text:
                text_blocks.append((full_text, y_top - font_size * 0.75, y_bottom))
        elif tag == "rect":
            y_str = elem.attrib.get("y")
            h_str = elem.attrib.get("height")
            w_str = elem.attrib.get("width")
            if y_str is None or h_str is None or w_str is None:
                continue
            y_val = float(y_str)
            h_val = float(h_str)
            w_val = float(w_str)
            # Exclude full-canvas background rects; identify CTA/pill-sized rects.
            if h_val < canvas_height * 0.5 and w_val < 900.0 and y_val > canvas_height * 0.55:
                assert 0.0 <= y_val and (y_val + h_val) <= canvas_height + 1.0, (
                    f"Rect y={y_val}..{y_val + h_val} exceeds canvas height {canvas_height}"
                )
                cta_rects.append((y_val, y_val + h_val))

    assert text_blocks, "Expected at least one <text> element in rendered landscape SVG"
    if cta_rects:
        cta_top = min(r[0] for r in cta_rects)
        for text_content, top_y, bottom_y in text_blocks:
            # Skip CTA label text itself, which intentionally sits inside the CTA button rect.
            if top_y >= cta_top - 4.0:
                continue
            assert bottom_y <= cta_top + 6.0, (
                f"Text block {text_content!r} (bottom_y={bottom_y}) overlaps CTA rect top (cta_top={cta_top})"
            )


def build_six_platform_plan_dict(
    *,
    campaign_id: str = "camp_sec_01",
    brand_name: str = "Test Studio Brand",
    product_name: str = "Test Smart Lamp",
    offer: str = "20% OFF",
    headline: str = "Smart Desk Lamp",
    primary_text: str = "Bright flicker-free lighting for focused work.",
    description: str = "Fast delivery and 30-day returns.",
    hook: str = "Upgrade your desk setup today",
    cta: str = "Shop Now",
    language: str = "en",
    tone: str = "warm, confident",
    primary_color: str = "#0F172A",
    secondary_color: str = "#F59E0B",
    accent_color: str = "#38BDF8",
    per_platform_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a pure-dict 6-platform CampaignPlan structure without importing src/."""
    overrides = per_platform_overrides or {}
    variants: list[dict[str, Any]] = []
    for idx, plat in enumerate(ALL_PLATFORMS, start=1):
        med = "cpc" if plat == "google_search" else "paid_social"
        v: dict[str, Any] = {
            "variant_id": f"{plat}-{language}-{idx}",
            "platform": plat,
            "language": language,
            "angle": "pain-point",
            "funnel_stage": "BOF",
            "persona": "Primary Buyer",
            "hook": hook,
            "primary_text": primary_text,
            "headline": headline,
            "description": description,
            "cta": cta,
            "utm_url": f"https://example.com/item?utm_source={plat}&utm_medium={med}&utm_campaign=smart-lamp&utm_content={plat}-{idx}",
            "image_prompt": f"Clean studio shot of {product_name}",
            "video_prompt": None if plat == "google_search" else f"9:16 demo of {product_name}",
            "storyboard": [] if plat == "google_search" else ["0-3s hook", "3-8s demo", "8-15s CTA"],
            "headlines": [headline, "Fast Tracked Delivery", "Top Rated Quality"] if plat == "google_search" else [],
            "descriptions": [description, "Order online with simple returns."] if plat == "google_search" else [],
            "keywords": ["smart desk lamp", "led desk lamp"] if plat == "google_search" else [],
            "hashtags": ["#DeskSetup"] if plat == "x" else [],
            "display_paths": ["shop", "lamp"] if plat == "google_search" else [],
        }
        if plat in overrides:
            v.update(overrides[plat])
        variants.append(v)

    return {
        "campaign_id": campaign_id,
        "schema_version": "2.0",
        "provider": "mock",
        "model_name": "smart-mock-v2",
        "brand": {
            "brand_name": brand_name,
            "tone": tone,
            "target_audience": "Online shoppers",
            "forbidden_claims": ["miracle", "cheap"],
            "primary_color": primary_color,
            "secondary_color": secondary_color,
            "accent_color": accent_color,
            "languages": language,
            "target_markets": ["SA", "AE", "US"],
        },
        "product": {
            "product_name": product_name,
            "description": description,
            "price": 149.0,
            "currency": "SAR" if language == "ar" else "USD",
            "unique_selling_points": ["Eye-care LED", "Wireless charging"],
            "offer": offer,
            "discount_percent": 20,
            "landing_page_url": "https://example.com/item",
            "objective": "conversions",
            "monthly_budget": 3000.0,
        },
        "strategy": {
            "funnel_budget_split": {
                "TOF": {"percent": 30, "amount": 900.0},
                "MOF": {"percent": 30, "amount": 900.0},
                "BOF": {"percent": 40, "amount": 1200.0},
            },
            "personas": [
                {"name": "Busy Professional", "pain": "Eye strain", "desire": "Clean desk"},
                {"name": "Remote Creator", "pain": "Cluttered cables", "desire": "All-in-one lamp"},
                {"name": "Gift Buyer", "pain": "Generic gifts", "desire": "Practical premium gift"},
            ],
            "angles": [
                {"angle": "pain-point", "message_en": "End desk eye strain", "message_ar": "وداعا لاجهاد العين"},
                {"angle": "transformation", "message_en": "Upgrade your workspace", "message_ar": "طور مساحة عملك"},
                {"angle": "social-proof", "message_en": "Loved by creators", "message_ar": "محبوب من المبدعين"},
                {"angle": "urgency", "message_en": "Limited launch offer", "message_ar": "عرض اطلاق محدود"},
            ],
        },
        "platform_budget_split": [
            {"platform": p, "percent": round(100.0 / 6, 2), "monthly_amount": 500.0, "daily_amount": 16.67, "learning_phase_ok": True}
            for p in ALL_PLATFORMS
        ],
        "projected_kpis": {"estimated_roas": 3.5, "estimated_ctr": 2.4},
        "telemetry": {"provider": "mock", "total_latency_ms": 1.0},
        "variants": variants,
        "critic": {
            "score": 96,
            "passed": True,
            "policy_flags": [],
            "char_limit_violations": [],
            "revision_instructions": [],
            "issues": [],
            "variant_scores": {v["variant_id"]: 96 for v in variants},
            "rubric": {"compliance": 100, "platform_fit": 95},
            "blockers_count": 0,
        },
        "revisions": 0,
        "trace": [],
    }
