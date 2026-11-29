-- Runs once, the first time the database starts.
CREATE TABLE IF NOT EXISTS jobs (
  id              SERIAL PRIMARY KEY,
  original_name   TEXT        NOT NULL,             -- file name the user uploaded
  original_path   TEXT        NOT NULL,             -- stored file name in /data/uploads
  original_size   BIGINT      NOT NULL,             -- bytes
  file_hash       TEXT,                             -- SHA-256 fingerprint of the uploaded file
  reused_from     INT,                              -- set when an identical image was processed before
  original_width  INT,
  original_height INT,
  thumb_path      TEXT,                             -- stored file name in /data/thumbs
  thumb_size      BIGINT,
  thumb_width     INT,
  thumb_height    INT,
  status          TEXT        NOT NULL DEFAULT 'PENDING',  -- PENDING, PROCESSING, DONE, FAILED
  attempts        INT         NOT NULL DEFAULT 0,
  error           TEXT,
  worker          TEXT,                             -- which Worker container processed it
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),  -- uploaded
  claimed_at      TIMESTAMPTZ,                      -- a Worker picked it up
  finished_at     TIMESTAMPTZ,                      -- DONE or FAILED
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS jobs_pending_idx ON jobs (created_at) WHERE status = 'PENDING';
-- Finds a finished job with the same fingerprint quickly (duplicate-image reuse)
CREATE INDEX IF NOT EXISTS jobs_hash_done_idx ON jobs (file_hash) WHERE status = 'DONE';
