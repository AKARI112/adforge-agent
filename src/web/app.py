"""FastAPI backend serving the CommercePulse dashboard and REST API."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from agent.engine import CommercePulseAgent
from config import Settings
from tools.brand_memory import BrandMemory, BrandProfile

STATIC_DIR = Path(__file__).parent / "static"


class BrandIn(BaseModel):
    brand_name: str
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    forbidden_words: list[str] = Field(default_factory=list)
    visual_style: str = "clean, modern, high-contrast product photography"
    language: str = "bilingual"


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

    return app


app = create_app()

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    _settings = Settings.from_env()
    uvicorn.run(app, host=_settings.host, port=_settings.port)
