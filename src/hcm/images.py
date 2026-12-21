"""Find, license-check, rank and download historical images."""
from __future__ import annotations

import base64
import hashlib
import html
import re
from pathlib import Path

import httpx
from pydantic import BaseModel

from .config import channel, env
from .llm import structured
from .models import ImageAsset, Scene

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
MIN_WIDTH = 800
DOWNLOAD_WIDTH = 2560  # big enough for 2x-oversampled 1080p zooms, far smaller than many originals


def _headers() -> dict:
    # Wikimedia asks API clients for a descriptive User-Agent with contact details.
    contact = env("WIKIMEDIA_CONTACT")
    detail = f"personal history video tool; contact {contact}" if contact else "personal history video tool"
    return {"User-Agent": f"HistoryChannelManager/0.2 ({detail}) python-httpx"}


def _strip_html(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def license_allowed(license_name: str, allowed: list[str] | None = None) -> bool:
    """True for public domain, CC0, CC BY and CC BY-SA. Rejects NC/ND and unknown licenses."""
    allowed = allowed or channel()["image_licenses_allowed"]
    name = license_name.lower().replace("-", " ").strip()
    if not name or " nc" in f" {name}" or " nd" in f" {name}":
        return False
    if name.startswith(("public domain", "pd")) or name == "cc0" or name.startswith("cc0"):
        return True
    return any(name.startswith(a.replace("-", " ")) for a in allowed)


def search_commons(query: str, limit: int = 12) -> list[ImageAsset]:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": limit,
        "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime", "iiurlwidth": DOWNLOAD_WIDTH,
    }
    r = httpx.get(COMMONS_API, params=params, headers=_headers(), timeout=30)
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages", {})
    out: list[ImageAsset] = []
    # keep the search engine's relevance order
    for page in sorted(pages.values(), key=lambda pg: pg.get("index", 999)):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = meta.get("LicenseShortName", {}).get("value", "")
        if info.get("mime") not in ("image/jpeg", "image/png") or info.get("width", 0) < MIN_WIDTH:
            continue
        if not license_allowed(lic):
            continue
        author = _strip_html(meta.get("Artist", {}).get("value", "")) or "Unknown author"
        title = page["title"].removeprefix("File:")
        # a resized copy downloads fast and reliably; the original can be 50+ MB
        big = info.get("thumburl") if info.get("width", 0) > DOWNLOAD_WIDTH else info["url"]
        small = (info.get("thumburl") or info["url"]).replace(f"/{DOWNLOAD_WIDTH}px-", "/640px-")
        out.append(ImageAsset(
            scene_key="", title=title, page_url=info.get("descriptionurl", ""),
            file_url=big or info["url"], license=lic, author=author,
            attribution=f'"{title}" by {author}, {lic}, via Wikimedia Commons ({info.get("descriptionurl", "")})',
            reason=small,  # temporary: thumbnail for ranking
        ))
    return out


OPENVERSE_API = "https://api.openverse.org/v1/images/"
_OV_LICENSES = {"pdm": "Public domain", "cc0": "CC0", "by": "CC BY", "by-sa": "CC BY-SA"}


def search_openverse(query: str, limit: int = 12) -> list[ImageAsset]:
    """Openverse: free, no key needed (anonymous rate limits apply). Filtered to reusable licenses."""
    params = {"q": query, "license": ",".join(_OV_LICENSES), "page_size": limit, "mature": "false"}
    r = httpx.get(OPENVERSE_API, params=params, headers=_headers(), timeout=30)
    r.raise_for_status()
    out: list[ImageAsset] = []
    for item in r.json().get("results", []):
        if (item.get("width") or 0) < MIN_WIDTH:
            continue
        code = (item.get("license") or "").lower()
        if code not in _OV_LICENSES:
            continue
        lic = f"{_OV_LICENSES[code]} {item.get('license_version') or ''}".strip()
        author = item.get("creator") or "Unknown author"
        title = item.get("title") or "Untitled"
        landing = item.get("foreign_landing_url") or ""
        out.append(ImageAsset(
            scene_key="", title=title, page_url=landing, file_url=item["url"], license=lic, author=author,
            attribution=f'"{title}" by {author}, {lic}, via {item.get("source", "Openverse")} ({landing})',
            reason=item.get("thumbnail") or item["url"],
        ))
    return out


