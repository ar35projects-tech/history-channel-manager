"""Find, license-check, rank and download historical images."""
from __future__ import annotations

import base64
from dataclasses import dataclass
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
# Wikimedia only serves a few standard thumbnail widths quickly (…, 500, 960, 1280, 1920, 3840); other widths
# have to be made on request and get rate-limited (HTTP 429), which made whole runs lose their Commons pictures.
DOWNLOAD_WIDTH = 1920
RANK_THUMB_WIDTH = 500


def _headers() -> dict:
    # Wikimedia asks API clients for a descriptive User-Agent with contact details.
    contact = env("WIKIMEDIA_CONTACT")
    detail = f"personal history video tool; contact {contact}" if contact else "personal history video tool"
    return {"User-Agent": f"HistoryChannelManager/0.2 ({detail}) python-httpx"}


class SourceDown(Exception):
    """A source is rate-limiting or failing; skip it for the rest of this run instead of waiting."""


_disabled: set[str] = set()   # hosts switched off for this run
_download_failures: dict[str, int] = {}
_failed: set[str] = set()     # searches that got an error (busy site) this run, not "no results"


def failed_searches() -> int:
    """How many searches failed this run; running `hcm images` again retries them."""
    return len(_failed)
_cache: dict[str, list[dict]] = {}
_cache_file: Path | None = None


def start_run(cache_file: Path | None = None) -> None:
    """Reset per-run state and load the search cache (re-runs reuse earlier search results)."""
    global _cache, _cache_file
    import json
    _disabled.clear()
    _download_failures.clear()
    _failed.clear()
    _cache_file = cache_file
    _cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file and cache_file.exists() else {}


def _save_cache() -> None:
    import json
    if _cache_file:
        _cache_file.parent.mkdir(parents=True, exist_ok=True)
        _cache_file.write_text(json.dumps(_cache), encoding="utf-8")


def commons_ready() -> bool:
    """Wikimedia refuses (HTTP 403) API clients that don't give contact details."""
    return bool(env("WIKIMEDIA_CONTACT"))


def _get(url: str, params: dict | None = None, tries: int = 3, max_wait: float = 15.0) -> httpx.Response:
    """GET with a couple of short polite retries for rate limits (429) and server hiccups (5xx).

    If the site still refuses, or asks us to wait longer than `max_wait`, the whole site is switched
    off for this run (SourceDown) so one slow source can't stretch the picture step into hours.
    """
    host = urlparse(url).netloc
    if host in _disabled:
        raise SourceDown(host)
    delay = 2.0
    for attempt in range(tries):
        r = httpx.get(url, params=params, headers=_headers(), timeout=30, follow_redirects=True)
        if r.status_code not in (429, 500, 502, 503, 504):
            r.raise_for_status()
            return r
        wait = r.headers.get("Retry-After")
        wait_s = float(wait) if wait and wait.isdigit() else delay
        if attempt == tries - 1 or wait_s > max_wait:
            _disabled.add(host)
            print(f"  {host} is busy (HTTP {r.status_code}); skipping it for the rest of this run")
            raise SourceDown(host)
        time.sleep(wait_s)
        delay *= 2
    raise SourceDown(host)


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


class SearchFailed(httpx.HTTPError):
    """The site answered, but with an error instead of results (e.g. "search is too busy")."""


def _commons_query(params: dict, tries: int = 4) -> dict:
    """Wikimedia's API answers HTTP 200 even when it fails: when search is busy the body is
    {"error": {"code": "cirrussearch-too-busy-error", ...}}. Reading that as "no results" emptied
    whole runs, so busy answers are retried with a short backoff and other errors are raised."""
    delay = 2.0
    for attempt in range(tries):
        data = _get(COMMONS_API, params).json()
        err = data.get("error")
        if not err:
            return data
        code = str(err.get("code", ""))
        if "busy" not in code and "ratelimit" not in code and code != "maxlag" or attempt == tries - 1:
            raise SearchFailed(f"Wikimedia search error: {code}: {err.get('info', '')}")
        time.sleep(delay)
        delay *= 2
    raise SearchFailed("unreachable")


