# History Channel Manager (hcm)

Topic in, researched and narrated history videos out: a 16:9 long-form YouTube video plus vertical reels,
with sourced facts, licensed images and credits, ready for review and then publishing to YouTube and Instagram.
The full spec and build plan is in [MASTER_PROMPT.md](MASTER_PROMPT.md).

## Quick start (free, no paid keys)

```bash
# needs Python 3.11+ and ffmpeg (brew install ffmpeg / sudo apt install ffmpeg / winget install ffmpeg)
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,free]"
cp .env.example .env
pytest -q                      # 23 tests, includes a tiny real render
hcm demo                       # full run on a bundled Gutenberg sample: images, voice, render, thumbnail
```

`hcm demo` writes `projects/gutenberg-s-printing-press/renders/` with `long.mp4`, `reel0.mp4` and `thumbnail.jpg`.
The first run downloads the free Piper voice (about 100 MB) into `assets/voices/`.

## What costs money and what doesn't

| Stage | Free option (default without keys) | Paid upgrade |
|---|---|---|
| Research + script | `hcm prompt` -> paste into Claude Code or claude.ai (your subscription) -> `hcm import` | Claude API (`ant auth login`), fully automatic with web search |
| Images | Wikimedia Commons + Openverse, license-filtered, keyword ranking | Claude vision picks the best image per scene |
| Voice | Piper, offline neural TTS (`PIPER_VOICE`) | ElevenLabs (`ELEVENLABS_API_KEY`) |
| Render, captions, thumbnail | FFmpeg + Pillow | none needed |
| Music | YouTube Audio Library tracks in `assets/music/` | paid library |
| YouTube upload | YouTube Data API (free quota) | none needed |
| Instagram Reels | Instagram Graph API (free) + a public file host, e.g. Cloudflare R2 free tier | none needed |

## Free path for a new topic

```bash
hcm prompt "The fall of Constantinople, 1453" research > research_prompt.txt
#  paste into Claude Code / claude.ai, save the JSON reply as research.json
hcm import "The fall of Constantinople, 1453" research research.json
hcm prompt "The fall of Constantinople, 1453" script > script_prompt.txt
#  paste, save the reply as script.json
hcm import "The fall of Constantinople, 1453" script script.json
hcm run "The fall of Constantinople, 1453"     # images -> voice -> render -> thumbnail
```

In Claude Code you can skip copy-paste: ask it to "research and script <topic> for hcm"; the skills in
`.claude/skills/` tell it to write the JSON and run `hcm import`.

With Claude API credentials, `hcm run "<topic>"` does research and script automatically.

## Review and publish

```bash
hcm render "<topic>" --check      # optional: a few stills to check framing first
hcm review "<topic>"              # watch renders/, read research.json + credits.txt
hcm review "<topic>" --approve
hcm publish "<topic>"             # dry run: shows what would be posted
hcm publish "<topic>" --live --publish-at 2027-01-05T16:00:00Z
```

## Topic queue and daily runs

```bash
hcm queue add "The fall of Constantinople, 1453" "The Library of Alexandria" --priority 1
hcm queue import topics.txt       # one topic per line, # for comments
hcm queue list
hcm next                          # runs the top topic up to render, then waits for your review
```

Run `hcm next` daily:

- macOS/Linux: `crontab -e`, then `0 6 * * * cd /path/to/hcm && .venv/bin/hcm next >> logs/next.log 2>&1`
- Windows: Task Scheduler, daily trigger, action `C:\path\to\hcm\.venv\Scripts\hcm.exe next`, start in `C:\path\to\hcm`

In free mode `hcm next` stops at research and prints the prompt steps; the topic stays queued.

## Status

| Stage | State |
|---|---|
| Research, script, chapters, reels, metadata (API or free import) | done |
| Images: Commons + Openverse, license filter, credits, ranking | done |
| Voice: Piper (free), ElevenLabs, silent | done |
| Render: Ken Burns, fades, captions, music bed, -14 LUFS | done (crossfades are a TODO) |
| Thumbnail 1280x720 | done |
| Topic queue + `hcm next` | done |
| YouTube upload, schedule, thumbnail, synthetic-media flag | done, dry run by default, needs your Google project |
| Instagram Reels | done, needs a public URL for the file (`PUBLIC_MEDIA_BASE_URL`) |
| Auto-upload to R2/S3, dashboard, analytics | next |

## Accounts (only for publishing)

- **YouTube**: Google Cloud project, enable YouTube Data API v3, OAuth client (Desktop app), save JSON to
  `secrets/youtube_client_secret.json`. Uploads from unaudited API projects can be forced private, so apply for
  the API compliance audit early.
- **Instagram**: Business or Creator account, a Meta developer app with Instagram API and
  `instagram_business_content_publish`, long-lived token in `.env`.
