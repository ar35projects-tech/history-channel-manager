from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

PROJECTS_DIR = Path(os.getenv("HCM_PROJECTS_DIR", ROOT / "projects"))
MODEL = os.getenv("HCM_MODEL", "claude-opus-5-5")


def channel() -> dict:
    with open(ROOT / "config" / "channel.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def env(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Missing setting {name}. Add it to .env (see .env.example).")
    return value
