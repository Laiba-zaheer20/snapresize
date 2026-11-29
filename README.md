# SnapResize

Upload an image and get a 200 px thumbnail back. Three services run on one machine with Docker Compose, with no cloud and no login. A fourth container, Adminer, is an optional database viewer.

| Service | Type | What it does |
| --- | --- | --- |
| `app` | Monolith (Python, Flask) | Web page, upload, status and gallery APIs, image downloads, in-memory Job Cache |
| `worker` | Microservice (Python, Pillow) | Claims jobs from PostgreSQL, makes thumbnails, records sizes and timings |
| `db` | PostgreSQL 16 | The `jobs` table, which is also the work queue |
| `adminer` | Admin tool (optional) | Database viewer in the browser at http://localhost:8081 |

The `app` and `worker` share a Docker volume mounted at `/data` (`/data/uploads` for originals, `/data/thumbs` for thumbnails).

## CI/CD pipeline (GitHub Actions → AWS)

Every push to `main` runs `.github/workflows/ci-cd.yml`:

1. **Security scan:** Gitleaks (secrets), Bandit (static code analysis), pip-audit (vulnerable dependencies)
2. **Unit tests:** `pytest` (20 tests); the pipeline stops if any fails
3. **Build:** `build-v1.0.<run number>.zip`
4. **Store in S3:** `builds/build-v1.0.N.zip` and `builds/latest.zip`
5. **Deploy:** the EC2 server downloads `latest.zip` from S3 and restarts the containers with `docker-compose.prod.yml`
6. **Verify:** checks that `http://<server>/api/version` reports the new version

`.github/workflows/codeql.yml` adds GitHub CodeQL code scanning. The version that is live is shown in the page header.

**Setup:** follow [CICD_SETUP.md](CICD_SETUP.md).

**Run the tests on your laptop:**
```bash
pip install -r requirements-dev.txt
pytest -v
```

## Project structure

```
snapresize/
├── .github/workflows/
│   ├── ci-cd.yml            # the CI/CD pipeline (6 jobs)
│   └── codeql.yml           # CodeQL security scanning (bonus)
├── app/                     # App Service (monolith)
│   ├── app.py               # backend API + Job Cache + duplicate check
│   ├── static/index.html    # frontend (the web page)
│   ├── VERSION              # set by the pipeline at build time
│   ├── requirements.txt
│   └── Dockerfile
├── worker/                  # Worker Service (microservice)
│   ├── worker.py
│   ├── requirements.txt
│   └── Dockerfile
├── db/init.sql              # creates the jobs table on first start
├── tests/                   # unit tests (pytest)
├── deploy/
│   ├── setup-ec2.sh         # run once on the EC2 server
│   └── deploy.sh            # run by the pipeline on every deploy
├── docker-compose.yml       # local development (with Adminer)
├── docker-compose.prod.yml  # production on EC2 (port 80)
├── requirements-dev.txt     # test dependencies
└── CICD_SETUP.md            # step-by-step AWS + GitHub setup
```

## Run it

You need Docker Desktop (Windows/Mac) or Docker Engine with the Compose plugin (Linux).

```bash
cd snapresize
docker compose down -v        # clears any old containers and data (needed after updates)
docker compose up --build
```

Then open **http://localhost:8080**, drag in one or more images and click **Upload and resize**.

> **Already ran an older version?** The database table gained new columns, so always run `docker compose down -v` once before `docker compose up --build`.

## What the web page shows

- **Stats bar:** images processed, space saved, average time from upload to thumbnail, and the Job Cache hit rate. Refreshes every 5 seconds.
- **Multiple uploads:** drop several images at once. Each shows its status, time and which Worker processed it.
- **Live architecture panel:** Browser → App Service → PostgreSQL → Worker → Job Cache light up as the selected job moves through the system.
- **Result:** original and thumbnail side by side with dimensions and file sizes, plus timings (queued, resizing, total).
- **Compare slider:** drag a handle across the original and the stretched thumbnail to see the detail lost.
- **Notifications:** pop-ups when an image is ready, fails, or is served from the cache.
- **Previous uploads:** the 24 most recent jobs. Click one to see it again (usually a cache hit).

**Best demo:** run 3 Workers with `docker compose up -d --scale worker=3`, then upload 6 images at once. The list shows different Worker names sharing the work.

Run it in the background instead:

```bash
docker compose up --build -d
```

## See the database

**In the browser (Adminer):** open **http://localhost:8081** and log in with:

| Field | Value |
| --- | --- |
| System | PostgreSQL |
| Server | `db` |
| Username | `snap` |
| Password | `snap` |
| Database | `snap` |

Click the `jobs` table, then **Select data** to see every job.

**Desktop tools (DBeaver, TablePlus, VS Code):** connect to `localhost`, port `5432`, database `snap`, user `snap`, password `snap`. If PostgreSQL is already installed on your computer and port 5432 is taken, change `"5432:5432"` to `"5433:5432"` in `docker-compose.yml` and use port 5433.

**Command line:**
```bash
docker compose exec db psql -U snap -d snap
```

## Useful commands

