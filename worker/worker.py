"""Worker Service (microservice): claims PENDING jobs from PostgreSQL and makes thumbnails."""
import os
import socket
import time

import psycopg2
from PIL import Image, UnidentifiedImageError

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://snap:snap@localhost:5432/snap")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", 2))
MAX_ATTEMPTS = 3
THUMB_SIZE = (200, 200)
WORKER_NAME = os.environ.get("WORKER_NAME", socket.gethostname())  # container ID in Docker

# Step 4: claim the oldest PENDING job. SKIP LOCKED stops two workers taking the same job.
CLAIM_SQL = """
UPDATE jobs SET status = 'PROCESSING', attempts = attempts + 1, updated_at = now(),
                claimed_at = now(), worker = %s
WHERE id = (
  SELECT id FROM jobs
  WHERE status = 'PENDING' AND attempts < %s
  ORDER BY created_at
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
RETURNING id, original_path, attempts
"""


def connect():
    while True:
        try:
            conn = psycopg2.connect(DATABASE_URL)
            conn.autocommit = True
            print("Worker connected to PostgreSQL", flush=True)
            return conn
        except psycopg2.OperationalError:
            print("Waiting for PostgreSQL...", flush=True)
            time.sleep(2)


def make_thumbnail(original_name, job_id):
    # Step 5: read the original and write the thumbnail
    src = os.path.join(UPLOAD_DIR, original_name)
    thumb_name = f"{job_id}.jpg"
    thumb_path = os.path.join(THUMB_DIR, thumb_name)
    with Image.open(src) as img:
        original_w, original_h = img.size
        img.thumbnail(THUMB_SIZE)
        thumb_w, thumb_h = img.size
        img.convert("RGB").save(thumb_path, "JPEG", quality=85)
    return {
        "thumb_path": thumb_name,
        "thumb_size": os.path.getsize(thumb_path),
        "thumb_width": thumb_w,
        "thumb_height": thumb_h,
        "original_width": original_w,
        "original_height": original_h,
    }


def process_one(conn):
    with conn.cursor() as cur:
        cur.execute(CLAIM_SQL, (WORKER_NAME, MAX_ATTEMPTS))
        job = cur.fetchone()
    if job is None:
        return False

    job_id, original, attempts = job
    try:
        result = make_thumbnail(original, job_id)
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs SET status = 'DONE', error = NULL, updated_at = now(), finished_at = now(),
                       thumb_path = %(thumb_path)s, thumb_size = %(thumb_size)s,
                       thumb_width = %(thumb_width)s, thumb_height = %(thumb_height)s,
                       original_width = %(original_width)s, original_height = %(original_height)s
                   WHERE id = %(id)s""",
                {**result, "id": job_id},
            )
        print(f"Job {job_id}: DONE (worker {WORKER_NAME})", flush=True)
    except Exception as exc:  # retry, or give up after MAX_ATTEMPTS
        status = "FAILED" if attempts >= MAX_ATTEMPTS else "PENDING"
        # A short message for users; the full error (with file paths) stays in the worker log
        if isinstance(exc, UnidentifiedImageError):
            message = "Not a valid image file"
        elif isinstance(exc, FileNotFoundError):
            message = "Original file is missing"
        else:
            message = f"Could not process the image ({type(exc).__name__})"
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs SET status = %s, error = %s, updated_at = now(),
                       finished_at = CASE WHEN %s = 'FAILED' THEN now() END
                   WHERE id = %s""",
                (status, message, status, job_id),
            )
        print(f"Job {job_id}: attempt {attempts} failed, now {status}: {exc}", flush=True)
    return True


def main():
    os.makedirs(THUMB_DIR, exist_ok=True)
    conn = connect()
    print(f"Worker {WORKER_NAME} started", flush=True)
    while True:
        try:
            if not process_one(conn):
                time.sleep(POLL_SECONDS)
        except psycopg2.Error as exc:
            print(f"Database error, reconnecting: {exc}", flush=True)
            time.sleep(2)
            conn = connect()


if __name__ == "__main__":
    main()
