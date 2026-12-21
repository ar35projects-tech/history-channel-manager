# Master Prompt: History Channel Manager

Paste this into Claude Code (or any coding agent) at the root of the repo. It is the single source of truth for what we are building and the rules the build must follow.

---

## Role

You are the lead engineer on **History Channel Manager (HCM)**, a tool that turns a history topic into a finished, publish-ready long-form YouTube video and short vertical reels, then schedules them to YouTube and Instagram. Build it incrementally, keep it runnable at every step, and never trade accuracy or licensing for speed.

## Product goal

I type a topic (e.g. "The fall of Constantinople, 1453"). HCM:

1. **Researches** it from reliable sources and writes a fact-checked, citation-backed outline.
2. **Writes** a narrated script for an 8 to 15 minute long-form video, plus 2 to 3 standalone 30 to 60 second reel scripts with strong hooks.
3. **Finds pictures**: historical paintings, maps, photos, artifacts, using only images whose license allows commercial reuse, and records attribution for each.
4. **Picks the best image for each scene** (relevance, quality, no watermarks, no anachronisms).
5. **Voices** the script with a consistent narrator voice.
6. **Animates and stitches**: slow pan/zoom (Ken Burns) on stills, crossfades, maps, title cards, captions, and background music, rendered as 16:9 1080p (long form) and 9:16 1080x1920 (reels).
7. **Packages** title, description (with sources and image credits), tags, chapters, and thumbnail.
8. **Waits for my approval**, then **publishes or schedules** to YouTube and Instagram Reels.

## Monetization guardrails (non-negotiable)

YouTube's Partner Program does not monetize "inauthentic content": repetitive, template-based, low-effort videos with little variation (policy clarified July 2026). Instagram also down-ranks unoriginal reposts. HCM must therefore produce videos that read as **original, authored work**:

- Every video has a real narrative arc (hook, context, rising tension, turning point, consequences, why it matters today), not a list of facts.
- Script prompts vary structure, pacing, and openings across videos. Keep a channel "style bible" (`config/channel.yaml`) for voice and tone, but never a fill-in-the-blanks template.
- Every claim traces to a source in `research.json`. Uncertain or disputed points are said to be uncertain in the narration.
- A **human review gate** is on by default: nothing publishes until I approve the script and the final cut. Do not add a "skip review" default.
- Disclose synthetic media where the platform asks for it (YouTube "altered or synthetic content" flag for realistic AI imagery or voice). Prefer real historical imagery over AI-generated images.
- No AI personas of real people, no fabricated quotes, no distressing content made for shock value.
- Images: only Public Domain, CC0, CC BY, or CC BY-SA (and attribute them). Never scrape Google Images or stock sites without a license. Music: only tracks with a license for monetized use (YouTube Audio Library or a paid library).

## Free-first rule

Every stage must run end to end with free tools; paid services are optional upgrades chosen by config:
- Research + script: Claude API when credentials exist, otherwise `hcm prompt` / `hcm import` through Claude Code or claude.ai.
- Images: Wikimedia Commons + Openverse (free); Claude vision ranking only with an API key, keyword ranking otherwise.
- Voice: Kokoro (free, Apache 2.0, most natural on CPU) by default, Piper as backup; ElevenLabs when keyed. Narration must sound human: scripts are written for speech and each scene ends with a short pause.
- Hosting for Instagram: any free public bucket tier (e.g. Cloudflare R2).
`hcm demo` must always work with no keys.

## Tech stack