| Task | Command |
| --- | --- |
| See running services | `docker compose ps` |
| Follow all logs | `docker compose logs -f` |
| Follow worker logs only | `docker compose logs -f worker` |
| Run 3 workers at once | `docker compose up -d --scale worker=3` |
| Look at the jobs table | `docker compose exec db psql -U snap -d snap -c "SELECT id, status, worker, reused_from, finished_at - created_at AS took FROM jobs ORDER BY id;"` |
| Restart one service | `docker compose restart worker` |
| Stop everything | `docker compose down` |
| Stop and delete all data | `docker compose down -v` |

## Test the API from the command line

```bash
# Step 1-3: upload an image (returns a job ID)
curl -F image=@photo.jpg http://localhost:8080/api/uploads
# {"id":1,"status":"PENDING"}

# Step 6: check the status
curl http://localhost:8080/api/jobs/1
# {"id":1,"status":"DONE",
#  "original":  {"width":4000,"height":3000,"size":346624,"url":"/uploads/....jpg", ...},
#  "thumbnail": {"width":200,"height":150,"size":3174,"url":"/thumbs/1.jpg"}, ...}

# Step 6: download the thumbnail
curl -o thumb.jpg http://localhost:8080/thumbs/1.jpg

# Gallery: list the most recent uploads
curl http://localhost:8080/api/jobs?limit=10
```

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/uploads` | Upload an image; returns a job ID |
| GET | `/api/jobs/{id}` | One job: status, sizes, timings and the Worker that processed it |
| GET | `/api/jobs?limit=24` | Recent jobs for the gallery, newest first |
| GET | `/api/stats` | Stats bar numbers: processed, space saved, average time, cache hit rate |
| GET | `/api/cache` | Job Cache statistics: cached jobs, hits, misses, hit rate |
| GET | `/uploads/{file}` | The original image |
| GET | `/thumbs/{file}` | The thumbnail |

## The 6-step flow

1. The user uploads an image to `POST /api/uploads`.
2. The App saves the original to `/data/uploads`.
3. The App creates a `PENDING` job in PostgreSQL and returns its ID.
4. The Worker polls PostgreSQL every 2 seconds and claims the job (`FOR UPDATE SKIP LOCKED`).
5. The Worker writes the thumbnail to `/data/thumbs` and marks the job `DONE`.
6. The user checks `GET /api/jobs/{id}` and downloads the thumbnail.

If a resize fails, the job goes back to `PENDING` and is retried. After 3 failed attempts it is marked `FAILED` and the error is saved.

## Job Cache

The App keeps finished jobs (`DONE` or `FAILED`) in memory, because they never change again. When the browser asks for a job:

- **Cache hit:** the job is in memory, so the App answers without touching PostgreSQL.
- **Cache miss:** the App reads PostgreSQL. If the job is finished, it saves it in the cache for next time. Jobs still `PENDING` or `PROCESSING` are never cached.

The cache holds up to 1,000 jobs (change it with the `CACHE_MAX_ITEMS` environment variable) and drops the least recently used job when full. It runs inside the single App process, so no extra service is needed.

See it working:

```bash
# Every response says where it came from
curl -s -D - -o /dev/null http://localhost:8080/api/jobs/1 | grep X-Cache
# X-Cache: MISS   (first time: read from PostgreSQL)
curl -s -D - -o /dev/null http://localhost:8080/api/jobs/1 | grep X-Cache
# X-Cache: HIT    (second time: answered from memory)

# Cache statistics
curl http://localhost:8080/api/cache
# {"cached_jobs":1,"hits":1,"misses":1,"hit_rate":"50%"}
```

On the web page, the result shows **⚡ From cache** or **From database**. Click a finished job in the gallery to see a cache hit.

## Duplicate image reuse

If the same image is uploaded again, the Worker does not resize it twice.

1. The App calculates the file's **SHA-256 fingerprint** while saving it. Identical files always get the same fingerprint, even with different names.
2. It looks for a `DONE` job with that fingerprint.
3. **Found:** the duplicate file is deleted and a new job is created as `DONE` straight away, reusing the earlier thumbnail. `reused_from` records which job. The Worker is skipped.
4. **Not found:** the job is queued for the Worker as usual.

Try it: upload any image, wait until it is ready, then upload the same file again. The page shows **♻ Reused from job #N** and the Worker step in the live panel is skipped.

```bash
curl -F image=@photo.jpg http://localhost:8080/api/uploads
# {"id":1,"status":"PENDING","reused_from":null}
curl -F image=@photo.jpg http://localhost:8080/api/uploads     # after job 1 is done
# {"id":2,"status":"DONE","reused_from":1}
```

## Try a failure

```bash
docker compose stop worker      # uploads still work; jobs wait as PENDING
docker compose start worker     # the worker picks up the waiting jobs
```

## Troubleshooting

- **Port 8080 already in use:** change `"8080:8080"` to `"9090:8080"` in `docker-compose.yml`, then open http://localhost:9090.
- **Changed `db/init.sql` but nothing happened:** it only runs on a fresh database. Run `docker compose down -v`, then start again.
