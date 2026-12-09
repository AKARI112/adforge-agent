# CLAUDE.md — AdForge

Architecture:
- `src/config.py`: validated runtime settings (`Settings.from_env()`), env aliases (`BRAND_MEMORY_DB` / `ADFORGE_DB_PATH`, `LLM_PROVIDER` / `ADFORGE_PROVIDER`), timeouts, retries, auth, CORS, and upload limits.
- `src/models`: Pydantic v2 bilingual schemas (`BrandKit`, `ProductBrief`, `AdVariant`, `CriticReport`, `CriticIssue`, `CampaignPlan`, `PerformanceMetrics`).
- `src/agent`: production LLM runtime (`llm.py` with structured JSON + repair loop, retries, telemetry, `SmartMockLLM`, Anthropic/OpenAI/Ollama) + legacy tool loop (`engine.py`).
- `src/agents`: `compliance.py` (6-platform specs, Arabic normalization, word-boundary phrase matching), `strategist.py`, `creative.py` (6 platforms incl. Google RSA & X), `critic.py` (zero-blocker hard gate & safe auto-revision), `orchestrator.py` (sync + async + SSE `event_hook`), `optimizer.py` (LFI-free CSV normalization & Critic-audited Round 2).
- `src/generators`: hardened bilingual multi-template SVG v2 (`svg_renderer.py`), Unicode/Arabic-safe UTM builder (`utm_builder.py`), formula-safe platform CSVs + SHA-256 manifest ZIP + XSS-safe HTML preview (`exporter.py`).
- `src/storage`: unified SQLite WAL store (`db.py` with FK cascade, migrations, closed connections) + backward-compatible `tools/brand_memory.py` adapter.
- Entrypoints: `src/web/app.py` + `src/web/static/index.html` (FastAPI + SSE + XSS-free bilingual RTL UI), `src/cli.py` (Typer/Rich CLI), `src/mcp_server.py` (FastMCP tools + resources).

Conventions:
- `LLM_PROVIDER=mock` MUST remain the default and work offline with zero API keys or network calls; live SDKs stay lazily imported.
- Templates (`brand_kit_bilingual.json`, `examples/brand_kit_bilingual.json`, `examples/product_brief.json`, `design.md`) MUST use explicit placeholders like `(اسم متجرك)` / `(Your Store Name)` — never invented brand names.
- Never commit real API keys or `.env`. Keep `AGENTS.md` and `CLAUDE.md` synchronized, and keep root/example `brand_kit_bilingual.json` synchronized.

Test commands:
- `.venv/bin/ruff check .` (rules `E,F,W,I`, `line-length=140`)
- `.venv/bin/pytest -q` (and `.venv/bin/pytest tests_e2e/ -q` for full opaque-box E2E verification)

Extension points:
- Add a platform in `models/schemas.py` + `agents/compliance.py` + `agents/creative.py` + `generators/exporter.py`.
- Add an LLM provider in `agent/llm.py`.
- Add SVG templates in `generators/svg_renderer.py`.
- Expose new MCP tools/resources in `mcp_server.py`.
- See `DEVELOPMENT_PROPOSALS_AR.md` for the 3-horizon strategic roadmap.