def search_commons(query: str, limit: int = 12) -> list[ImageAsset]:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": limit,
        "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime", "iiurlwidth": DOWNLOAD_WIDTH,
    }
    data = _commons_query(params)
    pages = (data.get("query") or {}).get("pages", {})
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
        year = _year(_strip_html(meta.get("DateTimeOriginal", {}).get("value", "")))
        keywords = " ".join([_strip_html(meta.get("ImageDescription", {}).get("value", ""))[:600],
                             meta.get("Categories", {}).get("value", "").replace("|", " "),
                             _strip_html(meta.get("ObjectName", {}).get("value", ""))])
        # a resized copy downloads fast and reliably; the original can be 50+ MB
        big = info.get("thumburl") if info.get("width", 0) > DOWNLOAD_WIDTH else info["url"]
        small = (info.get("thumburl") or info["url"]).replace(f"/{DOWNLOAD_WIDTH}px-", f"/{RANK_THUMB_WIDTH}px-")
        out.append(ImageAsset(
            scene_key="", title=title, page_url=info.get("descriptionurl", ""),
            file_url=big or info["url"], license=lic, author=author,
            attribution=f'"{title}" by {author}, {lic}, via Wikimedia Commons ({info.get("descriptionurl", "")})',
            reason=small,  # temporary: thumbnail for ranking
            keywords=keywords, width=info.get("width", 0), height=info.get("height", 0), year=year,
        ))
    return out


OPENVERSE_API = "https://api.openverse.org/v1/images/"
OPENVERSE_EXCLUDED = ("flickr", "wikimedia", "stocksnap", "rawpixel", "nappy", "wordpress", "spacex")
_OV_LICENSES = {"pdm": "Public domain", "cc0": "CC0", "by": "CC BY", "by-sa": "CC BY-SA"}


def search_openverse(query: str, limit: int = 12) -> list[ImageAsset]:
    """Openverse: free, no key needed (anonymous rate limits apply). Filtered to reusable licenses."""
    params = {"q": query, "license": ",".join(_OV_LICENSES), "page_size": limit, "mature": "false",
              # photo-sharing and stock sites bring modern photos of living people and flaky downloads;
              # Wikimedia is searched directly already
              "excluded_source": ",".join(OPENVERSE_EXCLUDED)}
    try:
        r = _get(OPENVERSE_API, params)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 400:
            raise
        params.pop("excluded_source")  # older API without the filter: filter results ourselves below
        r = _get(OPENVERSE_API, params)
    out: list[ImageAsset] = []
    for item in r.json().get("results", []):
        if (item.get("width") or 0) < MIN_WIDTH:
            continue
        if (item.get("source") or item.get("provider") or "").lower() in OPENVERSE_EXCLUDED:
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


def search_all(query: str, enough: int = 6) -> list[ImageAsset]:
    """Commons first (best for history). Openverse only when Commons found fewer than `enough`.
    Results are cached per project, so re-running `hcm images` doesn't search again."""
    found: list[ImageAsset] = []
    sources = (search_commons, search_openverse) if commons_ready() else (search_openverse,)
    for search in sources:
        if len(found) >= enough:
            break
        # v3: v2 saved "search busy" answers as empty results
        key = f"v3:{search.__name__}:{query}"
        if key in _cache:
            found += [ImageAsset.model_validate(x) for x in _cache[key]]
            continue
        try:
            results = search(query)
        except SourceDown:
            _failed.add(f"{search.__name__}:{query}")
            continue
        except httpx.HTTPError as e:
            print(f"  image search {search.__name__} failed for {query!r}: {e}")
            _failed.add(f"{search.__name__}:{query}")
            continue
        if results:  # an empty answer may be a hiccup: ask again next run instead of remembering it
            _cache[key] = [r.model_dump(mode="json") for r in results]
            _save_cache()
        found += results
    return found


# Pictures of modern life: never right for a history scene, and they show living people.
_MODERN_WORDS = {"living", "selfie", "sponsored", "sponsor", "conference", "festival", "concert", "wedding",
                 "party", "award", "awards", "premiere", "fans", "cosplay", "graduation", "marathon",
                 "smartphone", "instagram", "tourists", "tourist", "visitors", "convention", "expo", "summit",
                 "campaign", "rally", "protest", "nightclub", "model", "fashion", "influencer", "event"}
