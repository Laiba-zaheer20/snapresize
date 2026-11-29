"""App Service (monolith): upload, status, gallery and stats APIs, web page and image downloads."""
import hashlib
import os
import threading
import uuid
from collections import OrderedDict

import psycopg2
import psycopg2.extras
from flask import Flask, jsonify, request, send_from_directory

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://snap:snap@localhost:5432/snap")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
ALLOWED = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(THUMB_DIR, exist_ok=True)


def read_version():
    # The CI/CD pipeline writes the release number (e.g. v1.0.12) into app/VERSION at build time.
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
    try:
        with open(path) as f:
            return f.read().strip() or "dev"
    except OSError:
        return "dev"


APP_VERSION = os.environ.get("APP_VERSION") or read_version()

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB upload limit

# Complete, fixed SQL strings (no string building), with values passed as bound parameters
JOB_BY_ID_SQL = """
SELECT id, original_name, original_path, original_size, original_width, original_height,
       thumb_path, thumb_size, thumb_width, thumb_height, status, attempts, error,
       worker, created_at, claimed_at, finished_at, reused_from
FROM jobs WHERE id = %s
"""

RECENT_JOBS_SQL = """
SELECT id, original_name, original_path, original_size, original_width, original_height,
       thumb_path, thumb_size, thumb_width, thumb_height, status, attempts, error,
       worker, created_at, claimed_at, finished_at, reused_from
FROM jobs ORDER BY id DESC LIMIT %s
"""


def seconds_between(start, end):
    return round((end - start).total_seconds(), 2) if start and end else None


def db():
    return psycopg2.connect(DATABASE_URL)


# ---------------------------------------------------------------------------
# Job Cache (in memory)
# A job that is DONE or FAILED never changes again, so once it has been read
# from PostgreSQL it is kept here and later requests skip the database.
# PENDING and PROCESSING jobs are never cached, because they still change.
# ---------------------------------------------------------------------------
FINISHED = {"DONE", "FAILED"}
CACHE_MAX_ITEMS = int(os.environ.get("CACHE_MAX_ITEMS", 1000))
_job_cache = OrderedDict()          # job_id -> job dict, oldest first
_cache_lock = threading.Lock()
_cache_stats = {"hits": 0, "misses": 0}


def cache_get(job_id):
    with _cache_lock:
        job = _job_cache.get(job_id)
        if job is not None:
            _job_cache.move_to_end(job_id)   # recently used
            _cache_stats["hits"] += 1
        else:
            _cache_stats["misses"] += 1
        return job


def cache_put(job):
    if job["status"] not in FINISHED:
        return
    with _cache_lock:
        _job_cache[job["id"]] = job
        _job_cache.move_to_end(job["id"])
        while len(_job_cache) > CACHE_MAX_ITEMS:   # drop the least recently used
            _job_cache.popitem(last=False)


