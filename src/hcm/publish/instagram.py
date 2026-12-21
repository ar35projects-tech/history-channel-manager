"""Instagram Reels via the Instagram Graph API content publishing flow.

Needs a professional (Business/Creator) account, a token with instagram_business_content_publish
(or instagram_content_publish via Facebook Login), and the MP4 at a public URL when publishing runs.
Limit: about 100 API-published posts per 24h; check GET /{ig-user-id}/content_publishing_limit.
"""
from __future__ import annotations

import time

import httpx

from ..config import env
from ..models import PublishResult


def _base() -> str:
    return f"{env('IG_GRAPH_HOST', 'https://graph.instagram.com')}/{env('IG_GRAPH_VERSION', 'v24.0')}"


def publish_reel(video_url: str, caption: str, dry_run: bool = True,
                 poll_every: float = 30, timeout: float = 600) -> PublishResult:
    if dry_run:
        return PublishResult(platform="instagram", id="dry-run", status=f"would publish {video_url}")
    user = env("IG_USER_ID", required=True)
    token = env("IG_ACCESS_TOKEN", required=True)
    with httpx.Client(timeout=60) as http:
        r = http.post(f"{_base()}/{user}/media", data={
            "media_type": "REELS", "video_url": video_url, "caption": caption[:2200],
            "share_to_feed": "true", "access_token": token,
        })
        r.raise_for_status()
        container = r.json()["id"]

        waited = 0.0
        while True:
            s = http.get(f"{_base()}/{container}", params={"fields": "status_code,status", "access_token": token})
            s.raise_for_status()
            code = s.json().get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED") or waited >= timeout:
                raise RuntimeError(f"Instagram container {container} not ready: {s.json()}")
            time.sleep(poll_every)
            waited += poll_every

        p = http.post(f"{_base()}/{user}/media_publish", data={"creation_id": container, "access_token": token})
        p.raise_for_status()
        media_id = p.json()["id"]
        link = http.get(f"{_base()}/{media_id}", params={"fields": "permalink", "access_token": token})
        url = link.json().get("permalink", "") if link.is_success else ""
    return PublishResult(platform="instagram", id=media_id, url=url, status="published")
