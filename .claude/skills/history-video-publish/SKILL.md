---
name: history-video-publish
description: Use when reviewing, approving, scheduling or publishing hcm videos to YouTube and Instagram Reels, managing the topic queue, or setting up those API accounts.
---

# Review, publish, queue

## Review gate (always)
1. `hcm review "<topic>"`: watch every file in `renders/`, spot-check facts against `research.json`, confirm `credits.txt`.
2. Only the channel owner approves (`hcm review "<topic>" --approve`). Never approve on their behalf.

## Publish
1. Dry run first: `hcm publish "<topic>"`.
2. Go live only when the owner asks: `hcm publish "<topic>" --live [--publish-at 2027-01-05T16:00:00Z]`.
   Scheduled YouTube videos upload private with `publishAt`. Reels also go to YouTube as Shorts.
   Instagram needs the reel at `PUBLIC_MEDIA_BASE_URL/<slug>/reelN.mp4` first.

## Queue
`hcm queue add|import|list|remove`, `hcm next` runs the top topic to render. Statuses: queued, in_progress, rendered, approved, published, failed.

## Limits
- YouTube Data API: 10,000 units/day, uploads in a separate 100/day bucket, thumbnails.set 50 units. Unaudited projects may have uploads locked private.
- Instagram Graph API: professional account, about 100 API posts per 24h. Flow: REELS container, poll `status_code`, `media_publish`.
- Check current docs before changing API code.