# Words that say the picture shows a historical object, so a modern photo of it is fine
_OBJECT_WORDS = {"museum", "manuscript", "painting", "engraving", "woodcut", "etching", "lithograph", "map",
                 "fresco", "mosaic", "statue", "sculpture", "relief", "bible", "book", "codex", "incunable",
                 "incunabula", "artifact", "artefact", "coin", "armour", "armor", "ruins", "castle", "cathedral",
                 "church", "tapestry", "illumination", "miniature", "portrait", "drawing", "print", "press",
                 "type", "monument", "tomb", "replica", "facsimile"}


def _year(text: str) -> int | None:
    m = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", text or "")
    return int(m.group(1)) if m else None


def era_end(texts: list[str]) -> int | None:
    """Latest year mentioned in the research (digits only), or None if unknown."""
    years = [int(y) for t in texts for y in re.findall(r"\b(1[0-9]{3}|20[0-9]{2}|[5-9][0-9]{2})\b", t)]
    return max(years) if years else None


def unsuitable(c: ImageAsset, era: int | None) -> str:
    """Why a picture must not be used for a history scene ('' if it's fine)."""
    text = c.title + " " + c.keywords
    if re.search(r"living[ _]people", text, re.I):
        return "shows living people"
    words = _words(text)
    is_object = bool(words & _OBJECT_WORDS)
    if words & _MODERN_WORDS and not is_object:
        return "modern event photo"
    if era and era < 1900 and c.year and c.year > 1930 and not is_object:
        return f"modern photo ({c.year}) for a story ending around {era}"
    return ""


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "with", "by", "for", "from", "file", "jpg", "png", "jpeg"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


# Words that describe the kind of picture, not its subject: sharing only these is not a match.
_GENERIC = {"map", "maps", "page", "pages", "portrait", "engraving", "woodcut", "painting", "photo", "photograph",
            "picture", "image", "view", "illustration", "drawing", "print", "detail", "century", "th", "old",
            "historical", "history", "early", "late", "famous", "first", "great", "people", "man",
            "men", "woman", "city", "town", "world", "europe", "european", "medieval", "ancient"}
# Parts of a book that are usually blank or plain: wrong for a scene unless it asks for them.
_BOOK_PARTS = {"binding", "cover", "covers", "endpaper", "endpapers", "flyleaf", "pastedown", "spine", "blank",
               "boards", "clasp", "clasps"}
MIN_LLM_SCORE = 4.0


def scene_words(scene: Scene, narration: bool = False) -> set[str]:
    return _words(" ".join(scene.image_queries) + " " + scene.visual_brief + (" " + scene.narration if narration else ""))


def core_words(scene: Scene, context: str = "") -> set[str]:
    """The subject words a picture must share with the scene or topic to count as a match."""
    return (scene_words(scene) | _words(context)) - _GENERIC


_REGION_NAMES = ["China", "Japan", "Korea", "India", "Europe", "Egypt", "Mesoamerica", "the Islamic world"]


def _regions(words: set[str]) -> set[int]:
    return {i for i, g in enumerate(_REGIONS) if g & words}


# Different words for the same subject, as they appear in museum and Commons descriptions.
_SYNONYMS = {"ms": "manuscript", "mss": "manuscript", "codex": "manuscript", "codice": "manuscript",
             "illuminated": "manuscript", "illumination": "manuscript", "copyist": "scribe",
             "scriptorium": "scribe", "evangelist": "scribe", "biblia": "bible", "atlas": "map",
             "typeface": "type", "sort": "type", "typography": "type", "printer": "printing", "print": "printing",
             "printed": "printing", "korea": "korean", "mongolian": "mongol", "mongolia": "mongol"}


def _norm(text: str) -> set[str]:
    """Words for matching: lower case, singular, common synonyms folded together."""
    out = set()
    for w in _WORD.findall((text or "").lower()):
        w = _SYNONYMS.get(w, w)
        if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        out.add(_SYNONYMS.get(w, w))
    return out - _STOP


# Title words that say a picture shows a particular person
_PERSON_WORDS = {"archbishop", "bishop", "king", "queen", "emperor", "empress", "pope", "saint", "duke",
                 "duchess", "prince", "princess", "cardinal", "abbot", "elector", "margrave", "sultan", "khan",
                 "tsar", "shah", "pharaoh", "portrait", "bust", "effigy"}


