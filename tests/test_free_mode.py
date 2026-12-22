import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from hcm import images
from hcm.models import ImageAsset, Research, Scene, Script

SAMPLES = Path(__file__).parents[1] / "src" / "hcm" / "samples"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    import hcm.config, hcm.project, hcm.queue
    for mod in (hcm.config, hcm.project, hcm.queue):
        monkeypatch.setattr(mod, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setenv("HCM_LLM", "off")


def test_samples_validate():
    Research.model_validate_json((SAMPLES / "gutenberg.research.json").read_text())
    s = Script.model_validate_json((SAMPLES / "gutenberg.script.json").read_text())
    assert s.scenes and s.reels


def test_queue_order_and_status():
    from hcm import queue
    assert queue.add("Low topic")
    assert queue.add("Urgent topic", priority=5)
    assert not queue.add("Low topic")  # duplicate
    assert queue.next_queued()["topic"] == "Urgent topic"
    queue.set_status("Urgent topic", "rendered", "awaiting review")
    assert queue.next_queued()["topic"] == "Low topic"
    assert [r["status"] for r in queue.items("rendered")] == ["rendered"]


def test_heuristic_rank_prefers_matching_title():
    scene = Scene(index=0, narration="n", visual_brief="Gutenberg Bible page", image_queries=["Gutenberg Bible"])
    a = ImageAsset(scene_key="", title="Cat on a sofa.jpg", page_url="", file_url="a", license="CC0", author="x", attribution="")
    b = ImageAsset(scene_key="", title="Gutenberg Bible, Lenox Copy.jpg", page_url="", file_url="b",
                   license="Public domain", author="x", attribution="")
    assert images.heuristic_rank(scene, [a, b]).file_url == "b"
    # with no keyword match the top search result is still used (never an empty frame)
    assert images.heuristic_rank(scene, [a]).file_url == "a"
    assert images.heuristic_rank(scene, []) is None


def test_openverse_parsing(monkeypatch):
    payload = {"results": [
        {"title": "Map of Mainz", "url": "https://x/1.jpg", "foreign_landing_url": "https://src/1", "creator": "A",
         "license": "by-sa", "license_version": "4.0", "width": 2000, "height": 1500, "source": "smithsonian",
         "thumbnail": "https://x/1t.jpg"},
        {"title": "Tiny", "url": "https://x/2.jpg", "license": "cc0", "width": 300},
        {"title": "NC", "url": "https://x/3.jpg", "license": "by-nc", "width": 3000},
    ]}
    monkeypatch.setattr(images.httpx, "get", lambda *a, **k: httpx.Response(200, json=payload, request=httpx.Request("GET", "https://x")))
    found = images.search_openverse("mainz")
    assert [f.title for f in found] == ["Map of Mainz"]
    assert found[0].license == "CC BY-SA 4.0" and "smithsonian" in found[0].attribution


def test_thumbnail(tmp_path):
    from hcm.thumbnail import SIZE, make_thumbnail
    src = tmp_path / "bg.jpg"
    Image.new("RGB", (1600, 900), (150, 120, 90)).save(src)
    out = make_thumbnail(src, "The lawsuit that cost Gutenberg his press", tmp_path / "t.jpg")
    assert Image.open(out).size == SIZE
    assert make_thumbnail(None, "No image", tmp_path / "t2.jpg").exists()


@pytest.fixture
def fake_clipboard(monkeypatch):
    from hcm import clipboard
    board = {"text": None}
    monkeypatch.setattr(clipboard, "copy", lambda t: board.__setitem__("text", t) or True)
    monkeypatch.setattr(clipboard, "paste", lambda: board["text"])
    return board


def test_copy_paste_flow(fake_clipboard):
    from typer.testing import CliRunner
    from hcm.cli import app
    runner = CliRunner()
    r = runner.invoke(app, ["prompt", "Gutenberg", "research"])
    assert r.exit_code == 0 and "copied to your clipboard" in r.output
    assert "Search the web" in fake_clipboard["text"] and '"facts"' in fake_clipboard["text"]
    # a typical ChatGPT reply: chatter + fenced JSON
    fake_clipboard["text"] = ("Sure! Here's the research:\n```json\n" + (SAMPLES / "gutenberg.research.json").read_text()
                              + "\n```\nLet me know if you need more.")
    r = runner.invoke(app, ["paste", "Gutenberg", "research"])
    assert r.exit_code == 0 and "7 facts" in r.output, r.output
    r = runner.invoke(app, ["prompt", "Gutenberg", "script"])
    assert r.exit_code == 0 and "OUTPUT FORMAT" in fake_clipboard["text"]
    r = runner.invoke(app, ["import", "Gutenberg", "script", str(SAMPLES / "gutenberg.script.json")])
    assert r.exit_code == 0 and "8 scenes" in r.output, r.output


def test_bad_answer_puts_fix_request_on_clipboard(fake_clipboard):
    from typer.testing import CliRunner
    from hcm.cli import app
    fake_clipboard["text"] = '{"topic": "Gutenberg", "summary": "x"}'
    r = CliRunner().invoke(app, ["paste", "Gutenberg", "research"])
    assert r.exit_code == 1 and "missing or has wrong fields" in r.output
    assert fake_clipboard["text"].startswith("Your JSON did not pass validation") and "facts" in fake_clipboard["text"]


@pytest.mark.parametrize("reply", [
    '{"a": 1}',
    'Here you go:\n```json\n{"a": 1}\n```',
    'Intro text {"a": 1} outro',
    '{"a": [1, 2,], }',
])
def test_extract_json_forgiving(reply):
    from hcm.clipboard import extract_json
    assert json.loads(extract_json(reply)) == {"a": [1, 2]} or json.loads(extract_json(reply)) == {"a": 1}


def test_extract_json_explains_failure():
    from hcm.clipboard import extract_json
    with pytest.raises(ValueError, match="No JSON"):
        extract_json("I can't help with that.")
    with pytest.raises(ValueError, match="empty"):
        extract_json("   ")


def test_research_without_llm_explains_free_path():
    from typer.testing import CliRunner
    from hcm.cli import app
    r = CliRunner().invoke(app, ["research", "Anything"])
    assert r.exit_code == 2 and "hcm prompt" in r.output


def test_tts_provider_selection(monkeypatch):
    from hcm import voice
    monkeypatch.setenv("HCM_TTS", "silent")
    assert isinstance(voice.provider(), voice.SilentTTS)
    monkeypatch.delenv("HCM_TTS")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setattr(voice, "_piper_installed", lambda: False)
    monkeypatch.setattr(voice, "_installed", lambda m: False)
    assert isinstance(voice.provider(), voice.SilentTTS)


def test_kokoro_is_default_free_voice(monkeypatch, tmp_path):
    """Kokoro is picked when installed; uses a fake module so the test needs no model download."""
    import sys
    import types
    import numpy as np
    from hcm import voice

    calls = {}

    class FakePipeline:
        def __init__(self, lang_code):
            calls["lang"] = lang_code

        def __call__(self, text, voice, speed, split_pattern):
            calls.update(voice=voice, speed=speed)
            yield text, "", np.zeros(24000, dtype=np.float32)          # 1.0 s
            yield text, "", np.zeros(12000, dtype=np.float32)          # 0.5 s

    monkeypatch.setitem(sys.modules, "kokoro", types.SimpleNamespace(KPipeline=FakePipeline))
    monkeypatch.delenv("HCM_TTS", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setenv("KOKORO_VOICE", "bm_george")
    tts = voice.provider()
    assert isinstance(tts, voice.KokoroTTS) and calls["lang"] == "b"
    if not __import__("shutil").which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    pytest.importorskip("soundfile")
    d = tts.synthesize("Hello there. A second sentence.", tmp_path / "k.mp3")
    assert abs(d - 1.5) < 0.1 and calls["voice"] == "bm_george"


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_add_pause_extends_audio(tmp_path):
    from hcm import voice
    f = tmp_path / "a.mp3"
    base = voice.SilentTTS().synthesize("one two three four five six", f)
    assert abs(voice.add_pause(f, 0.5) - (base + 0.5)) < 0.1


def test_publish_dry_run_uses_hosting(monkeypatch):
    from typer.testing import CliRunner
    from hcm.cli import app
    from hcm.models import Stage
    from hcm.project import Project
    for k, v in {"MEDIA_S3_ENDPOINT": "https://acc.r2.cloudflarestorage.com", "MEDIA_S3_BUCKET": "b",
                 "MEDIA_S3_KEY_ID": "k", "MEDIA_S3_SECRET": "s",
                 "PUBLIC_MEDIA_BASE_URL": "https://pub-x.r2.dev"}.items():
        monkeypatch.setenv(k, v)
    runner = CliRunner()
    assert runner.invoke(app, ["import", "Gutenberg", "script", str(SAMPLES / "gutenberg.script.json")]).exit_code == 0
    p = Project.load("Gutenberg")
    p.set_stage(Stage.APPROVED)
    r = runner.invoke(app, ["publish", "Gutenberg"])
    assert r.exit_code == 0, r.output
    assert "would upload reel0.mp4 -> https://pub-x.r2.dev/gutenberg/reel0.mp4" in r.output
    results = json.loads((p.path / "publish.json").read_text())
    assert {x["platform"] for x in results} == {"youtube", "instagram"}


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_finish_scene_trims_dead_air(tmp_path):
    """0.5 s lead-in + speech + 1 s mid pause + speech + 0.6 s tail -> tight speech with short breaths."""
    import subprocess
    from hcm import voice
    f = tmp_path / "s.mp3"
    tone = "sine=frequency=220:duration=1"
    graph = (f"anullsrc=r=24000:cl=mono:d=0.5[a];{tone}[b];anullsrc=r=24000:cl=mono:d=1.0[c];"
             f"{tone}[d];anullsrc=r=24000:cl=mono:d=0.6[e];[a][b][c][d][e]concat=n=5:v=0:a=1")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", graph, str(f)], check=True)
    d = voice.finish_scene(f, gap=0.15)
    assert 2.2 < d < 2.9, d        # was 4.1 s (mp3 frames add a few hundredths)


def test_missing_scene_images_fall_back(monkeypatch, tmp_path):
    from hcm.models import ImageAsset, Scene
    hits = {"Mainz": [ImageAsset(scene_key="", title="Mainz view.jpg", page_url="", file_url="u1",
                                 license="Public domain", author="a", attribution="x", reason="")]}
    monkeypatch.setattr(images, "search_all", lambda q: hits.get(q, []))
    monkeypatch.setattr(images, "download", lambda a, folder: a)
    monkeypatch.setenv("HCM_LLM", "off")
    scene = Scene(index=0, narration="n", visual_brief="Old Mainz", image_queries=["nothing here"])
    got = images.pick_for_scene(scene, "long:0", tmp_path, set(), fallback_queries=["brief", "Mainz"],
                                context="Gutenberg")
    assert got.file_url == "u1" and got.scene_key == "long:0"
    # already used everywhere: reuse rather than return nothing
    again = images.pick_for_scene(scene, "long:1", tmp_path, {"u1"}, fallback_queries=["Mainz"],
                                  context="Gutenberg")
    assert again.file_url == "u1"


def test_keywords_and_region_clash_pick_the_right_picture():
    from hcm.models import Scene
    scene = Scene(index=0, narration="n", visual_brief="Medieval scribe at a writing desk",
                  image_queries=["medieval scribe manuscript"])
    scroll = ImageAsset(scene_key="", title="Scribe.jpg", page_url="", file_url="cn", license="Public domain",
                        author="a", attribution="", keywords="Chinese scroll Ming dynasty scribe")
    monk = ImageAsset(scene_key="", title="Miniature 1450.jpg", page_url="", file_url="eu", license="CC BY-SA 4.0",
                      author="a", attribution="", keywords="Medieval European manuscript illumination scribe Germany")
    assert images.heuristic_rank(scene, [scroll, monk], context="Gutenberg Mainz printing").file_url == "eu"


def test_download_suffix_ignores_query_string(monkeypatch, tmp_path):
    import io
    buf = io.BytesIO()
    Image.effect_noise((64, 64), 80).convert("RGB").save(buf, "PNG")

    class FakeStream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        status_code = 200
        def raise_for_status(self): pass
        def iter_bytes(self): yield buf.getvalue()

    monkeypatch.setattr(images.httpx, "stream", lambda *a, **k: FakeStream())
    a = ImageAsset(scene_key="", title="t", page_url="", file_url="https://x/img.png?width=2560&foo=1",
                   license="CC0", author="a", attribution="")
    out = Path(images.download(a, tmp_path).local_path)
    assert out.suffix == ".png" and out.exists()


def test_download_rejects_non_image(monkeypatch, tmp_path):
    class FakeStream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        status_code = 200
        def raise_for_status(self): pass
        def iter_bytes(self): yield b"<html>Forbidden</html>"

    monkeypatch.setattr(images.httpx, "stream", lambda *a, **k: FakeStream())
    a = ImageAsset(scene_key="", title="t", page_url="", file_url="https://x/a.jpg", license="CC0", author="a", attribution="")
    with pytest.raises(Exception):
        images.download(a, tmp_path)
    assert not list(tmp_path.iterdir())  # no half-written or bogus file left behind


def test_rate_limit_retry(monkeypatch):
    calls = []

    def fake_get(url, **k):
        calls.append(1)
        req = httpx.Request("GET", url)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "0"}, request=req)
        return httpx.Response(200, json={"ok": True}, request=req)

    monkeypatch.setattr(images.httpx, "get", fake_get)
    monkeypatch.setattr(images.time, "sleep", lambda s: None)
    assert images._get("https://x").json() == {"ok": True} and len(calls) == 3


