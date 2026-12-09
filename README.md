# AdForge Studio (`adforge-agent` v2.0)

[![CI](https://github.com/AKARI112/adforge-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/AKARI112/adforge-agent/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**AdForge Studio** is a production-hardened, bilingual (**English & Arabic RTL**) autonomous multi-agent ad campaign studio. It transforms a brand kit and product brief into policy-checked, platform-native ad campaigns across **6 platforms** (`Meta Feed`, `Meta Reels`, `TikTok`, `Snapchat`, `Google Search RSA`, and `X`), with multi-template SVG ad creatives, AI image/video prompt packs, formula-safe bulk CSVs + SHA-256 ZIP bundles, live SSE streaming, and a closed-loop ROAS/CTR performance optimizer.

It runs **100% offline with zero API keys** in default `mock` mode (`LLM_PROVIDER=mock`), and supports live **Anthropic Claude**, **OpenAI / Codex-compatible**, and local **Ollama** providers with automatic JSON schema repair, retries, telemetry, and fallback chains.

> 📖 **مقترحات التطوير الشامل وخارطة الطريق بالعربية:** راجع [DEVELOPMENT_PROPOSALS_AR.md](DEVELOPMENT_PROPOSALS_AR.md) للاطلاع على خارطة الطريق الاستراتيجية والهندسية عبر 3 آفاق (`v1.x`, `v2.x`, `v3.0`) ومصفوفة الأثر × الجهد ومؤشرات الأداء وخطة المخاطر.

---

## ملخص بالعربية

**AdForge Studio v2.0** استوديو حملات إعلانية مستقل متعدد الوكلاء يدعم **العربية (RTL)** والإنجليزية كأولوية متساوية عبر **6 منصات إعلانية** (`Meta Feed`، `Meta Reels`، `TikTok`، `Snapchat`، `Google Search RSA`، و`X`).

أبرز القدرات والمزايا:
- **قاعدة بيانات موحدة ومحصّنة (`SQLite WAL`)** لحفظ هويات العلامات التجارية والحملات والنسخ وسجلات التدقيق وجولات التحسين مع حذف متسلسل (`ON DELETE CASCADE`).
- **محرك امتثال عربي/إنجليزي صارم** مع تطبيع التشكيل والهمزات والتطويل والتاء المربوطة، وبوابة حظر صارمة (`Zero-Blocker Hard Gate`) وتنقيح آمن لا يعيد العبارات المحظورة.
- **مولّد تصاميم SVG ثنائي اللغة بـ 4 قوالب** (`bold_gradient`, `editorial_split`, `offer_spotlight`, `minimal_card`)، وتباين ألوان تلقائي وفق WCAG، ومناطق أمان 9:16، وحماية كاملة ضد SVG/XSS.
- **مصدّرات آمنة لمنصات الإعلانات** (ملفات CSV محمية من حقن الصيغ مع UTF-8 BOM لبرنامج Excel العربي، معاينة `preview.html` معزولة، وحزمة ZIP تتضمن `manifest.json` ببصمات SHA-256).
- **محسّن أداء مغلق وآمن** (خالي من ثغرات LFI، يطبّع ملفات CSV والعملات وأسماء الأعمدة، ويطبّق بوابة حجم العينة، ويعيد توزيع الميزانية، ويولّد نسخ الجولة الثانية مُدققة بالناقد).
- **3 واجهات متكاملة:** لوحة تحكم ويب RTL/LTR مع بث مباشر `SSE` ومصادقة اختيارية `ADFORGE_API_KEY`، وواجهة سطر أوامر موحدة `adforge`، وخادم `MCP` كامل مع Resources للربط مع Claude Code.

---

## Brand Identity Templates | قوالب هوية العلامة

Replace every value in parentheses — e.g. `(اسم متجرك)` / `(Your Store Name)` — with your real brand values:

- **`brand_kit_bilingual.json`** (synced with `examples/brand_kit_bilingual.json`) — machine-readable bilingual brand kit ingested directly via `BrandKit.from_template_dict()` or `adforge brand import`.
- **`examples/product_brief.json`** — starter product brief template.
- **`design.md`** — human-readable visual identity guide.

---

## Architecture

```mermaid
flowchart TD
    CLI[Unified CLI<br/>src/cli.py] --> Studio
    Web[FastAPI REST + SSE + RTL UI<br/>src/web/app.py] --> Studio
    MCP[FastMCP Server + Resources<br/>src/mcp_server.py] --> Studio
    Studio[Orchestrator sync+async] --> Strat[Strategist<br/>Objective Funnel + Platform Splits + KPIs]
    Strat --> Creative[Creative<br/>6 Platforms EN/AR + Google RSA]
    Creative --> Critic[Compliance + Critic<br/>AR Normalization + Zero-Blocker Gate]
    Critic -->|blockers > 0 or score < threshold| Creative
    Critic -->|passed| Store[(Unified SQLite WAL<br/>brands · campaigns · variants · audits · optimizations)]
    Store --> SVG[SVG v2 Renderer<br/>4 Templates · WCAG · 9:16 Safe Zone]
    Store --> Export[Formula-Safe Exporters<br/>5 Platform CSVs · HTML Preview · SHA-256 ZIP]
    Opt[Closed-Loop Optimizer<br/>LFI-Free CSV · Reallocation · Critic Round 2] --> Store
```

---

## Quickstart

Requires Python 3.11+.

```bash
git clone https://github.com/AKARI112/adforge-agent.git
cd adforge-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Defaults to LLM_PROVIDER=mock (zero API keys)

# Run lint & tests
ruff check .
pytest -q

# Start the Web Studio (lazy factory, zero import-time DB creation)
PYTHONPATH=src uvicorn web.app:get_app --factory --host 127.0.0.1 --port 8000
```

---

## CLI Usage

```bash
export PYTHONPATH=src

# Brand Kits CRUD & import
python -m cli brand import examples/brand_kit_bilingual.json
python -m cli brand save "Noor Studio" --colors "#0F172A,#F59E0B,#38BDF8" --lang bilingual --forbidden "miracle,يعالج"
python -m cli brand list
python -m cli brand show "Noor Studio"

# Multi-agent Campaign Studio (6 platforms, real --provider/--model wiring)
python -m cli create --brand "Noor Studio" --brief examples/product_brief.json --budget 2400 \
  --platforms meta_feed,meta_reels,tiktok,snapchat,google_search,x --provider mock

# Inspect, audit, render SVG, optimize, export, and diagnose
python -m cli campaigns list
python -m cli audit --campaign <campaign_id>
python -m cli render-svg "اكتشف سيروم الإشراقة" --size story --template offer_spotlight --safe-zone --out ./exports
python -m cli iterate --campaign <campaign_id> --metrics examples/sample_metrics.csv
python -m cli export --campaign <campaign_id> --format zip --out ./exports
python -m cli doctor
```

---

## REST API & SSE Endpoints

Optional authentication: set `ADFORGE_API_KEY` in `.env` and send `X-API-Key: <key>` or `Authorization: Bearer <key>` on `/api/*` (`/health` stays public).

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Bilingual RTL/LTR Studio UI (zero `innerHTML`, sandboxed SVG `<img>`) |
| `GET` | `/health` | DB-aware health check |
| `GET / POST` | `/api/brands` | List or upsert brand kits (plus `GET/PUT/DELETE /api/brands/{key}`) |
| `POST` | `/api/campaigns/create` | Create multi-agent campaign + SVG creatives |
| `POST` | `/api/campaigns/create/stream` | Live SSE trace + completed campaign stream |
| `GET` | `/api/campaigns` | Paginated & searchable campaign history (`limit`, `offset`, `brand_name`, `q`) |
| `GET / DELETE` | `/api/campaigns/{id}` | Fetch or cascade-delete a campaign |
| `POST` | `/api/campaigns/{id}/audit` | Re-run compliance Critic on campaign |
| `POST` | `/api/campaigns/{id}/revise` | Auto-revise and persist updated campaign |
| `GET` | `/api/campaigns/{id}/svg/{ratio}` | Sandboxed SVG creative (`square`, `story`, `landscape`) |
| `GET` | `/api/campaigns/{id}/export.zip` | Full ZIP bundle with SHA-256 `manifest.json` |
| `GET` | `/api/campaigns/{id}/{platform}.csv` | Formula-safe UTF-8 BOM CSV (`meta`, `google`, `tiktok`, `snapchat`, `x`) |
| `GET` | `/api/campaigns/{id}/preview.html` | XSS-safe self-contained HTML preview |
| `POST` | `/api/optimize` | Upload-capped, LFI-free CSV performance optimizer (optional `campaign_id`) |

---

## MCP Server

Exposes full Brand CRUD, Campaign Studio CRUD, `audit_ad_copy`, `revise_ad_copy`, `render_svg_creatives`, `export_campaign_csv`, LFI-free `optimize_campaign_metrics`, legacy tools (`export_campaign_bundle`, `run_agent_tool`), and MCP resources (`adforge://brands`, `adforge://campaigns`):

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

## Docker

```bash
docker compose up --build
```

## License

MIT — see [LICENSE](LICENSE).