def _names(text: str) -> set[str]:
    """Capitalised words that don't start a sentence: the people (and places) a line names."""
    out = set()
    for m in re.finditer(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-zäöüé]+)", text or ""):
        out |= _norm(m.group(1))
    return out - _norm(" ".join(set().union(*_REGIONS)))


@dataclass
class Match:
    """How a picture relates to a scene.
    good:  shows the scene's own subject; may be picked for the scene.
    weak:  only related to the topic; may fill a gap in the video, never chosen as a scene's own picture.
    wrong: contradicts the line (another culture, a plain cover); never used for this scene."""
    verdict: str
    score: float
    reason: str


def key_words(scene: Scene, context: str = "") -> set[str]:
    """The scene's main subject: its first search query, without the topic's name and generic words."""
    generic = _norm(" ".join(_GENERIC))
    distinctive = _norm(" ".join(scene.image_queries) + " " + scene.visual_brief) - _norm(context) - generic
    return (_norm(scene.image_queries[0]) if scene.image_queries else set()) - _norm(context) - generic or distinctive


def match(scene: Scene, c: ImageAsset, context: str = "", home: str = "", others: set[str] = frozenset()) -> Match:
    """Judge a picture for a scene from its title, description and categories.

    Evidence adds up instead of each rule rejecting on its own, so one good signal (the title says
    "Jikji") isn't thrown away because another is missing (the description doesn't say "Korea").
    - distinctive words: the scene's own subject beyond the topic's name ("bible", "jikji", "scribe").
      A picture needs at least one to be good; sharing only "Gutenberg" or "map" makes it weak.
    - key words: those of the scene's first search query, its main subject.
    - a line about another culture than the story's home (Korea in a story set in Mainz) needs a
      picture of that culture or of the key subject; otherwise the picture is wrong for it.
    - a picture naming places, none of them the line's, is wrong (a picture naming several places,
      like the Jikji kept in Paris, is fine if one of them is the line's).
    - evidence must be strong: a distinctive word in the title, or two in the description. One word
      deep in a description ("spread", "workshop") is weak.
    - `others` holds the other scenes' key words: a picture whose title names another scene's subject
      (a "Gutenberg Bible" catalogue photo for the line about metal type) belongs to that scene.
    `context` is the topic and key people; `home` is the research summary (where the story is set).
    """
    title = _norm(Path(c.title).stem if c.title[-5:].count(".") else c.title)
    text = title | _norm(c.keywords)
    brief = _norm(" ".join(scene.image_queries) + " " + scene.visual_brief)
    line = _norm(scene.narration)
    topic = _norm(context)
    generic = _norm(" ".join(_GENERIC))
    distinctive = brief - topic - generic
    key = key_words(scene, context)
    d_hit, k_hit = text & distinctive, text & key
    other = text & (brief | line) - generic - distinctive
    t_hit = text & topic - generic
    # The title says what the picture is; a long description mentions much more (a temple's page
    # mentions the Jikji, a Bible's catalogue entry mentions metal type), so title words count most.
    score = (3.0 * len(title & distinctive) + 1.0 * len(d_hit - title) + 2.0 * bool(title & key)
             + 0.5 * len(other) + 0.25 * len(t_hit))

    line_r, pic_r = _regions(brief | line), _regions(text)
    home_r = _regions(_norm(home) | topic)
    foreign = line_r - home_r if home_r else set()  # unknown home: can't tell what's foreign
    if foreign:
        score += 2.0 if pic_r & foreign else 0.0
    if text & _norm(" ".join(_BOOK_PARTS)) and not (brief | line) & _norm(" ".join(_BOOK_PARTS)):
        return Match("wrong", score, "a book cover or binding, not a page")
    if foreign and not pic_r & foreign and not k_hit:
        names = "/".join(sorted(_REGION_NAMES[i] for i in foreign))
        return Match("wrong", score, f"the line is about {names} but the picture isn't")
    if title & _PERSON_WORDS:
        # A picture of a named person: viewers take that person for whoever the line is about.
        # Fine if it names someone the line names, or a person of the topic while the line names no
        # one else of the topic (Gutenberg's portrait for "his Bible"). Wrong if the line names another
        # of the topic's people (an archbishop, or even Gutenberg, for "Fust sued him").
        line_names = _names(scene.narration)
        line_people = line_names & topic
        if not title & line_names and (line_people - title or not title & topic):
            if line_people:
                return Match("wrong", score, "shows a person the line doesn't name (the line names "
                             + ", ".join(sorted(line_people)) + ")")
            return Match("weak", score, "shows a person the line doesn't name")
    if line_r and pic_r and not pic_r & line_r:
        return Match("wrong", score, "shows another region or culture than the line")
    strong = bool(title & distinctive) or len(d_hit) >= 2
    if strong and title & (others - distinctive) and not title & distinctive:
        return Match("weak", score, "its title names another scene's subject: "
                     + ", ".join(sorted(title & (others - distinctive))))
    if strong or (not distinctive and t_hit | other):
        return Match("good", score, "matches " + ", ".join(sorted(d_hit or t_hit | other)[:5]))
    if d_hit:
        return Match("weak", score, f"only a passing mention of {', '.join(sorted(d_hit))} in its description")
    if t_hit or other:
        return Match("weak", score, f"shares only the topic's name, none of {sorted(distinctive)[:6]}")
    return Match("weak", 0.0, "shares no subject word with the scene or topic")