def test_commons_skipped_without_contact(monkeypatch):
    monkeypatch.delenv("WIKIMEDIA_CONTACT", raising=False)
    called = []
    monkeypatch.setattr(images, "search_commons", lambda q: called.append("commons") or [])
    monkeypatch.setattr(images, "search_openverse", lambda q: called.append("openverse") or [])
    images.search_all("x")
    assert called == ["openverse"]


def test_framing_keeps_tall_portraits_whole(tmp_path):
    from hcm import render as rnd
    tall = tmp_path / "tall.jpg"
    Image.new("RGB", (800, 1200)).save(tall)
    graph, fx, fy, fitted = rnd.framing(tall, 3840, 2160)
    assert fitted and "boxblur" in graph and fy < 0.5          # whole portrait over a blurred backdrop
    wide = tmp_path / "wide.jpg"
    Image.new("RGB", (1600, 1000)).save(wide)
    graph, fx, fy, fitted = rnd.framing(wide, 3840, 2160)
    assert not fitted and graph.startswith("scale=")


def test_no_picture_shown_twice_in_a_row(tmp_path, fake_clipboard):
    from typer.testing import CliRunner
    from hcm.cli import _shots, app
    from hcm.project import Project
    assert CliRunner().invoke(app, ["import", "G", "script", str(SAMPLES / "gutenberg.script.json")]).exit_code == 0
    p = Project.load("G")
    assets = []
    for i in (0, 4, 6):  # only three scenes of eight have their own picture
        f = p.path / "images" / f"{i}.jpg"
        Image.new("RGB", (1600, 900)).save(f)
        assets.append(ImageAsset(scene_key=f"long:{i}", title="t", page_url="", file_url=f"u{i}", local_path=str(f),
                                 license="CC0", author="a", attribution=""))
    p.save("images.json", assets)
    s = p.read("script.json", Script)
    shots = _shots(p, s, "long", (1920, 1080))
    seq = [sh.image.name for sh in shots]
    assert all(a != b for a, b in zip(seq, seq[1:])), seq


