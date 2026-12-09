# AdForge (`adforge-agent`)

[![CI](https://github.com/AKARI112/adforge-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/AKARI112/adforge-agent/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**AdForge** is an autonomous multi-agent marketing automation & ad campaign
studio that turns a brand kit and product brief into ready-to-launch,
policy-checked, multi-platform ad campaigns in **English and Arabic (RTL)** —
with programmatic SVG ad creatives, AI image/video prompt packs, bulk export
spreadsheets, and post-launch ROAS/CTR optimization loops.

It runs fully offline in mock mode (`LLM_PROVIDER=mock`, the default), and can
use **Anthropic Claude**, **OpenAI / Codex-compatible**, or local **Ollama** providers via `.env`.
It also includes a multi-agent Campaign Studio: Strategist → Creative → Critic
(Evaluator-Optimizer auto-revision), programmatic SVG ad creatives (EN + Arabic RTL),
UTM links, Meta/Google bulk CSV + ZIP exports, and a ROAS/CTR performance optimizer.

## ملخص بالعربية

**AdForge** وكيل ذكاء اصطناعي مستقل لعمليات التجارة الإلكترونية
والتسويق. يحلّل المنتجات (التموضع، نقاط القوة، شرائح الأسعار، وآلام العملاء)،
ويحفظ هوية علامتك التجارية (النبرة، الجمهور، الكلمات الممنوعة، الأسلوب
البصري) في قاعدة بيانات SQLite محلية، ثم يولّد أوصاف منتجات محسّنة لمحركات
البحث وإعلانات Meta وTikTok وسيناريوهات فيديو قصيرة بالعربية والإنجليزية.
يعمل بالكامل دون اتصال في وضع `mock`، ويمكن ربطه بـ Anthropic Claude أو
OpenAI عبر ملف `.env`. يتضمن لوحة تحكم ويب تدعم العربية (RTL) والإنجليزية
(LTR)، وواجهة سطر أوامر، وخادم MCP للربط مع Claude Code.

## Brand identity templates | قوالب هوية العلامة

Two ready-to-fill bilingual templates ship with the project. Replace every
value in parentheses — e.g. `(اسم متجرك)` / `(Your Store Name)` — with your
store's real values:

- **`brand_kit_bilingual.json`** — the machine-readable brand kit the agent
  reads directly (brand name, tone, target audience, forbidden words, visual
  style, language) plus extended identity, messaging, channel, operations,
  and compliance sections. Pass it as `brand_profile` when running the agent,
  or save it through the dashboard/CLI.
- **`design.md`** — the human-readable visual identity guide for you and your
  designer: colors, typography, logo rules, product photography, and social
  design sizes. Keep both files in sync when your identity changes.

يأتي المشروع مع قالبين ثنائيي اللغة جاهزين للتعبئة: استبدل كل قيمة بين
قوسين مثل `(اسم متجرك)` بقيم متجرك الحقيقية. ملف `brand_kit_bilingual.json`
هو نسخة الوكيل التي يقرأها آليًا، وملف `design.md` هو مرجع الهوية البصرية
المقروء لك ولمصممك.

## Architecture

```mermaid
flowchart TD
    CLI[CLI<br/>src/cli.py] --> Agent
    Web[Web Dashboard + REST API<br/>src/web/app.py] --> Agent
    MCP[MCP stdio server<br/>src/mcp_server.py] --> Agent
    Agent[Agent Engine<br/>Plan → Execute Tools → Self-Critique → Final] --> LLM{LLM Provider<br/>mock / anthropic / openai / ollama}
    Agent --> BM[brand_memory<br/>SQLite data/brand_memory.db]
    Agent --> PA[product_analyzer<br/>positioning · USP · pricing · pain points]
    Agent --> CG[campaign_generator<br/>bilingual AR/EN SEO · Meta/TikTok ads · video scripts]
    Agent --> EB[export_bundle<br/>outputs/*.md + *.json]
    CLI --> Studio[Multi-Agent Studio]
    Web --> Studio
    MCP --> Studio
    Studio --> Strategist --> Creative --> Critic
    Critic -->|score < 85, auto-revise x2| Creative
    Critic -->|score >= 85| Finalize[Finalize + SQLite]
    Finalize --> SVG[SVG Renderer 1:1 / 9:16 / 16:9]
    Finalize --> Export[CSV / ZIP Exporter]
    Optimizer[Performance Optimizer<br/>CTR CPC CPA ROAS] --> Creative
```

## Project structure

```text
adforge-agent/
├── pyproject.toml
├── requirements.txt
├── .env.example
├── src/
│   ├── config.py            # Settings from .env
│   ├── cli.py               # Typer CLI
│   ├── mcp_server.py        # MCP stdio server (official mcp SDK)
│   ├── agent/
│   │   ├── engine.py        # Tool-calling loop + self-critique
│   │   └── llm.py           # mock / anthropic / openai / ollama providers
│   ├── tools/
│   │   ├── brand_memory.py  # SQLite brand profiles
│   │   ├── product_analyzer.py
│   │   ├── campaign_generator.py
│   │   └── export_bundle.py
│   └── web/
│       ├── app.py           # FastAPI backend
│       └── static/index.html# RTL/LTR dashboard (AR/EN toggle)
├── tests/                   # pytest: agent loop, SQLite, tools, FastAPI
├── data/                    # brand_memory.db lives here (git-ignored)
└── outputs/                 # exported bundles (git-ignored)
```

## Quickstart

Requires Python 3.11+.

```bash
git clone <your-repo-url> adforge-agent
cd adforge-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # defaults to LLM_PROVIDER=mock (offline)

# Run the test suite
python -m pytest -q

# Start the web dashboard
PYTHONPATH=src uvicorn web.app:app --host 127.0.0.1 --port 8000
# → open http://127.0.0.1:8000  (health check: http://127.0.0.1:8000/health)
```

### Live LLM providers

Edit `.env`:

```dotenv
# Anthropic Claude
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
MODEL_NAME=claude-3-5-sonnet-latest

# — or — OpenAI / Codex-compatible
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
MODEL_NAME=gpt-4o-mini
# OPENAI_BASE_URL=https://your-compatible-endpoint/v1
```

Never commit your real `.env` (it is git-ignored).


## Campaign Studio (multi-agent)

Zero-API-key bilingual demo in mock mode:

```bash
PYTHONPATH=src python -m cli init-brand --name "(اسم متجرك)" --colors "#111827,#F59E0B,#2563EB" --lang bilingual
PYTHONPATH=src python -m cli create --brand examples/brand_kit_bilingual.json \
  --product "(اسم منتجك)" --brief examples/product_brief.json --budget 1500 \
  --platforms meta_feed,meta_reels,tiktok,snapchat,google_search --provider mock
PYTHONPATH=src python -m cli iterate --campaign <campaign_id> --metrics examples/sample_metrics.csv
PYTHONPATH=src python -m cli export --campaign <campaign_id> --format zip --out ./exports
PYTHONPATH=src python -m cli serve --port 8000   # Web Campaign Studio
PYTHONPATH=src python -m cli mcp                 # MCP stdio server
```

The web studio (dark mode, RTL/LTR toggle) offers a campaign creation form,
switchable SVG creative gallery (1:1, 9:16, 16:9), ad cards with Critic score
badges and image/video prompt sections, funnel budget bar, A/B matrix, CSV
optimizer upload, and ZIP/CSV downloads. MCP tools include `generate_campaign`,
`audit_ad_copy`, `render_svg_creatives`, and `optimize_campaign_metrics`
alongside the original brand/product tools. Docker: `docker compose up --build`.

## CLI usage

```bash
export PYTHONPATH=src

# Save a brand profile
python -m cli brand save "(اسم متجرك)" --tone "warm, premium" \
  --audience "women 25-40 in Saudi Arabia" --forbidden "cheap,guaranteed cure"
python -m cli brand list

# Run the full agent loop (structured JSON output)
python -m cli run "Vitamin C Glow Serum" \
  --description "Brightening serum for sensitive skin" \
  --brand "(اسم متجرك)" --price 39 --export

# Serve the dashboard
python -m cli serve --host 127.0.0.1 --port 8000
```

## REST API

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Web dashboard (RTL/LTR, Arabic/English toggle) |
| `GET` | `/health` | Health check |
| `GET` | `/api/brands` | List saved brand profiles |
| `POST` | `/api/brand` | Save/update a brand profile |
| `GET` | `/api/brand/{brand_name}` | Get one brand profile |
| `POST` | `/api/run` | Run the agent on a product |

```bash
curl -X POST http://127.0.0.1:8000/api/run \
  -H 'Content-Type: application/json' \
  -d '{"product_name":"Vitamin C Glow Serum",
       "description":"Brightening serum for sensitive skin",
       "brand_name":"(اسم متجرك)","price":39,"export":true}'
```

The response contains the plan, step-by-step tool logs, product analysis,
bilingual campaign (SEO copy, Meta/TikTok ads, video scripts), the
self-critique result, and export paths when `export` is `true`.

## MCP server

Expose the tools to Claude Code or any MCP client over stdio. Example
configuration (adjust the absolute path):

```json
{
  "mcpServers": {
    "adforge": {
      "command": "/absolute/path/to/adforge-agent/.venv/bin/python",
      "args": ["-m", "mcp_server"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/adforge-agent/src",
        "LLM_PROVIDER": "mock"
      }
    }
  }
}
```

Tools exposed: `save_brand_profile`, `get_brand_profile`,
`analyze_product_tool`, `generate_campaign_tool`, `run_agent_tool`,
`export_campaign_bundle`.

## Testing

```bash
source .venv/bin/activate
python -m pytest -q
```

Tests cover the agent loop, SQLite brand memory, tool execution, and the
FastAPI endpoints — all offline in mock mode.

## License

MIT — see [LICENSE](LICENSE).
