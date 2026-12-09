"""CLI interface (Typer): run the agent, manage brands, serve the dashboard."""
from __future__ import annotations

import json

import typer

from agent.engine import CommercePulseAgent
from config import Settings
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


if __name__ == "__main__":
    app()
