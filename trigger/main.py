"""HTTP endpoints that start the daily_image Cloud Run Job and set its query."""

import hmac
import json
import logging
import os

import google.auth
from flask import Flask, jsonify, request
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
from google.cloud.exceptions import NotFound

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("daily_image_trigger")

PROJECT_ID = os.environ["PROJECT_ID"]
REGION = os.environ["REGION"]
JOB_NAME = os.environ["JOB_NAME"]
GCS_BUCKET = os.environ["GCS_BUCKET"]
QUERY_OBJECT = os.environ.get("QUERY_OBJECT", "state/query.json")
TRIGGER_TOKEN = os.environ["TRIGGER_TOKEN"]
if not TRIGGER_TOKEN:
    raise RuntimeError("TRIGGER_TOKEN must not be empty")

MAX_QUERY_LENGTH = 200

RUN_URL = (
    f"https://run.googleapis.com/v2/projects/{PROJECT_ID}"
    f"/locations/{REGION}/jobs/{JOB_NAME}:run"
)

app = Flask(__name__)


def _authorized() -> bool:
    supplied = request.headers.get("Authorization", "")
    return hmac.compare_digest(supplied.encode(), f"Bearer {TRIGGER_TOKEN}".encode())


def _query_blob() -> storage.Blob:
    return storage.Client().bucket(GCS_BUCKET).blob(QUERY_OBJECT)


@app.post("/run")
def run_job():
    if not _authorized():
        return jsonify(error="unauthorized"), 401

    credentials, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    resp = AuthorizedSession(credentials).post(RUN_URL, json={}, timeout=30)
    if not resp.ok:
        logger.error("Job run request failed: %s %s", resp.status_code, resp.text)
        return jsonify(error="failed to start job"), 502

    logger.info("Started %s", JOB_NAME)
    return jsonify(status="started"), 202


@app.get("/query")
def get_query():
    if not _authorized():
        return jsonify(error="unauthorized"), 401

    try:
        data = json.loads(_query_blob().download_as_text())
    except NotFound:
        data = {}
    query = data.get("query") if isinstance(data, dict) else None
    return jsonify(query=query if isinstance(query, str) else "")


@app.post("/query")
def set_query():
    if not _authorized():
        return jsonify(error="unauthorized"), 401

    body = request.get_json(silent=True)
    query = body.get("query") if isinstance(body, dict) else None
    if not isinstance(query, str):
        return jsonify(error='body must be JSON: {"query": "<text>"}'), 400
    query = query.strip()
    if len(query) > MAX_QUERY_LENGTH:
        return jsonify(error=f"query longer than {MAX_QUERY_LENGTH} characters"), 400

    blob = _query_blob()
    if query:
        blob.cache_control = "no-store"
        blob.upload_from_string(json.dumps({"query": query}), content_type="application/json")
    else:
        try:
            blob.delete()
        except NotFound:
            pass

    logger.info("Query set to %r", query)
    return jsonify(query=query)
