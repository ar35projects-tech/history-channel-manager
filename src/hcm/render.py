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
    detail: int = 0  # >0: show a close-up of part of the picture (a picture shown twice looks different)


def motion(index: int, frames: int, w: int, h: int, fx: float = 0.5, fy: float = 0.5,
           zoom_only: bool = False) -> str:
    """Alternate zoom-in, zoom-out, pan-right, pan-left so consecutive shots differ.
    Zooms close in on the focus point (fx, fy as fractions of the frame), e.g. a face."""
    z_in = f"min(1+0.15*on/{frames},1.15)"
    z_out = f"max(1.15-0.15*on/{frames},1.0)"
    focus_x, focus_y = f"(iw-iw/zoom)*{fx:.3f}", f"(ih-ih/zoom)*{fy:.3f}"
    pan_r = f"(iw-iw/zoom)*on/{frames}"
    pan_l = f"(iw-iw/zoom)*(1-on/{frames})"
    moves = [(z_in, focus_x), (z_out, focus_x), ("1.12", pan_r), ("1.12", pan_l)]
    z, x = moves[index % 2] if zoom_only else moves[index % 4]
    return f"zoompan=z='{z}':x='{x}':y='{focus_y}':d={frames}:s={w}x{h}:fps={FPS}"


def find_focus(image: Path) -> tuple[float, float]:
    """Where the important part of a picture is, as fractions (x, y).

    Uses face detection when OpenCV is installed (free: opencv-python-headless), so portraits keep
    their faces in frame. Otherwise assumes the upper-middle for tall pictures (heads are usually there).
    """
    from PIL import Image
    with Image.open(image) as im:
        iw, ih = im.size
    try:
        import cv2
        gray = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
        if gray is not None:
            scale = 800 / max(gray.shape)
            if scale < 1:
                gray = cv2.resize(gray, None, fx=scale, fy=scale)
            cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6,
                                             minSize=(max(24, gray.shape[1] // 20),) * 2)
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                gh, gw = gray.shape
                # aim a little above the face centre so the whole head, not the chin, is framed
                return (x + w / 2) / gw, max(0.0, (y + h * 0.4) / gh)
    except (ImportError, AttributeError):  # OpenCV missing, or a build without Haar cascades
        pass
    return 0.5, (0.35 if ih > iw else 0.5)


# Where close-ups look, in turn: around the main subject first, then other parts of the picture
_DETAIL_SPOTS = [(0.3, 0.35), (0.7, 0.65), (0.7, 0.35), (0.3, 0.65)]


def detail_crop(image: Path, w2: int, h2: int, n: int) -> tuple[str, int, int, float, float]:
    """A close-up: a region of the picture with the video's shape, about 60% of the largest that fits.
    Returns the crop filter, its size, and the focus inside it."""
    from PIL import Image
    with Image.open(image) as im:
        iw, ih = im.size
    target = w2 / h2
    cw, ch = (ih * target, ih) if iw / ih > target else (iw, iw / target)
    cw, ch = round(cw * 0.6), round(ch * 0.6)
    fx, fy = find_focus(image)
    sx, sy = (fx, fy) if n == 1 else _DETAIL_SPOTS[(n - 2) % len(_DETAIL_SPOTS)]
    x = min(max(0, round(sx * iw - cw / 2)), iw - cw)
    y = min(max(0, round(sy * ih - ch / 2)), ih - ch)
    return f"crop={cw}:{ch}:{x}:{y}", cw, ch, 0.5, 0.5


def framing(image: Path, w2: int, h2: int, detail: int = 0) -> tuple[str, float, float, bool]:
    """Filters that fill a w2 x h2 canvas from the picture, plus the focus inside that canvas.

    - Similar shape: crop to fill, keeping the focus point (e.g. a face) in the frame.
    - Very different shape (a tall portrait in a wide video, or the reverse): show the whole picture
      over a blurred, darkened copy of itself, so nothing important is cut off.
    """
    from PIL import Image
    if detail:
        crop, cw, ch, fx, fy = detail_crop(image, w2, h2, detail)
        return f"{crop},scale={w2}:{h2}", fx, fy, False
    with Image.open(image) as im:
        iw, ih = im.size
    mismatch = max((iw / ih) / (w2 / h2), (w2 / h2) / (iw / ih))
    fx, fy = find_focus(image)
    if mismatch > 1.45:
        graph = (f"split[bgs][fgs];[bgs]scale={w2}:{h2}:force_original_aspect_ratio=increase,"
                 f"crop={w2}:{h2},boxblur=40:2,eq=brightness=-0.18[bg];"
                 f"[fgs]scale={w2}:{h2}:force_original_aspect_ratio=decrease[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
        # the picture sits in the middle; keep zooms centred on its focus horizontally/vertically
        fit = min(w2 / iw, h2 / ih)
        ox, oy = (w2 - iw * fit) / 2, (h2 - ih * fit) / 2
        return graph, (ox + fx * iw * fit) / w2, (oy + fy * ih * fit) / h2, True
    scale = max(w2 / iw, h2 / ih)
    sw, sh = max(w2, round(iw * scale)), max(h2, round(ih * scale))
    cx = min(max(0, round(fx * sw - w2 / 2)), sw - w2)
    cy = min(max(0, round(fy * sh - h2 / 2)), sh - h2)
    graph = f"scale={sw}:{sh},crop={w2}:{h2}:{cx}:{cy}"
    return graph, (fx * sw - cx) / w2, (fy * sh - cy) / h2, False


def clip_cmd(shot: Shot, index: int, size: tuple[int, int], out: Path,
             length: float | None = None, fade_in: bool = True, fade_out: bool = True) -> list[str]:
    """One Ken Burns clip. `length` can exceed the shot so the next shot can crossfade over the tail."""
    w, h = size
    length = length or shot.duration
    frames = max(1, round(length * FPS))
    # oversample 2x so zoompan moves smoothly
    base, fx, fy, fitted = framing(shot.image, w * 2, h * 2, shot.detail)
    filters = [base, motion(index, frames, w, h, fx, fy, zoom_only=fitted)]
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
        # White text on a semi-transparent dark box (BorderStyle=3 draws a box behind each line; libass colours are &HAABBGGRR,
        # alpha 00 = solid). Readable over pale parchment and printed pages as well as dark paintings.
        style = (f"FontName=Arial,FontSize={12 if vertical else 17},Bold=1,PrimaryColour=&H00FFFFFF,"
                 f"BorderStyle=3,OutlineColour=&H30000000,BackColour=&H30000000,Outline=3,Shadow=0,"
                 f"MarginV={margin}")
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