def why_not(scene: Scene, c: ImageAsset, context: str = "", home: str = "", narration: bool = False,
            strict: bool = True, others: set[str] = frozenset()) -> str:
    """'' if the picture may be used for the scene, else why not. strict: must be good, not just not wrong."""
    m = match(scene, c, context, home, others)
    ok = m.verdict == "good" or (not strict and m.verdict == "weak" and m.score > 0)
    return "" if ok else m.reason


def fit(scene: Scene, c: ImageAsset, context: str = "", narration: bool = False, home: str = "",
        strict: bool = True, others: set[str] = frozenset()) -> float | None:
    """Score of a usable picture (good ones always above weak ones), or None (see why_not)."""
    if why_not(scene, c, context, home, narration, strict, others):
        return None
    m = match(scene, c, context, home, others)
    return m.score + (100.0 if m.verdict == "good" else 0.0)


def looks_blank(path: Path) -> bool:
    """True for a nearly empty picture: a blank page, plain endpaper or cover with almost no detail."""
    from PIL import Image, ImageFilter, ImageStat
    with Image.open(path) as im:
        g = im.convert("L")
        g.thumbnail((512, 512))
    edges = g.filter(ImageFilter.FIND_EDGES)
    busy = sum(edges.histogram()[40:]) / max(1, g.width * g.height)
    return busy < 0.01 and ImageStat.Stat(g).stddev[0] < 25


def heuristic_rank(scene: Scene, candidates: list[ImageAsset], context: str = "", home: str = "",
                   others: set[str] = frozenset()) -> ImageAsset | None:
    """Free ranking without an LLM: the match score (see match), then search order, then public domain."""
    if not candidates:
        return None
    n = len(candidates)

    def score(i_c):
        i, c = i_c
        m = match(scene, c, context, home, others)
        s = m.score - (5.0 if m.verdict == "wrong" else 0.0)
        s += (n - i) / n
        s += 0.5 if c.license.lower().startswith(("public domain", "pd", "cc0")) else 0.0
        return s

    i, best = max(enumerate(candidates), key=score)
    chosen = best.model_copy()
    chosen.score = round(max(0.0, min(10.0, score((i, best)))), 2)
    chosen.reason = match(scene, best, context, home, others).reason + " (free mode)"
    return chosen


