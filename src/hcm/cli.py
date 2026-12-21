"""hcm command line. Each stage reads the previous stage's files, so any stage can be re-run."""
from __future__ import annotations

import json
from pathlib import Path

import typer
from PIL import Image, ImageDraw, ImageFont

from . import images as img
from . import render as rnd
from .config import ROOT, channel, env
from .models import ImageAsset, PublishResult, Research, Scene, Script, Stage
from .project import Project
from .voice import provider

app = typer.Typer(help="History Channel Manager", no_args_is_help=True)


def _scene_sets(script: Script) -> dict[str, list[Scene]]:
    sets = {"long": script.scenes}
    for i, reel in enumerate(script.reels):
        sets[f"reel{i}"] = reel.scenes
    return sets


@app.command()
def new(topic: str):
    """Create a project folder for a topic."""
    p = Project.create(topic)
    typer.echo(f"Project ready: {p.path}")


@app.command()
def research(topic: str):
    """Web research with sources -> research.json"""
    from .llm import research as do_research
    p = Project.create(topic)
    r = do_research(p.topic)
    p.save("research.json", r)
    p.set_stage(Stage.RESEARCHED, f"{len(r.facts)} facts, {len(r.sources)} sources")
    typer.echo(f"{len(r.facts)} facts from {len(r.sources)} sources -> {p.path / 'research.json'}")


@app.command()
def script(topic: str):
    """Narration, scenes, reels and metadata -> script.json"""
    from .llm import write_script
    p = Project.load(topic)
    s = write_script(p.read("research.json", Research))
    p.save("script.json", s)
    p.set_stage(Stage.SCRIPTED, f"{len(s.scenes)} scenes, {len(s.reels)} reels")
    typer.echo(f"{len(s.scenes)} scenes, {len(s.reels)} reels. Titles: {s.title_options}")


@app.command()
def images(topic: str):
    """Find licensed images, rank with Claude vision, download -> images.json"""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    used: set[str] = set()
    chosen: list[ImageAsset] = []
    missing: list[str] = []
    for set_name, scenes in _scene_sets(s).items():
        for sc in scenes:
            key = f"{set_name}:{sc.index}"
            asset = img.pick_for_scene(sc, key, p.path / "images", used)
            if asset:
                chosen.append(asset)
                typer.echo(f"{key}: {asset.title} ({asset.license}, score {asset.score})")
            else:
                missing.append(key)
                typer.echo(f"{key}: no suitable licensed image, a title card will be used")
    p.save("images.json", chosen)
    (p.path / "credits.txt").write_text(img.credits_text(chosen), encoding="utf-8")
    p.set_stage(Stage.IMAGES_SELECTED, f"{len(chosen)} images, {len(missing)} missing")


@app.command()
def voice(topic: str):
    """Narrate each scene -> audio/*.mp3, durations written into script.json"""
    p = Project.load(topic)
    s = p.read("script.json", Script)
    tts = provider()
    total = 0.0
    for set_name, scenes in _scene_sets(s).items():
        for sc in scenes:
            out = p.path / "audio" / f"{set_name}_{sc.index:03}.mp3"
            sc.duration_s = tts.synthesize(sc.narration, out) + 0.4  # small breath between scenes
            total += sc.duration_s if set_name == "long" else 0
    p.save("script.json", s)
    p.set_stage(Stage.VOICED, f"long form {total / 60:.1f} min, voice={type(tts).__name__}")
    typer.echo(f"Long form runs {total / 60:.1f} minutes ({type(tts).__name__}).")


def _title_card(text: str, size: tuple[int, int], out: Path) -> Path:
    im = Image.new("RGB", (size[0] * 2, size[1] * 2), (18, 16, 14))
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=int(size[1] * 0.06))
    d.multiline_text((im.width // 2, im.height // 2), text[:80], font=font, fill=(235, 225, 205),
                     anchor="mm", align="center")
    im.save(out)
    return out


def _shots(p: Project, s: Script, set_name: str, size: tuple[int, int]) -> list[rnd.Shot]:
    assets = {a.scene_key: a for a in p.read_list("images.json", ImageAsset)} \
        if (p.path / "images.json").exists() else {}
    shots, last_image = [], None
    for sc in _scene_sets(s)[set_name]:
        a = assets.get(f"{set_name}:{sc.index}")
        image = Path(a.local_path) if a else last_image
        if image is None:
            image = _title_card(sc.on_screen_text or s.title_options[0],
                                size, p.path / "work" / f"card_{set_name}_{sc.index}.png")
        last_image = image
        shots.append(rnd.Shot(image=image, audio=p.path / "audio" / f"{set_name}_{sc.index:03}.mp3",
                              duration=sc.duration_s or 4.0, caption=sc.narration))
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
                         music=music, music_db=ch["music"]["volume_db"], captions=ch["captions"])
        typer.echo(f"rendered {out}")
    if not check:
        p.set_stage(Stage.RENDERED)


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
    base = env("PUBLIC_MEDIA_BASE_URL")
    for i, reel in enumerate(s.reels):
        file = renders / f"reel{i}.mp4"
        caption = f"{reel.caption}\n\n" + " ".join(f"#{h.lstrip('#')}" for h in reel.hashtags)
        results.append(youtube.upload(file, f"{reel.hook[:90]} #shorts", caption, s.tags,
                                      synthetic_media=synthetic_media, dry_run=not live))
        if base:
            results.append(instagram.publish_reel(f"{base.rstrip('/')}/{p.path.name}/reel{i}.mp4", caption,
                                                  dry_run=not live))
        else:
            typer.echo("PUBLIC_MEDIA_BASE_URL not set: skipping Instagram (it needs a public video URL).")
    p.save("publish.json", results)
    for r in results:
        typer.echo(f"{r.platform}: {r.status} {r.url}")
    if live:
        p.set_stage(Stage.PUBLISHED)


@app.command()
def run(topic: str):
    """Research -> script -> images -> voice -> render, then stop for review."""
    research(topic)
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
        m = json.loads(meta.read_text())
        typer.echo(f"{m['stage']:<16} {m['topic']}")


if __name__ == "__main__":
    app()
