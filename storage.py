"""Google Cloud Storage helpers: image upload and job state."""

import io
import json
import logging

from google.cloud import storage
from google.cloud.exceptions import NotFound
from PIL import Image

logger = logging.getLogger("daily_image")


def upload_png(
    bucket_name: str,
    object_name: str,
    image: Image.Image,
) -> str:
    """Save `image` as a PNG and upload it to gs://bucket_name/object_name.

    PNG is lossless, so the dithered image's exact 6 palette colours survive
    upload untouched -- unlike JPEG, which introduces chroma-subsampling
    bleed at colour edges and can't cleanly represent the dithering noise.
    Saving a palette ('P' mode) image keeps the file small despite that
    noise, since PNG only needs to store 1-of-6 indices per pixel.

    Returns the blob's public URL. The bucket itself must already grant
    public read (uniform bucket-level access + an allUsers objectViewer IAM
    binding) -- see README.md -- since object-level ACLs require the bucket
    to use fine-grained access, which is not the recommended configuration.
    """
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    buf.seek(0)

    client = storage.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(object_name)
    # The object changes at most once a day (or on an ad-hoc manual run), so
    # force every fetch to revalidate against GCS's ETag rather than risk
    # serving a stale image out of a browser/CDN cache for up to max-age.
    # must-revalidate keeps this cheap: unchanged fetches get a 304, not a
    # full re-download.
    blob.cache_control = "no-cache, must-revalidate"
    blob.upload_from_file(buf, content_type="image/png")
    return blob.public_url


def load_recent_photo_ids(bucket_name: str, object_name: str) -> list[str]:
    """Read the recently-used Unsplash photo IDs, newest first.

    Returns an empty list if the object doesn't exist yet (first run) or is
    unreadable -- a missing memory means "no photos to avoid", which is a
    safe default, so this never raises for those cases.
    """
    blob = storage.Client().bucket(bucket_name).blob(object_name)
    try:
        raw = blob.download_as_text()
    except NotFound:
        return []
    except Exception as exc:
        logger.warning("Could not read %s, treating as empty: %s", object_name, exc)
        return []

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("Could not parse %s, treating as empty: %s", object_name, exc)
        return []

    ids = data.get("photo_ids") if isinstance(data, dict) else data
    if not isinstance(ids, list):
        return []
    return [i for i in ids if isinstance(i, str)]


def save_recent_photo_ids(
    bucket_name: str, object_name: str, photo_ids: list[str]
) -> None:
    """Write the recently-used photo IDs, newest first."""
    blob = storage.Client().bucket(bucket_name).blob(object_name)
    blob.cache_control = "no-store"
    blob.upload_from_string(
        json.dumps({"photo_ids": list(photo_ids)}), content_type="application/json"
    )


def load_query(bucket_name: str, object_name: str) -> str | None:
    """Read the search query set through the trigger service.

    Returns None if the object is missing, unreadable or has no query, so the
    caller can fall back to its default.
    """
    blob = storage.Client().bucket(bucket_name).blob(object_name)
    try:
        data = json.loads(blob.download_as_text())
    except NotFound:
        return None
    except Exception as exc:
        logger.warning("Could not read %s, ignoring: %s", object_name, exc)
        return None

    query = data.get("query") if isinstance(data, dict) else None
    if not isinstance(query, str):
        return None
    return query.strip() or None
