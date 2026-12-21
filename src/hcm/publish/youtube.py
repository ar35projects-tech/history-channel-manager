"""YouTube Data API v3 upload. Quota: uploads have their own 100/day bucket; thumbnails.set costs 50 units.

Note: uploads from an API project that has not passed Google's audit may be locked to private.
Request the audit (YouTube API Services compliance) before relying on public/scheduled uploads.
"""
from __future__ import annotations

from pathlib import Path

from ..config import ROOT, env
from ..models import PublishResult

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    token_file = ROOT / env("YOUTUBE_TOKEN_FILE", "secrets/youtube_token.json")
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES) if token_file.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            secrets = ROOT / env("YOUTUBE_CLIENT_SECRETS", "secrets/youtube_client_secret.json")
            creds = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES).run_local_server(port=0)
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def build_body(title: str, description: str, tags: list[str], publish_at: str | None,
               synthetic_media: bool, category_id: str = "27") -> dict:
    status = {
        "privacyStatus": "private" if publish_at else "public",
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": synthetic_media,
    }
    if publish_at:
        status["publishAt"] = publish_at  # ISO 8601 UTC; video must be private until then
    return {
        "snippet": {"title": title[:100], "description": description[:5000],
                    "tags": tags[:30], "categoryId": category_id},  # 27 = Education
        "status": status,
    }


def upload(video: Path, title: str, description: str, tags: list[str], thumbnail: Path | None = None,
           publish_at: str | None = None, synthetic_media: bool = False, dry_run: bool = True) -> PublishResult:
    body = build_body(title, description, tags, publish_at, synthetic_media)
    if dry_run:
        return PublishResult(platform="youtube", id="dry-run", status=f"would upload {video.name}",
                             scheduled_for=publish_at)
    from googleapiclient.http import MediaFileUpload

    yt = _service()
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    if thumbnail and thumbnail.exists():
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail))).execute()
    return PublishResult(platform="youtube", id=vid, url=f"https://youtu.be/{vid}",
                         status=resp["status"]["privacyStatus"], scheduled_for=publish_at)
