# Contributing

1. Fork the repo and create a feature branch.
2. Create a venv, install `requirements.txt`, and copy `.env.example` to `.env`
   (mock mode needs no API keys).
3. Run `ruff check .` and `pytest -q` — both must pass.
4. Keep templates placeholder-based: never commit invented brand names or
   real secrets.
5. Open a pull request with a Conventional Commit title.
