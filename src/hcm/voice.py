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
        # slightly slower than default reads better for documentary narration
        self.config = SynthesisConfig(length_scale=float(env("PIPER_LENGTH_SCALE", "1.08")), sentence_silence=0.25)

    def synthesize(self, text: str, out: Path) -> float:
        wav_path = out.with_suffix(".wav")
        with wave.open(str(wav_path), "wb") as wf:
            self.voice.synthesize_wav(text, wf, syn_config=self.config)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                        "-c:a", "libmp3lame", "-q:a", "2", str(out)], check=True)
        wav_path.unlink(missing_ok=True)
        return probe_duration(out)


def _piper_installed() -> bool:
    try:
        import piper_tts  # noqa: F401
        return True
    except ImportError:
        return False


def provider() -> TTSProvider:
    """HCM_TTS=elevenlabs|piper|silent. Default: ElevenLabs if keyed, else free Piper, else silent."""
    choice = (env("HCM_TTS") or "").lower()
    if choice == "elevenlabs" or (not choice and env("ELEVENLABS_API_KEY")):
        return ElevenLabsTTS()
    if choice == "piper" or (not choice and _piper_installed()):
        return PiperTTS()
    return SilentTTS()
