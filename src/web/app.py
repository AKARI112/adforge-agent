"""Hardened FastAPI backend serving the AdForge bilingual RTL studio, REST API, and SSE stream."""
from __future__ import annotations

import asyncio
import hmac
import json
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from agent.engine import AdForgeAgent
from agents.creative import DEFAULT_PLATFORMS, PLATFORMS
from agents.critic import audit_variants, revise_variants
from agents.optimizer import optimize_csv_text
from agents.orchestrator import arun_campaign, run_campaign
from config import Settings
from generators.exporter import (
    campaign_svgs,
    export_zip_bytes,
    google_ads_csv,
    meta_ads_csv,
    preview_html,
    sanitize_campaign_id,
    snapchat_ads_csv,
    tiktok_ads_csv,
    x_ads_csv,
)
from generators.svg_renderer import SIZES, TEMPLATES, render_svg
from models.schemas import (
    AdVariant,
    BrandKit,
    Language,
    Objective,
    ProductBrief,
    _check_hex,
    _validate_http_url,
)
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile

STATIC_DIR = Path(__file__).parent / "static"


class BrandIn(BaseModel):
    brand_name: str = Field(..., min_length=1)
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    forbidden_words: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)
    visual_style: str = "clean, modern, high-contrast product photography"
    language: Language | None = None
    languages: Language | None = None
    primary_color: str = "#111827"
    secondary_color: str = "#F59E0B"
    accent_color: str = "#2563EB"
    target_markets: list[str] = Field(default_factory=list)
    website_url: str = ""
    brand_name_ar: str = ""
    brand_name_en: str = ""
    default_currency: str = "USD"

    @field_validator("brand_name")
    @classmethod
    def _non_empty_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("brand_name must not be empty")
        return cleaned

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def _validate_hex(cls, v: str) -> str:
        return _check_hex(v)

    @field_validator("website_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        return _validate_http_url(v, allow_empty=True)


class CampaignIn(BaseModel):
    brand_id: str | None = None
    brand_name: str = "(اسم متجرك) | (Your Store Name)"
    brand_name_ar: str = ""
    brand_name_en: str = ""
    tone: str = "friendly and confident"
    target_audience: str = "online shoppers"
    target_markets: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)
    product_name: str = "(اسم منتجك) | (Your Product Name)"
    description: str = ""
    budget: float = Field(default=1500.0, ge=0)
    price: float | None = Field(default=None, ge=0)
    currency: str = "USD"
    offer: str = ""
    discount_percent: float | None = Field(default=None, ge=0, le=95)
    unique_selling_points: list[str] = Field(default_factory=list)
    objective: Objective = "conversions"
    language: Language = "bilingual"
    platforms: list[str] = Field(default_factory=lambda: list(DEFAULT_PLATFORMS))
    variants_per_platform: int = Field(default=1, ge=1, le=5)
    max_revisions: int = Field(default=2, ge=0, le=5)
    primary_color: str = "#111827"
    secondary_color: str = "#F59E0B"
    accent_color: str = "#2563EB"
    landing_page_url: str = "https://example.com/product"
    guarantee: str = ""
    shipping_offer: str = ""
    social_proof: str = ""
    template: str = "bold_gradient"
    show_safe_zone: bool = False

    @field_validator("product_name")
    @classmethod
    def _validate_product_name(cls, v: str) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("product_name must not be empty")
        return v.strip()

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def _validate_hex(cls, v: str) -> str:
        return _check_hex(v)

    @field_validator("landing_page_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        return _validate_http_url(v, allow_empty=False)

    @field_validator("platforms")
    @classmethod
    def _validate_platforms(cls, v: list[str]) -> list[str]:
        if not v:
            return list(DEFAULT_PLATFORMS)
        invalid = [p for p in v if p not in PLATFORMS]
        if invalid:
            raise ValueError(f"Unsupported platform(s): {invalid}. Allowed: {PLATFORMS}")
        return v

    @field_validator("template")
    @classmethod
    def _validate_template(cls, v: str) -> str:
        if v not in TEMPLATES:
            raise ValueError(f"Unsupported template: {v!r}. Allowed: {TEMPLATES}")
        return v


class SvgRenderIn(BaseModel):
    headline: str = Field(..., min_length=1)
    brand_name: str = "(اسم متجرك)"
    cta: str = "Shop Now"
    offer: str = ""
    subtext: str = ""
    primary_color: str = "#0F172A"
    secondary_color: str = "#F59E0B"
    accent_color: str = "#38BDF8"
    size: str = "square"
    template: str = "bold_gradient"
    show_safe_zone: bool = False

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def _validate_hex(cls, v: str) -> str:
        return _check_hex(v)

    @field_validator("size")
    @classmethod
    def _validate_size(cls, v: str) -> str:
        if v not in SIZES:
            raise ValueError(f"Unsupported size: {v!r}. Allowed: {list(SIZES)}")
        return v

    @field_validator("template")
    @classmethod
    def _validate_template(cls, v: str) -> str:
        if v not in TEMPLATES:
            raise ValueError(f"Unsupported template: {v!r}. Allowed: {TEMPLATES}")
        return v


class AuditIn(BaseModel):
    variants: list[AdVariant]
    forbidden_claims: list[str] = Field(default_factory=list)
    threshold: int = Field(default=85, ge=0, le=100)


class RunIn(BaseModel):
    product_name: str
    description: str = ""
    brand_name: str | None = None
    brand_profile: BrandIn | None = None
    price: float | None = Field(default=None, ge=0)
    currency: str = "USD"
    features: list[str] | None = None
    export: bool = False


def _safe_attachment_header(filename: str) -> dict[str, str]:
    cleaned = filename.replace("\r", "").replace("\n", "").replace('"', "")
    return {"Content-Disposition": f'attachment; filename="{cleaned}"'}


def _build_brand_and_product(payload: CampaignIn, store: CampaignStore) -> tuple[BrandKit, ProductBrief]:
    saved: dict[str, Any] | None = None
    if payload.brand_id:
        saved = store.get_brand(payload.brand_id)
    elif payload.brand_name and payload.brand_name != "(اسم متجرك) | (Your Store Name)":
        saved = store.get_brand(payload.brand_name)

    fields_set = payload.model_fields_set

    def _pick(field: str, fallback: Any) -> Any:
        if field in fields_set:
            return getattr(payload, field)
        if saved and field in saved and saved[field] not in (None, ""):
            return saved[field]
        return fallback

    lang_val = (
        payload.language
        if "language" in fields_set
        else (saved.get("languages") if saved and saved.get("languages") in ("en", "ar", "bilingual") else payload.language)
    )
    forbidden = (
        payload.forbidden_claims
        if "forbidden_claims" in fields_set
        else (saved.get("forbidden_claims") if saved else [])
    )

    brand = BrandKit(
        brand_name=str(_pick("brand_name", payload.brand_name)),
        brand_name_ar=str(_pick("brand_name_ar", payload.brand_name_ar)),
        brand_name_en=str(_pick("brand_name_en", payload.brand_name_en)),
        tone=str(_pick("tone", payload.tone)),
        target_audience=str(_pick("target_audience", payload.target_audience)),
        target_markets=list(_pick("target_markets", payload.target_markets)),
        forbidden_claims=list(forbidden or []),
        languages=lang_val,
        primary_color=str(_pick("primary_color", payload.primary_color)),
        secondary_color=str(_pick("secondary_color", payload.secondary_color)),
        accent_color=str(_pick("accent_color", payload.accent_color)),
    )
    product = ProductBrief(
        product_name=payload.product_name,
        description=payload.description,
        monthly_budget=payload.budget,
        price=payload.price,
        currency=payload.currency,
        unique_selling_points=list(payload.unique_selling_points),
        offer=payload.offer,
        discount_percent=payload.discount_percent,
        landing_page_url=payload.landing_page_url,
        objective=payload.objective,
        guarantee=payload.guarantee,
        shipping_offer=payload.shipping_offer,
        social_proof=payload.social_proof,
    )
    return brand, product


def create_app(
    settings: Settings | None = None,
    db_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> FastAPI:
    """Application factory: zero import-time side effects, isolated per-call storage."""
    cfg = settings or Settings.from_env()
    resolved_db = Path(db_path) if db_path is not None else cfg.db_path
    outputs = Path(output_dir) if output_dir is not None else cfg.outputs_path

    store = CampaignStore(resolved_db)
    memory = BrandMemory(resolved_db)
    agent = AdForgeAgent(settings=cfg, brand_memory=memory)

    app = FastAPI(title="AdForge Studio", version="2.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )

    @app.middleware("http")
    async def security_and_auth_middleware(request: Request, call_next: Any) -> Response:
        # Enforce optional API key on all /api/* endpoints (leaving /health, /, OPTIONS open)
        if cfg.api_key and request.url.path.startswith("/api/") and request.method != "OPTIONS":
            provided = request.headers.get("x-api-key", "").strip()
            if not provided:
                auth_header = request.headers.get("authorization", "").strip()
                if auth_header.lower().startswith("bearer "):
                    provided = auth_header[7:].strip()
            if not provided or not hmac.compare_digest(provided, cfg.api_key):
                return Response(
                    content=json.dumps({"detail": "Unauthorized: valid X-API-Key or Bearer token required"}),
                    status_code=401,
                    media_type="application/json",
                    headers={
                        "X-Content-Type-Options": "nosniff",
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                    },
                )

        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
        )
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        db_ok = store.ping()
        if not db_ok:
            raise HTTPException(status_code=503, detail="Database health check failed")
        return {
            "status": "ok",
            "service": "adforge-agent",
            "version": "2.0.0",
            "provider": agent.llm.name,
            "db": "ok",
        }

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    # -- Unified Brand CRUD (plus legacy /api/brand aliases) --------------
    def _save_brand_payload(payload: BrandIn) -> dict[str, Any]:
        raw = payload.model_dump()
        lang = raw.get("languages") or raw.get("language") or "bilingual"
        forbidden = list(dict.fromkeys(list(raw.get("forbidden_claims") or []) + list(raw.get("forbidden_words") or [])))
        record = {
            "brand_name": raw["brand_name"],
            "brand_name_ar": raw["brand_name_ar"],
            "brand_name_en": raw["brand_name_en"],
            "tone": raw["tone"],
            "target_audience": raw["target_audience"],
            "forbidden_claims": forbidden,
            "visual_style": raw["visual_style"],
            "primary_color": raw["primary_color"],
            "secondary_color": raw["secondary_color"],
            "accent_color": raw["accent_color"],
            "languages": lang,
            "target_markets": raw["target_markets"],
            "website_url": raw["website_url"],
            "default_currency": raw["default_currency"],
        }
        brand_id = store.save_brand(record)
        saved = store.get_brand(brand_id) or record
        return {"brand_id": brand_id, "brand": saved}

    @app.get("/api/brands")
    def list_brands() -> dict[str, Any]:
        return {"brands": store.list_brands()}

    @app.post("/api/brands")
    def create_or_update_brand(payload: BrandIn) -> dict[str, Any]:
        return _save_brand_payload(payload)

    @app.get("/api/brands/{brand_key}")
    def get_brand_v2(brand_key: str) -> dict[str, Any]:
        found = store.get_brand(brand_key)
        if found is None:
            raise HTTPException(status_code=404, detail="Brand profile not found")
        return {"brand": found}

    @app.put("/api/brands/{brand_key}")
    def update_brand_v2(brand_key: str, payload: BrandIn) -> dict[str, Any]:
        existing = store.get_brand(brand_key)
        data = payload.model_dump()
        if existing:
            data["id"] = existing["id"]
        lang = data.get("languages") or data.get("language") or "bilingual"
        forbidden = list(dict.fromkeys(list(data.get("forbidden_claims") or []) + list(data.get("forbidden_words") or [])))
        data["languages"] = lang
        data["forbidden_claims"] = forbidden
        brand_id = store.save_brand(data)
        return {"brand_id": brand_id, "brand": store.get_brand(brand_id)}

    @app.delete("/api/brands/{brand_key}")
    def delete_brand_v2(brand_key: str) -> dict[str, Any]:
        deleted = store.delete_brand(brand_key)
        if not deleted:
            raise HTTPException(status_code=404, detail="Brand profile not found")
        return {"deleted": True, "brand": brand_key}

    # Legacy aliases preserved for backward compatibility
    @app.post("/api/brand")
    def save_brand_legacy(payload: BrandIn) -> dict[str, Any]:
        res = _save_brand_payload(payload)
        # Ensure BrandProfile keys (forbidden_words, language) are also present
        b = dict(res["brand"])
        b.setdefault("forbidden_words", list(b.get("forbidden_claims") or []))
        b.setdefault("language", b.get("languages", "bilingual"))
        return {"brand": b, "brand_id": res["brand_id"]}

    @app.get("/api/brand/{brand_name}")
    def get_brand_legacy(brand_name: str) -> dict[str, Any]:
        profile = memory.get(brand_name)
        if profile is None:
            raise HTTPException(status_code=404, detail="Brand profile not found")
        data = profile.to_dict()
        return {**data, "brand": data}

    @app.delete("/api/brand/{brand_name}")
    def delete_brand_legacy(brand_name: str) -> dict[str, Any]:
        deleted = store.delete_brand(brand_name)
        if not deleted:
            raise HTTPException(status_code=404, detail="Brand profile not found")
        return {"deleted": True, "brand": brand_name}

    # -- Legacy single-agent run endpoint ---------------------------------
    @app.post("/api/run")
    def run_agent(payload: RunIn) -> dict[str, Any]:
        if not payload.product_name.strip():
            raise HTTPException(status_code=422, detail="product_name is required")
        bp_dict = None
        if payload.brand_profile is not None:
            bp = payload.brand_profile
            bp_dict = BrandProfile(
                brand_name=bp.brand_name,
                tone=bp.tone,
                target_audience=bp.target_audience,
                forbidden_words=list(dict.fromkeys(bp.forbidden_words + bp.forbidden_claims)),
                visual_style=bp.visual_style,
                language=bp.language or bp.languages or "bilingual",
            ).to_dict()
        return agent.run(
            product_name=payload.product_name,
            description=payload.description,
            brand_name=payload.brand_name,
            brand_profile=bp_dict,
            price=payload.price,
            currency=payload.currency,
            features=payload.features,
            export=payload.export,
            output_dir=outputs,
        )

    # -- Multi-Agent Campaign Studio endpoints ----------------------------
    @app.post("/api/campaigns/create")
    def create_campaign(payload: CampaignIn) -> dict[str, Any]:
        brand, product = _build_brand_and_product(payload, store)
        plan = run_campaign(
            brand,
            product,
            platforms=payload.platforms,
            max_revisions=payload.max_revisions,
            store=store,
            settings=cfg,
            variants_per_platform=payload.variants_per_platform,
        )
        plan["svgs"] = campaign_svgs(
            plan,
            template=payload.template,
            show_safe_zone=payload.show_safe_zone,
        )
        return plan

    @app.post("/api/campaigns/create/stream")
    async def create_campaign_stream(payload: CampaignIn) -> StreamingResponse:
        brand, product = _build_brand_and_product(payload, store)
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def _hook(ev: dict[str, Any]) -> None:
            await queue.put(("trace", ev))

        async def _producer() -> None:
            try:
                plan = await arun_campaign(
                    brand,
                    product,
                    platforms=payload.platforms,
                    max_revisions=payload.max_revisions,
                    store=store,
                    settings=cfg,
                    variants_per_platform=payload.variants_per_platform,
                    event_hook=_hook,
                )
                plan["svgs"] = campaign_svgs(
                    plan,
                    template=payload.template,
                    show_safe_zone=payload.show_safe_zone,
                )
                await queue.put(("complete", plan))
            except Exception as exc:
                await queue.put(("error", {"detail": str(exc)}))
            finally:
                await queue.put(None)

        async def _event_generator():
            task = asyncio.create_task(_producer())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    ev_name, data = item
                    yield f"event: {ev_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/campaigns")
    def list_campaigns(
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        brand_name: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {
            "campaigns": store.list_campaigns(
                limit=limit,
                offset=offset,
                brand_name=brand_name,
                q=q,
            )
        }

    @app.get("/api/campaigns/{campaign_id}")
    def get_campaign(campaign_id: str) -> dict[str, Any]:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return plan

    @app.delete("/api/campaigns/{campaign_id}")
    def delete_campaign(campaign_id: str) -> dict[str, Any]:
        deleted = store.delete_campaign(campaign_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return {"deleted": True, "campaign_id": campaign_id}

    @app.post("/api/campaigns/{campaign_id}/audit")
    def audit_campaign(campaign_id: str) -> dict[str, Any]:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        brand = BrandKit(**(plan.get("brand") or {}))
        variants = [AdVariant(**v) for v in (plan.get("variants") or [])]
        report = audit_variants(variants, brand, threshold=cfg.critic_pass_threshold)
        report_dict = report.model_dump()
        store.save_audit(campaign_id, report_dict)
        return report_dict

    @app.post("/api/campaigns/{campaign_id}/revise")
    def revise_campaign(campaign_id: str) -> dict[str, Any]:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        brand = BrandKit(**(plan.get("brand") or {}))
        product = ProductBrief(**(plan.get("product") or {}))
        variants = [AdVariant(**v) for v in (plan.get("variants") or [])]
        before = audit_variants(variants, brand, threshold=cfg.critic_pass_threshold)
        revised = revise_variants(variants, brand, report=before, product=product, llm=agent.llm)
        after = audit_variants(revised, brand, threshold=cfg.critic_pass_threshold)
        plan["variants"] = [v.model_dump() for v in revised]
        plan["critic"] = after.model_dump()
        plan["revisions"] = int(plan.get("revisions", 0)) + 1
        store.save_campaign(plan)
        return plan

    @app.get("/api/campaigns/{campaign_id}/audits")
    def get_campaign_audits(campaign_id: str) -> dict[str, Any]:
        if store.get_campaign(campaign_id) is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return {"audits": store.get_audits(campaign_id)}

    @app.get("/api/campaigns/{campaign_id}/optimizations")
    def get_campaign_optimizations(campaign_id: str) -> dict[str, Any]:
        if store.get_campaign(campaign_id) is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return {"optimizations": store.get_optimizations(campaign_id)}

    @app.post("/api/audit")
    def audit_ad_hoc(payload: AuditIn) -> dict[str, Any]:
        brand = BrandKit(forbidden_claims=payload.forbidden_claims)
        return audit_variants(payload.variants, brand, threshold=payload.threshold).model_dump()

    def _safe_id_or_400(campaign_id: str) -> str:
        try:
            return sanitize_campaign_id(campaign_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # -- SVG & Export Endpoints -------------------------------------------
    @app.post("/api/svg/render")
    def render_svg_endpoint(payload: SvgRenderIn) -> Response:
        svg = render_svg(
            payload.headline,
            brand_name=payload.brand_name,
            cta=payload.cta,
            offer=payload.offer,
            primary_color=payload.primary_color,
            secondary_color=payload.secondary_color,
            accent_color=payload.accent_color,
            size=payload.size,
            subtext=payload.subtext,
            template=payload.template,
            show_safe_zone=payload.show_safe_zone,
        )
        return Response(svg, media_type="image/svg+xml; charset=utf-8")

    def _serve_campaign_svg(
        campaign_id: str,
        ratio: str,
        template: str,
        safe_zone: bool,
    ) -> Response:
        cleaned_ratio = ratio[:-4] if ratio.endswith(".svg") else ratio
        if cleaned_ratio not in SIZES:
            raise HTTPException(status_code=422, detail=f"Unsupported SVG ratio: {ratio!r}")
        if template not in TEMPLATES:
            raise HTTPException(status_code=422, detail=f"Unsupported template: {template!r}")
        safe_id = _safe_id_or_400(campaign_id)
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        ratio_map = {"1:1": "square", "9:16": "story", "16:9": "landscape"}
        key = ratio_map.get(cleaned_ratio, cleaned_ratio)
        svgs = campaign_svgs(plan, template=template, show_safe_zone=safe_zone)
        return Response(
            svgs[key],
            media_type="image/svg+xml; charset=utf-8",
            headers=_safe_attachment_header(f"campaign-{safe_id}-{key}.svg"),
        )

    @app.get("/api/campaigns/{campaign_id}/svg/{ratio}")
    def get_campaign_svg(
        campaign_id: str,
        ratio: str,
        template: str = Query(default="bold_gradient"),
        safe_zone: bool = Query(default=False),
    ) -> Response:
        return _serve_campaign_svg(campaign_id, ratio, template, safe_zone)

    @app.get("/api/campaigns/{campaign_id}/creatives/{ratio}")
    def get_campaign_creative_svg(
        campaign_id: str,
        ratio: str,
        template: str = Query(default="bold_gradient"),
        safe_zone: bool = Query(default=False),
    ) -> Response:
        return _serve_campaign_svg(campaign_id, ratio, template, safe_zone)

    @app.get("/api/campaigns/{campaign_id}/export.zip")
    def download_zip(
        campaign_id: str,
        template: str = Query(default="bold_gradient"),
    ) -> Response:
        if template not in TEMPLATES:
            raise HTTPException(status_code=422, detail=f"Unsupported template: {template!r}")
        safe_id = _safe_id_or_400(campaign_id)
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return Response(
            export_zip_bytes(plan, template=template),
            media_type="application/zip",
            headers=_safe_attachment_header(f"campaign-{safe_id}.zip"),
        )

    def _csv_response(campaign_id: str, suffix: str, content: str) -> PlainTextResponse:
        safe_id = _safe_id_or_400(campaign_id)
        return PlainTextResponse(
            content,
            media_type="text/csv; charset=utf-8",
            headers=_safe_attachment_header(f"campaign-{safe_id}-{suffix}.csv"),
        )

    @app.get("/api/campaigns/{campaign_id}/meta.csv")
    def download_meta_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _csv_response(campaign_id, "meta", meta_ads_csv(plan))

    @app.get("/api/campaigns/{campaign_id}/google.csv")
    def download_google_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _csv_response(campaign_id, "google", google_ads_csv(plan))

    @app.get("/api/campaigns/{campaign_id}/tiktok.csv")
    def download_tiktok_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _csv_response(campaign_id, "tiktok", tiktok_ads_csv(plan))

    @app.get("/api/campaigns/{campaign_id}/snapchat.csv")
    def download_snapchat_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _csv_response(campaign_id, "snapchat", snapchat_ads_csv(plan))

    @app.get("/api/campaigns/{campaign_id}/x.csv")
    def download_x_csv(campaign_id: str) -> PlainTextResponse:
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return _csv_response(campaign_id, "x", x_ads_csv(plan))

    @app.get("/api/campaigns/{campaign_id}/preview.html")
    def download_preview_html(
        campaign_id: str,
        template: str = Query(default="bold_gradient"),
    ) -> HTMLResponse:
        if template not in TEMPLATES:
            raise HTTPException(status_code=422, detail=f"Unsupported template: {template!r}")
        plan = store.get_campaign(campaign_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return HTMLResponse(preview_html(plan, template=template))

    # -- Hardened, LFI-Free Performance Optimizer -------------------------
    @app.post("/api/optimize")
    async def optimize_upload(
        file: UploadFile = File(...),
        campaign_id: str = Form(default=""),
        campaign_id_q: str = Query(default="", alias="campaign_id"),
        target_roas: float = Query(default=3.0, gt=0),
    ) -> dict[str, Any]:
        raw_bytes = await file.read(cfg.max_upload_bytes + 1)
        if len(raw_bytes) > cfg.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size of {cfg.max_upload_bytes} bytes",
            )
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail="Uploaded CSV must be valid UTF-8 text") from exc

        linked_id = (campaign_id or campaign_id_q or "").strip()
        plan: dict[str, Any] | None = None
        if linked_id:
            plan = store.get_campaign(linked_id)
            if plan is None:
                raise HTTPException(status_code=404, detail=f"Campaign not found: {linked_id}")

        try:
            result = optimize_csv_text(text, campaign_plan=plan, llm=agent.llm, target_roas=target_roas)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if linked_id:
            opt_id = store.save_optimization(linked_id, result)
            result["optimization_id"] = opt_id
        return result

    return app


_DEFAULT_APP: FastAPI | None = None


def get_app() -> FastAPI:
    """Lazy ASGI app accessor (avoids import-time DB creation)."""
    global _DEFAULT_APP
    if _DEFAULT_APP is None:
        _DEFAULT_APP = create_app()
    return _DEFAULT_APP


def __getattr__(name: Literal["app"] | str) -> Any:
    if name == "app":
        return get_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    _settings = Settings.from_env()
    uvicorn.run(get_app(), host=_settings.host, port=_settings.port)
