"""Documentation, template parity, and Arabic development proposal integrity tests (INV-2, INV-7, F19)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_agents_and_claude_md_are_synchronized():
    agents_lines = (ROOT / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    claude_lines = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    assert agents_lines[0].startswith("# AGENTS.md")
    assert claude_lines[0].startswith("# CLAUDE.md")
    assert agents_lines[1:] == claude_lines[1:]


def test_bilingual_brand_kit_templates_are_synchronized_and_placeholder_only():
    root_kit = json.loads((ROOT / "brand_kit_bilingual.json").read_text(encoding="utf-8"))
    example_kit = json.loads((ROOT / "examples" / "brand_kit_bilingual.json").read_text(encoding="utf-8"))
    assert root_kit == example_kit
    assert "(اسم متجرك)" in root_kit["brand_name"]
    assert "(Your Store Name)" in root_kit["brand_name"]

    brief = json.loads((ROOT / "examples" / "product_brief.json").read_text(encoding="utf-8"))
    assert "(اسم منتجك)" in brief["product_name"]
    assert "(Your Product Name)" in brief["product_name"]


def test_arabic_development_proposals_doc_completeness():
    doc = (ROOT / "DEVELOPMENT_PROPOSALS_AR.md").read_text(encoding="utf-8")
    assert len(doc) > 3000
    for required_marker in (
        "v1.x",
        "v2.x",
        "v3.0",
        "SFDA",
        "Salla",
        "Zid",
        "Shopify",
        "Bayesian",
        "KPIs",
        "مصفوفة الأثر",
        "المخاطر",
    ):
        assert required_marker in doc, f"Missing expected section/term {required_marker!r} in DEVELOPMENT_PROPOSALS_AR.md"
