---
name: history-video-script
description: Use when researching a history topic and writing a sourced, original documentary script plus reel scripts for hcm, including the free path without an API key.
---

# History video research and script

Goal: a script that is accurate, sourced, and clearly authored, so the channel stays eligible for YouTube monetization.

## With an API key
`hcm research "<topic>"` then `hcm script "<topic>"`.

## Free path (no API key): you are the researcher
1. `hcm prompt "<topic>" research --show` prints the instructions and JSON Schema (and saves them to the project). Follow them: research with web search, prefer museum, university, encyclopedia and primary-source sites, then write ONLY the JSON to `research.json`.
2. `hcm import "<topic>" research research.json` (it explains any validation problems; fix and retry).
3. `hcm prompt "<topic>" script --show`, write `script.json`, then `hcm import "<topic>" script script.json`.

The owner can also do this by hand with free ChatGPT: `hcm prompt` copies the prompt, `hcm paste` loads the copied answer.

## Quality bar (check before moving on)
- Every fact has a source id; disputed points are marked `disputed` and said to be uncertain out loud.
- Hook in the first 10 seconds; a real arc (setup, tension, turning point, consequences, why it matters).
- Pick a structure that fits this story (in medias res, mystery, countdown, two perspectives, object-led). Don't reuse the last video's opening.
- 1 to 3 sentences per scene, written for the ear; about 150 words per minute.
- No invented quotes, no present-day political commentary, no shock content.
- Image queries name real people, places, years and media (painting, engraving, map, photograph).
- Each reel stands alone, opens on a surprising fact within 2 seconds, 30 to 60 seconds.
- Titles under 70 characters, curious but truthful.
