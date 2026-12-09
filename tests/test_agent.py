import json

from agent.engine import CommercePulseAgent
from agent.llm import MockLLM, get_llm_provider
from config import Settings
from tools.brand_memory import BrandMemory


def _agent(tmp_path):
    return CommercePulseAgent(
        settings=Settings(llm_provider="mock"),
        brand_memory=BrandMemory(tmp_path / "brand_memory.db"),
    )


def test_mock_provider_selected():
    assert isinstance(get_llm_provider(Settings(llm_provider="mock")), MockLLM)


def test_agent_loop_end_to_end(tmp_path):
    agent = _agent(tmp_path)
    result = agent.run(
        product_name="Vitamin C Glow Serum",
        description="Brightening serum for sensitive skin.",
        brand_profile={
            "brand_name": "Noor Beauty",
            "tone": "warm",
            "target_audience": "women 25-40",
            "forbidden_words": ["cheap"],
            "visual_style": "bright studio",
        },
        price=39,
        export=True,
        output_dir=tmp_path / "outputs",
    )
    # Plan -> Execute -> Self-Critique -> Final, structured JSON throughout.
    assert [s["tool"] for s in result["plan"]] == [
        "brand_memory",
        "product_analyzer",
        "campaign_generator",
        "self_critique",
        "export_bundle",
    ]
    assert len(result["logs"]) == 5
    assert all(log["status"] == "ok" for log in result["logs"])
    assert result["critique"]["passed"] is True
    assert result["critique"]["score"] == 100
    assert result["final"]["ready_to_publish"] is True
    assert result["campaign"]["seo"]["description_ar"]
    assert result["export"]["markdown_path"].endswith(".md")
    json.dumps(result, ensure_ascii=False)  # fully JSON-serialisable
    # Brand profile was persisted by the loop.
    assert agent.brand_memory.get("Noor Beauty") is not None


def test_agent_uses_saved_brand_and_defaults(tmp_path):
    agent = _agent(tmp_path)
    result = agent.run(product_name="Smart Wireless Charger", description="fast wireless charger")
    assert result["brand"]["brand_name"] == "Your Brand"
    assert result["analysis"]["category"] == "electronics"