@pytest.fixture(autouse=True)
def _fresh_image_run():
    images.start_run()  # no disabled sites or cached searches carried between tests
    yield
    images.start_run()


def _asset(url, title, keywords="", year=None, **k):
    return ImageAsset(scene_key="", title=title, page_url="", file_url=url, license="Public domain",
                      author="a", attribution="", keywords=keywords, year=year, **k)


def test_modern_event_photos_and_living_people_are_rejected():
    event = _asset("f1", "Two women at sponsored event", "Mainz festival sponsored event visitors")
    living = _asset("f2", "Portrait.jpg", "Category:Living people Category:People of Mainz")
    late = _asset("f3", "Mainz street.jpg", "Mainz street Gutenberg", year=2016)
    bible = _asset("f4", "Gutenberg Bible at the museum.jpg", "Gutenberg Bible museum Mainz", year=2016)
    woodcut = _asset("f5", "Printing workshop woodcut 1568.jpg", "woodcut printing press", year=1568)
    assert images.unsuitable(event, 1468) and images.unsuitable(living, 1468)
    assert images.unsuitable(late, 1468)                  # 2016 street photo for a story ending in 1468
    assert not images.unsuitable(bible, 1468)             # modern photo OF a historical object is fine
    assert not images.unsuitable(woodcut, 1468)
    assert images.era_end(["1439 - first press", "1455 - Bible finished", "1468 - Gutenberg dies"]) == 1468


