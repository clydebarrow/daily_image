"""Entrypoint for the daily_image Cloud Run Job.

Fetches a random portrait photo from Unsplash, dithers it to the E Ink
Spectra E6 six-colour palette, and uploads it as a PNG to a fixed object
name in a public GCS bucket so the resulting URL never changes day to day.
"""

import logging
import os
import random
import sys
from datetime import datetime, timezone

from caption import add_attribution
from dither import dither_to_spectra_e6, snap_to_spectra_e6
from storage import load_query, load_recent_photo_ids, save_recent_photo_ids, upload_png
from unsplash import download_constrained_image, fetch_random_photos, notify_download

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("daily_image")


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _pick_unseen(candidates: list[dict], recent_ids: list[str]) -> dict:
    """Pick a candidate that hasn't been used recently, at random.

    Every candidate having been used is possible with a narrow query or a
    small candidate count; a repeat beats failing the run, so log it and
    reuse one anyway.
    """
    seen = set(recent_ids)
    unseen = [c for c in candidates if c.get("id") not in seen]
    if not unseen:
        logger.warning(
            "All %d candidates are among the %d recently used; reusing one",
            len(candidates),
            len(seen),
        )
        return random.choice(candidates)
    return random.choice(unseen)


def main() -> None:
    unsplash_access_key = _require_env("UNSPLASH_ACCESS_KEY")
    gcs_bucket = _require_env("GCS_BUCKET")

    image_width = int(os.environ.get("IMAGE_WIDTH", "1200"))
    image_height = int(os.environ.get("IMAGE_HEIGHT", "1600"))
    object_name = os.environ.get("OBJECT_NAME", "latest.png")
    archive_objects = os.environ.get("ARCHIVE_OBJECTS", "false").lower() == "true"
    recent_limit = int(os.environ.get("RECENT_PHOTO_LIMIT", "15"))
    candidate_count = int(os.environ.get("UNSPLASH_CANDIDATE_COUNT", "30"))
    state_object = os.environ.get("STATE_OBJECT", "state/recent_photo_ids.json")
    query_object = os.environ.get("QUERY_OBJECT", "state/query.json")

    unsplash_query = (
        load_query(gcs_bucket, query_object) or os.environ.get("UNSPLASH_QUERY") or None
    )
    logger.info("Search query: %s", unsplash_query or "(none)")

    recent_ids = load_recent_photo_ids(gcs_bucket, state_object) if recent_limit else []
    logger.info("Avoiding %d recently used photo(s)", len(recent_ids))

    logger.info("Fetching %d random portrait photos from Unsplash", candidate_count)
    candidates = fetch_random_photos(
        unsplash_access_key, count=candidate_count, query=unsplash_query
    )
    photo = _pick_unseen(candidates, recent_ids)
    logger.info("Selected photo id=%s by %s", photo.get("id"), photo.get("user", {}).get("name"))
    notify_download(photo, unsplash_access_key)

    logger.info("Downloading image constrained to %sx%s", image_width, image_height)
    image = download_constrained_image(photo, image_width, image_height)

    logger.info("Dithering to Spectra E6 six-colour palette")
    dithered = dither_to_spectra_e6(image)

    photographer = photo.get("user", {}).get("name")
    if photographer:
        logger.info("Overlaying attribution for %s", photographer)
        dithered = snap_to_spectra_e6(add_attribution(dithered, photographer))

    logger.info("Uploading to gs://%s/%s", gcs_bucket, object_name)
    public_url = upload_png(gcs_bucket, object_name, dithered)
    logger.info("Public URL: %s", public_url)

    # Recorded only after a successful upload, so a run that fails partway
    # doesn't burn the photo's place in the recent list.
    if recent_limit:
        updated = [photo["id"]] + [i for i in recent_ids if i != photo["id"]]
        save_recent_photo_ids(gcs_bucket, state_object, updated[:recent_limit])
        logger.info("Recent photo list now holds %d id(s)", len(updated[:recent_limit]))

    if archive_objects:
        archive_name = f"archive/{datetime.now(timezone.utc):%Y-%m-%d}.png"
        upload_png(gcs_bucket, archive_name, dithered)
        logger.info("Archived copy at gs://%s/%s", gcs_bucket, archive_name)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logger.exception("daily_image job failed")
        sys.exit(1)
