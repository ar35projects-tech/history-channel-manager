"""Upload renders to S3-compatible storage so Instagram can fetch them by public URL.

Free option: Cloudflare R2 (10 GB free, no egress fees). Any S3-compatible bucket works
(AWS S3, Backblaze B2, MinIO). The bucket or a custom domain must serve files publicly at
PUBLIC_MEDIA_BASE_URL, e.g. https://pub-xxxx.r2.dev
"""
from __future__ import annotations

from pathlib import Path

from ..config import env


def configured() -> bool:
    return all(env(k) for k in ("MEDIA_S3_ENDPOINT", "MEDIA_S3_BUCKET", "MEDIA_S3_KEY_ID",
                                "MEDIA_S3_SECRET", "PUBLIC_MEDIA_BASE_URL"))


def public_url(key: str) -> str:
    return f"{env('PUBLIC_MEDIA_BASE_URL', required=True).rstrip('/')}/{key}"


def upload(path: Path, key: str, dry_run: bool = True) -> str:
    """Upload a file and return its public URL."""
    if dry_run:
        return public_url(key)
    import boto3

    s3 = boto3.client(
        "s3",
        endpoint_url=env("MEDIA_S3_ENDPOINT", required=True),
        aws_access_key_id=env("MEDIA_S3_KEY_ID", required=True),
        aws_secret_access_key=env("MEDIA_S3_SECRET", required=True),
        region_name=env("MEDIA_S3_REGION", "auto"),
    )
    s3.upload_file(str(path), env("MEDIA_S3_BUCKET", required=True), key,
                   ExtraArgs={"ContentType": "video/mp4" if path.suffix == ".mp4" else "application/octet-stream"})
    return public_url(key)
