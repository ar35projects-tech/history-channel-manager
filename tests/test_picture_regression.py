"""Every good and bad picture seen in the Gutenberg demo runs on the PC, in one test.

tests/data/gutenberg_search.json holds the real Wikimedia search results from those runs (titles,
descriptions, categories), so picture choice is replayed offline. A change that fixes one scene and
breaks another fails here. When a new run finds a new mistake, add it to WRONG or EXPECTED below.
"""
import json
import hashlib
from pathlib import Path

import pytest
from PIL import Image

from hcm import cli, images
from hcm.models import ImageAsset, Script
from hcm.project import Project

DATA = json.loads((Path(__file__).parent / "data" / "gutenberg_search.json").read_text(encoding="utf-8"))
TOPIC = "Gutenberg's printing press"

# scene -> words the shown picture's title must contain (any one), from the runs' good choices
EXPECTED = {
    "long:0": ["manuscript"],              # Walters manuscript page (0ecfb59), not a Bible's inside cover
    "long:1": ["gutenberg", "guttenberg"],  # a portrait of Gutenberg
    "long:2": ["jikji"],                   # the Jikji itself, not a European press (c5aa45e) or a text card (f29561b)
    "long:4": ["gutenberg bible"],
    "reel0:1": ["gutenberg bible"],        # "finished his famous Bible": the long video's Bible photo (f29561b had a map)
}
# pictures that must never be shown for a scene ("*" = any scene), from the runs' mistakes
WRONG = {
    "*": ["africa",                        # colonial-era relief (c5aa45e, reel0:1)
          "isothermen",                    # isotherm and volcano map (c5aa45e/f29561b, long:6)
          "geog. verbreitung",             # 19th-century world map for the year 1500 (f29561b, long:6, reel0:3)
          "wdl7782"],                      # a Bible's inside cover (c5aa45e, long:7; f29561b, long:0)
    "long:2": ["printing machine of johanes"],  # European press over a line about Korean type (c5aa45e)
    "long:4": ["jikji"],                   # Korean type over "a Bible in Latin" (0ecfb59)
    "long:5": ["hatto"],                   # an archbishop over "his financier, Johann Fust, sued him" (b8df102)
    "reel0:1": ["map"],                    # world map over "finished his famous Bible" (0ecfb59, f29561b)
    "reel0:3": ["map of europe", "europe in 1923", "satellite", "blank map"],  # modern maps for the year 1500
}


@pytest.fixture
def gutenberg_run(tmp_path, monkeypatch):
    """Run `hcm images` on the demo with the recorded search results, then build the shots."""
    monkeypatch.setattr("hcm.project.PROJECTS_DIR", tmp_path)
    monkeypatch.setenv("HCM_LLM", "off")
    monkeypatch.setenv("WIKIMEDIA_CONTACT", "test@example.org")
    monkeypatch.setattr(images, "search_all", lambda q, **k: [ImageAsset(scene_key="", reason="", **x)
                                                              for x in DATA.get(q, [])])

    def fake_download(a, folder):
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / (hashlib.sha1(a.file_url.encode()).hexdigest()[:12] + ".png")
        if not f.exists():
            Image.effect_noise((320, 200), 80).convert("RGB").save(f)
        return a.model_copy(update={"local_path": str(f), "content_hash": a.file_url})
    monkeypatch.setattr(images, "download", fake_download)
    samples = Path(cli.__file__).parent / "samples"
    Project.create(TOPIC)
    cli.import_(TOPIC, "research", samples / "gutenberg.research.json")
    cli.import_(TOPIC, "script", samples / "gutenberg.script.json")
    cli.images(TOPIC)
    p = Project.load(TOPIC)
    script = p.read("script.json", Script)
    titles = {Path(a.local_path): a.title for a in p.read_list("images.json", ImageAsset)}
    shown = {}
    for set_name, scenes in cli._scene_sets(script).items():
        for sc, shot in zip(scenes, cli._shots(p, script, set_name, (1920, 1080))):
            shown[f"{set_name}:{sc.index}"] = (sc, shot, titles.get(Path(shot.image), "(text card)"))
    return p, shown


def test_expected_pictures_are_shown(gutenberg_run):
    _, shown = gutenberg_run
    for key, words in EXPECTED.items():
        title = shown[key][2].lower()
        assert any(w in title for w in words), f"{key} shows {title!r}, expected one of {words}"


def test_known_wrong_pictures_are_never_shown(gutenberg_run):
    _, shown = gutenberg_run
    for key, (_, _, title) in shown.items():
        for bad in WRONG["*"] + WRONG.get(key, []):
            assert bad not in title.lower(), f"{key} shows {title!r}"


def test_no_picture_contradicts_its_line(gutenberg_run):
    p, shown = gutenberg_run
    context, home = cli._image_context(p), cli._image_home(p)
    by_title = {a.title: a for a in p.read_list("images.json", ImageAsset)}
    for key, (sc, _, title) in shown.items():
        if title in by_title:
            m = images.match(sc, by_title[title], context, home)
            assert m.verdict != "wrong", f"{key} shows {title!r}: {m.reason}"


def test_repeats_within_a_video_are_close_ups_and_few_text_cards(gutenberg_run):
    _, shown = gutenberg_run
    seen = set()  # within one video; a reel may show a long-video picture in full
    for key, (_, shot, title) in shown.items():
        video = key.split(":")[0]
        if (video, shot.image) in seen:
            assert shot.detail > 0, f"{key} repeats {title!r} without a close-up"
        seen.add((video, shot.image))
    cards = [k for k, (_, _, t) in shown.items() if t == "(text card)"]
    assert len(cards) <= 1, f"text cards for {cards}"


def test_picture_log_explains_every_scene(gutenberg_run):
    p, shown = gutenberg_run
    log = json.loads((p.path / "work" / "picture_log.json").read_text(encoding="utf-8"))
    assert set(log) == {k for k in shown}
    jikji = [e for e in log["long:2"] if "picked" in e]
    assert jikji and "jikji" in jikji[0]["title"].lower()
