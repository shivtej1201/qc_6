-- (034) Website Intelligence foundation (docs/website-intelligence/WI_0_ARCHITECTURE_AUDIT.md, phase WI-1).
-- Additive: three new tables, no existing table or column changes. Component definitions live in sites.settings
-- ("components", validated by qc6.wi.components), like custom extraction and JavaScript snippets.
--
-- * wi_observations: what one check saw of one component on one page, per view (ssr / dom / hydrated / visible /
--   interaction / api), with the derived status (qc6.wi.status) and redacted values. Deleted with the check.
-- * wi_api_calls: the page's own API calls that a component's definition watches: method, endpoint (no query string
--   values are kept beyond the path), status, timing, and only the allowlisted, redacted fields. Never headers or
--   cookies (header names only). Deleted with the check.
-- * wi_plans: remediation planning fields for a fix, set by people (priority, owner team, sprint, effort,
--   verification gate). Apart from fixes: a fix's identity, status, severity and score are not touched.
--
-- Rollback: DROP TABLE IF EXISTS wi_plans, wi_api_calls, wi_observations;
--           DELETE FROM schema_migrations WHERE version = '034_website_intelligence.sql';

CREATE TABLE IF NOT EXISTS wi_observations (
    id            BIGSERIAL PRIMARY KEY,
    run_id        BIGINT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    site_id       BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    component_key TEXT NOT NULL,
    page_url      TEXT NOT NULL,
    device        TEXT NOT NULL DEFAULT 'desktop' CHECK (device IN ('desktop', 'mobile')),
    view          TEXT NOT NULL CHECK (view IN ('ssr', 'dom', 'hydrated', 'visible', 'interaction', 'api')),
    found         BOOLEAN,                               -- NULL: not observed in this view
    status        TEXT NOT NULL CHECK (status IN ('PRESENT', 'NOT_PRESENT', 'BROKEN', 'DATA_MISMATCH', 'NOT_VERIFIED',
                                                  'UNKNOWN', 'NOT_APPLICABLE', 'FIXED_PENDING_RETEST', 'VERIFIED_FIXED')),
    value         JSONB NOT NULL DEFAULT '{}'::jsonb,    -- redacted (qc6.wi.redact)
    evidence      JSONB NOT NULL DEFAULT '{}'::jsonb,    -- selector matched, HTML snippet, screenshot file, reason
    observed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS wi_observations_run ON wi_observations (run_id, component_key);
CREATE INDEX IF NOT EXISTS wi_observations_site_page ON wi_observations (site_id, page_url);

CREATE TABLE IF NOT EXISTS wi_api_calls (
    id            BIGSERIAL PRIMARY KEY,
    run_id        BIGINT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    page_url      TEXT NOT NULL,
    component_key TEXT,
    method        TEXT NOT NULL,
    endpoint      TEXT NOT NULL,                         -- scheme://host/path, no query values
    status        INT,                                   -- NULL: failed before a response (timeout, blocked, aborted)
    ms            INT,
    outcome       TEXT NOT NULL DEFAULT 'ok',            -- ok | http_error | empty | slow | failed | not_json
    fields        JSONB NOT NULL DEFAULT '{}'::jsonb,    -- allowlisted paths only, redacted
    header_names  TEXT[] NOT NULL DEFAULT '{}',
    observed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS wi_api_calls_run ON wi_api_calls (run_id, endpoint);

CREATE TABLE IF NOT EXISTS wi_plans (
    fix_id            BIGINT PRIMARY KEY REFERENCES fixes(id) ON DELETE CASCADE,
    priority          TEXT CHECK (priority IN ('P0', 'P1', 'P2', 'P3', 'hygiene')),
    owner_team        TEXT,
    sprint            TEXT,
    effort            TEXT CHECK (effort IN ('easy', 'medium', 'hard')),
    verification_gate TEXT,
    updated_by        BIGINT REFERENCES members(id) ON DELETE SET NULL,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
