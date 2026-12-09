import atexit
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Layer 1: Module-level isolation BEFORE pytest collects/imports test modules
# (prevents import-time create_app() / mcp_server setup from touching repo data/ or outputs/).
_IMPORT_TMP = tempfile.TemporaryDirectory(prefix="adforge-pytest-import-")
atexit.register(_IMPORT_TMP.cleanup)
_IMPORT_DIR = Path(_IMPORT_TMP.name)
_IMPORT_DB = str(_IMPORT_DIR / "import_brand_memory.db")
_IMPORT_OUT = str(_IMPORT_DIR / "import_outputs")

os.environ["BRAND_MEMORY_DB"] = _IMPORT_DB
os.environ["ADFORGE_DB_PATH"] = _IMPORT_DB
os.environ["OUTPUTS_DIR"] = _IMPORT_OUT
os.environ.setdefault("LLM_PROVIDER", "mock")


# Layer 2: Per-test isolation via autouse fixture using tmp_path.
@pytest.fixture(autouse=True)
def _isolate_storage_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = str(tmp_path / "adforge_test.db")
    out_dir = str(tmp_path / "outputs")
    monkeypatch.setenv("BRAND_MEMORY_DB", db_file)
    monkeypatch.setenv("ADFORGE_DB_PATH", db_file)
    monkeypatch.setenv("OUTPUTS_DIR", out_dir)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
