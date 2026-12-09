"""Orchestrator: Strategist -> Creative -> Critic -> revise -> Finalize."""
from __future__ import annotations

import uuid

from agents.creative import generate_variants
from agents.critic import audit_variants, revise_variants
from agents.strategist import build_strategy
from models.schemas import BrandKit, CampaignPlan, ProductBrief


def run_campaign(brand: BrandKit, product: ProductBrief,
                 platforms: list[str] | None = None, max_revisions: int = 2,
                 store=None, initial_variants=None) -> dict:
    trace: list[dict] = []

    def log(agent: str, detail: str) -> None:
        trace.append({"step": len(trace) + 1, "agent": agent, "detail": detail})

    strategy = build_strategy(brand, product)
    log("strategist", f"{len(strategy['personas'])} personas, "
                      f"{len(strategy['angles'])} angles, funnel split ready")
    variants = initial_variants or generate_variants(brand, product, platforms)
    log("creative", f"Generated {len(variants)} platform variants")
    critic = audit_variants(variants, brand)
    log("critic", f"Score {critic.score}/100, flags={len(critic.policy_flags)}, "
                  f"violations={len(critic.char_limit_violations)}")
    revisions = 0
    while critic.score < 85 and revisions < max_revisions:
        variants = revise_variants(variants, brand)
        revisions += 1
        critic = audit_variants(variants, brand)
        log("critic", f"Auto-revision {revisions}: score now {critic.score}/100")
    plan = CampaignPlan(
        campaign_id=uuid.uuid4().hex[:12], brand=brand, product=product,
        personas=strategy["personas"], angles=strategy["angles"],
        ab_hypotheses=strategy["ab_hypotheses"],
        funnel_budget_split=strategy["funnel_budget_split"],
        variants=variants, critic=critic, trace=trace, revisions=revisions,
    )
    log("orchestrator", "Finalized campaign plan")
    plan.trace = trace
    result = plan.model_dump()
    if store is not None:
        store.save_campaign(result)
    return result
