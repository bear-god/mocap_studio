CREATE TABLE runs (
    id                TEXT PRIMARY KEY,
    filename          TEXT NOT NULL,
    video_stem        TEXT NOT NULL,
    input_ext         TEXT NOT NULL CHECK (input_ext IN ('mp4','mov')),
    input_sha256      TEXT NOT NULL,
    size_bytes        INTEGER NOT NULL CHECK (size_bytes > 0),
    status            TEXT NOT NULL CHECK (status IN
                        ('queued','running','succeeded','failed','cancelled')),
    stage             TEXT CHECK (stage IS NULL OR stage IN
                        ('detection','camera','feature_extract','generation','glb_export')),
    progress          INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    cancel_requested  INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0,1)),
    error_code        TEXT,
    error_message     TEXT,
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    num_frames        INTEGER CHECK (num_frames IS NULL OR num_frames > 0),
    fps               INTEGER NOT NULL DEFAULT 30 CHECK (fps = 30),
    duration_ms       INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    camera_backend    TEXT CHECK (camera_backend IS NULL OR camera_backend IN
                        ('pi4','vggt','simplevo','static')),
    params_json       TEXT NOT NULL,
    glb_size          INTEGER CHECK (glb_size IS NULL OR glb_size > 0),
    glb_sha256        TEXT,
    npz_size          INTEGER CHECK (npz_size IS NULL OR npz_size > 0),
    npz_sha256        TEXT,
    worker_version    TEXT,

    CONSTRAINT runs_error_pair CHECK ((error_code IS NULL) = (error_message IS NULL)),
    CONSTRAINT runs_glb_pair   CHECK ((glb_size IS NULL) = (glb_sha256 IS NULL)),
    CONSTRAINT runs_npz_pair   CHECK ((npz_size IS NULL) = (npz_sha256 IS NULL)),
    CONSTRAINT runs_terminal   CHECK ((status IN ('succeeded','failed','cancelled'))
                                      = (finished_at IS NOT NULL)),
    CONSTRAINT runs_success_artifacts CHECK
        (status <> 'succeeded' OR (glb_size IS NOT NULL AND npz_size IS NOT NULL))
);

CREATE INDEX idx_runs_created_at ON runs (created_at DESC, id DESC);
CREATE INDEX idx_runs_status     ON runs (status);

CREATE TABLE run_stages (
    run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    name        TEXT NOT NULL CHECK (name IN
                    ('detection','camera','feature_extract','generation','glb_export')),
    position    INTEGER NOT NULL CHECK (position BETWEEN 0 AND 4),
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                    ('pending','running','completed','failed','cancelled')),
    progress    INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    message     TEXT NOT NULL DEFAULT '',
    started_at  TEXT,
    finished_at TEXT,
    PRIMARY KEY (run_id, name),
    UNIQUE (run_id, position)
) WITHOUT ROWID;
