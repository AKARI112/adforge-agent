"""Unified Typer/Rich CLI for AdForge: campaigns, brands, compliance audits, SVGs, optimization, and MCP."""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import typer

from agent.engine import AdForgeAgent
from agents.creative import DEFAULT_PLATFORMS, PLATFORMS
from agents.critic import audit_variants
from agents.optimizer import optimize, parse_metrics_csv_file
from agents.orchestrator import run_campaign
from config import Settings
from generators.exporter import (
    export_bundle_zip,
    google_ads_csv,
    meta_ads_csv,
    preview_html,
    sanitize_campaign_id,
    snapchat_ads_csv,
    tiktok_ads_csv,
    x_ads_csv,
)
from generators.svg_renderer import SIZES, TEMPLATES, render_svg, render_svg_creatives
from models.schemas import AdVariant, BrandKit, ProductBrief
from storage.db import CampaignStore

app = typer.Typer(help="AdForge — autonomous bilingual e-commerce & marketing studio")
brand_app = typer.Typer(help="Manage saved brand kits")
campaigns_app = typer.Typer(help="Inspect and manage saved campaigns")
app.add_typer(brand_app, name="brand")
app.add_typer(campaigns_app, name="campaigns")

_VALID_EXPORT_FORMATS = (
    "zip",
    "meta-csv",
    "google-csv",
    "tiktok-csv",
    "snapchat-csv",
    "x-csv",
    "preview-html",
    "json",
)


def _echo_json(data: Any) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _load_brand(value: str | None, store: CampaignStore) -> BrandKit:
    if value:
        p = Path(value)
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8"))
            return BrandKit.from_template_dict(raw)
        if found := store.get_brand(value):
            return BrandKit.from_template_dict(found)
        return BrandKit(brand_name=value)
    return BrandKit()


@app.command()
def run(
    product_name: str = typer.Argument(..., help="Product name"),
    description: str = typer.Option("", "--description", "-d", help="Raw product specs/idea"),
    brand: str = typer.Option(None, "--brand", "-b", help="Saved brand name"),
    price: float = typer.Option(None, "--price", "-p", help="Base price"),
    currency: str = typer.Option("USD", "--currency", help="Currency code (e.g. USD, SAR, AED)"),
    export: bool = typer.Option(False, "--export", help="Export Markdown+JSON bundle to outputs/"),
) -> None:
    """Run the legacy single-agent loop on a product and print structured JSON."""
    agent = AdForgeAgent()
    result = agent.run(
        product_name=product_name,
        description=description,
        brand_name=brand,
        price=price,
        currency=currency,
        export=export,
    )
    _echo_json(result)


# -- Brand subcommands (unified CampaignStore) ----------------------------
@brand_app.command("save")
def brand_save(
    brand_name: str = typer.Argument(..., help="Brand name"),
    tone: str = typer.Option("friendly and confident", "--tone"),
    audience: str = typer.Option("online shoppers", "--audience"),
    forbidden: str = typer.Option("", "--forbidden", help="Comma-separated forbidden claims"),
    visual_style: str = typer.Option(
        "clean, modern, high-contrast product photography", "--visual-style"
    ),
    colors: str = typer.Option("#111827,#F59E0B,#2563EB", "--colors", help="primary,secondary,accent hex"),
    lang: str = typer.Option("bilingual", "--lang", help="en | ar | bilingual"),
    website: str = typer.Option("", "--website", help="Brand website URL"),
) -> None:
    """Save or update a brand kit in the unified SQLite store."""
    parts = [c.strip() for c in colors.split(",") if c.strip()]
    while len(parts) < 3:
        parts.append(parts[-1] if parts else "#111827")
    try:
        kit = BrandKit(
            brand_name=brand_name,
            tone=tone,
            target_audience=audience,
            forbidden_claims=[w.strip() for w in forbidden.split(",") if w.strip()],
            visual_style=visual_style,
            primary_color=parts[0],
            secondary_color=parts[1],
            accent_color=parts[2],
            languages=lang,  # type: ignore[arg-type]
            website_url=website,
        )
    except Exception as exc:
        raise typer.BadParameter(str(exc)) from exc
    store = CampaignStore(Settings.from_env().db_path)
    brand_id = store.save_brand(kit.model_dump())
    saved = store.get_brand(brand_id) or kit.model_dump()
    _echo_json(saved)


