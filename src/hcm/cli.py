"""hcm command line. Each stage reads the previous stage's files, so any stage can be re-run."""
from __future__ import annotations

import json
import textwrap
from pathlib import Path

import typer
from PIL import Image, ImageDraw, ImageFont

from . import images as img
from . import render as rnd
from .config import ROOT, channel, env
from .models import ImageAsset, PublishResult, Research, Scene, Script, Stage
from .project import Project
from .voice import finish_scene, provider

app = typer.Typer(help="History Channel Manager", no_args_is_help=True)


def _scene_sets(script: Script) -> dict[str, list[Scene]]:
    sets = {"long": script.scenes}
    for i, reel in enumerate(script.reels):
        sets[f"reel{i}"] = reel.scenes
    return sets


def _no_llm(topic: str, stage: str) -> None:
    typer.echo(
        f"No Claude API key, so {stage} uses copy-paste mode (free with ChatGPT, Gemini, claude.ai or any chatbot):\n"
        f"  1. hcm prompt \"{topic}\" {stage}     (copies the prompt for you)\n"
        f"  2. Paste it into the chatbot, wait for the full answer, click its Copy button\n"
        f"  3. hcm paste \"{topic}\" {stage}\n"
        "Or run `hcm demo` to try the whole pipeline with a bundled sample script."
    )
    raise typer.Exit(2)


