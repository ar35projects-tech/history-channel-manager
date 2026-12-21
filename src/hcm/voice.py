"""Text to speech. Providers write one audio file per scene and return its duration."""
from __future__ import annotations

import subprocess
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


def provider() -> TTSProvider:
    return ElevenLabsTTS() if env("ELEVENLABS_API_KEY") else SilentTTS()
