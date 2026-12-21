"""Find, license-check, rank and download historical images."""
from __future__ import annotations

import base64
import hashlib
import html
import re
import time
from pathlib import Path
from urllib.parse import urlparse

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


def commons_ready() -> bool:
    """Wikimedia refuses (HTTP 403) API clients that don't give contact details."""
    return bool(env("WIKIMEDIA_CONTACT"))


def _get(url: str, params: dict | None = None, tries: int = 4) -> httpx.Response:
    """GET with polite retries for rate limits (429) and server hiccups (5xx)."""
    delay = 2.0
    for attempt in range(tries):
        r = httpx.get(url, params=params, headers=_headers(), timeout=30, follow_redirects=True)
        if r.status_code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
            r.raise_for_status()
            return r
        wait = r.headers.get("Retry-After")
        time.sleep(min(60.0, float(wait)) if wait and wait.isdigit() else delay)
        delay *= 2
    raise RuntimeError("unreachable")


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
    r = _get(COMMONS_API, params)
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
        keywords = " ".join([_strip_html(meta.get("ImageDescription", {}).get("value", ""))[:600],
                             meta.get("Categories", {}).get("value", "").replace("|", " "),
                             _strip_html(meta.get("ObjectName", {}).get("value", ""))])
        # a resized copy downloads fast and reliably; the original can be 50+ MB
        big = info.get("thumburl") if info.get("width", 0) > DOWNLOAD_WIDTH else info["url"]
        small = (info.get("thumburl") or info["url"]).replace(f"/{DOWNLOAD_WIDTH}px-", "/640px-")
        out.append(ImageAsset(
            scene_key="", title=title, page_url=info.get("descriptionurl", ""),
            file_url=big or info["url"], license=lic, author=author,
            attribution=f'"{title}" by {author}, {lic}, via Wikimedia Commons ({info.get("descriptionurl", "")})',
            reason=small,  # temporary: thumbnail for ranking
            keywords=keywords, width=info.get("width", 0), height=info.get("height", 0),
        ))
    return out


OPENVERSE_API = "https://api.openverse.org/v1/images/"
_OV_LICENSES = {"pdm": "Public domain", "cc0": "CC0", "by": "CC BY", "by-sa": "CC BY-SA"}


def search_openverse(query: str, limit: int = 12) -> list[ImageAsset]:
    """Openverse: free, no key needed (anonymous rate limits apply). Filtered to reusable licenses."""
    params = {"q": query, "license": ",".join(_OV_LICENSES), "page_size": limit, "mature": "false"}
    r = _get(OPENVERSE_API, params)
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
            keywords=" ".join(t.get("name", "") for t in (item.get("tags") or [])),
            width=item.get("width") or 0, height=item.get("height") or 0,
        ))
    return out


def search_all(query: str) -> list[ImageAsset]:
    """Commons first (best for history), Openverse second. A failing source is skipped."""
    found: list[ImageAsset] = []
    sources = (search_commons, search_openverse) if commons_ready() else (search_openverse,)
    for search in sources:
        try:
            found += search(query)
        except httpx.HTTPError as e:
            print(f"  image search {search.__name__} failed for {query!r}: {e}")
    return found


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "with", "by", "for", "from", "file", "jpg", "png", "jpeg"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def heuristic_rank(scene: Scene, candidates: list[ImageAsset], context: str = "") -> ImageAsset | None:
    """Free ranking without an LLM.

    Words from the scene's queries and brief count most, words from the topic (context) help, matched
    against each image's title, description, categories and tags. Search order breaks ties, then
    public domain. Images whose text names a different region or era than the scene are pushed down.
    """
    if not candidates:
        return None
    scene_words = _words(" ".join(scene.image_queries) + " " + scene.visual_brief)
    topic_words = _words(context) - scene_words
    n = len(candidates)

    def score(i_c):
        i, c = i_c
        text = _words(c.title + " " + c.keywords)
        s = 2.0 * len(scene_words & text) + 1.0 * len(topic_words & text)
        s -= 3.0 * len(_clashes(scene_words | topic_words, text))
        s += (n - i) / n
        s += 0.5 if c.license.lower().startswith(("public domain", "pd", "cc0")) else 0.0
        return s

    i, best = max(enumerate(candidates), key=score)
    chosen = best.model_copy()
    chosen.score = round(max(0.0, min(10.0, score((i, best)))), 2)
    chosen.reason = "description/category match (free mode)"
    return chosen


# Words that place an image somewhere specific. If the image says one group and the scene
# says another (and not this one), it's probably the wrong culture or era.
_REGIONS = [
    {"china", "chinese", "ming", "qing", "tang", "song"}, {"japan", "japanese", "edo"},
    {"korea", "korean", "joseon", "goryeo"}, {"india", "indian", "mughal"},
    {"europe", "european", "german", "germany", "mainz", "france", "french", "italy", "italian",
     "england", "english", "medieval", "renaissance"},
    {"egypt", "egyptian", "pharaoh"}, {"aztec", "maya", "inca", "mesoamerican"},
    {"islamic", "ottoman", "persian", "arabic"},
]


def _clashes(wanted: set[str], have: set[str]) -> set[str]:
    out = set()
    for group in _REGIONS:
        if group & have and not group & wanted and any(g & wanted for g in _REGIONS if g is not group):
            out |= group & have
    return out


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
    ext = Path(urlparse(asset.file_url).path).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    path = folder / (hashlib.sha1(asset.file_url.encode()).hexdigest()[:16] + ext)
    if not path.exists():
        tmp = path.with_suffix(path.suffix + ".part")
        try:
            with httpx.stream("GET", asset.file_url, headers=_headers(), timeout=120, follow_redirects=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
            from PIL import Image
            with Image.open(tmp) as im:  # make sure it's a real picture, not an error page
                im.verify()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    asset.local_path = str(path)
    return asset


def pick_for_scene(scene: Scene, scene_key: str, folder: Path, used: set[str],
                   fallback_queries: list[str] | None = None, context: str = "") -> ImageAsset | None:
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
            best = rank(scene, fresh) if llm_available() else heuristic_rank(scene, fresh, context)
            if best is None:
                break
            try:
                asset = download(best, folder)
            except Exception as e:  # network error, bad file: try the next candidate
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