def search_all(query: str) -> list[ImageAsset]:
    """Commons first (best for history), Openverse second. A failing source is skipped."""
    found: list[ImageAsset] = []
    for search in (search_commons, search_openverse):
        try:
            found += search(query)
        except httpx.HTTPError as e:
            print(f"  image search {search.__name__} failed for {query!r}: {e}")
    return found


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "with", "by", "for", "from", "file", "jpg", "png", "jpeg"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def heuristic_rank(scene: Scene, candidates: list[ImageAsset]) -> ImageAsset | None:
    """Free ranking without an LLM. Candidates arrive in search-relevance order; words shared
    between the image title and the scene's queries move an image up, public domain breaks ties."""
    if not candidates:
        return None
    wanted = _words(" ".join(scene.image_queries) + " " + scene.visual_brief)
    n = len(candidates)

    def score(i_c):
        i, c = i_c
        overlap = len(wanted & _words(c.title))
        pd = 0.5 if c.license.lower().startswith(("public domain", "pd", "cc0")) else 0.0
        return overlap * 2 + (n - i) / n + pd

    i, best = max(enumerate(candidates), key=score)
    chosen = best.model_copy()
    chosen.score = round(min(10.0, score((i, best))), 2)
    chosen.reason = "search relevance + title keywords (free mode)"
    return chosen


class _Pick(BaseModel):
    candidate_number: int
    score: float
    reason: str


class _Ranking(BaseModel):
    best: _Pick
    all_unsuitable: bool


def rank(scene: Scene, candidates: list[ImageAsset]) -> ImageAsset | None:
    """Ask Claude to look at thumbnails and pick the best image for the scene."""
    content: list[dict] = []
    for i, c in enumerate(candidates[:8]):
        try:
            img = httpx.get(c.reason, headers=_headers(), timeout=30, follow_redirects=True)
            img.raise_for_status()
        except httpx.HTTPError:
            continue
        media = "image/png" if c.reason.lower().endswith(".png") else "image/jpeg"
        content.append({"type": "text", "text": f"Candidate {i}: {c.title}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                       "data": base64.b64encode(img.content).decode()}})
    if not content:
        return None
    content.append({"type": "text", "text": (
        f"Scene narration: {scene.narration}\nVisual brief: {scene.visual_brief}\n\n"
        "Pick the candidate that best fits. Penalise watermarks, modern objects, low resolution, text-heavy "
        "scans and images of the wrong era or place. Score 0-10. If none fit, set all_unsuitable=true."
    )})
    ranking = structured_messages(content)
    if ranking.all_unsuitable or not (0 <= ranking.best.candidate_number < len(candidates)):
        return None
    chosen = candidates[ranking.best.candidate_number].model_copy()
    chosen.score, chosen.reason = ranking.best.score, ranking.best.reason
    return chosen


def structured_messages(content: list[dict]) -> _Ranking:
    # Thin wrapper so tests can patch it.
    from .llm import client, BETAS, FALLBACKS, MODEL, _check
    resp = client().beta.messages.parse(
        model=MODEL, max_tokens=4000, thinking={"type": "adaptive"}, output_config={"effort": "low"},
        betas=BETAS, fallbacks=FALLBACKS,
        messages=[{"role": "user", "content": content}], output_format=_Ranking,
    )
    _check(resp)
    return resp.parsed_output


def download(asset: ImageAsset, folder: Path) -> ImageAsset:
    folder.mkdir(parents=True, exist_ok=True)
    ext = Path(asset.file_url).suffix.lower() or ".jpg"
    path = folder / (hashlib.sha1(asset.file_url.encode()).hexdigest()[:16] + ext)
    if not path.exists():
        with httpx.stream("GET", asset.file_url, headers=_headers(), timeout=120, follow_redirects=True) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    asset.local_path = str(path)
    return asset


def pick_for_scene(scene: Scene, scene_key: str, folder: Path, used: set[str],
                   fallback_queries: list[str] | None = None) -> ImageAsset | None:
    """Best licensed image for a scene. Tries the scene's own queries, then broader fallbacks,
    and allows reusing an earlier image only when nothing new is found."""
    from .llm import llm_available
    for queries in (scene.image_queries, fallback_queries or []):
        found: dict[str, ImageAsset] = {}
        for q in queries:
            for c in search_all(q):
                found.setdefault(c.file_url, c)
            if len([u for u in found if u not in used]) >= 8:
                break
        fresh = [c for u, c in found.items() if u not in used] or list(found.values())
        while fresh:
            best = rank(scene, fresh) if llm_available() else heuristic_rank(scene, fresh)
            if best is None:
                break
            try:
                asset = download(best, folder)
            except (httpx.HTTPError, OSError) as e:
                print(f"  download failed for {best.title}: {e}")
                fresh = [c for c in fresh if c.file_url != best.file_url]
                continue
            asset.scene_key = scene_key
            used.add(asset.file_url)
            return asset
    return None


def credits_text(assets: list[ImageAsset]) -> str:
    unique = {a.file_url: a for a in assets}.values()
    return "Image credits:\n" + "\n".join(f"- {a.attribution}" for a in unique)

