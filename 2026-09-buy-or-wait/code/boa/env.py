"""Load a .env file at the repo root into os.environ, if present.

Tries python-dotenv first (if installed); otherwise falls back to a minimal
parser for the simple KEY=VALUE lines this project's .env ever needs, so the
submission still picks up ANTHROPIC_API_KEY on a bare Python install with no
pip install step. Never overrides a variable already set in the real
environment (standard .env precedence).
"""
from __future__ import annotations

from pathlib import Path


def _minimal_load(path: Path) -> None:
    import os

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_dotenv_if_present(path: str | Path | None = None) -> None:
    if path is None:
        # code/boa/env.py -> <repo_root>/.env
        path = Path(__file__).resolve().parents[2] / ".env"
    path = Path(path)
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=path, override=False)
    except ImportError:
        _minimal_load(path)
