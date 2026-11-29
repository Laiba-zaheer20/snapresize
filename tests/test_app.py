"""Unit tests for the App Service (monolith). None of these need PostgreSQL."""
import datetime as dt
import io


# ---------- endpoints that need no database ----------

def test_health_reports_ok_and_version(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ok", "version": "v-test"}


def test_version_endpoint(client):
    res = client.get("/api/version")
    assert res.status_code == 200
    assert res.get_json()["version"] == "v-test"


def test_home_page_is_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"SnapResize" in res.data
    assert b'id="ver"' in res.data          # the version badge is on the page


# ---------- upload validation (rejected before touching the database) ----------

def test_upload_without_a_file_is_rejected(client):
    res = client.post("/api/uploads", data={})
    assert res.status_code == 400
    assert "image" in res.get_json()["error"]


def test_upload_of_wrong_file_type_is_rejected(client):
    data = {"image": (io.BytesIO(b"hello"), "notes.txt")}
    res = client.post("/api/uploads", data=data, content_type="multipart/form-data")
    assert res.status_code == 400
    assert ".txt" in res.get_json()["error"]


def test_upload_over_10_mb_is_rejected(client):
    big = io.BytesIO(b"0" * (11 * 1024 * 1024))
    res = client.post("/api/uploads", data={"image": (big, "huge.jpg")}, content_type="multipart/form-data")
    assert res.status_code == 413


def test_gallery_rejects_a_non_numeric_limit(client):
    res = client.get("/api/jobs?limit=abc")
    assert res.status_code == 400


# ---------- Job Cache rules ----------

def job(job_id, status):
    return {"id": job_id, "status": status}


def test_unfinished_jobs_are_never_cached(app_mod):
    app_mod.cache_put(job(1, "PENDING"))
    app_mod.cache_put(job(2, "PROCESSING"))
    assert app_mod.cache_get(1) is None
    assert app_mod.cache_get(2) is None


def test_finished_jobs_are_cached_and_counted_as_hits(app_mod):
    app_mod.cache_put(job(3, "DONE"))
    app_mod.cache_put(job(4, "FAILED"))
    assert app_mod.cache_get(3)["status"] == "DONE"
    assert app_mod.cache_get(4)["status"] == "FAILED"
    assert app_mod.cache_get(99) is None
    numbers = app_mod.cache_numbers()
    assert numbers["hits"] == 2 and numbers["misses"] == 1
    assert numbers["hit_rate"] == 67


def test_cache_drops_the_least_recently_used_job_when_full(app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "CACHE_MAX_ITEMS", 2)
    app_mod.cache_put(job(1, "DONE"))
    app_mod.cache_put(job(2, "DONE"))
    app_mod.cache_get(1)                    # job 1 is now the most recently used
    app_mod.cache_put(job(3, "DONE"))       # so job 2 is dropped
    assert app_mod.cache_get(2) is None
    assert app_mod.cache_get(1) is not None
    assert app_mod.cache_get(3) is not None


def test_cache_endpoint_reports_numbers(client, app_mod):
    app_mod.cache_put(job(5, "DONE"))
    app_mod.cache_get(5)
    data = client.get("/api/cache").get_json()
    assert data["cached_jobs"] == 1 and data["hits"] == 1


# ---------- duplicate image fingerprint ----------

def test_same_bytes_give_the_same_fingerprint(app_mod, tmp_path):
    a, b, c = tmp_path / "a.jpg", tmp_path / "renamed.jpg", tmp_path / "other.jpg"
    a.write_bytes(b"same image bytes")
    b.write_bytes(b"same image bytes")
    c.write_bytes(b"different bytes")
    assert app_mod.sha256_of(a) == app_mod.sha256_of(b)
    assert app_mod.sha256_of(a) != app_mod.sha256_of(c)
    assert len(app_mod.sha256_of(a)) == 64


# ---------- helpers ----------

def test_seconds_between(app_mod):
    start = dt.datetime(2026, 1, 1, 12, 0, 0)
    assert app_mod.seconds_between(start, start + dt.timedelta(milliseconds=1500)) == 1.5
    assert app_mod.seconds_between(start, None) is None


def test_job_to_dict_only_has_a_thumbnail_when_done(app_mod):
    now = dt.datetime(2026, 1, 1, 12, 0, 0)
    row = {
        "id": 7, "original_name": "cat.jpg", "original_path": "abc.jpg", "original_size": 5000,
        "original_width": 400, "original_height": 300, "thumb_path": "7.jpg", "thumb_size": 900,
        "thumb_width": 200, "thumb_height": 150, "status": "PENDING", "attempts": 0, "error": None,
        "worker": None, "created_at": now, "claimed_at": None, "finished_at": None, "reused_from": None,
    }
    assert app_mod.job_to_dict(row)["thumbnail"] is None

    row.update(status="DONE", claimed_at=now + dt.timedelta(seconds=1), finished_at=now + dt.timedelta(seconds=3))
    d = app_mod.job_to_dict(row)
    assert d["thumbnail"]["url"] == "/thumbs/7.jpg"
    assert d["timing"] == {"queued": 1.0, "resizing": 2.0, "total": 3.0}
