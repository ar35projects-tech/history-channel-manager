"""Text to speech. Providers write one audio file per scene and return its duration."""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import httpx

from .config import channel, env


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


class TTSProvider:
    def synthesize(self, text: str, out: Path) -> float:
        raise NotImplementedError


class SilentTTS(TTSProvider):
    """Offline dev voice: silence sized to the reading time, so renders have real timing."""

    def synthesize(self, text: str, out: Path) -> float:
        wpm = channel()["long_form"]["words_per_minute"]
        seconds = max(2.0, len(text.split()) / wpm * 60)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
             "-t", f"{seconds:.2f}", "-c:a", "libmp3lame", str(out)],
            check=True,
        )
        return seconds


class ElevenLabsTTS(TTSProvider):
    def __init__(self) -> None:
        self.key = env("ELEVENLABS_API_KEY", required=True)
        self.voice = env("ELEVENLABS_VOICE_ID", required=True)
        self.model = env("ELEVENLABS_MODEL", "eleven_multilingual_v2")

    def synthesize(self, text: str, out: Path) -> float:
        r = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": self.key},
            json={"text": text, "model_id": self.model},
            timeout=120,
        )
        r.raise_for_status()
        out.write_bytes(r.content)
        return probe_duration(out)


class PiperTTS(TTSProvider):
    """Free, offline neural TTS (MIT licensed). `pip install piper-tts`.

    The voice model downloads once (60 to 120 MB depending on quality) into assets/voices/.
    Pick another voice with PIPER_VOICE, e.g. en_GB-alan-medium or en_US-ryan-high.
    """

    def __init__(self) -> None:
        from piper_tts import PiperVoice, SynthesisConfig
        from piper_tts.download_voices import download_voice

        from .config import ROOT

        name = env("PIPER_VOICE", "en_US-ryan-high")
        folder = ROOT / "assets" / "voices"
        folder.mkdir(parents=True, exist_ok=True)
        model = folder / f"{name}.onnx"
        if not model.exists():
            name = download_voice(name, folder)
            model = folder / f"{name}.onnx"
        self.voice = PiperVoice.load(model)
        # a touch faster than default, with short sentence breaths, for an explainer pace
        self.config = SynthesisConfig(length_scale=float(env("PIPER_LENGTH_SCALE", "0.92")), sentence_silence=0.12)

    def synthesize(self, text: str, out: Path) -> float:
        wav_path = out.with_suffix(".wav")
        with wave.open(str(wav_path), "wb") as wf:
            self.voice.synthesize_wav(text, wf, syn_config=self.config)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                        "-c:a", "libmp3lame", "-q:a", "2", str(out)], check=True)
        wav_path.unlink(missing_ok=True)
        return probe_duration(out)


class KokoroTTS(TTSProvider):
    """Free, natural-sounding neural TTS (Kokoro-82M, Apache 2.0: fine for monetized videos).

    Runs on a normal CPU faster than real time. `pip install -e ".[free]"`; the model
    (about 330 MB) downloads once from Hugging Face on first use.
    Voices: af_heart (warm, most natural), af_bella, am_michael, am_fenrir (US);
    bf_emma, bm_george, bm_fable (UK). Set KOKORO_VOICE; KOKORO_SPEED (default 1.1, brisk explainer pace).
    """

    SAMPLE_RATE = 24000

    def __init__(self) -> None:
        from kokoro import KPipeline

        self.voice = env("KOKORO_VOICE", "af_heart")
        self.speed = float(env("KOKORO_SPEED", "1.1"))  # brisk, conversational
        # first letter of the voice name is the language: a = US English, b = UK English, ...
        self.pipeline = KPipeline(lang_code=self.voice[0])

    def synthesize(self, text: str, out: Path) -> float:
        import numpy as np
        import soundfile as sf

        chunks = [audio for _, _, audio in self.pipeline(text, voice=self.voice, speed=self.speed,
                                                          split_pattern=r"\n+")]
        if not chunks:
            raise RuntimeError(f"Kokoro produced no audio for: {text[:60]!r}")
        audio = np.concatenate([np.asarray(c, dtype=np.float32) for c in chunks])
        wav_path = out.with_suffix(".wav")
        sf.write(str(wav_path), audio, self.SAMPLE_RATE)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                        "-c:a", "libmp3lame", "-q:a", "2", str(out)], check=True)
        wav_path.unlink(missing_ok=True)
        return probe_duration(out)


def _installed(module: str) -> bool:
    try:
        __import__(module)
        return True
    except ImportError:
        return False


def _piper_installed() -> bool:
    try:
        import piper_tts  # noqa: F401
        return True
    except ImportError:
        return False


def provider() -> TTSProvider:
    """HCM_TTS=elevenlabs|kokoro|piper|silent.

    Default order: ElevenLabs if keyed, else Kokoro (free, most natural), else Piper, else silent.
    """
    choice = (env("HCM_TTS") or "").lower()
    if choice == "elevenlabs" or (not choice and env("ELEVENLABS_API_KEY")):
        return ElevenLabsTTS()
    if choice == "kokoro" or (not choice and _installed("kokoro")):
        return KokoroTTS()
    if choice == "piper" or (not choice and _piper_installed()):
        return PiperTTS()
    return SilentTTS()


SILENCE_DB = -45  # below this counts as silence


def finish_scene(path: Path, gap: float, tighten: bool = True, max_pause: float = 0.28) -> float:
    """Make one scene's narration sound continuous, then return its exact length.

    1. Trim dead air at the start and end (TTS engines add their own padding).
    2. Shorten any pause inside the scene that is longer than `max_pause`.
    3. Add `gap` seconds of silence at the end, a short natural breath before the next scene.
    The picture for the scene is cut to exactly this length, so voice and visuals stay in sync.
    """
    filters = []
    if tighten:
        trim = f"silenceremove=start_periods=1:start_threshold={SILENCE_DB}dB:start_silence=0.03"
        filters += [trim, "areverse", trim, "areverse",
                    f"silenceremove=stop_periods=-1:stop_duration={max_pause}:"
                    f"stop_threshold={SILENCE_DB}dB:stop_silence={max_pause * 0.7:.2f}"]
    if gap > 0:
        filters.append(f"apad=pad_dur={gap}")
    if not filters:
        return probe_duration(path)
    original = probe_duration(path)
    tmp = path.with_name(path.stem + ".tight" + path.suffix)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-af", ",".join(filters),
                    "-c:a", "libmp3lame", "-q:a", "2", str(tmp)], check=True)
    new = probe_duration(tmp)
    if tighten and new < min(0.5, original * 0.3):
        # nothing audible (e.g. the silent test voice): keep the original timing
        tmp.unlink(missing_ok=True)
        return finish_scene(path, gap, tighten=False)
    tmp.replace(path)
    return new


def add_pause(path: Path, seconds: float) -> float:
    """Append silence only (no trimming)."""
    return finish_scene(path, seconds, tighten=False)
