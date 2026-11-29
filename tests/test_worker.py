"""Unit tests for the Worker Service (microservice). Uses real images, and a fake database connection."""
import os

import pytest
from PIL import Image, UnidentifiedImageError


def save_image(worker_mod, name, size):
    Image.new("RGB", size, (40, 120, 200)).save(os.path.join(worker_mod.UPLOAD_DIR, name), "JPEG")


def test_landscape_image_becomes_a_200px_wide_thumbnail(worker_mod):
    save_image(worker_mod, "wide.jpg", (4000, 3000))
    result = worker_mod.make_thumbnail("wide.jpg", 101)
    assert (result["original_width"], result["original_height"]) == (4000, 3000)
    assert (result["thumb_width"], result["thumb_height"]) == (200, 150)
    path = os.path.join(worker_mod.THUMB_DIR, result["thumb_path"])
    assert os.path.exists(path)
    assert result["thumb_size"] == os.path.getsize(path) > 0


def test_portrait_image_keeps_its_shape(worker_mod):
    save_image(worker_mod, "tall.jpg", (1000, 2000))
    result = worker_mod.make_thumbnail("tall.jpg", 102)
    assert (result["thumb_width"], result["thumb_height"]) == (100, 200)


def test_broken_file_raises_an_image_error(worker_mod):
    with open(os.path.join(worker_mod.UPLOAD_DIR, "broken.png"), "w") as f:
        f.write("not an image")
    with pytest.raises(UnidentifiedImageError):
        worker_mod.make_thumbnail("broken.png", 103)


# ---------- process_one with a fake PostgreSQL connection ----------

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self.conn.claimed


class FakeConn:
    def __init__(self, claimed):
        self.claimed = claimed      # what the claim query returns: (id, original_path, attempts) or None
        self.calls = []

    def cursor(self):
        return FakeCursor(self)


def test_no_pending_job_means_nothing_to_do(worker_mod):
    conn = FakeConn(None)
    assert worker_mod.process_one(conn) is False
    assert "FOR UPDATE SKIP LOCKED" in conn.calls[0][0]


def test_successful_job_is_marked_done_with_sizes(worker_mod):
    save_image(worker_mod, "ok.jpg", (800, 600))
    conn = FakeConn((201, "ok.jpg", 1))
    assert worker_mod.process_one(conn) is True
    sql, params = conn.calls[-1]
    assert "status = 'DONE'" in sql
    assert params["id"] == 201 and params["thumb_width"] == 200


def test_broken_image_is_retried_then_failed_with_a_friendly_message(worker_mod):
    with open(os.path.join(worker_mod.UPLOAD_DIR, "bad.png"), "w") as f:
        f.write("not an image")

    first_try = FakeConn((301, "bad.png", 1))
    worker_mod.process_one(first_try)
    assert first_try.calls[-1][1][0] == "PENDING"              # goes back to the queue

    last_try = FakeConn((301, "bad.png", worker_mod.MAX_ATTEMPTS))
    worker_mod.process_one(last_try)
    status, message = last_try.calls[-1][1][0], last_try.calls[-1][1][1]
    assert status == "FAILED"
    assert message == "Not a valid image file"                 # no server file paths leak to users