def test_pick_skips_modern_photo_even_if_it_ranks_first(monkeypatch, tmp_path):
    from hcm.models import Scene
    event = _asset("f1", "Gutenberg Mainz event.jpg", "Gutenberg Mainz sponsored event festival")
    print_ = _asset("p1", "Gutenberg workshop engraving.jpg", "Gutenberg Mainz engraving workshop")
    monkeypatch.setattr(images, "search_all", lambda q: [event, print_])
    monkeypatch.setattr(images, "download", lambda a, folder: a)
    monkeypatch.setenv("HCM_LLM", "off")
    scene = Scene(index=0, narration="n", visual_brief="Gutenberg in Mainz", image_queries=["Gutenberg Mainz"])
    assert images.pick_for_scene(scene, "long:0", tmp_path, set(), era=1468).file_url == "p1"


def test_fallback_queries_tried_before_reusing(monkeypatch, tmp_path):
    """The old code reused the scene's own result before even trying the broader searches."""
    from hcm.models import Scene
    hits = {"manuscript": [_asset("m1", "Illuminated manuscript.jpg", "illuminated manuscript")],
            "brief": [_asset("m2", "Scriptorium miniature.jpg", "scriptorium miniature")]}
    monkeypatch.setattr(images, "search_all", lambda q: hits.get(q, []))
    monkeypatch.setattr(images, "download", lambda a, folder: a)
    monkeypatch.setenv("HCM_LLM", "off")
    scene = Scene(index=1, narration="n", visual_brief="scriptorium", image_queries=["manuscript"])
    used = {"m1"}
    assert images.pick_for_scene(scene, "long:1", tmp_path, used, fallback_queries=["brief"]).file_url == "m2"