def job_to_dict(row):
    done = row["status"] == "DONE"
    return {
        "id": row["id"],
        "status": row["status"],
        "attempts": row["attempts"],
        "error": row["error"],
        "worker": row["worker"],
        "reused_from": row["reused_from"],   # job ID whose thumbnail was reused, if any
        "created_at": row["created_at"].isoformat(),
        "timing": {   # seconds spent in each stage
            "queued": seconds_between(row["created_at"], row["claimed_at"]),
            "resizing": seconds_between(row["claimed_at"], row["finished_at"]),
            "total": seconds_between(row["created_at"], row["finished_at"]),
        },
        "original": {
            "name": row["original_name"],
            "url": f"/uploads/{row['original_path']}",
            "size": row["original_size"],
            "width": row["original_width"],
            "height": row["original_height"],
        },
        "thumbnail": {
            "url": f"/thumbs/{row['thumb_path']}",
            "size": row["thumb_size"],
            "width": row["thumb_width"],
            "height": row["thumb_height"],
        } if done else None,
    }


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.post("/api/uploads")
def upload():
    # Step 1: receive the image
    file = request.files.get("image")
    if file is None or file.filename == "":
        return jsonify(error="Send an image in the 'image' form field"), 400
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED:
        return jsonify(error=f"File type {ext or 'unknown'} is not supported"), 400

    # Step 2: save the original to the shared folder and take its fingerprint
    stored = f"{uuid.uuid4().hex}{ext}"
    path = os.path.join(UPLOAD_DIR, stored)
    file.save(path)
    size = os.path.getsize(path)
    file_hash = sha256_of(path)
    name = file.filename[:200]

    with db() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        # Duplicate check: was this exact image already processed?
        cur.execute(REUSE_LOOKUP_SQL, (file_hash,))
        match = cur.fetchone()
        if match:
            # Reuse the earlier result: the new job is DONE at once and the Worker is skipped.
            # The duplicate upload is deleted; the new job points at the existing files.
            os.remove(path)
            cur.execute(REUSE_INSERT_SQL, {**match, "name": name, "file_hash": file_hash})
            job_id = cur.fetchone()["id"]
            return jsonify(id=job_id, status="DONE", reused_from=match["id"]), 201

        # Step 3: new image, so create a PENDING job for the Worker
        cur.execute(
            """INSERT INTO jobs (original_name, original_path, original_size, file_hash)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (name, stored, size, file_hash),
        )
        job_id = cur.fetchone()["id"]
    return jsonify(id=job_id, status="PENDING", reused_from=None), 201


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# The oldest finished job with the same fingerprint
REUSE_LOOKUP_SQL = """
SELECT id, original_path, original_size, original_width, original_height,
       thumb_path, thumb_size, thumb_width, thumb_height
FROM jobs WHERE file_hash = %s AND status = 'DONE'
ORDER BY id LIMIT 1
"""

# A new job that is already DONE, copying the earlier job's results
REUSE_INSERT_SQL = """
INSERT INTO jobs (original_name, original_path, original_size, original_width, original_height,
                  thumb_path, thumb_size, thumb_width, thumb_height, file_hash, reused_from,
                  status, attempts, worker, claimed_at, finished_at)
VALUES (%(name)s, %(original_path)s, %(original_size)s, %(original_width)s, %(original_height)s,
        %(thumb_path)s, %(thumb_size)s, %(thumb_width)s, %(thumb_height)s, %(file_hash)s, %(id)s,
        'DONE', 0, NULL, now(), now())
RETURNING id
"""


@app.get("/api/jobs/<int:job_id>")
def job_status(job_id):
    # Step 6: check the Job Cache first
    job = cache_get(job_id)
    if job is not None:
        resp = jsonify(job)
        resp.headers["X-Cache"] = "HIT"
        return resp

    # Step 7: cache miss, so read PostgreSQL and keep the job if it is finished
    with db() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(JOB_BY_ID_SQL, (job_id,))
        row = cur.fetchone()
    if row is None:
        return jsonify(error="Job not found"), 404
    job = job_to_dict(row)
    cache_put(job)
    resp = jsonify(job)
    resp.headers["X-Cache"] = "MISS"
    return resp


def cache_numbers():
    with _cache_lock:
        hits, misses = _cache_stats["hits"], _cache_stats["misses"]
        size = len(_job_cache)
    total = hits + misses
    return {
        "cached_jobs": size,
        "hits": hits,
        "misses": misses,
        "hit_rate": round(hits / total * 100) if total else 0,   # percent
    }


@app.get("/api/cache")
def cache_info():
    # Shows how well the cache is working
    return jsonify(cache_numbers())


STATS_SQL = """
SELECT count(*)                                                        AS total,
       count(*) FILTER (WHERE status = 'DONE')                         AS done,
       count(*) FILTER (WHERE status = 'FAILED')                       AS failed,
       count(*) FILTER (WHERE status IN ('PENDING', 'PROCESSING'))     AS in_queue,
       count(*) FILTER (WHERE reused_from IS NOT NULL)                 AS reused,
       COALESCE(sum(original_size) FILTER (WHERE status = 'DONE'), 0)  AS original_bytes,
       COALESCE(sum(thumb_size)    FILTER (WHERE status = 'DONE'), 0)  AS thumb_bytes,
       avg(EXTRACT(EPOCH FROM finished_at - created_at)) FILTER (WHERE status = 'DONE' AND reused_from IS NULL) AS avg_total,
       count(DISTINCT worker)                                          AS workers_seen
FROM jobs
"""


@app.get("/api/stats")
def stats():
    # Numbers for the stats bar at the top of the page
    with db() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(STATS_SQL)
        s = cur.fetchone()
    return jsonify(
        total=s["total"],
        done=s["done"],
        failed=s["failed"],
        in_queue=s["in_queue"],
        reused=s["reused"],   # uploads answered by reusing an identical earlier image
        bytes_saved=int(s["original_bytes"] - s["thumb_bytes"]),
        avg_seconds=round(float(s["avg_total"]), 2) if s["avg_total"] is not None else None,
        workers_seen=s["workers_seen"],
        cache=cache_numbers(),
    )


@app.get("/api/jobs")
def list_jobs():
    # Gallery: the most recent uploads, newest first
    try:
        limit = max(1, min(int(request.args.get("limit", 24)), 100))
    except ValueError:
        return jsonify(error="limit must be a number"), 400
    with db() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(RECENT_JOBS_SQL, (limit,))
        rows = cur.fetchall()
    return jsonify([job_to_dict(r) for r in rows])


@app.get("/uploads/<path:name>")
def original(name):
    return send_from_directory(UPLOAD_DIR, name, max_age=86400)


@app.get("/thumbs/<path:name>")
def thumbnail(name):
    # The browser may cache images for a day
    return send_from_directory(THUMB_DIR, name, max_age=86400)


@app.get("/health")
def health():
    return jsonify(status="ok", version=APP_VERSION)


@app.get("/api/version")
def version():
    # The pipeline's "verify" step calls this to confirm production runs the new build
    return jsonify(version=APP_VERSION)


if __name__ == "__main__":
    # Local development only (python app.py); in Docker the app runs under gunicorn
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8080)))
