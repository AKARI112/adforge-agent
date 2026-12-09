"""CLI interface (Typer): run the agent, manage brands, serve the dashboard."""
from __future__ import annotations

import json
from pathlib import Path

import typer

from agent.engine import CommercePulseAgent
from agents.optimizer import optimize
from agents.orchestrator import run_campaign
from config import Settings
from generators.exporter import export_bundle_zip, google_ads_csv, meta_ads_csv
from models.schemas import BrandKit, ProductBrief
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile

app = typer.Typer(help="CommercePulse AI — autonomous e-commerce & marketing agent")
brand_app = typer.Typer(help="Manage saved brand profiles")
app.add_typer(brand_app, name="brand")


@app.command()
def run(
    product_name: str = typer.Argument(..., help="Product name"),
    description: str = typer.Option("", "--description", "-d", help="Raw product specs/idea"),
    brand: str = typer.Option(None, "--brand", "-b", help="Saved brand name"),
    price: float = typer.Option(None, "--price", "-p", help="Base price"),
    export: bool = typer.Option(False, "--export", help="Export Markdown+JSON bundle to outputs/"),
) -> None:
    """Run the full agent loop on a product and print structured JSON."""
    agent = CommercePulseAgent()
    result = agent.run(
        product_name=product_name,
        description=description,
        brand_name=brand,
        price=price,
        export=export,
    )
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@brand_app.command("save")
def brand_save(
    brand_name: str = typer.Argument(...),
    tone: str = typer.Option("friendly and confident", "--tone"),
    audience: str = typer.Option("online shoppers", "--audience"),
    forbidden: str = typer.Option("", "--forbidden", help="Comma-separated forbidden words"),
    visual_style: str = typer.Option(
        "clean, modern, high-contrast product photography", "--visual-style"
    ),
) -> None:
    """Save or update a brand profile in SQLite brand memory."""
    memory = BrandMemory(Settings.from_env().db_path)
    profile = memory.save(
        BrandProfile(
            brand_name=brand_name,
            tone=tone,
            target_audience=audience,
            forbidden_words=[w.strip() for w in forbidden.split(",") if w.strip()],
            visual_style=visual_style,
        )
    )
    typer.echo(json.dumps(profile.to_dict(), ensure_ascii=False, indent=2))


@brand_app.command("list")
def brand_list() -> None:
    """List saved brand profiles."""
    memory = BrandMemory(Settings.from_env().db_path)
    typer.echo(json.dumps([b.to_dict() for b in memory.list()], ensure_ascii=False, indent=2))


@app.command()
def serve(
    host: str = typer.Option(None, "--host"),
    port: int = typer.Option(None, "--port"),
) -> None:
    """Start the FastAPI web dashboard."""
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("web.app:app", host=host or settings.host, port=port or settings.port)



def _load_brand(value: str | None, store: CampaignStore) -> BrandKit:
    if value and Path(value).exists():
        return BrandKit.from_template_dict(
            json.loads(Path(value).read_text(encoding="utf-8")))
    if value and (found := store.get_brand(value)):
        return BrandKit(**found)
    return BrandKit(brand_name=value) if value else BrandKit()


@app.command("init-brand")
def init_brand(
    name: str = typer.Option(..., "--name", help="Brand name"),
    colors: str = typer.Option("#111827,#F59E0B,#2563EB", "--colors",
                               help="primary,secondary,accent hex colors"),
    lang: str = typer.Option("bilingual", "--lang", help="en | ar | bilingual"),
    tone: str = typer.Option("friendly and confident", "--tone"),
    audience: str = typer.Option("online shoppers", "--audience"),
) -> None:
    """Create and save a brand kit."""
    parts = [c.strip() for c in colors.split(",") if c.strip()]
    while len(parts) < 3:
        parts.append(parts[-1] if parts else "#111827")
    brand = BrandKit(brand_name=name, tone=tone, target_audience=audience,
                     primary_color=parts[0], secondary_color=parts[1],
                     accent_color=parts[2], languages=lang)
    store = CampaignStore(Settings.from_env().db_path)
    brand_id = store.save_brand(brand.model_dump())
    typer.echo(json.dumps({"brand_id": brand_id, "brand": brand.model_dump()},
                          ensure_ascii=False, indent=2))


@app.command()
def create(
    brand: str = typer.Option(None, "--brand", help="Brand id, name, or JSON file"),
    product: str = typer.Option(..., "--product", help="Product name"),
    budget: float = typer.Option(1500.0, "--budget", help="Monthly budget"),
    platforms: str = typer.Option("meta_feed,meta_reels,tiktok,snapchat,google_search",
                                  "--platforms"),
    provider: str = typer.Option("mock", "--provider",
                                 help="mock | openai | anthropic | ollama"),
    price: float = typer.Option(None, "--price"),
    offer: str = typer.Option("", "--offer"),
    brief_file: str = typer.Option(None, "--brief", help="Product brief JSON file"),
) -> None:
    """Run the multi-agent campaign studio (Strategist->Creative->Critic)."""
    settings = Settings.from_env()
    store = CampaignStore(settings.db_path)
    brand_kit = _load_brand(brand, store)
    if brief_file and Path(brief_file).exists():
        brief = ProductBrief(**json.loads(Path(brief_file).read_text(encoding="utf-8")))
        brief.monthly_budget = budget
    else:
        brief = ProductBrief(product_name=product, monthly_budget=budget,
                             price=price, offer=offer)
    plan = run_campaign(brand_kit, brief,
                        platforms=[p.strip() for p in platforms.split(",") if p.strip()],
                        store=store)
    plan["provider"] = provider
    typer.echo(json.dumps(plan, ensure_ascii=False, indent=2))


@app.command()
def iterate(
    campaign: str = typer.Option(..., "--campaign", help="Campaign id"),
    metrics: str = typer.Option(..., "--metrics", help="Performance metrics CSV"),
) -> None:
    """Run the performance optimizer on a metrics CSV (Round 2 variants)."""
    store = CampaignStore(Settings.from_env().db_path)
    result = optimize(metrics)
    store.save_optimization(campaign, result)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command()
def export(
    campaign: str = typer.Option(..., "--campaign", help="Campaign id"),
    format: str = typer.Option("zip", "--format", help="zip | meta-csv | google-csv | json"),
    out: str = typer.Option("./exports", "--out"),
) -> None:
    """Export a campaign bundle (ZIP with playbook, CSVs, prompts, SVGs)."""
    store = CampaignStore(Settings.from_env().db_path)
    plan = store.get_campaign(campaign)
    if plan is None:
        raise typer.BadParameter(f"Campaign not found: {campaign}")
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if format == "zip":
        typer.echo(export_bundle_zip(plan, out_dir))
    elif format in ("meta-csv", "google-csv"):
        text = meta_ads_csv(plan) if format == "meta-csv" else google_ads_csv(plan)
        path = out_dir / f"campaign-{campaign}-{format}.csv"
        path.write_text(text, encoding="utf-8")
        typer.echo(str(path))
    else:
        path = out_dir / f"campaign-{campaign}.json"
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        typer.echo(str(path))


@app.command()
def mcp() -> None:
    """Start the MCP stdio server."""
    from mcp_server import main as mcp_main

    mcp_main()


if __name__ == "__main__":
    app()
