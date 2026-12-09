# AGENTS.md — CommercePulse AI

Architecture: `src/agent` (original tool loop + LLM providers incl. Ollama),
`src/agents` (strategist/creative/critic/orchestrator/optimizer),
`src/models` (Pydantic schemas), `src/generators` (SVG/UTM/exporter),
`src/storage` (SQLite campaigns), `src/tools`, `src/web`, `src/cli.py`,
`src/mcp_server.py`.

Conventions: mock provider must work offline with zero API keys; templates
and examples use placeholders like `(اسم متجرك)` — never invented brand
names; no real secrets in the repo.

Test commands: `ruff check .` and `pytest -q` (PYTHONPATH=src for CLI runs).

Extension points: add a platform in `agents/creative.py` + limits in
`agents/critic.py`; add an LLM provider in `agent/llm.py`; add exporters in
`generators/exporter.py`; expose new MCP tools in `mcp_server.py`.