def test_same_picture_under_another_link_counts_as_used(monkeypatch, tmp_path):
    from hcm.models import Scene
    big = _asset("https://a/Manuscript_page.jpg", "File:Manuscript page.jpg")
    thumb = _asset("https://b/2560px-Manuscript_page.jpg", "File:Manuscript page.jpg")
    other = _asset("https://c/Scribe.jpg", "File:Scribe at desk.jpg")
    monkeypatch.setattr(images, "download", lambda a, folder: a)
    monkeypatch.setenv("HCM_LLM", "off")
    scene = Scene(index=0, narration="n", visual_brief="scribe manuscript", image_queries=["q"])
    used: set[str] = set()
    monkeypatch.setattr(images, "search_all", lambda q: [big])
    images.pick_for_scene(scene, "long:0", tmp_path, used)
    monkeypatch.setattr(images, "search_all", lambda q: [thumb, other])
    assert images.pick_for_scene(scene, "long:1", tmp_path, used).file_url == "https://c/Scribe.jpg"


def test_identical_file_bytes_count_as_used(monkeypatch, tmp_path):
    from hcm.models import Scene

    def fake_download(a, folder):
        a.content_hash = "same"  # both links serve the very same file
        return a
    monkeypatch.setattr(images, "download", fake_download)
    monkeypatch.setenv("HCM_LLM", "off")
    scene = Scene(index=0, narration="n", visual_brief="scribe manuscript", image_queries=["q"])
    used: set[str] = set()
    monkeypatch.setattr(images, "search_all", lambda q: [_asset("u1", "Manuscript one.jpg")])
    images.pick_for_scene(scene, "long:0", tmp_path, used)
    monkeypatch.setattr(images, "search_all", lambda q: [_asset("u2", "Manuscript two.jpg"), _asset("u3", "Manuscript three.jpg")])
    calls = []
    monkeypatch.setattr(images, "download", lambda a, folder: calls.append(a.file_url) or
                        a.model_copy(update={"content_hash": "same" if a.file_url == "u2" else "new"}))
    assert images.pick_for_scene(scene, "long:1", tmp_path, used).file_url in {"u2", "u3"}
    got = [c for c in calls]
    assert got[-1] == "u3" or "u2" not in got


def test_busy_site_is_switched_off_instead_of_waiting(monkeypatch):
    calls = []

    def fake_get(url, **k):
        calls.append(url)
        return httpx.Response(429, headers={"Retry-After": "120"}, request=httpx.Request("GET", url))
    monkeypatch.setattr(images.httpx, "get", fake_get)
    monkeypatch.setattr(images.time, "sleep", lambda s: pytest.fail("should not wait 2 minutes"))
    with pytest.raises(images.SourceDown):
        images._get("https://api.openverse.org/v1/images/")
    with pytest.raises(images.SourceDown):
        images._get("https://api.openverse.org/v1/images/")
    assert len(calls) == 1  # second call never hit the network


def test_openverse_only_when_commons_is_short_and_results_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("WIKIMEDIA_CONTACT", "test@example.org")
    calls = []
    many = [_asset(f"c{i}", f"Pic {i}.jpg") for i in range(8)]
    monkeypatch.setattr(images, "search_commons", lambda q: calls.append("commons") or many)
    monkeypatch.setattr(images, "search_openverse", lambda q: calls.append("openverse") or [])
    images.start_run(tmp_path / "cache.json")
    assert len(images.search_all("Gutenberg")) == 8 and calls == ["commons"]
    images.start_run(tmp_path / "cache.json")      # a re-run loads the cache from disk
    assert len(images.search_all("Gutenberg")) == 8 and calls == ["commons"]


def test_openverse_drops_flickr_results(monkeypatch):
    def fake_get(url, params=None, **k):
        return httpx.Response(200, request=httpx.Request("GET", url), json={"results": [
            {"width": 2000, "height": 1500, "license": "by", "license_version": "2.0", "source": "flickr",
             "title": "Event", "url": "https://live.staticflickr.com/x.jpg", "tags": []},
            {"width": 2000, "height": 1500, "license": "cc0", "source": "smithsonian",
             "title": "Woodcut", "url": "https://ids.si.edu/x.jpg", "tags": []}]})
    monkeypatch.setattr(images.httpx, "get", fake_get)
    got = images.search_openverse("Gutenberg")
    assert [g.title for g in got] == ["Woodcut"]


def _scene(i, narration, brief, queries):
    from hcm.models import Scene
    return Scene(index=i, narration=narration, visual_brief=brief, image_queries=queries)