@brand_app.command("list")
def brand_list() -> None:
    """List all saved brand kits."""
    store = CampaignStore(Settings.from_env().db_path)
    _echo_json(store.list_brands())


@brand_app.command("show")
def brand_show(name_or_id: str = typer.Argument(..., help="Brand name or ID")) -> None:
    """Show details of a saved brand kit."""
    store = CampaignStore(Settings.from_env().db_path)
    found = store.get_brand(name_or_id)
    if found is None:
        raise typer.BadParameter(f"Brand not found: {name_or_id}")
    _echo_json(found)


@brand_app.command("delete")
def brand_delete(name_or_id: str = typer.Argument(..., help="Brand name or ID")) -> None:
    """Delete a saved brand kit."""
    store = CampaignStore(Settings.from_env().db_path)
    deleted = store.delete_brand(name_or_id)
    if not deleted:
        raise typer.BadParameter(f"Brand not found: {name_or_id}")
    _echo_json({"deleted": True, "brand": name_or_id})


@brand_app.command("import")
def brand_import(file: Path = typer.Argument(..., help="Path to brand kit JSON file")) -> None:
    """Import a brand kit JSON (flat or bilingual template) into SQLite."""
    if not file.is_file():
        raise typer.BadParameter(f"Brand file not found: {file}")
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
        kit = BrandKit.from_template_dict(raw)
    except Exception as exc:
        raise typer.BadParameter(f"Invalid brand JSON: {exc}") from exc
    store = CampaignStore(Settings.from_env().db_path)
    brand_id = store.save_brand(kit.model_dump())
    _echo_json({"brand_id": brand_id, "brand": store.get_brand(brand_id)})


@app.command("init-brand")
def init_brand(
    name: str = typer.Option(..., "--name", help="Brand name"),
    colors: str = typer.Option("#111827,#F59E0B,#2563EB", "--colors", help="primary,secondary,accent hex colors"),
    lang: str = typer.Option("bilingual", "--lang", help="en | ar | bilingual"),
    tone: str = typer.Option("friendly and confident", "--tone"),
    audience: str = typer.Option("online shoppers", "--audience"),
    forbidden: str = typer.Option("", "--forbidden", help="Comma-separated forbidden claims"),
) -> None:
    """Create and save a brand kit (top-level alias for `brand save`)."""
    parts = [c.strip() for c in colors.split(",") if c.strip()]
    while len(parts) < 3:
        parts.append(parts[-1] if parts else "#111827")
    try:
        brand = BrandKit(
            brand_name=name,
            tone=tone,
            target_audience=audience,
            forbidden_claims=[w.strip() for w in forbidden.split(",") if w.strip()],
            primary_color=parts[0],
            secondary_color=parts[1],
            accent_color=parts[2],
            languages=lang,  # type: ignore[arg-type]
        )
    except Exception as exc:
        raise typer.BadParameter(str(exc)) from exc
    store = CampaignStore(Settings.from_env().db_path)
    brand_id = store.save_brand(brand.model_dump())
    _echo_json({"brand_id": brand_id, "brand": store.get_brand(brand_id) or brand.model_dump()})


