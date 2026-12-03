-- Report packages are built in the background (the worker's report loop), so the next check doesn't wait for them.
ALTER TABLE reports DROP CONSTRAINT IF EXISTS reports_status_check;
ALTER TABLE reports ADD CONSTRAINT reports_status_check
    CHECK (status IN ('queued', 'building', 'ready', 'failed', 'replaced', 'deleted'));
ALTER TABLE reports ADD COLUMN IF NOT EXISTS claimed_by TEXT;
ALTER TABLE reports ADD COLUMN IF NOT EXISTS send_mail BOOLEAN NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS reports_queue ON reports (status, id) WHERE status IN ('queued', 'building');
