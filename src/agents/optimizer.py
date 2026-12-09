"""Optimizer agent: performance CSV -> metrics, classification, Round 2."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from models.schemas import PerformanceMetrics


def parse_metrics_csv(source: str | Path) -> list[PerformanceMetrics]:
    text = Path(source).read_text(encoding="utf-8") if Path(str(source)).exists() \
        and "\n" not in str(source) else str(source)
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        rows.append(PerformanceMetrics(
            variant_id=row.get("variant_id", ""), platform=row.get("platform", ""),
            impressions=int(float(row.get("impressions") or 0)),
            clicks=int(float(row.get("clicks") or 0)),
            spend=float(row.get("spend") or 0),
            conversions=float(row.get("conversions") or 0),
            revenue=float(row.get("revenue") or 0),
        ).compute())
    return rows


def optimize(source: str | Path) -> dict:
    metrics = parse_metrics_csv(source)
    winners = [m for m in metrics if m.classification == "winner"]
    round2 = []
    for i, m in enumerate(winners or metrics[:1]):
        round2.append({
            "variant_id": f"{m.variant_id}-r2", "platform": m.platform,
            "based_on": m.variant_id, "classification_basis": m.classification,
            "hook_en": "Back by popular demand — see why customers love it",
            "hook_ar": "رجع بطلبكم — شوف ليش يحبه العملاء",
            "recommendation": "Scale budget +20% and refresh creative angle"
            if m.classification == "winner" else "Refresh hook and creative, retest",
            "metrics": {"ctr": m.ctr, "cpc": m.cpc, "cpa": m.cpa, "roas": m.roas},
        })
    return {
        "metrics": [m.model_dump() for m in metrics],
        "summary": {
            "variants": len(metrics),
            "winners": len(winners),
            "fatigued": sum(1 for m in metrics if m.classification == "fatigued"),
            "underperforming": sum(1 for m in metrics
                                   if m.classification == "underperforming"),
            "total_spend": round(sum(m.spend for m in metrics), 2),
            "total_revenue": round(sum(m.revenue for m in metrics), 2),
        },
        "round2_variants": round2,
    }
