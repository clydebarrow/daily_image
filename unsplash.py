"""Fetch a random portrait photo from the Unsplash API, size-constrained."""

from __future__ import annotations

import logging
import uuid

import requests
from PIL import Image
import io

logger = logging.getLogger("daily_image")

UNSPLASH_API_BASE = "https://api.unsplash.com"
UNSPLASH_MAX_COUNT = 30


def fetch_random_photos(
    access_key: str, count: int = UNSPLASH_MAX_COUNT, query: str | None = None
) -> list[dict]:
    """Return metadata for `count` random portrait-oriented Unsplash photos.

    Fetching a batch in one call (rather than one photo at a time) lets the
    caller skip photos it has used recently without spending extra API
    requests. Unsplash caps `count` at 30.

    Unsplash's /photos/random sits behind a CDN that caches responses by the
    exact request URL, so two calls with an identical query string can return
    the same cached photos instead of fresh random picks. `_cb` is an unused
    parameter that only exists to vary the URL per call and bust that cache.
    """
    params = {
        "orientation": "portrait",
        "content_filter": "high",
        "count": max(1, min(count, UNSPLASH_MAX_COUNT)),
        "_cb": uuid.uuid4().hex,
    }
    if query:
        params["query"] = query

    resp = requests.get(
        f"{UNSPLASH_API_BASE}/photos/random",
        headers={"Authorization": f"Client-ID {access_key}"},
        params=params,
        timeout=30,
    )
    resp.raise_for_status()
    payload = resp.json()
    # /photos/random returns a bare object for count=1, a list otherwise.
    return payload if isinstance(payload, list) else [payload]


def notify_download(photo: dict, access_key: str) -> None:
    """Ping Unsplash's download-tracking endpoint, per their API guidelines."""
    download_location = photo.get("links", {}).get("download_location")
    if not download_location:
        return
    try:
        resp = requests.get(
            download_location,
            headers={"Authorization": f"Client-ID {access_key}"},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("Failed to register Unsplash download event: %s", exc)


def download_constrained_image(photo: dict, width: int, height: int) -> Image.Image:
    """Download the photo cropped/resized to exactly width x height.

    Uses Unsplash's imgix-backed URL query parameters (w, h, fit=crop) on the
    `raw` image URL so the server returns an image already constrained to the
    requested dimensions, rather than fetching a full-size image and cropping
    client-side.
    """
    raw_url = photo["urls"]["raw"]
    params = {
        "w": width,
        "h": height,
        "fit": "crop",
        "crop": "entropy",
        "q": 90,
        "fm": "jpg",
    }
    resp = requests.get(raw_url, params=params, timeout=30)
    resp.raise_for_status()

    image = Image.open(io.BytesIO(resp.content)).convert("RGB")
    if image.size != (width, height):
        image = image.resize((width, height), Image.LANCZOS)
    return image
