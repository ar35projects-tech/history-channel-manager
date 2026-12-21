---
name: history-video-render
description: Use when choosing licensed images, voicing, rendering long-form and reel videos or thumbnails in hcm, or debugging an FFmpeg render.
---

# Images, voice, render, thumbnail

## Images (`hcm images`)
- Wikimedia Commons first, then Openverse. Allowed: Public Domain, CC0, CC BY, CC BY-SA. Reject NC, ND, unknown.
- With an API key Claude vision ranks candidates; without, keyword ranking. Check `images.json` and swap weak picks by hand.
- `credits.txt` must list every image used; it goes into the YouTube description.

## Voice (`hcm voice`)
- Default free voice is Kokoro (`KOKORO_VOICE`, `KOKORO_SPEED`); `HCM_TTS=piper|elevenlabs|silent` to switch.
- Listen to a scene or two before rendering. If a name is mispronounced, respell it phonetically in `script.json`.
- Durations are written back to `script.json`; re-render after re-voicing.

## Render (`hcm render`)
1. `hcm render "<topic>" --check` writes a few stills; look at them before a full encode.
2. Long form 1920x1080, reels 1080x1920, 30 fps, CRF 18, -14 LUFS, burned-in captions, music from `assets/music/`.
3. Scenes without an image hold the previous image; only the opening uses a title card.
4. `hcm thumbnail "<topic>" [--text "..."]` makes `renders/thumbnail.jpg`. Put an OFL display font at `assets/fonts/thumbnail.ttf` for a stronger look.

## Debugging
- `--only long` or `--only reel0`; intermediate clips and the SRT are in `projects/<slug>/work/<set>/`.
- After changing FFmpeg filters run `pytest -k render_small`.