# -- Campaigns subcommands ------------------------------------------------
@campaigns_app.command("list")
def campaigns_list(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
    brand: str = typer.Option(None, "--brand", help="Filter by brand name"),
    q: str = typer.Option(None, "--q", help="Search query"),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """List saved campaigns."""
    store = CampaignStore(Settings.from_env().db_path)
    items = store.list_campaigns(limit=limit, offset=offset, brand_name=brand, q=q)
    if json_output:
        _echo_json({"campaigns": items})
    else:
        for item in items:
            typer.echo(f"{item['campaign_id']} | {item['brand_name']} | {item['product_name']}")


@campaigns_app.command("show")
def campaigns_show(
    campaign_id: str = typer.Argument(..., help="Campaign ID"),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """Show a saved campaign plan by ID."""
    store = CampaignStore(Settings.from_env().db_path)
    plan = store.get_campaign(campaign_id)
    if plan is None:
        raise typer.BadParameter(f"Campaign not found: {campaign_id}")
    _echo_json(plan)


@campaigns_app.command("delete")
def campaigns_delete(
    campaign_id: str = typer.Argument(..., help="Campaign ID"),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """Delete a saved campaign and its cascaded variants/audits."""
    store = CampaignStore(Settings.from_env().db_path)
    if not store.delete_campaign(campaign_id):
        raise typer.BadParameter(f"Campaign not found: {campaign_id}")
    _echo_json({"deleted": True, "campaign_id": campaign_id})


# -- Core Multi-Agent Studio commands -------------------------------------
@app.command()
def create(
    brand: str = typer.Option(None, "--brand", help="Brand id, name, or JSON file"),
    product: str = typer.Option(None, "--product", help="Product name (optional if --brief is provided)"),
    budget: float = typer.Option(None, "--budget", help="Monthly budget override"),
    platforms: str = typer.Option(
        ",".join(DEFAULT_PLATFORMS),
        "--platforms",
        help=f"Comma-separated platforms ({','.join(PLATFORMS)})",
    ),
    provider: str = typer.Option(None, "--provider", help="mock | openai | anthropic | ollama"),
    model: str = typer.Option(None, "--model", help="Optional model name override"),
    price: float = typer.Option(None, "--price"),
    currency: str = typer.Option(None, "--currency", help="Currency code"),
    offer: str = typer.Option(None, "--offer"),
    objective: str = typer.Option(None, "--objective", help="awareness | traffic | conversions"),
    language: str = typer.Option(None, "--language", help="en | ar | bilingual"),
    variants_per_platform: int = typer.Option(1, "--variants-per-platform", min=1, max=5),
    brief_file: str = typer.Option(None, "--brief", help="Product brief JSON file"),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """Run the multi-agent campaign studio (Strategist -> Creative -> Critic -> Revise)."""
    base_settings = Settings.from_env()
    effective_settings = replace(
        base_settings,
        llm_provider=(provider or base_settings.llm_provider).strip().lower(),
        model_name=(model if model is not None else base_settings.model_name),
    )
    store = CampaignStore(effective_settings.db_path)
    brand_kit = _load_brand(brand, store)
    if language:
        if language not in ("en", "ar", "bilingual"):
            raise typer.BadParameter(f"Invalid language: {language!r}")
        brand_kit = brand_kit.model_copy(update={"languages": language})

    if brief_file is not None:
        brief_path = Path(brief_file)
        if not brief_path.is_file():
            raise typer.BadParameter(f"Brief file not found: {brief_file}")
        try:
            brief_data = json.loads(brief_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise typer.BadParameter(f"Invalid JSON in brief file: {exc}") from exc
        if product is not None:
            brief_data["product_name"] = product
        if budget is not None:
            brief_data["monthly_budget"] = budget
        if price is not None:
            brief_data["price"] = price
        if currency is not None:
            brief_data["currency"] = currency
        if offer is not None:
            brief_data["offer"] = offer
        if objective is not None:
            brief_data["objective"] = objective
        try:
            brief = ProductBrief(**brief_data)
        except Exception as exc:
            raise typer.BadParameter(f"Invalid brief: {exc}") from exc
    else:
        if not product or not product.strip():
            raise typer.BadParameter("Either --product or --brief must be provided")
        try:
            brief = ProductBrief(
                product_name=product.strip(),
                monthly_budget=1500.0 if budget is None else budget,
                price=price,
                currency=currency or "USD",
                offer=offer or "",
                objective=objective or "conversions",  # type: ignore[arg-type]
            )
        except Exception as exc:
            raise typer.BadParameter(f"Invalid product brief: {exc}") from exc

    chosen_platforms = [p.strip() for p in platforms.split(",") if p.strip()]
    invalid_p = [p for p in chosen_platforms if p not in PLATFORMS]
    if invalid_p:
        raise typer.BadParameter(f"Unsupported platform(s): {invalid_p}. Allowed: {PLATFORMS}")

    plan = run_campaign(
        brand_kit,
        brief,
        platforms=chosen_platforms,
        store=store,
        settings=effective_settings,
        variants_per_platform=variants_per_platform,
    )
    if json_output:
        _echo_json(plan)
    else:
        typer.echo(
            f"Campaign {plan['campaign_id']} created | variants={len(plan['variants'])} "
            f"| critic={plan['critic']['score']}/100 (passed={plan['critic']['passed']})"
        )


@app.command()
def audit(
    campaign: str = typer.Option(None, "--campaign", help="Saved campaign ID to audit"),
    file: Path = typer.Option(None, "--file", help="Path to campaign/variants JSON file"),
    threshold: int = typer.Option(85, "--threshold", min=0, max=100),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """Run the compliance Critic against a saved campaign or JSON file."""
    if not campaign and not file:
        raise typer.BadParameter("Provide either --campaign or --file")

    brand = BrandKit()
    if campaign:
        store = CampaignStore(Settings.from_env().db_path)
        plan = store.get_campaign(campaign)
        if plan is None:
            raise typer.BadParameter(f"Campaign not found: {campaign}")
        brand = BrandKit(**(plan.get("brand") or {}))
        variants = [AdVariant(**v) for v in (plan.get("variants") or [])]
    else:
        assert file is not None
        if not file.is_file():
            raise typer.BadParameter(f"File not found: {file}")
        raw = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            if isinstance(raw.get("brand"), dict):
                brand = BrandKit(**raw["brand"])
            variants = [AdVariant(**v) for v in (raw.get("variants") or [])]
        elif isinstance(raw, list):
            variants = [AdVariant(**v) for v in raw]
        else:
            raise typer.BadParameter("JSON file must be a campaign object or a list of variants")

    report = audit_variants(variants, brand, threshold=threshold)
    _echo_json(report.model_dump())


@app.command("render-svg")
def render_svg_cmd(
    headline: str | None = typer.Argument(None, help="Ad headline text (EN or AR)"),
    headline_opt: str | None = typer.Option(None, "--headline", help="Ad headline text (EN or AR)"),
    brand: str = typer.Option("(اسم متجرك)", "--brand"),
    offer: str = typer.Option("", "--offer"),
    cta: str = typer.Option("Shop Now", "--cta"),
    subtext: str = typer.Option("", "--subtext"),
    size: str = typer.Option("square", "--size", help="square | story | landscape | all"),
    template: str = typer.Option("bold_gradient", "--template", help="|".join(TEMPLATES)),
    safe_zone: bool = typer.Option(False, "--safe-zone", help="Draw 9:16 safe-zone guides"),
    primary: str = typer.Option("#0F172A", "--primary"),
    secondary: str = typer.Option("#F59E0B", "--secondary"),
    accent: str = typer.Option("#38BDF8", "--accent"),
    out: Path = typer.Option(None, "--out", help="Output directory (prints JSON if omitted)"),
) -> None:
    """Render bilingual EN/AR RTL SVG ad creative(s)."""
    resolved_headline = (headline_opt if headline_opt is not None else headline) or ""
    if not resolved_headline.strip():
        raise typer.BadParameter("Provide headline as positional argument or via --headline")
    if template not in TEMPLATES:
        raise typer.BadParameter(f"Unsupported template: {template!r}. Allowed: {TEMPLATES}")
    if size != "all" and size not in SIZES:
        raise typer.BadParameter(f"Unsupported size: {size!r}. Allowed: all, {list(SIZES)}")

    try:
        if size == "all":
            rendered = render_svg_creatives(
                resolved_headline,
                brand_name=brand,
                offer=offer,
                cta=cta,
                subtext=subtext,
                primary_color=primary,
                secondary_color=secondary,
                accent_color=accent,
                template=template,
                show_safe_zone=safe_zone,
            )
        else:
            rendered = {
                size: render_svg(
                    resolved_headline,
                    brand_name=brand,
                    offer=offer,
                    cta=cta,
                    subtext=subtext,
                    primary_color=primary,
                    secondary_color=secondary,
                    accent_color=accent,
                    size=size,
                    template=template,
                    show_safe_zone=safe_zone,
                )
            }
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        written: dict[str, str] = {}
        for name, svg_xml in rendered.items():
            target = out / f"creative-{name}.svg"
            target.write_text(svg_xml, encoding="utf-8")
            written[name] = str(target)
        _echo_json({"files": written, "template": template})
    else:
        _echo_json({"svgs": rendered, "template": template})


@app.command()
def iterate(
    campaign: str = typer.Option(..., "--campaign", help="Saved campaign ID"),
    metrics: str = typer.Option(..., "--metrics", help="Path to performance metrics CSV"),
    target_roas: float = typer.Option(3.0, "--target-roas", help="Target ROAS threshold"),
    json_output: bool = typer.Option(True, "--json/--no-json", help="Print JSON output"),
) -> None:
    """Run the closed-loop performance optimizer on a metrics CSV and persist Round 2."""
    store = CampaignStore(Settings.from_env().db_path)
    plan = store.get_campaign(campaign)
    if plan is None:
        raise typer.BadParameter(f"Campaign not found: {campaign}")
    metrics_path = Path(metrics)
    if not metrics_path.is_file():
        raise typer.BadParameter(f"Metrics CSV file not found: {metrics}")
    try:
        parse_metrics_csv_file(metrics_path, target_roas=target_roas)
        result = optimize(metrics_path, campaign_plan=plan, target_roas=target_roas)
    except Exception as exc:
        raise typer.BadParameter(f"Failed to parse metrics CSV: {exc}") from exc
    opt_id = store.save_optimization(campaign, result)
    result["optimization_id"] = opt_id
    _echo_json(result)


@app.command()
def export(
    campaign: str = typer.Option(..., "--campaign", help="Campaign ID"),
    format: str = typer.Option("zip", "--format", help=" | ".join(_VALID_EXPORT_FORMATS)),
    out: str = typer.Option("./exports", "--out"),
    template: str = typer.Option("bold_gradient", "--template", help="|".join(TEMPLATES)),
) -> None:
    """Export a campaign bundle (ZIP, platform CSVs, HTML preview, or JSON)."""
    if format not in _VALID_EXPORT_FORMATS:
        raise typer.BadParameter(f"Unsupported format: {format!r}. Allowed: {', '.join(_VALID_EXPORT_FORMATS)}")
    if template not in TEMPLATES:
        raise typer.BadParameter(f"Unsupported template: {template!r}. Allowed: {TEMPLATES}")

    store = CampaignStore(Settings.from_env().db_path)
    plan = store.get_campaign(campaign)
    if plan is None:
        raise typer.BadParameter(f"Campaign not found: {campaign}")
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        safe_id = sanitize_campaign_id(campaign)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if format == "zip":
        path = export_bundle_zip(plan, out_dir, template=template)
        typer.echo(str(path))
    elif format == "meta-csv":
        path = out_dir / f"campaign-{safe_id}-meta.csv"
        path.write_text(meta_ads_csv(plan), encoding="utf-8")
        typer.echo(str(path))
    elif format == "google-csv":
        path = out_dir / f"campaign-{safe_id}-google.csv"
        path.write_text(google_ads_csv(plan), encoding="utf-8")
        typer.echo(str(path))
    elif format == "tiktok-csv":
        path = out_dir / f"campaign-{safe_id}-tiktok.csv"
        path.write_text(tiktok_ads_csv(plan), encoding="utf-8")
        typer.echo(str(path))
    elif format == "snapchat-csv":
        path = out_dir / f"campaign-{safe_id}-snapchat.csv"
        path.write_text(snapchat_ads_csv(plan), encoding="utf-8")
        typer.echo(str(path))
    elif format == "x-csv":
        path = out_dir / f"campaign-{safe_id}-x.csv"
        path.write_text(x_ads_csv(plan), encoding="utf-8")
        typer.echo(str(path))
    elif format == "preview-html":
        path = out_dir / f"campaign-{safe_id}-preview.html"
        path.write_text(preview_html(plan, template=template), encoding="utf-8")
        typer.echo(str(path))
    else:
        path = out_dir / f"campaign-{safe_id}.json"
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        typer.echo(str(path))


@app.command()
def doctor() -> None:
    """Run environment, storage, and configuration diagnostics."""
    settings = Settings.from_env()
    store = CampaignStore(settings.db_path)
    db_ok = store.ping()
    report = {
        "status": "ok" if db_ok else "degraded",
        "python": sys.version.split()[0],
        "provider": settings.llm_provider,
        "model_name": settings.model_name,
        "db_path": str(settings.db_path),
        "db_ok": db_ok,
        "outputs_dir": str(settings.outputs_path),
        "critic_pass_threshold": settings.critic_pass_threshold,
        "api_auth_enabled": bool(settings.api_key),
        "platforms_supported": list(PLATFORMS),
        "svg_templates": list(TEMPLATES),
    }
    _echo_json(report)


@app.command()
def serve(
    host: str = typer.Option(None, "--host"),
    port: int = typer.Option(None, "--port"),
) -> None:
    """Start the FastAPI web studio."""
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("web.app:get_app", factory=True, host=host or settings.host, port=port or settings.port)


@app.command()
def mcp() -> None:
    """Start the MCP stdio server."""
    from mcp_server import main as mcp_main

    mcp_main()


if __name__ == "__main__":
    app()