def test_weak_matches_and_contradicting_pictures_do_not_fit():
    ctx = "Gutenberg's printing press Johannes Gutenberg Johann Fust"
    spread = _scene(6, "His idea spread across Europe.", "map of the spread of printing", ["spread of printing Europe map"])
    isotherms = _asset("m", "Map of isotherms and volcanoes of Europe.jpg", "isotherms volcanoes Europe map")
    incunabula = _asset("i", "Spread of printing incunabula map.png", "printing towns incunabula map")
    assert images.fit(spread, isotherms, ctx) is None              # shares only "map" and "Europe"
    assert images.fit(spread, incunabula, ctx) > 0

    bible = _scene(4, "Around fourteen fifty-five his workshop finished a Bible in Latin.", "Gutenberg Bible page",
                   ["Gutenberg Bible page"])
    jikji = _asset("j", "Jikji.jpg", "Korean Buddhist text printed with movable metal type, before the Gutenberg Bible")
    cover = _asset("c", "Gutenberg Bible binding.jpg", "Gutenberg Bible front cover binding")
    page = _asset("p", "Gutenberg Bible Genesis page.jpg", "Gutenberg Bible Latin page Mainz")
    assert images.fit(bible, jikji, ctx, narration=True) is None   # Korean type over a Latin Bible
    assert images.fit(bible, cover, ctx) is None                   # plain cover, scene didn't ask for one
    assert images.fit(bible, page, ctx, narration=True) > 0


def test_blank_pages_are_detected(tmp_path):
    from PIL import ImageDraw
    blank = tmp_path / "blank.jpg"
    Image.new("RGB", (800, 1000), (222, 205, 170)).save(blank)
    page = tmp_path / "page.jpg"
    im = Image.new("RGB", (800, 1000), (240, 232, 210))
    d = ImageDraw.Draw(im)
    for y in range(60, 940, 24):
        for x in range(60, 740, 14):
            d.rectangle([x, y, x + 8, y + 12], fill=(30, 25, 20))
    im.save(page)
    assert images.looks_blank(blank) and not images.looks_blank(page)


def test_low_llm_score_is_no_match(monkeypatch):
    monkeypatch.setattr(images.httpx, "get", lambda *a, **k: httpx.Response(200, content=b"x", request=httpx.Request("GET", "https://x")))
    monkeypatch.setattr(images, "structured_messages", lambda content: images._Ranking(
        best=images._Pick(candidate_number=0, score=2.0, reason="vaguely related"), all_unsuitable=False))
    scene = _scene(0, "n", "b", ["q"])
    assert images.rank(scene, [_asset("u", "t.jpg", reason="https://x/t.jpg")]) is None


def _project_with_pictures(tmp_path, monkeypatch, pictures):
    """A project whose images.json holds the given (scene_key, title, keywords) pictures."""
    from hcm import cli
    from hcm.models import Script
    from hcm.project import Project
    import json
    monkeypatch.setattr("hcm.project.PROJECTS_DIR", tmp_path)
    sample = json.loads((Path(cli.__file__).parent / "samples" / "gutenberg.script.json").read_text(encoding="utf-8"))
    p = Project.create("Gutenberg's printing press")
    script = Script.model_validate(sample)
    assets = []
    for i, (key, title, kw) in enumerate(pictures):
        f = p.path / "images" / f"{i}.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        Image.effect_noise((400, 300), 80).convert("RGB").save(f)
        assets.append(_asset(f"u{i}", title, kw, local_path=str(f)).model_copy(update={"scene_key": key}))
    p.save("images.json", assets)
    return cli, p, script


def test_missing_scene_borrows_a_fitting_picture_as_a_close_up(tmp_path, monkeypatch):
    # long scenes 3 and 4 have no picture of their own (as in the Gutenberg run on the PC)
    cli, p, script = _project_with_pictures(tmp_path, monkeypatch, [
        ("long:0", "Walters Gospels.jpg", "medieval manuscript scribe gospel book"),
        ("long:1", "Johannes Gutenberg portrait.jpg", "Johannes Gutenberg portrait engraving"),
        ("long:2", "Jikji.jpg", "Korean Buddhist text movable metal type 1377 before the Gutenberg Bible"),
        ("long:5", "Mainz Nuremberg Chronicle.jpg", "Mainz woodcut Nuremberg Chronicle"),
        ("long:6", "Incunabula map.png", "spread of printing incunabula Europe map"),
        ("long:7", "Movable type sorts.jpg", "movable type metal letters printing type sorts"),
    ])
    shots = cli._shots(p, script, "long", (1920, 1080))
    names = [Path(s.image).name for s in shots]
    jikji = str(p.path / "images" / "2.png")
    assert str(shots[4].image) != jikji                  # never Korean type over "a Bible in Latin"
    for i in (3, 4):
        assert shots[i].image.parent.name == "images"   # a real picture that fits, not a text card
    for i, s in enumerate(shots):                       # a repeated picture is always a close-up
        if names.count(Path(s.image).name) > 1 and names.index(Path(s.image).name) < i:
            assert s.detail > 0


