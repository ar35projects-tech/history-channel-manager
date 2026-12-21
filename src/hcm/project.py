from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from .config import PROJECTS_DIR
from .models import STAGE_ORDER, Stage

M = TypeVar("M", bound=BaseModel)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


class Project:
    def __init__(self, path: Path):
        self.path = path
        self.meta_file = path / "project.json"

    @classmethod
    def create(cls, topic: str) -> "Project":
        path = PROJECTS_DIR / slugify(topic)
        for sub in ("images", "audio", "renders", "work"):
            (path / sub).mkdir(parents=True, exist_ok=True)
        p = cls(path)
        if not p.meta_file.exists():
            p._write_meta({"topic": topic, "stage": Stage.NEW.value, "created": _now(), "log": []})
        return p

    @classmethod
    def load(cls, slug_or_topic: str) -> "Project":
        path = PROJECTS_DIR / slugify(slug_or_topic)
        if not (path / "project.json").exists():
            raise FileNotFoundError(f"No project at {path}. Run `hcm new` first.")
        return cls(path)

    @property
    def meta(self) -> dict:
        return json.loads(self.meta_file.read_text(encoding="utf-8"))

    @property
    def topic(self) -> str:
        return self.meta["topic"]

    @property
    def stage(self) -> Stage:
        return Stage(self.meta["stage"])

    def at_least(self, stage: Stage) -> bool:
        return STAGE_ORDER.index(self.stage) >= STAGE_ORDER.index(stage)

    def set_stage(self, stage: Stage, note: str = "") -> None:
        meta = self.meta
        meta["stage"] = stage.value
        meta["log"].append({"at": _now(), "stage": stage.value, "note": note})
        self._write_meta(meta)

    def save(self, name: str, model: BaseModel | list[BaseModel]) -> Path:
        out = self.path / name
        if isinstance(model, list):
            data = [m.model_dump(mode="json") for m in model]
        else:
            data = model.model_dump(mode="json")
        out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return out

    def read(self, name: str, model: type[M]) -> M:
        return model.model_validate_json((self.path / name).read_text(encoding="utf-8"))

    def read_list(self, name: str, model: type[M]) -> list[M]:
        raw = json.loads((self.path / name).read_text(encoding="utf-8"))
        return [model.model_validate(x) for x in raw]

    def _write_meta(self, meta: dict) -> None:
        self.meta_file.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