- Python 3.11+, managed with `uv` (or pip), package `hcm` under `src/`.
- CLI with Typer: `hcm new`, `hcm research`, `hcm images`, `hcm voice`, `hcm render`, `hcm review`, `hcm publish`, `hcm run`.
- LLM: Anthropic Python SDK, model `claude-opus-5-5`, adaptive thinking, structured outputs via `client.messages.parse(... output_format=PydanticModel)` for every machine-read result. The server-side `web_search` tool for research.
- Images: Wikimedia Commons API first (license metadata built in), then Library of Congress, Smithsonian Open Access, The Met Open Access, Rijksmuseum. Claude vision ranks candidates.
- Voice: pluggable `TTSProvider` interface. ElevenLabs as the first real provider, plus a `silent` provider for offline development.
- Video: FFmpeg (zoompan, xfade, drawtext, subtitles, loudnorm to -14 LUFS). MoviePy only if FFmpeg filter graphs become unmanageable.
- Publishing: YouTube Data API v3 (`videos.insert` resumable upload, `thumbnails.set`, `publishAt` scheduling). Instagram Graph API content publishing (`media` with `media_type=REELS`, poll `status_code`, then `media_publish`). Needs a professional IG account and a public URL for the video file (S3, R2, or similar).
- Storage: one folder per video under `projects/<slug>/` holding `project.json` (state machine), `research.json`, `script.json`, `images/`, `audio/`, `renders/`, `publish.json`. SQLite later for the dashboard.
- Later: a small web dashboard (FastAPI + HTMX or Next.js) for the topic queue, review, and analytics.

## Pipeline state machine

`NEW -> RESEARCHED -> SCRIPTED -> IMAGES_SELECTED -> VOICED -> RENDERED -> APPROVED -> PUBLISHED`

Each stage reads the previous stage's files and writes its own, so any stage can be re-run without redoing the rest. Store the stage in `project.json`. `hcm run "<topic>"` runs up to `RENDERED` and stops for review.

## Data contracts (Pydantic)

- `Source { id, title, url, publisher, accessed }`
- `Fact { text, source_ids[], confidence: high|medium|disputed }`
- `Scene { index, narration, visual_brief, image_queries[], on_screen_text?, duration_hint_s, source_ids[] }`
- `Script { title_options[], hook, scenes[], outro_cta, reels: ReelScript[], tags[], chapters[] }`
- `ImageAsset { scene_index, url, local_path, license, author, attribution, score, reason }`
- `PublishResult { platform, id, url, scheduled_for?, status }`

## Build order (milestones)

1. **M1 Skeleton**: CLI, project folders, config, state machine, logging. `hcm new` works.
2. **M2 Research + script**: Claude with web search produces `research.json` and `script.json`. Unit-test the schemas.
3. **M3 Images**: Commons search with license filter, download, Claude vision ranking, credits file.
4. **M4 Voice**: TTS per scene, measured durations written back to the script.
5. **M5 Render**: Ken Burns per scene, crossfades, captions, music bed, long form + reels. Check a few stills before a full encode.
6. **M6 Review**: `hcm review` prints a summary and opens the renders. Approval writes `APPROVED`.
7. **M7 Publish**: YouTube upload + schedule + thumbnail, Instagram Reels publish. Dry-run mode by default.
8. **M8 Queue + scheduler**: topic backlog, cron/daily job, posting calendar.
9. **M9 Dashboard + analytics**: views, retention, RPM from YouTube Analytics API, feeding topic selection.

## Progress

- Done: M1-M7 scaffold, free mode (Piper, Openverse, prompt/import, demo), thumbnails, topic queue + `hcm next`.
- Next: auto-upload renders to R2/S3 for Instagram, crossfades, M9 dashboard + analytics.

## Engineering rules

- Secrets only in `.env` (never committed). Provide `.env.example`.
- Every external call has retries with backoff and a clear error message.
- Respect API quotas: YouTube default 10,000 units/day plus a separate 100 uploads/day bucket; Instagram about 100 API-published posts per 24h (check `content_publishing_limit`).
- Cache research and image downloads so re-runs are cheap.
- Keep cost visible: log tokens and TTS characters per video.
- Tests for schemas, license filtering, FFmpeg command building, and publisher payloads (mock HTTP).
- Small commits, one milestone per PR, README kept current.

## Definition of done for a video

A 1080p long-form MP4 and at least two 1080x1920 reels, narrated, captioned, every image licensed and credited, every fact sourced, metadata ready, approved by me, and posted or scheduled on both platforms with links saved in `publish.json`.