def _load_stage(p: Project, stage: str, text: str) -> str:
    """Validate chatbot output and save it. Returns a summary line; raises ValueError with a readable message."""
    from pydantic import ValidationError

    from .clipboard import extract_json
    raw = extract_json(text)
    try:
        if stage == "research":
            r = Research.model_validate_json(raw)
            p.save("research.json", r)
            p.set_stage(Stage.RESEARCHED, "imported")
            return f"{len(r.facts)} facts, {len(r.sources)} sources"
        if stage == "script":
            s = Script.model_validate_json(raw)
            p.save("script.json", s)
            p.set_stage(Stage.SCRIPTED, "imported")
            return f"{len(s.scenes)} scenes, {len(s.reels)} reels"
    except ValidationError as e:
        problems = "\n".join(f"- {'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:15])
        raise ValueError(f"The JSON is missing or has wrong fields:\n{problems}") from e
    raise typer.BadParameter("stage must be research or script")


def _check_stage(stage: str) -> None:
    if stage not in ("research", "script"):
        raise typer.BadParameter("stage must be research or script")


@app.command()
def prompt(topic: str, stage: str = typer.Argument(..., help="research or script"),
           show: bool = typer.Option(False, "--show", help="Also print the prompt here")):
    """Copy-paste mode, step 1: copy a ready-made prompt for ChatGPT or any chatbot."""
    from . import clipboard
    from .llm import manual_prompt
    _check_stage(stage)
    if stage == "script":
        p = Project.load(topic)
        if not (p.path / "research.json").exists():
            raise typer.BadParameter(f"Do research first: hcm prompt \"{topic}\" research")
        text = manual_prompt(stage, topic, p.read("research.json", Research))
    else:
        p = Project.create(topic)
        text = manual_prompt(stage, topic)
    saved = p.path / f"{stage}_prompt.txt"
    saved.write_text(text, encoding="utf-8")
    if show:
        typer.echo(text)
    copied = clipboard.copy(text)
    typer.echo(("Prompt copied to your clipboard. " if copied else f"Open {saved} and copy everything. ")
               + f"(Also saved at {saved})\n"
               "Next: paste it into ChatGPT (or any chatbot). When the answer is complete, click its Copy button, "
               f"then run:\n  hcm paste \"{topic}\" {stage}")


@app.command()
def paste(topic: str, stage: str = typer.Argument(..., help="research or script")):
    """Copy-paste mode, step 2: load the chatbot's answer from your clipboard."""
    from . import clipboard
    _check_stage(stage)
    text = clipboard.paste()
    if text is None:
        typer.echo("Couldn't read the clipboard here. Save the answer to a file and use: "
                   f"hcm import \"{topic}\" {stage} answer.json")
        raise typer.Exit(1)
    _import_text(topic, stage, text, source="clipboard")


@app.command("import")
def import_(topic: str, stage: str = typer.Argument(..., help="research or script"), file: Path = typer.Argument(...)):
    """Load the chatbot's answer from a file (same as paste, for saved answers)."""
    _check_stage(stage)
    _import_text(topic, stage, file.read_text(encoding="utf-8"), source=str(file))


def _import_text(topic: str, stage: str, text: str, source: str) -> None:
    from . import clipboard
    p = Project.create(topic)
    try:
        summary = _load_stage(p, stage, text)
    except ValueError as e:
        (p.path / f"{stage}_answer_rejected.txt").write_text(text, encoding="utf-8")
        fix = clipboard.fix_request(str(e))
        copied = clipboard.copy(fix)
        typer.echo(f"That answer from the {source} couldn't be used.\n{e}\n\n"
                   + ("A fix-up message is now on your clipboard: paste it into the same chat, copy the new answer, "
                      f"and run `hcm paste \"{topic}\" {stage}` again." if copied else
                      "Ask the chatbot to fix the problems above and reply with the complete JSON only."))
        raise typer.Exit(1)
    nxt = (f'hcm prompt "{topic}" script' if stage == "research" else f'hcm run "{topic}"')
    typer.echo(f"Loaded {stage} for {p.topic}: {summary}. Next: {nxt}")


@app.command()
def demo(skip_images: bool = typer.Option(False, help="Use title cards instead of downloading images")):
    """Full free run on a bundled sample (Gutenberg's printing press)."""
    samples = Path(__file__).parent / "samples"
    topic = "Gutenberg's printing press"
    import_(topic, "research", samples / "gutenberg.research.json")
    import_(topic, "script", samples / "gutenberg.script.json")
    if not skip_images:
        images(topic)
    voice(topic)
    render(topic, only="", check=False)
    typer.echo(f"Demo rendered to {Project.load(topic).path / 'renders'}")


@app.command()
def new(topic: str):
    """Create a project folder for a topic."""
    p = Project.create(topic)
    typer.echo(f"Project ready: {p.path}")


@app.command()
def research(topic: str):
    """Web research with sources -> research.json"""
    from .llm import llm_available, research as do_research
    p = Project.create(topic)
    if not llm_available():
        _no_llm(topic, "research")
    r = do_research(p.topic)
    p.save("research.json", r)
    p.set_stage(Stage.RESEARCHED, f"{len(r.facts)} facts, {len(r.sources)} sources")
    typer.echo(f"{len(r.facts)} facts from {len(r.sources)} sources -> {p.path / 'research.json'}")


@app.command()
def script(topic: str):
    """Narration, scenes, reels and metadata -> script.json"""
    from .llm import llm_available, write_script
    p = Project.load(topic)
    if not llm_available():
        _no_llm(topic, "script")
    s = write_script(p.read("research.json", Research))
    p.save("script.json", s)
    p.set_stage(Stage.SCRIPTED, f"{len(s.scenes)} scenes, {len(s.reels)} reels")
    typer.echo(f"{len(s.scenes)} scenes, {len(s.reels)} reels. Titles: {s.title_options}")


@app.command()
def images(topic: str):
    """Find licensed images, rank with Claude vision, download -> images.json"""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    if not img.commons_ready():
        typer.echo("Note: WIKIMEDIA_CONTACT is empty in .env, so Wikimedia Commons (the best source for history "
                   "pictures) is skipped; Wikimedia blocks tools that don't give a contact. Add your email there "
                   "for much better pictures. Using Openverse only for now.")
    context = _image_context(p)
    era = None
    if (p.path / "research.json").exists():
        era = img.era_end(p.read("research.json", Research).timeline)  # pictures taken long after this are modern photos, not history
    img.start_run(p.path / "work" / "search_cache.json")
    home = _image_home(p)
    log: dict[str, list] = {}  # why each picture was picked or skipped, per scene
    keys = {f"{n}:{sc.index}": img.key_words(sc, context) for n, scs in _scene_sets(s).items() for sc in scs}
    used: set[str] = set()
    chosen: list[ImageAsset] = []
    missing: list[str] = []
    for set_name, scenes in _scene_sets(s).items():
        for sc in scenes:
            key = f"{set_name}:{sc.index}"
            fallbacks = [sc.visual_brief, f"{p.topic} {sc.on_screen_text or ''}".strip(), p.topic]
            asset = img.pick_for_scene(sc, key, p.path / "images", used, fallback_queries=fallbacks, context=context,
                                       era=era, home=home, log=log.setdefault(key, []),
                                       others=set().union(*(v for k, v in keys.items() if k != key)))
            if asset:
                chosen.append(asset)
                typer.echo(f"{key}: {asset.title} ({asset.license}, score {asset.score})")
            else:
                missing.append(key)
                typer.echo(f"{key}: no licensed image found; another picture from this video will be used")
    p.save("images.json", chosen)
    (p.path / "work").mkdir(exist_ok=True)
    (p.path / "work" / "picture_log.json").write_text(json.dumps(log, indent=1, ensure_ascii=False), encoding="utf-8")
    total = len(chosen) + len(missing)
    typer.echo(f"Pictures found for {len(chosen)} of {total} scenes.")
    if img.failed_searches():
        typer.echo(f"{img.failed_searches()} picture searches failed (the picture sites were busy or couldn't be reached). "
                   f"Run `hcm images \"{topic}\"` again in a few minutes to fill the gaps "
                   "(searches that worked are saved, so it's quick).")
    if not chosen:
        typer.echo("No pictures at all: this usually means the image sites couldn't be reached. "
                   "Check your internet connection or firewall, then run `hcm images` again.")
    (p.path / "credits.txt").write_text(img.credits_text(chosen), encoding="utf-8")
    p.set_stage(Stage.IMAGES_SELECTED, f"{len(chosen)} images, {len(missing)} missing")


@app.command()
def voice(topic: str):
    """Narrate each scene -> audio/*.mp3, durations written into script.json"""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    tts = provider()
    ch = channel()
    gap = float(ch.get("scene_gap_s", 0.15))
    chapter_gap = float(ch.get("chapter_gap_s", 0.45))
    chapter_starts = {c.first_scene_index for c in s.chapters if c.first_scene_index > 0}
    total = 0.0
    for set_name, scenes in _scene_sets(s).items():
        for sc in scenes:
            out = p.path / "audio" / f"{set_name}_{sc.index:03}.mp3"
            tts.synthesize(sc.narration, out)
            # a slightly longer beat before a new chapter, a short breath everywhere else
            next_is_chapter = set_name == "long" and (sc.index + 1) in chapter_starts
            sc.duration_s = finish_scene(out, chapter_gap if next_is_chapter else gap)
            total += sc.duration_s if set_name == "long" else 0
    p.save("script.json", s)
    p.set_stage(Stage.VOICED, f"long form {total / 60:.1f} min, voice={type(tts).__name__}")
    typer.echo(f"Long form runs {total / 60:.1f} minutes ({type(tts).__name__}).")


def _title_card(text: str, size: tuple[int, int], out: Path) -> Path:
    im = Image.new("RGB", (size[0] * 2, size[1] * 2), (18, 16, 14))
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=int(min(size) * 0.09))
    d.multiline_text((im.width // 2, im.height // 2), textwrap.fill(text[:80], 22), font=font, fill=(235, 225, 205),
                     anchor="mm", align="center")
    im.save(out)
    return out


def _image_context(p: Project) -> str:
    """Topic plus key figures: words that make a picture relevant to this video."""
    context = p.topic
    if (p.path / "research.json").exists():
        context += " " + " ".join(p.read("research.json", Research).key_figures)
    return context


def _image_home(p: Project) -> str:
    """Where the story is set (from the research summary), so a line about another culture is noticed."""
    if (p.path / "research.json").exists():
        r = p.read("research.json", Research)
        return r.topic + " " + r.summary
    return p.topic


def _shots(p: Project, s: Script, set_name: str, size: tuple[int, int]) -> list[rnd.Shot]:
    assets = {a.scene_key: a for a in p.read_list("images.json", ImageAsset)} \
        if (p.path / "images.json").exists() else {}
    assets = {k: a for k, a in assets.items() if Path(a.local_path).exists()}
    scenes = _scene_sets(s)[set_name]
    pool = list(assets.values())  # any picture of this project, so a reel can use the long video's
    context = _image_context(p)
    home = _image_home(p)

    def own_image(sc: Scene) -> Path | None:
        a = assets.get(f"{set_name}:{sc.index}")
        return Path(a.local_path) if a else None

    def borrow(sc: Scene, avoid: set[Path]) -> Path | None:
        """The picture from this project that fits this line best (a reel may use the long video's).
        Fit comes first: a picture of the line's own subject, then one related to the topic; never
        one that contradicts it. Among equal fits, not the picture just shown or coming next."""
        scored = []
        for a in pool:
            f = img.fit(sc, a, context, narration=True, home=home, strict=False)
            if f is not None:
                scored.append((f, Path(a.local_path) not in avoid, Path(a.local_path)))
        return max(scored)[2] if scored else None

    shots, shown, last_image = [], {}, None
    for pos, sc in enumerate(scenes):
        image = own_image(sc)
        if image is None and pool:
            upcoming = own_image(scenes[pos + 1]) if pos + 1 < len(scenes) else None
            image = borrow(sc, {x for x in (last_image, upcoming) if x})
        if image is None:
            # nothing fits this line: a readable card is better than a misleading picture
            card_text = sc.on_screen_text or (s.title_options[0] if sc.index == 0 else sc.visual_brief)
            image = _title_card(card_text, size, p.path / "work" / f"card_{set_name}_{sc.index}.png")
        # a picture already shown in this video comes back as a close-up of a different part
        detail = shown.get(image, -1) + 1
        shown[image] = detail
        last_image = image
        shots.append(rnd.Shot(image=image, audio=p.path / "audio" / f"{set_name}_{sc.index:03}.mp3",
                              duration=sc.duration_s or 4.0, caption=sc.narration, detail=detail))
    return shots


@app.command()
def render(topic: str, only: str = typer.Option("", help="long, reel0, reel1 ... (default all)"),
           check: bool = typer.Option(False, help="Render a few stills instead of full videos")):
    """Ken Burns + captions + music -> renders/*.mp4"""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    ch = channel()
    music = rnd.pick_music(ROOT / ch["music"]["dir"])
    for set_name in _scene_sets(s):
        if only and set_name != only:
            continue
        size = rnd.LONG if set_name == "long" else rnd.REEL
        shots = _shots(p, s, set_name, size)
        if check:
            for i in (0, len(shots) // 2, len(shots) - 1):
                out = rnd.still(shots[i], i, size, p.path / "renders" / f"check_{set_name}_{i}.png")
                typer.echo(f"still: {out}")
            continue
        out = rnd.render(shots, size, p.path / "renders" / f"{set_name}.mp4", p.path / "work" / set_name,
                         music=music, music_db=ch["music"]["volume_db"], captions=ch["captions"],
                         crossfade=float(ch.get("crossfade_s", 0.6)))
        typer.echo(f"rendered {out}")
        if set_name == "long":
            thumbnail(topic, title=0, text="")
    if not check:
        p.set_stage(Stage.RENDERED)


@app.command()
def thumbnail(topic: str, title: int = 0, text: str = typer.Option("", help="Override the thumbnail text")):
    """1280x720 thumbnail from the best-scored image -> renders/thumbnail.jpg"""
    from .thumbnail import make_thumbnail
    p = Project.load(topic)
    s = p.read("script.json", Script)
    assets = p.read_list("images.json", ImageAsset) if (p.path / "images.json").exists() else []
    long_assets = sorted((a for a in assets if a.scene_key.startswith("long:")), key=lambda a: -a.score)
    image = Path(long_assets[0].local_path) if long_assets else None
    out = make_thumbnail(image, text or s.title_options[title], p.path / "renders" / "thumbnail.jpg")
    typer.echo(f"thumbnail: {out}")


queue_app = typer.Typer(help="Topic backlog")
app.add_typer(queue_app, name="queue")


@queue_app.command("add")
def queue_add(topics: list[str], priority: int = 0):
    """Add one or more topics."""
    from . import queue as q
    for t in topics:
        typer.echo(("queued: " if q.add(t, priority) else "already queued: ") + t)


@queue_app.command("import")
def queue_import(file: Path, priority: int = 0):
    """Add topics from a text file, one per line (# for comments)."""
    from . import queue as q
    lines = [l.strip() for l in file.read_text(encoding="utf-8").splitlines()]
    added = sum(q.add(l, priority) for l in lines if l and not l.startswith("#"))
    typer.echo(f"{added} topics added")


@queue_app.command("list")
def queue_list(status: str = typer.Option(None, help="Filter by status")):
    from . import queue as q
    for r in q.items(status):
        typer.echo(f"{r['id']:>4}  {r['status']:<12} p{r['priority']:<3} {r['topic']}" + (f"  ({r['note']})" if r["note"] else ""))


@queue_app.command("remove")
def queue_remove(topic_id: int):
    from . import queue as q
    typer.echo("removed" if q.remove(topic_id) else "no such id")


@app.command("next")
def next_topic():
    """Take the top queued topic and run it up to render (then it waits for your review).

    Schedule this daily with cron (macOS/Linux) or Task Scheduler (Windows); see README.
    """
    from . import queue as q
    row = q.next_queued()
    if row is None:
        typer.echo("Queue is empty. Add topics with `hcm queue add`.")
        return
    topic = row["topic"]
    q.set_status(topic, "in_progress")
    try:
        run(topic)
    except typer.Exit as e:
        q.set_status(topic, "queued", "waiting for research/script import (free mode)")
        raise e
    except Exception as e:  # keep the queue moving; the error is recorded
        q.set_status(topic, "failed", f"{type(e).__name__}: {e}")
        raise
    q.set_status(topic, "rendered", "awaiting review")


@app.command()
def review(topic: str, approve: bool = typer.Option(False, "--approve")):
    """Show what will be published; --approve marks it ready."""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    typer.echo(f"Topic: {p.topic}\nStage: {p.stage.value}\nTitles: {s.title_options}")
    typer.echo(f"Renders: {[f.name for f in (p.path / 'renders').glob('*.mp4')]}")
    typer.echo("Watch every render, check facts against research.json, and confirm credits.txt.")
    if approve:
        if not p.at_least(Stage.RENDERED):
            raise typer.BadParameter("Render first.")
        p.set_stage(Stage.APPROVED, "approved by owner")
        from . import queue as q
        q.set_status(p.topic, "approved")
        typer.echo("Approved.")


def _description(p: Project, s: Script) -> str:
    chapters = []
    for c in s.chapters:
        start = sum((sc.duration_s or 0) for sc in s.scenes if sc.index < c.first_scene_index)
        chapters.append(f"{int(start // 60)}:{int(start % 60):02} {c.title}")
    credits = (p.path / "credits.txt").read_text(encoding="utf-8") if (p.path / "credits.txt").exists() else ""
    return f"{s.description}\n\nChapters:\n" + "\n".join(chapters) + f"\n\n{credits}"


@app.command()
def publish(topic: str, title: int = 0, publish_at: str = typer.Option(None, help="ISO time UTC, e.g. 2027-01-05T16:00:00Z"),
            synthetic_media: bool = False, live: bool = typer.Option(False, "--live", help="Actually post (default dry run)")):
    """Upload long form + reels to YouTube, reels to Instagram."""
    from .publish import instagram, youtube
    p = Project.load(topic)
    if channel().get("require_review", True) and not p.at_least(Stage.APPROVED):
        raise typer.BadParameter("Not approved yet. Run `hcm review --approve` after watching the renders.")
    s = p.read("script.json", Script)
    results: list[PublishResult] = []
    renders = p.path / "renders"
    results.append(youtube.upload(renders / "long.mp4", s.title_options[title], _description(p, s), s.tags,
                                  thumbnail=renders / "thumbnail.jpg", publish_at=publish_at,
                                  synthetic_media=synthetic_media, dry_run=not live))
    from .publish import hosting
    base = env("PUBLIC_MEDIA_BASE_URL")
    for i, reel in enumerate(s.reels):
        file = renders / f"reel{i}.mp4"
        caption = f"{reel.caption}\n\n" + " ".join(f"#{h.lstrip('#')}" for h in reel.hashtags)
        results.append(youtube.upload(file, f"{reel.hook[:90]} #shorts", caption, s.tags,
                                      synthetic_media=synthetic_media, dry_run=not live))
        key = f"{p.path.name}/reel{i}.mp4"
        if hosting.configured():
            url = hosting.upload(file, key, dry_run=not live)
            typer.echo(f"{'uploaded' if live else 'would upload'} {file.name} -> {url}")
        elif base:
            url = f"{base.rstrip('/')}/{key}"
            typer.echo(f"Using {url}; upload the file there yourself (no MEDIA_S3_* settings).")
        else:
            typer.echo("No public hosting set up: skipping Instagram (it needs a public video URL). See README.")
            continue
        results.append(instagram.publish_reel(url, caption, dry_run=not live))
    p.save("publish.json", results)
    for r in results:
        typer.echo(f"{r.platform}: {r.status} {r.url}")
    if live:
        p.set_stage(Stage.PUBLISHED)
        from . import queue as q
        q.set_status(p.topic, "published")


@app.command()
def run(topic: str):
    """Research -> script -> images -> voice -> render, then stop for review. Finished stages are kept."""
    p = Project.create(topic)
    if not p.at_least(Stage.RESEARCHED):
        research(topic)
    if not p.at_least(Stage.SCRIPTED):
        script(topic)
    images(topic)
    voice(topic)
    render(topic, only="", check=False)
    typer.echo("Rendered. Review with `hcm review` before publishing.")


@app.command()
def status():
    """List projects and their stage."""
    from .config import PROJECTS_DIR
    for meta in sorted(PROJECTS_DIR.glob("*/project.json")):
        m = json.loads(meta.read_text(encoding="utf-8"))
        typer.echo(f"{m['stage']:<16} {m['topic']}")


if __name__ == "__main__":
    app()
