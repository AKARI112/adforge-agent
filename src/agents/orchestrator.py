"""Orchestrator: Strategist -> Creative -> Critic -> Blocker-Aware Revise -> Finalize (sync & async)."""
from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from agent.llm import get_llm_provider
from agents.creative import generate_variants
from agents.critic import audit_variants, revise_variants
from agents.strategist import build_strategy
from config import Settings
from models.schemas import AdVariant, BrandKit, CampaignPlan, ProductBrief


def _normalize_variants(items: list[Any]) -> list[AdVariant]:
    return [v if isinstance(v, AdVariant) else AdVariant(**v) for v in items]


def _variants_fingerprint(variants: list[AdVariant]) -> tuple[tuple[str, str, str, str, str, str], ...]:
    return tuple(
        (v.variant_id, v.hook, v.headline, v.primary_text, v.description, v.cta)
        for v in variants
    )


def _make_trace_event(step: int, agent: str, detail: str, *, status: str = "ok", duration_ms: float = 0.0) -> dict[str, Any]:
    return {
        "step": step,
        "agent": agent,
        "status": status,
        "detail": detail,
        "duration_ms": round(duration_ms, 2),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def run_campaign(
    brand: BrandKit,
    product: ProductBrief,
    platforms: list[str] | None = None,
    max_revisions: int = 2,
    store: Any = None,
    initial_variants: list[AdVariant] | None = None,
    llm: Any = None,
    settings: Settings | None = None,
    variants_per_platform: int = 1,
    event_hook: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Run the synchronous multi-agent campaign studio workflow."""
    started_at = time.perf_counter()
    cfg = settings or Settings.from_env()
    provider_obj = llm if llm is not None else get_llm_provider(cfg)
    provider_name = getattr(provider_obj, "name", cfg.llm_provider)
    model_name = getattr(provider_obj, "model", cfg.model_name) or cfg.model_name
    threshold = int(getattr(cfg, "critic_pass_threshold", 85))

    trace: list[dict[str, Any]] = []

    def emit(agent: str, detail: str, *, status: str = "ok", duration_ms: float = 0.0) -> None:
        ev = _make_trace_event(len(trace) + 1, agent, detail, status=status, duration_ms=duration_ms)
        trace.append(ev)
        if event_hook is not None:
            event_hook(ev)

    # 1. Strategist
    t0 = time.perf_counter()
    strategy = build_strategy(brand, product, platforms=platforms, llm=provider_obj)
    emit(
        "strategist",
        f"{len(strategy['personas'])} personas, {len(strategy['angles'])} angles, "
        f"objective={product.objective} funnel & {len(strategy['platform_budget_split'])} platform splits ready",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )

    # 2. Creative
    t1 = time.perf_counter()
    if initial_variants is not None:
        variants = _normalize_variants(initial_variants)
        emit(
            "creative",
            f"Loaded {len(variants)} caller-supplied variants",
            duration_ms=(time.perf_counter() - t1) * 1000.0,
        )
    else:
        variants = generate_variants(
            brand,
            product,
            platforms=platforms,
            strategy=strategy,
            llm=provider_obj,
            variants_per_platform=variants_per_platform,
        )
        emit(
            "creative",
            f"Generated {len(variants)} platform-native variants",
            duration_ms=(time.perf_counter() - t1) * 1000.0,
        )

    # 3. Critic Audit + Blocker-Aware Revision Loop with Stall Guard
    t2 = time.perf_counter()
    critic = audit_variants(variants, brand, threshold=threshold)
    emit(
        "critic",
        f"Score {critic.score}/100, passed={critic.passed}, blockers={critic.blockers_count}, "
        f"flags={len(critic.policy_flags)}, violations={len(critic.char_limit_violations)}",
        status="ok" if critic.passed else "warning",
        duration_ms=(time.perf_counter() - t2) * 1000.0,
    )

    revisions = 0
    max_rev = max(0, int(max_revisions))
    while (not critic.passed or critic.blockers_count > 0 or critic.score < threshold) and revisions < max_rev:
        prev_fp = _variants_fingerprint(variants)
        prev_score = critic.score
        prev_blockers = critic.blockers_count

        t_rev = time.perf_counter()
        variants = revise_variants(
            variants,
            brand,
            report=critic,
            product=product,
            llm=provider_obj,
        )
        revisions += 1
        critic = audit_variants(variants, brand, threshold=threshold)
        emit(
            "critic",
            f"Auto-revision {revisions}: score now {critic.score}/100, "
            f"passed={critic.passed}, blockers={critic.blockers_count}",
            status="ok" if critic.passed else "warning",
            duration_ms=(time.perf_counter() - t_rev) * 1000.0,
        )

        if (
            _variants_fingerprint(variants) == prev_fp
            and critic.score == prev_score
            and critic.blockers_count == prev_blockers
        ):
            emit("orchestrator", "Revision stall guard triggered; stopping revision loop", status="warning")
            break

    total_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    telemetry: dict[str, Any] = {
        "provider": provider_name,
        "model": model_name,
        "total_duration_ms": total_ms,
        "revisions": revisions,
        "variants_count": len(variants),
        "blockers_remaining": critic.blockers_count,
        "critic_threshold": threshold,
        "llm_usage": strategy.get("_llm_usage") or {},
    }

    strategy_view = {
        "personas": strategy["personas"],
        "angles": strategy["angles"],
        "ab_hypotheses": strategy["ab_hypotheses"],
        "funnel_budget_split": strategy["funnel_budget_split"],
        "platform_budget_split": strategy["platform_budget_split"],
        "projected_kpis": strategy["projected_kpis"],
    }

    plan = CampaignPlan(
        campaign_id=uuid.uuid4().hex[:12],
        brand=brand,
        product=product,
        strategy=strategy_view,
        personas=strategy["personas"],
        angles=strategy["angles"],
        ab_hypotheses=strategy["ab_hypotheses"],
        funnel_budget_split=strategy["funnel_budget_split"],
        platform_budget_split=strategy["platform_budget_split"],
        projected_kpis=strategy["projected_kpis"],
        variants=variants,
        critic=critic,
        trace=trace,
        revisions=revisions,
        provider=provider_name,
        model_name=model_name,
        telemetry=telemetry,
        schema_version="2.0",
    )
    emit("orchestrator", "Finalized campaign plan", duration_ms=total_ms)
    plan.trace = trace
    result = plan.model_dump()
    if store is not None:
        store.save_campaign(result)
    return result


async def arun_campaign(
    brand: BrandKit,
    product: ProductBrief,
    platforms: list[str] | None = None,
    max_revisions: int = 2,
    store: Any = None,
    initial_variants: list[AdVariant] | None = None,
    llm: Any = None,
    settings: Settings | None = None,
    variants_per_platform: int = 1,
    event_hook: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Run the multi-agent campaign studio workflow asynchronously with optional SSE event hook."""
    started_at = time.perf_counter()
    cfg = settings or Settings.from_env()
    provider_obj = llm if llm is not None else get_llm_provider(cfg)
    provider_name = getattr(provider_obj, "name", cfg.llm_provider)
    model_name = getattr(provider_obj, "model", cfg.model_name) or cfg.model_name
    threshold = int(getattr(cfg, "critic_pass_threshold", 85))

    trace: list[dict[str, Any]] = []

    async def emit(agent: str, detail: str, *, status: str = "ok", duration_ms: float = 0.0) -> None:
        ev = _make_trace_event(len(trace) + 1, agent, detail, status=status, duration_ms=duration_ms)
        trace.append(ev)
        if event_hook is not None:
            res = event_hook(ev)
            if inspect.isawaitable(res):
                await res

    t0 = time.perf_counter()
    strategy = await asyncio.to_thread(build_strategy, brand, product, platforms, provider_obj)
    await emit(
        "strategist",
        f"{len(strategy['personas'])} personas, {len(strategy['angles'])} angles, "
        f"objective={product.objective} funnel & {len(strategy['platform_budget_split'])} platform splits ready",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )

    t1 = time.perf_counter()
    if initial_variants is not None:
        variants = _normalize_variants(initial_variants)
        await emit(
            "creative",
            f"Loaded {len(variants)} caller-supplied variants",
            duration_ms=(time.perf_counter() - t1) * 1000.0,
        )
    else:
        variants = await asyncio.to_thread(
            generate_variants,
            brand,
            product,
            platforms,
            strategy,
            provider_obj,
            variants_per_platform,
        )
        await emit(
            "creative",
            f"Generated {len(variants)} platform-native variants",
            duration_ms=(time.perf_counter() - t1) * 1000.0,
        )

    t2 = time.perf_counter()
    critic = await asyncio.to_thread(audit_variants, variants, brand, threshold)
    await emit(
        "critic",
        f"Score {critic.score}/100, passed={critic.passed}, blockers={critic.blockers_count}, "
        f"flags={len(critic.policy_flags)}, violations={len(critic.char_limit_violations)}",
        status="ok" if critic.passed else "warning",
        duration_ms=(time.perf_counter() - t2) * 1000.0,
    )

    revisions = 0
    max_rev = max(0, int(max_revisions))
    while (not critic.passed or critic.blockers_count > 0 or critic.score < threshold) and revisions < max_rev:
        prev_fp = _variants_fingerprint(variants)
        prev_score = critic.score
        prev_blockers = critic.blockers_count

        t_rev = time.perf_counter()
        variants = await asyncio.to_thread(
            revise_variants,
            variants,
            brand,
            report=critic,
            product=product,
            llm=provider_obj,
        )
        revisions += 1
        critic = await asyncio.to_thread(audit_variants, variants, brand, threshold)
        await emit(
            "critic",
            f"Auto-revision {revisions}: score now {critic.score}/100, "
            f"passed={critic.passed}, blockers={critic.blockers_count}",
            status="ok" if critic.passed else "warning",
            duration_ms=(time.perf_counter() - t_rev) * 1000.0,
        )

        if (
            _variants_fingerprint(variants) == prev_fp
            and critic.score == prev_score
            and critic.blockers_count == prev_blockers
        ):
            await emit("orchestrator", "Revision stall guard triggered; stopping revision loop", status="warning")
            break

    total_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    telemetry: dict[str, Any] = {
        "provider": provider_name,
        "model": model_name,
        "total_duration_ms": total_ms,
        "revisions": revisions,
        "variants_count": len(variants),
        "blockers_remaining": critic.blockers_count,
        "critic_threshold": threshold,
        "llm_usage": strategy.get("_llm_usage") or {},
    }

    strategy_view = {
        "personas": strategy["personas"],
        "angles": strategy["angles"],
        "ab_hypotheses": strategy["ab_hypotheses"],
        "funnel_budget_split": strategy["funnel_budget_split"],
        "platform_budget_split": strategy["platform_budget_split"],
        "projected_kpis": strategy["projected_kpis"],
    }

    plan = CampaignPlan(
        campaign_id=uuid.uuid4().hex[:12],
        brand=brand,
        product=product,
        strategy=strategy_view,
        personas=strategy["personas"],
        angles=strategy["angles"],
        ab_hypotheses=strategy["ab_hypotheses"],
        funnel_budget_split=strategy["funnel_budget_split"],
        platform_budget_split=strategy["platform_budget_split"],
        projected_kpis=strategy["projected_kpis"],
        variants=variants,
        critic=critic,
        trace=trace,
        revisions=revisions,
        provider=provider_name,
        model_name=model_name,
        telemetry=telemetry,
        schema_version="2.0",
    )
    await emit("orchestrator", "Finalized campaign plan", duration_ms=total_ms)
    plan.trace = trace
    result = plan.model_dump()
    if store is not None:
        if hasattr(store, "asave_campaign"):
            await store.asave_campaign(result)
        else:
            await asyncio.to_thread(store.save_campaign, result)
    return result
