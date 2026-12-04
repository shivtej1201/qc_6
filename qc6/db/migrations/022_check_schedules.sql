-- Scheduled checks: repeat a sitemap (read again each time) or a fixed list of pages, then e-mail a summary
-- and / or an alert when something got worse. Additive only.
CREATE TABLE IF NOT EXISTS check_schedules (
    id            BIGSERIAL PRIMARY KEY,
    workspace_id  BIGINT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    site_id       BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    source        TEXT NOT NULL CHECK (source IN ('sitemap', 'list')),
    sitemap_url   TEXT,
    urls          TEXT[] NOT NULL DEFAULT '{}',             -- a fixed list: kept here, so deleting the list doesn't break it
    label         TEXT NOT NULL,
    schedule      TEXT NOT NULL,                             -- "daily 06:30", "weekdays 07:15", "mondays 09:00", "every 6 hours"
    timezone      TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    preset        TEXT,                                      -- crawl speed; NULL: the usual one for the list size
    email         TEXT NOT NULL DEFAULT 'alerts' CHECK (email IN ('every', 'alerts', 'off')),
    recipients    TEXT[] NOT NULL DEFAULT '{}',              -- empty: the recipients in the e-mail settings
    alerts        JSONB NOT NULL DEFAULT '{}'::jsonb,        -- {"score_drop": 5, "new_problems": true, "broken_up": 10, "failed": true}
    enabled       BOOLEAN NOT NULL DEFAULT true,
    last_fired_at TIMESTAMPTZ,
    pending_list  BIGINT REFERENCES url_lists(id) ON DELETE SET NULL,   -- read from the sitemap, waiting to start
    last_run_id   BIGINT REFERENCES runs(id) ON DELETE SET NULL,
    prev_run_id   BIGINT REFERENCES runs(id) ON DELETE SET NULL,        -- what the last run is compared with
    last_status   TEXT,                                      -- reading | waiting | started | completed | failed | alerted
    last_note     TEXT,
    created_by    BIGINT REFERENCES members(id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS check_schedules_ws ON check_schedules (workspace_id, id);

CREATE TABLE IF NOT EXISTS schedule_alerts (
    id            BIGSERIAL PRIMARY KEY,
    schedule_id   BIGINT NOT NULL REFERENCES check_schedules(id) ON DELETE CASCADE,
    run_id        BIGINT REFERENCES runs(id) ON DELETE SET NULL,
    kind          TEXT NOT NULL,                             -- summary | alert | failed
    subject       TEXT NOT NULL,
    reasons       JSONB NOT NULL DEFAULT '[]'::jsonb,
    sent          BOOLEAN NOT NULL,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS schedule_alerts_schedule ON schedule_alerts (schedule_id, id DESC);
