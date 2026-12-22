# History Channel Manager (hcm)

![tests](https://github.com/ar35projects-tech/history-channel-manager/actions/workflows/tests.yml/badge.svg)

Topic in, researched and narrated history videos out: a 16:9 long-form YouTube video plus vertical reels,
with sourced facts, licensed images and credits, ready for review and then publishing to YouTube and Instagram.
The full spec and build plan is in [MASTER_PROMPT.md](MASTER_PROMPT.md).

## Quick start (free, no paid keys)

```bash
# needs Python 3.11+ and ffmpeg (brew install ffmpeg / sudo apt install ffmpeg / winget install ffmpeg)
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,free]"
cp .env.example .env            # then put your email in WIKIMEDIA_CONTACT (needed for Wikimedia pictures)
pytest -q                      # includes small real renders
hcm demo                       # full run on a bundled Gutenberg sample: images, voice, render, thumbnail
```

`hcm demo` writes `projects/gutenberg-s-printing-press/renders/` with `long.mp4`, `reel0.mp4` and `thumbnail.jpg`.
The first run downloads the free Kokoro voice model (about 330 MB) once.

## What costs money and what doesn't

| Stage | Free option (default without keys) | Paid upgrade |
|---|---|---|
| Research + script | Copy-paste mode: `hcm prompt` -> free ChatGPT or any chatbot -> `hcm paste` | Claude API (`ant auth login`), fully automatic with web search |
| Images | Wikimedia Commons + Openverse, license-filtered, matched on descriptions and categories; faces kept in frame (OpenCV) | Claude vision picks the best image per scene |
| Voice | Kokoro, natural-sounding neural TTS on your PC (`KOKORO_VOICE`); Piper as a lighter backup | ElevenLabs (`ELEVENLABS_API_KEY`) |
| Render, captions, thumbnail | FFmpeg + Pillow | none needed |
| Music | YouTube Audio Library tracks in `assets/music/` | paid library |
| YouTube upload | YouTube Data API (free quota) | none needed |
| Instagram Reels | Instagram Graph API (free) + a public file host, e.g. Cloudflare R2 free tier | none needed |

## Copy-paste mode: free research and scripts with ChatGPT (or any chatbot)

No API key needed. Works with free ChatGPT, Gemini, claude.ai or any chatbot that can search the web.

```bash
hcm prompt "The fall of Constantinople, 1453" research
#  -> the prompt is now on your clipboard. Paste it into ChatGPT, wait for the full answer,
#     click the answer's Copy button, then:
hcm paste "The fall of Constantinople, 1453" research

hcm prompt "The fall of Constantinople, 1453" script
#  -> paste into the same or a new chat, copy the answer, then:
hcm paste "The fall of Constantinople, 1453" script

hcm run "The fall of Constantinople, 1453"     # images -> voice -> render -> thumbnail
```

- `hcm paste` ignores chatty text around the answer, code fences and small JSON slips.
- If the answer is incomplete or wrong, `hcm paste` explains what's missing and puts a ready-made
  "please fix" message on your clipboard: paste it into the same chat, copy the new answer, run `hcm paste` again.
- Prompts are also saved in `projects/<slug>/research_prompt.txt` and `script_prompt.txt`;
  `hcm import <topic> <stage> answer.json` loads an answer saved to a file.
- Check the facts: free chatbots can be wrong. Spot-check dates and names against the source links in `research.json`.

With Claude API credentials, `hcm run "<topic>"` does research and script automatically instead.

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

In copy-paste mode `hcm next` stops at research and prints the steps; the topic stays queued.

## Status

| Stage | State |
|---|---|
| Research, script, chapters, reels, metadata (API or free import) | done |
| Images: Commons + Openverse, license filter, credits, ranking | done |
| Voice: Kokoro (free, default), Piper, ElevenLabs, silent | done |
| Render: Ken Burns, crossfades, captions, music bed, -14 LUFS | done |
| Thumbnail 1280x720 | done |
| Topic queue + `hcm next` | done |
| YouTube upload, schedule, thumbnail, synthetic-media flag | done, dry run by default, needs your Google project |
| Instagram Reels + auto-upload to Cloudflare R2 / any S3 bucket | done, dry run by default |
| Tests on Windows and Linux (GitHub Actions) | done |
| Dashboard, analytics | next |

## Accounts (only for publishing)

- **YouTube**: Google Cloud project, enable YouTube Data API v3, OAuth client (Desktop app), save JSON to
  `secrets/youtube_client_secret.json`. Uploads from unaudited API projects can be forced private, so apply for
  the API compliance audit early.
- **Instagram**: Business or Creator account, a Meta developer app with Instagram API and
  `instagram_business_content_publish`, long-lived token in `.env`.
- **Free video hosting for Instagram (Cloudflare R2)**: Instagram fetches the reel from a public URL.
  In the Cloudflare dashboard create an R2 bucket, turn on its public `r2.dev` URL, and create an R2 API token
  with Object Read & Write. Put the endpoint, bucket, key id, secret and public URL in `.env` (`MEDIA_S3_*`,
  `PUBLIC_MEDIA_BASE_URL`). `hcm publish --live` then uploads each reel before posting it.

## Voice

Kokoro is the default free narrator: it runs on a normal CPU, sounds close to a human reader, and its
Apache 2.0 license allows monetized videos. Pick a voice in `.env`:

| `KOKORO_VOICE` | Sound |
|---|---|
| `af_heart` (default) | warm US female, the most natural |
| `am_michael`, `am_fenrir` | US male |
| `bm_george`, `bm_fable` | British male, classic documentary feel |
| `bf_emma` | British female |

`KOKORO_SPEED` (default 1.1, a brisk explainer pace) sets the speed. Dead air from the voice engine is trimmed,
long pauses inside a scene are shortened, and scenes are joined with a short breath (`scene_gap_s`, 0.15 s) or a
slightly longer beat before a new chapter (`chapter_gap_s`). Each picture is cut to its narration, so they stay in sync.
Listen to one scene quickly with `hcm voice "<topic>"` and open `projects/<slug>/audio/long_000.mp3`.
For an even more lifelike or cloned voice, ElevenLabs is the paid upgrade.

## Pictures

- Wikimedia Commons is searched first (add your email to `WIKIMEDIA_CONTACT`). Openverse is only asked when Commons finds too few, and only museum and library sources: Flickr and stock-photo sites are left out because they bring modern photos of real people.
- Photos of modern events, pictures tagged "living people", and photos taken long after the story's last date are skipped, unless they show a historical object (a museum piece, a manuscript, a building).
- Each candidate is judged good, weak or wrong for its scene. Good: its title names the scene's own subject (or its description names two of its words). Weak: it only relates to the topic (a Gutenberg medal for a line about scribes). Wrong: it contradicts the line (another culture, a plain book cover). A scene picks only good pictures; gaps are filled with the best good or weak picture from the project, never a wrong one.
- `tests/test_picture_regression.py` replays the real Gutenberg search results and checks every good and bad picture seen so far. Add new mistakes there before fixing them.
- Each picture is used once per video. The same picture under a different link or file name counts as used. A picture is reused only when nothing new can be found, and then it comes back as a close-up of a different part. A scene with no picture of its own borrows the best-fitting one from the same video, never one that contradicts its line; if nothing fits, it gets a text card.
- If a site is rate-limiting, it is skipped for the rest of the run instead of waiting. Searches are saved in `projects/<topic>/work/search_cache.json`, so running `hcm images` again is quick. Delete that file to search fresh.

## Windows notes

- Install ffmpeg with `winget install ffmpeg` (or `choco install ffmpeg`), then open a new terminal.
- Optional for Kokoro: install espeak-ng (the `.msi` from its GitHub releases) so unusual names are pronounced better.
- Activate the venv with `.venv\Scripts\activate`. Everything else is the same; CI runs the tests on Windows too.
