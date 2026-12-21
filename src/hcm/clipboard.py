"""Clipboard and forgiving JSON parsing for the copy-paste (ChatGPT / any chatbot) workflow."""
from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess

_PS_UTF8 = "[Console]::InputEncoding=[Text.Encoding]::UTF8;[Console]::OutputEncoding=[Text.Encoding]::UTF8;"


def copy(text: str) -> bool:
    """Put text on the clipboard. Returns False if no clipboard tool is available."""
    system = platform.system()
    if system == "Windows":
        cmd = ["powershell", "-NoProfile", "-Command", _PS_UTF8 + "Set-Clipboard -Value ([Console]::In.ReadToEnd())"]
    elif system == "Darwin":
        cmd = ["pbcopy"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    else:
        return False
    try:
        subprocess.run(cmd, input=text.encode("utf-8"), check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def paste() -> str | None:
    """Read the clipboard as text, or None if no clipboard tool is available."""
    system = platform.system()
    if system == "Windows":
        cmd = ["powershell", "-NoProfile", "-Command", _PS_UTF8 + "Get-Clipboard -Raw"]
    elif system == "Darwin":
        cmd = ["pbpaste"]
    elif shutil.which("wl-paste"):
        cmd = ["wl-paste", "--no-newline"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard", "-o"]
    else:
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, check=True)
        return out.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.CalledProcessError):
        return None


_SMART = {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"}


def extract_json(text: str) -> str:
    """Pull the JSON object out of a chatbot reply.

    Handles code fences, chatty text before/after, and a trailing comma before } or ].
    Raises ValueError with a plain-English message if no JSON object is found.
    """
    if not text or not text.strip():
        raise ValueError("The clipboard is empty. Copy the chatbot's whole answer first.")
    fenced = re.findall(r"```(?:json|JSON)?\s*(.*?)```", text, flags=re.S)
    candidates = [f for f in fenced if "{" in f] or [text]
    body = max(candidates, key=len)
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON found in the answer. Ask the chatbot to reply with only the JSON object.")
    raw = body[start:end + 1]
    try:
        json.loads(raw)
        return raw
    except json.JSONDecodeError:
        pass
    # common chatbot slips: curly quotes used as JSON quotes, trailing commas
    fixed = raw
    if '"' not in fixed:
        for k, v in _SMART.items():
            fixed = fixed.replace(k, v)
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
    try:
        json.loads(fixed)
        return fixed
    except json.JSONDecodeError as e:
        raise ValueError(f"The answer isn't valid JSON (line {e.lineno}, column {e.colno}: {e.msg}).") from e


def fix_request(error: str) -> str:
    """A message to paste back into the chatbot when its JSON didn't validate."""
    return (
        "Your JSON did not pass validation. Fix only these problems and reply again with the COMPLETE "
        "corrected JSON object, nothing else (no explanation, no code fences):\n\n" + error.strip()
    )
