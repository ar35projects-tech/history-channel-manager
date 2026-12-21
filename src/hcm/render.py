"""FFmpeg rendering: Ken Burns clips per scene, captions, narration + music mix."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

FPS = 30
LONG = (1920, 1080)
REEL = (1080, 1920)
FADE = 0.35


@dataclass
class Shot:
    image: Path
    audio: Path
    duration: float
    caption: str


def motion(index: int, frames: int, w: int, h: int) -> str:
    """Alternate zoom-in, zoom-out, pan-right, pan-left so consecutive shots differ."""
    z_in = f"min(1+0.15*on/{frames},1.15)"
    z_out = f"max(1.15-0.15*on/{frames},1.0)"
    center_x, center_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    pan_r = f"(iw-iw/zoom)*on/{frames}"
    pan_l = f"(iw-iw/zoom)*(1-on/{frames})"
    z, x = [(z_in, center_x), (z_out, center_x), ("1.12", pan_r), ("1.12", pan_l)][index % 4]
    return f"zoompan=z='{z}':x='{x}':y='{center_y}':d={frames}:s={w}x{h}:fps={FPS}"


def clip_cmd(shot: Shot, index: int, size: tuple[int, int], out: Path) -> list[str]:
    w, h = size
    frames = max(1, round(shot.duration * FPS))
    vf = ",".join([
        # oversample 2x so zoompan moves smoothly, fill the frame (crop, no letterbox)
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase",
        f"crop={w * 2}:{h * 2}",
        motion(index, frames, w, h),
        f"fade=t=in:st=0:d={FADE}",
        f"fade=t=out:st={max(0.0, shot.duration - FADE):.3f}:d={FADE}",
        "format=yuv420p",
    ])
    return ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(shot.image),
            "-vf", vf, "-frames:v", str(frames), "-r", str(FPS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-an", str(out)]


def srt(shots: list[Shot], words_per_line: int = 7) -> str:
    """Split each scene's narration evenly across its duration."""
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    lines, n, t0 = [], 1, 0.0
    for shot in shots:
        words = shot.caption.split()
        chunks = [" ".join(words[i:i + words_per_line]) for i in range(0, len(words), words_per_line)] or [""]
        step = shot.duration / len(chunks)
        for i, chunk in enumerate(chunks):
            if chunk:
                lines.append(f"{n}\n{ts(t0 + i * step)} --> {ts(t0 + (i + 1) * step)}\n{chunk}\n")
                n += 1
        t0 += shot.duration
    return "\n".join(lines)


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def render(shots: list[Shot], size: tuple[int, int], out: Path, work: Path,
           music: Path | None = None, music_db: float = -22, captions: bool = True) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, shot in enumerate(shots):
        clip = work / f"clip_{i:03}.mp4"
        run(clip_cmd(shot, i, size, clip))
        clips.append(clip)

    (work / "clips.txt").write_text("".join(f"file '{c.resolve()}'\n" for c in clips))
    (work / "audio.txt").write_text("".join(f"file '{s.audio.resolve()}'\n" for s in shots))
    video = work / "video.mp4"
    narration = work / "narration.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "clips.txt"),
         "-c", "copy", str(video)])
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "audio.txt"),
         "-ar", "48000", "-ac", "2", str(narration)])

    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(narration)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
        audio = f"[2:a]volume={music_db}dB[m];[1:a][m]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5[a]"
    else:
        audio = "[1:a]loudnorm=I=-14:TP=-1.5[a]"
    vfilter = "[0:v]null[v]"
    if captions:
        sub = work / "captions.srt"
        sub.write_text(srt(shots), encoding="utf-8")
        margin = 70 if size[1] > size[0] else 40  # libass units (288-line canvas)
        style = f"FontSize={14 if size[1] > size[0] else 18},Outline=2,MarginV={margin}"
        vfilter = f"[0:v]subtitles='{sub.resolve()}':force_style='{style}'[v]"
    cmd += ["-filter_complex", f"{vfilter};{audio}", "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(out)]
    run(cmd)
    return out


def still(shot: Shot, index: int, size: tuple[int, int], out: Path, at: float = 0.5) -> Path:
    """Render one frame of a shot to check framing before a full encode."""
    tmp = out.with_suffix(".mp4")
    run(clip_cmd(Shot(shot.image, shot.audio, max(at + 0.1, 0.5), shot.caption), index, size, tmp))
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at}", "-i", str(tmp), "-frames:v", "1", str(out)])
    tmp.unlink(missing_ok=True)
    return out


def pick_music(folder: Path) -> Path | None:
    if not folder.exists():
        return None
    tracks = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a"))
    return tracks[0] if tracks else None


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None
