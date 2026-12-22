from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class Stage(str, Enum):
    NEW = "NEW"
    RESEARCHED = "RESEARCHED"
    SCRIPTED = "SCRIPTED"
    IMAGES_SELECTED = "IMAGES_SELECTED"
    VOICED = "VOICED"
    RENDERED = "RENDERED"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"


STAGE_ORDER = list(Stage)


class Source(BaseModel):
    id: str
    title: str
    url: str
    publisher: str = ""


class Fact(BaseModel):
    text: str
    source_ids: list[str]
    confidence: Literal["high", "medium", "disputed"]


class Research(BaseModel):
    topic: str
    summary: str
    timeline: list[str]
    key_figures: list[str]
    facts: list[Fact]
    open_questions: list[str] = Field(description="Disputed or uncertain points to flag in narration")
    sources: list[Source]


class Scene(BaseModel):
    index: int
    narration: str
    visual_brief: str = Field(description="What the viewer should see")
    image_queries: list[str] = Field(description="2-4 search queries for historical images")
    on_screen_text: str | None = None
    source_ids: list[str] = []
    duration_s: float | None = None  # filled in after voicing


class ReelScript(BaseModel):
    hook: str
    scenes: list[Scene]
    caption: str
    hashtags: list[str]


class Chapter(BaseModel):
    title: str
    first_scene_index: int


class Script(BaseModel):
    title_options: list[str]
    hook: str
    scenes: list[Scene]
    outro_cta: str
    chapters: list[Chapter]
    description: str
    tags: list[str]
    reels: list[ReelScript]


class ImageAsset(BaseModel):
    scene_key: str  # "long:3" or "reel0:1"
    title: str
    page_url: str
    file_url: str
    local_path: str = ""
    license: str
    author: str
    attribution: str
    score: float = 0.0
    reason: str = ""
    keywords: str = ""  # description, categories, tags: used for free-mode matching
    width: int = 0
    height: int = 0
    year: int | None = None  # when the picture was made or photographed, if known
    content_hash: str = ""  # sha1 of the downloaded file, to catch the same picture under different links


class PublishResult(BaseModel):
    platform: Literal["youtube", "instagram"]
    id: str
    url: str = ""
    status: str
    scheduled_for: str | None = None