def test_reel_never_fills_a_gap_with_an_unrelated_map(tmp_path, monkeypatch):
    cli, p, script = _project_with_pictures(tmp_path, monkeypatch, [
        ("reel0:0", "Johannes Gutenberg portrait.jpg", "Johannes Gutenberg portrait engraving"),
        ("reel0:2", "World map.jpg", "world map 1570 Ortelius"),
    ])
    shots = cli._shots(p, script, "reel0", (1080, 1920))
    world_map = p.path / "images" / "1.png"
    assert shots[3].image != world_map          # "spread of printing" never gets a picture sharing only "map"
    assert shots[1].image != world_map and shots[1].detail > 0   # "his famous Bible": portrait close-up


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_detail_crop_renders(tmp_path):
    from hcm import render as rnd
    src = tmp_path / "pic.png"
    Image.effect_noise((1600, 1000), 80).convert("RGB").save(src)
    graph, fx, fy, fitted = rnd.framing(src, 3840, 2160, detail=2)
    assert graph.startswith("crop=") and not fitted
    import subprocess
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", graph, "-frames:v", "1",
                    str(tmp_path / "o.png")], check=True)
    assert Image.open(tmp_path / "o.png").size == (3840, 2160)


# The pictures from the Gutenberg run on the PC at c5aa45e, with the lines they were shown on.
GUTENBERG_CTX = "Gutenberg's printing press Johannes Gutenberg Johann Fust Peter Schöffer"
GUTENBERG_HOME = ("Gutenberg's printing press In Mainz in the mid-1400s, Johannes Gutenberg combined cast metal type "
                  "and a screw press. Within decades presses spread across Europe.")


def _gutenberg_scene(set_name, i):
    from hcm.models import Script
    s = Script.model_validate_json((Path(images.__file__).parent / "samples" / "gutenberg.script.json").read_text("utf-8"))
    return (s.scenes if set_name == "long" else s.reels[0].scenes)[i]


def test_pc_run_mismatches_are_rejected_and_good_pictures_kept():
    def why(set_name, i, title, kw):
        return images.why_not(_gutenberg_scene(set_name, i), _asset("u", title, kw), GUTENBERG_CTX, GUTENBERG_HOME)
    # the Jikji is kept in Paris: naming France as well as Korea must not count against it
    assert why("long", 2, "Jikji pages.jpg", "Jikji Korean book printed with movable metal type 1377, "
               "Bibliothèque nationale de France, Paris") == ""
    # a European press for a line about Korean type
    assert why("long", 2, "Printing machine of Johanes Gutenbrg1.jpg", "printing press movable type museum")
    # a monument relief that only shares Gutenberg's name, for "finished his famous Bible"
    assert why("reel0", 1, "The printing press bringing freedom and European civilization to Africa.jpg",
               "Gutenberg monument relief Mainz printing press Africa")
    # maps that share only "map", "world" or "Europe" for lines about the spread of printing
    assert why("long", 6, "Isotherms and volcanoes.jpg", "world map isotherms volcanoes Europe")
    assert why("reel0", 3, "World map 1570.jpg", "world map Ortelius Europe")
    assert why("reel0", 3, "Spread of printing in Europe 1500.png", "map spread of printing incunabula Europe") == ""
    # a Bible's inside cover for a line about metal type
    assert why("long", 7, "Gutenberg Bible WDL7782.jpg", "Gutenberg Bible World Digital Library binding")
    assert why("long", 7, "Metal type sorts.jpg", "movable metal type letters sorts printing") == ""
    # good matches from the same run stay
    assert why("long", 1, "Johannes Gutenberg engraving.jpg", "Johannes Gutenberg portrait engraving") == ""
    assert why("long", 4, "Gutenberg Bible Genesis.jpg", "Gutenberg Bible Latin page Genesis") == ""
    assert why("long", 5, "Mainz Nuremberg Chronicle.jpg", "Mainz woodcut Nuremberg Chronicle 1493") == ""


@pytest.mark.parametrize("topic,home,brief,queries,narration,good,bad", [
    ("Genghis Khan", "The Mongol Empire under Genghis Khan conquered Central Asia and northern China.",
     "Mongol horse archers", ["Mongol horse archers"], "His riders could shoot while galloping.",
     ("Mongol mounted archer.jpg", "Mongol horse archer miniature Rashid al-Din"),
     ("Genghis Khan statue.jpg", "Genghis Khan equestrian statue Tsonjin Boldog 2008 tourists")),
    ("Roman legions", "The Roman army of the Republic and Empire in Italy and the provinces.",
     "Legionaries in testudo formation", ["Roman testudo", "legionaries formation"],
     "Locked shields made the testudo almost arrow-proof.",
     ("Testudo Trajan's Column.jpg", "Roman legionaries testudo formation relief Trajan's Column"),
     ("Roman soldier reenactment.jpg", "Roman legion reenactment festival event 2015")),
    ("The Great Wall", "The Ming dynasty rebuilt the Great Wall of China.",
     "Ming soldiers on the wall", ["Ming dynasty soldiers Great Wall"],
     "Ming garrisons lived on the wall for years.",
     ("Ming soldiers.jpg", "Ming dynasty soldiers painting Great Wall garrison China"),
     ("Hadrian's Wall.jpg", "Hadrian's Wall England Roman frontier")),
])
def test_relevance_rules_on_other_topics(topic, home, brief, queries, narration, good, bad):
    from hcm.models import Scene
    scene = Scene(index=0, narration=narration, visual_brief=brief, image_queries=queries)
    g, b = _asset("g", *good), _asset("b", *bad)
    assert images.why_not(scene, g, topic, home) == "" and not images.unsuitable(g, None)
    assert images.why_not(scene, b, topic, home) or images.unsuitable(b, None)


