"""FastAPI backend serving the CommercePulse dashboard and REST API."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from agent.engine import CommercePulseAgent
from agents.optimizer import optimize
from agents.orchestrator import run_campaign
from config import Settings
from generators.exporter import export_zip_bytes, google_ads_csv, meta_ads_csv
from generators.svg_renderer import render_svg_creatives
from models.schemas import BrandKit, ProductBrief
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile

STATIC_DIR = Path(__file__).parent / "static"


class BrandIn(BaseModel):
    brand_name: str
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    forbidden_words: list[str] = Field(default_factory=list)
    visual_style: str = "clean, modern, high-contrast product photography"
    language: str = "bilingual"


class CampaignIn(BaseModel):
    brand_name: str = "(اسم متجرك) | (Your Store Name)"
    product_name: str = "(اسم منتجك) | (Your Product Name)"
    budget: float = 1500.0
    price: float | None = None
    offer: str = ""
    language: str = "bilingual"
    platforms: list[str] = Field(
        default_factory=lambda: ["meta_feed", "meta_reels", "tiktok",
                                 "snapchat", "google_search"])
    primary_color: str = "#111827"
    secondary_color: str = "#F59E0B"
    accent_color: str = "#2563EB"
    landing_page_url: str = "https://example.com/product"


class RunIn(BaseModel):
    product_name: str
    description: str = ""
    brand_name: str | None = None
    brand_profile: BrandIn | None = None
    price: float | None = None
    features: list[str] | None = None
    export: bool = False


def create_app(
    settings: Settings | None = None,
    db_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    memory = BrandMemory(db_path or settings.db_path)
    agent = CommercePulseAgent(settings=settings, brand_memory=memory)
    outputs = Path(output_dir) if output_dir else settings.outputs_path
    store = CampaignStore(db_path or settings.db_path)

    app = FastAPI(title="CommercePulse AI", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "commercepulse-agent", "provider": agent.llm.name}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    @app.get("/api/brands")
    def list_brands() -> dict:
        return {"brands": [b.to_dict() for b in memory.list()]}

    @app.post("/api/brand")
    def save_brand(payload: BrandIn) -> dict:
        profile = memory.save(BrandProfile.from_dict(payload.model_dump()))
        return {"brand": profile.to_dict()}

    @app.get("/api/brand/{brand_name}")
    def get_brand(brand_name: str) -> dict:
        profile = memory.get(brand_name)
        if profile is None:
            raise HTTPException(status_code=404, detail="Brand profile not found")
        return {"brand": profile.to_dict()}

    @app.post("/api/run")
    def run_agent(payload: RunIn) -> dict:
        if not payload.product_name.strip():
            raise HTTPException(status_code=422, detail="product_name is required")
        return agent.run(
            product_name=payload.product_name,
            description=payload.description,
            brand_name=payload.brand_name,
            brand_profile=payload.brand_profile.model_dump() if payload.brand_profile else None,
            price=payload.price,
            features=payload.features,
            export=payload.export,
            output_dir=outputs,
        )


    @app.post("/api/campaigns/create")
    def create_campaign(payload: CampaignIn) -> dict:
        lang = payload.language if payload.language in ("en", "ar", "bilingual") else "bilingual"
        brand = BrandKit(brand_name=payload.brand_name, languages=lang,
                         primary_color=payload.primary_color,
                         secondary_color=payload.secondary_color,
                         accent_color=payload.accent_color)
        product = ProductBrief(product_name=payload.product_name,
                               monthly_budget=payload.budget, price=payload.price,
                               offer=payload.offer,
                               landing_page_url=payload.landing_page_url)
        plan = run_campaign(brand, product, platforms=payload.platforms, store=store)
        plan["svgs"] = render_svg_creatives(
            product.product_name, brand_name=brand.brand_name,
            offer=product.offer, primary_color=brand.primary_color,
            secondary_color=brand.secondary_color, accent_color=brand.accent_color)
        return plan

    @app.get("/api/campaigns")
    def list_campaigns() -> dict:
        return {"campaigns": store.list_campaigns()}

    @app.get("/api/campaigns/{campaign_id}")
    def get_campaign(campaign_id: str) -> dict:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return plan

    @app.get("/api/campaigns/{campaign_id}/export.zip")
    def download_zip(campaign_id: str) -> Response:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return Response(export_zip_bytes(plan), media_type="application/zip",
                        headers={"Content-Disposition":
                                 f'attachment; filename="campaign-{campaign_id}.zip"'})

    @app.get("/api/campaigns/{campaign_id}/meta.csv")
    def download_meta_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return PlainTextResponse(meta_ads_csv(plan), media_type="text/csv")

    @app.get("/api/campaigns/{campaign_id}/google.csv")
    def download_google_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return PlainTextResponse(google_ads_csv(plan), media_type="text/csv")

    @app.post("/api/optimize")
    async def optimize_upload(file: UploadFile = File(...),
                              campaign_id: str = "") -> dict:
        text = (await file.read()).decode("utf-8")
        result = optimize(text)
        if campaign_id:
            store.save_optimization(campaign_id, result)
        return result

    return app


app = create_app()

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    _settings = Settings.from_env()
    uvicorn.run(app, host=_settings.host, port=_settings.port)
