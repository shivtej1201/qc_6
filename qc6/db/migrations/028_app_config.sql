-- Server settings changed in the web app (Settings > Server), on top of the QC6_* environment variables.
-- Only the keys in qc6/runtime_config.py REGISTRY are accepted.
CREATE TABLE IF NOT EXISTS app_config (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by  TEXT
);