# Words that place an image somewhere specific. If the image says one group and the scene
# says another (and not this one), it's probably the wrong culture or era.
_REGIONS = [
    {"china", "chinese", "ming", "qing", "tang", "song"}, {"japan", "japanese", "edo"},
    {"korea", "korean", "joseon", "goryeo"}, {"india", "indian", "mughal"},
    {"europe", "european", "german", "germany", "mainz", "france", "french", "italy", "italian",
     "england", "english", "medieval", "renaissance", "latin", "gothic"},
    {"egypt", "egyptian", "pharaoh"}, {"aztec", "maya", "inca", "mesoamerican"},
    {"islamic", "ottoman", "persian", "arabic"},
]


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
    if ranking.best.score < MIN_LLM_SCORE:  # a weak match misleads more than a reused relevant picture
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
        host = urlparse(asset.file_url).netloc
        if host in _disabled:
            raise SourceDown(host)
        try:
            with httpx.stream("GET", asset.file_url, headers=_headers(), timeout=45, follow_redirects=True) as r:
                if r.status_code in (429, 502, 503, 504):
                    _download_failures[host] = _download_failures.get(host, 0) + 1
                    if _download_failures[host] >= 6:  # six failures in a row: the site is down for us
                        _disabled.add(host)
                        print(f"  {host} keeps failing (HTTP {r.status_code}); skipping it for this run")
                    wait = r.headers.get("Retry-After", "")
                    time.sleep(min(10.0, float(wait)) if wait.isdigit() else 2.0)
                r.raise_for_status()
                _download_failures[host] = 0
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
            from PIL import Image
            with Image.open(tmp) as im:  # make sure it's a real picture, not an error page
                im.verify()
            if looks_blank(tmp):
                raise ValueError("picture is nearly blank (an empty page, a plain cover or endpaper)")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    asset.local_path = str(path)
    asset.content_hash = hashlib.sha1(path.read_bytes()).hexdigest()
    return asset


def _title_key(c: ImageAsset) -> str:
    """Same picture under different links (original vs resized, Commons vs a mirror) shares a title."""
    stem = Path(urlparse(c.title).path).stem if "." in c.title[-5:] else c.title
    return "title:" + re.sub(r"[^a-z0-9]+", "", stem.lower())[:80]


def pick_for_scene(scene: Scene, scene_key: str, folder: Path, used: set[str],
                   fallback_queries: list[str] | None = None, context: str = "",
                   era: int | None = None, home: str = "", log: list | None = None,
                   others: set[str] = frozenset()) -> ImageAsset | None:
    """Best licensed image for a scene.

    Pass 1 looks for a picture not used anywhere else in this project, first with the scene's own
    queries, then broader fallbacks. Only if all of that finds nothing new does pass 2 allow reuse.
    `used` holds links, title keys and file hashes of pictures already chosen.
    """
    from .llm import llm_available
    groups = [scene.image_queries, fallback_queries or []]
    pools: list[list[ImageAsset]] = []
    logged: set[str] = set()
    for queries in groups:
        found: dict[str, ImageAsset] = {}
        for q in queries:
            for c in search_all(q):
                why = unsuitable(c, era) or why_not(scene, c, context, home, others=others)
                if why:
                    if log is not None and c.file_url not in logged:
                        logged.add(c.file_url)
                        log.append({"title": c.title, "skipped": why})
                    continue
                found.setdefault(c.file_url, c)
        pools.append(list(found.values()))

    for allow_reuse in (False, True):
        for pool in pools:
            fresh = pool if allow_reuse else [c for c in pool if not _is_used(c, used)]
            while fresh:
                best = rank(scene, fresh) if llm_available() else heuristic_rank(scene, fresh, context, home, others)
                if best is None:
                    break
                fresh = [c for c in fresh if c.file_url != best.file_url]
                try:
                    asset = download(best, folder)
                except Exception as e:  # network error, bad file: try the next candidate
                    print(f"  download failed for {best.title}: {e}")
                    if log is not None:
                        log.append({"title": best.title, "skipped": f"download: {e}"})
                    continue
                if not allow_reuse and asset.content_hash and asset.content_hash in used:
                    continue  # identical file already used under another link
                asset.scene_key = scene_key
                if log is not None:
                    log.append({"title": asset.title, "picked": f"score {asset.score}", "reuse": allow_reuse})
                used.update(k for k in (asset.file_url, _title_key(asset), asset.content_hash) if k)
                return asset
    return None


def _is_used(c: ImageAsset, used: set[str]) -> bool:
    return c.file_url in used or _title_key(c) in used


def credits_text(assets: list[ImageAsset]) -> str:
    unique = {a.file_url: a for a in assets}.values()
    return "Image credits:\n" + "\n".join(f"- {a.attribution}" for a in unique)

