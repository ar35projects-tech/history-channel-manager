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


def clip_cmd(shot: Shot, index: int, size: tuple[int, int], out: Path,
             length: float | None = None, fade_in: bool = True, fade_out: bool = True) -> list[str]:
    """One Ken Burns clip. `length` can exceed the shot so the next shot can crossfade over the tail."""
    w, h = size
    length = length or shot.duration
    frames = max(1, round(length * FPS))
    filters = [
        # oversample 2x so zoompan moves smoothly, fill the frame (crop, no letterbox)
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase",
        f"crop={w * 2}:{h * 2}",
        motion(index, frames, w, h),
    ]
    if fade_in:
        filters.append(f"fade=t=in:st=0:d={FADE}")
    if fade_out:
        filters.append(f"fade=t=out:st={max(0.0, length - FADE):.3f}:d={FADE}")
    filters.append("format=yuv420p")
    return ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(shot.image),
            "-vf", ",".join(filters), "-frames:v", str(frames), "-r", str(FPS),
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-an", str(out)]


def xfade_chain(durations: list[float], crossfade: float) -> str:
    """Filtergraph joining inputs 0..n-1 with crossfades; output label [vx].

    Clip i (except the last) is rendered `crossfade` seconds longer than its shot, and each
    transition starts exactly where the shot ends, so the total length still equals the narration.
    """
    if len(durations) == 1:
        return "[0:v]null[vx]"
    parts, prev, offset = [], "[0:v]", 0.0
    for i in range(1, len(durations)):
        offset += durations[i - 1]
        label = "[vx]" if i == len(durations) - 1 else f"[x{i}]"
        parts.append(f"{prev}[{i}:v]xfade=transition=fade:duration={crossfade}:offset={offset:.3f}{label}")
        prev = label
    return ";".join(parts)


def _concat_line(path: Path) -> str:
    # forward slashes and escaped quotes work for the concat demuxer on Windows, macOS and Linux
    return "file '" + path.resolve().as_posix().replace("'", "'\\''") + "'\n"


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


def run(cmd: list[str], cwd: Path | None = None) -> None:
    subprocess.run(cmd, check=True, cwd=cwd)


def render(shots: list[Shot], size: tuple[int, int], out: Path, work: Path,
           music: Path | None = None, music_db: float = -22, captions: bool = True,
           crossfade: float = 0.6) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    n = len(shots)
    xf = crossfade if n > 1 and crossfade > 0 else 0.0
    clips = []
    for i, shot in enumerate(shots):
        clip = work / f"clip_{i:03}.mp4"
        last = i == n - 1
        length = shot.duration + (0 if last else xf)
        run(clip_cmd(shot, i, size, clip, length=length,
                     fade_in=(i == 0 or not xf), fade_out=(last or not xf)))
        clips.append(clip)

    narration = work / "narration.wav"
    (work / "audio.txt").write_text("".join(_concat_line(s.audio) for s in shots), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "audio.txt",
         "-ar", "48000", "-ac", "2", "narration.wav"], cwd=work)

    # One final encode: crossfades, captions and the audio mix together.
    # Runs inside `work` so the subtitles filter gets a plain relative name (Windows drive
    # letters like C: break FFmpeg filter syntax).
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for c in clips:
        cmd += ["-i", c.name]
    cmd += ["-i", narration.name]
    a_idx = n
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music.resolve())]
        audio = (f"[{n + 1}:a]volume={music_db}dB[m];[{a_idx}:a][m]amix=inputs=2:duration=first:normalize=0,"
                 "loudnorm=I=-14:TP=-1.5[a]")
    else:
        audio = f"[{a_idx}:a]loudnorm=I=-14:TP=-1.5[a]"
    video = xfade_chain([s.duration for s in shots], xf) if xf else \
        "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vx]"
    if captions:
        (work / "captions.srt").write_text(srt(shots), encoding="utf-8")
        vertical = size[1] > size[0]
        margin = 70 if vertical else 40  # libass units (288-line canvas)
        style = f"FontSize={14 if vertical else 18},Outline=2,MarginV={margin}"
        video += f";[vx]subtitles=captions.srt:force_style='{style}'[v]"
    else:
        video += ";[vx]null[v]"
    cmd += ["-filter_complex", f"{video};{audio}", "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(out.resolve())]
    run(cmd, cwd=work)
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
