# History Channel Manager (hcm)

Topic in, researched and narrated history videos out: a 16:9 long-form YouTube video plus vertical reels,
with sourced facts, licensed images and credits, ready for review and then publishing to YouTube and Instagram.
The full spec and build plan is in [MASTER_PROMPT.md](MASTER_PROMPT.md).

## Setup

```bash
# needs Python 3.11+ and ffmpeg (brew install ffmpeg / apt install ffmpeg / winget install ffmpeg)
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
ant auth login        # or set ANTHROPIC_API_KEY in .env
pytest -q             # 15 tests, includes a tiny real render
```

## Make a video

```bash
hcm run "The fall of Constantinople, 1453"     # research -> script -> images -> voice -> render
hcm render "The fall of Constantinople, 1453" --check   # optional: a few stills to check framing
hcm review "The fall of Constantinople, 1453"           # watch renders/, read research.json + credits.txt
hcm review "The fall of Constantinople, 1453" --approve
hcm publish "The fall of Constantinople, 1453"          # dry run: shows what would be posted
hcm publish "The fall of Constantinople, 1453" --live --publish-at 2027-01-05T16:00:00Z
hcm status
```

Each stage can be re-run on its own (`hcm research`, `script`, `images`, `voice`, `render`).
Files live in `projects/<slug>/`.

## What is real vs. stubbed today

| Stage | State |
|---|---|
| Research (Claude + web search, sourced facts) | implemented |
| Script, chapters, reels, metadata | implemented |
| Images: Wikimedia Commons, license filter, Claude vision ranking, credits | implemented |
| Voice | ElevenLabs if `ELEVENLABS_API_KEY` is set, otherwise silent placeholder audio |
| Render: Ken Burns, fades, captions, music bed, -14 LUFS | implemented (hard cuts with fades; crossfades are a TODO) |
| YouTube upload, schedule, thumbnail, synthetic-media flag | implemented, dry run by default |
| Instagram Reels | implemented, needs the reel at a public URL (`PUBLIC_MEDIA_BASE_URL`) |
| Thumbnail generation, S3/R2 upload, queue/scheduler, dashboard, analytics | next milestones |

## Accounts you need

- **Claude API**: `ant auth login` (Console account) or an API key.
- **YouTube**: Google Cloud project, enable YouTube Data API v3, OAuth client (Desktop app), save JSON to
  `secrets/youtube_client_secret.json`. First publish opens a browser to sign in. Uploads from unaudited API
  projects can be forced private, so apply for the API compliance audit early.
- **Instagram**: Business or Creator account, a Meta developer app with Instagram API and
  `instagram_business_content_publish`, long-lived token in `.env`.
- **ElevenLabs** (or another TTS) for the narrator voice.
- **Music**: put tracks licensed for monetized use (e.g. YouTube Audio Library) in `assets/music/`.
