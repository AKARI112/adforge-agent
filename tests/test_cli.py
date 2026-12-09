"""Unit and integration tests for the unified Typer CLI."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET

from typer.testing import CliRunner

from cli import app

runner = CliRunner()


def test_cli_brand_campaign_audit_svg_export_iterate_doctor(tmp_path, monkeypatch):
    db = tmp_path / "cli.db"
    out_dir = tmp_path / "exports"
    monkeypatch.setenv("BRAND_MEMORY_DB", str(db))
    monkeypatch.setenv("LLM_PROVIDER", "mock")

    # 1. brand save & list & show
    r_save = runner.invoke(
        app,
        ["brand", "save", "Noor Beauty", "--tone", "warm", "--lang", "bilingual", "--colors", "#0F172A,#F59E0B,#38BDF8"],
    )
    assert r_save.exit_code == 0, r_save.output
    assert json.loads(r_save.output)["brand_name"] == "Noor Beauty"

    r_list = runner.invoke(app, ["brand", "list"])
    assert r_list.exit_code == 0
    assert len(json.loads(r_list.output)) == 1

    r_show = runner.invoke(app, ["brand", "show", "Noor Beauty"])
    assert r_show.exit_code == 0
    assert json.loads(r_show.output)["primary_color"] == "#0F172A"

    # 2. create with --brief WITHOUT --product, overriding --budget
    brief_path = tmp_path / "brief.json"
    brief_path.write_text(
        json.dumps({"product_name": "سيروم الإشراقة", "monthly_budget": 1000, "currency": "SAR"}),
        encoding="utf-8",
    )
    r_create = runner.invoke(
        app,
        ["create", "--brand", "Noor Beauty", "--brief", str(brief_path), "--budget", "2400", "--platforms", "meta_feed,google_search,x"],
    )
    assert r_create.exit_code == 0, r_create.output
    plan = json.loads(r_create.output)
    cid = plan["campaign_id"]
    assert plan["product"]["monthly_budget"] == 2400.0
    assert len(plan["variants"]) == 6

    # 3. campaigns list / show
    r_clist = runner.invoke(app, ["campaigns", "list"])
    assert r_clist.exit_code == 0
    assert any(c["id"] == cid for c in json.loads(r_clist.output)["campaigns"])

    r_cshow = runner.invoke(app, ["campaigns", "show", cid])
    assert r_cshow.exit_code == 0
    assert json.loads(r_cshow.output)["campaign_id"] == cid

    # 4. audit
    r_audit = runner.invoke(app, ["audit", "--campaign", cid])
    assert r_audit.exit_code == 0
    assert json.loads(r_audit.output)["passed"] is True

    # 5. render-svg Arabic RTL
    svg_dir = tmp_path / "svgs"
    r_svg = runner.invoke(
        app,
        ["render-svg", "اكتشف سيروم الإشراقة", "--size", "story", "--template", "offer_spotlight", "--safe-zone", "--out", str(svg_dir)],
    )
    assert r_svg.exit_code == 0, r_svg.output
    svg_path = json.loads(r_svg.output)["files"]["story"]
    svg_xml = open(svg_path, encoding="utf-8").read()
    ET.fromstring(svg_xml)
    assert 'dir="rtl"' in svg_xml

    # 6. export zip, meta-csv, google-csv, and reject invalid format
    for fmt in ("zip", "meta-csv", "google-csv", "x-csv"):
        r_exp = runner.invoke(app, ["export", "--campaign", cid, "--format", fmt, "--out", str(out_dir)])
        assert r_exp.exit_code == 0, r_exp.output
    r_bad_fmt = runner.invoke(app, ["export", "--campaign", cid, "--format", "invalid-fmt", "--out", str(out_dir)])
    assert r_bad_fmt.exit_code != 0

    # 7. iterate
    csv_path = tmp_path / "m.csv"
    csv_path.write_text(
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        "meta_feed-en-1,meta_feed,10000,300,100,20,600\n",
        encoding="utf-8",
    )
    r_iter = runner.invoke(app, ["iterate", "--campaign", cid, "--metrics", str(csv_path)])
    assert r_iter.exit_code == 0, r_iter.output
    assert json.loads(r_iter.output)["summary"]["winners"] == 1

    # 8. doctor
    r_doc = runner.invoke(app, ["doctor"])
    assert r_doc.exit_code == 0
    doc = json.loads(r_doc.output)
    assert doc["status"] == "ok" and doc["db_ok"] is True

    # 9. delete campaign & brand
    assert runner.invoke(app, ["campaigns", "delete", cid]).exit_code == 0
    assert runner.invoke(app, ["brand", "delete", "Noor Beauty"]).exit_code == 0