def test_commons_busy_answer_is_retried_not_read_as_no_results(monkeypatch, tmp_path):
    busy = {"error": {"code": "cirrussearch-too-busy-error", "info": "Search is currently too busy. Please try again later."}}
    ok = {"query": {"pages": {"1": {"title": "File:Jikji pages.jpg", "index": 1, "imageinfo": [{
        "url": "https://upload.wikimedia.org/a.jpg", "descriptionurl": "https://commons.wikimedia.org/wiki/File:J",
        "mime": "image/jpeg", "width": 2000, "height": 1500,
        "extmetadata": {"LicenseShortName": {"value": "Public domain"}}}]}}}}
    answers = [busy, busy, ok]
    monkeypatch.setattr(images.httpx, "get", lambda url, **k: httpx.Response(200, json=answers.pop(0),
                                                                             request=httpx.Request("GET", url)))
    monkeypatch.setattr(images.time, "sleep", lambda s: None)
    assert [c.title for c in images.search_commons("Jikji")] == ["Jikji pages.jpg"]


def test_failed_or_empty_searches_are_not_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("WIKIMEDIA_CONTACT", "test@example.org")
    images.start_run(tmp_path / "cache.json")

    def always_busy(q):
        raise images.SearchFailed("Wikimedia search error: cirrussearch-too-busy-error")
    monkeypatch.setattr(images, "search_commons", always_busy)
    monkeypatch.setattr(images, "search_openverse", lambda q: [])
    assert images.search_all("Jikji") == []
    assert not (tmp_path / "cache.json").exists() or "Jikji" not in (tmp_path / "cache.json").read_text()


def test_a_named_person_must_be_someone_the_line_names():
    ctx = GUTENBERG_CTX
    fust = _gutenberg_scene("long", 5)    # "his financier, Johann Fust, sued him", brief "Old city of Mainz"
    hatto = _asset("h", "Nuremberg chronicles - Hatto, Archbishop of Mainz (CLXXXIIv).jpg",
                   "Nuremberg Chronicle Mainz woodcut")
    city = _asset("c", "Schedelsche Weltchronik - Mainz Frankfurt.png", "Nuremberg Chronicle 15th century Mainz")
    gutenberg = _asset("g", "Portrait of Johannes Gutenberg.jpg", "Johannes Gutenberg engraving Mainz")
    fust_pic = _asset("f", "Portrait of Johann Fust.jpg", "Johann Fust Mainz printer")
    assert images.match(fust, hatto, ctx, GUTENBERG_HOME).verdict == "wrong"      # someone else entirely
    assert images.match(fust, gutenberg, ctx, GUTENBERG_HOME).verdict == "wrong"  # the line is about Fust
    assert images.match(fust, city, ctx, GUTENBERG_HOME).verdict == "good"
    assert images.match(fust, fust_pic, ctx, GUTENBERG_HOME).verdict != "wrong"
    bible = _gutenberg_scene("long", 4)   # "his workshop finished a Bible": Gutenberg's portrait may fill a gap
    assert images.match(bible, gutenberg, ctx, GUTENBERG_HOME).verdict == "weak"
    portrait = _gutenberg_scene("long", 1)
    assert images.match(portrait, gutenberg, ctx, GUTENBERG_HOME).verdict == "good"


def test_failed_searches_are_counted_for_the_closing_message(monkeypatch, tmp_path):
    monkeypatch.setenv("WIKIMEDIA_CONTACT", "test@example.org")
    images.start_run(tmp_path / "cache.json")
    monkeypatch.setattr(images, "search_commons", lambda q: (_ for _ in ()).throw(images.SearchFailed("busy")))
    monkeypatch.setattr(images, "search_openverse", lambda q: [])
    images.search_all("Jikji"); images.search_all("Mainz")
    assert images.failed_searches() == 2
    images.start_run(tmp_path / "cache.json")
    assert images.failed_searches() == 0
