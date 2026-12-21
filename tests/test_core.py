from pathlib import Path

import pytest
from PIL import Image

from hcm import render as rnd
from hcm.images import license_allowed
from hcm.models import Script
from hcm.publish.youtube import build_body

ALLOWED = ["public domain", "pd", "cc0", "cc by", "cc by-sa"]


@pytest.mark.parametrize("name,ok", [
    ("Public domain", True), ("PD-US", True), ("CC0", True), ("CC BY 4.0", True),
    ("CC BY-SA 3.0", True), ("CC BY-NC 4.0", False), ("CC BY-ND 2.0", False),
    ("CC BY-NC-SA 4.0", False), ("", False), ("All rights reserved", False),
])
def test_license_filter(name, ok):
    assert license_allowed(name, ALLOWED) is ok


def test_srt_timing():
    shots = [rnd.Shot(Path("a"), Path("a"), 4.0, "one two three four five six seven eight"),
             rnd.Shot(Path("b"), Path("b"), 2.0, "nine ten")]
    out = rnd.srt(shots, words_per_line=4)
    assert "00:00:00,000 --> 00:00:02,000\none two three four" in out
    assert "00:00:04,000 --> 00:00:06,000\nnine ten" in out


def test_motion_varies():
    assert len({rnd.motion(i, 90, 1920, 1080) for i in range(4)}) == 4


def test_youtube_schedule_is_private():
    body = build_body("T", "D", ["a"], "2027-01-05T16:00:00Z", synthetic_media=True)
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == "2027-01-05T16:00:00Z"
    assert body["status"]["containsSyntheticMedia"] is True


def test_script_schema_roundtrip():
    s = Script(title_options=["t"], hook="h", scenes=[], outro_cta="c", chapters=[],
               description="d", tags=[], reels=[])
    assert Script.model_validate_json(s.model_dump_json()) == s


@pytest.mark.skipif(not rnd.ffmpeg_available(), reason="ffmpeg not installed")
def test_render_small(tmp_path):
    from hcm.voice import SilentTTS
    shots = []
    for i, color in enumerate([(120, 80, 40), (40, 80, 120)]):
        im = tmp_path / f"{i}.jpg"
        Image.new("RGB", (1600, 1000), color).save(im)
        audio = tmp_path / f"{i}.mp3"
        SilentTTS().synthesize("a few words here for timing", audio)
        shots.append(rnd.Shot(im, audio, 1.5, "a few words here for timing"))
    out = rnd.render(shots, (480, 270), tmp_path / "out.mp4", tmp_path / "work", captions=True)
    from hcm.voice import probe_duration
    assert 2.5 < probe_duration(out) < 3.6
