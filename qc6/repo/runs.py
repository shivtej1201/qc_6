"""Database queries for the API: Checks (runs), the live stream and the simple URL-list flow.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def list_runs_for_runs(db, site_id):
    """Used by runs."""
    return await db.fetch("SELECT id, kind, status, progress, summary, error, created_at, started_at, finished_at, "
                            "options->'spot' AS spot FROM runs WHERE site_id = $1 ORDER BY id DESC LIMIT 50", site_id)


async def get_runs_for_run(db, run_id, workspace_id):
    """Used by run."""
    return await db.fetchrow("SELECT r.* FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def list_visits_for_run(db, run_id):
    """Used by run."""
    return await db.fetch("SELECT page_url, device, status, timeline, started_at FROM visits WHERE run_id = $1 ORDER BY id DESC LIMIT 20", run_id)


async def list_findings_for_run(db, run_id):
    """Used by run. The 12 problems the check found most recently, with how many pages each is on.
    The 12 are picked first (by their newest finding), and pages are counted for those 12 only, not for every problem
    of the check (findings.fix_id is NOT NULL and references fixes, so the join drops nothing)."""
    return await db.fetch("""WITH top AS (SELECT fix_id, MAX(id) AS last FROM findings WHERE run_id = $1
                                           GROUP BY fix_id ORDER BY last DESC LIMIT 12)
        SELECT f.id, f.title, f.severity,
               (SELECT COUNT(DISTINCT fd.page_url) FROM findings fd WHERE fd.run_id = $1 AND fd.fix_id = top.fix_id) AS pages
        FROM top JOIN fixes f ON f.id = top.fix_id ORDER BY top.last DESC""", run_id)


async def update_runs_for_run_transition(db, run_id, workspace_id, dst, src):
    """Used by _run_transition."""
    return await db.fetchrow("UPDATE runs r SET status = $3, finished_at = CASE WHEN $3 = 'cancelled' THEN now() ELSE r.finished_at END "
                              "FROM sites s WHERE r.id = $1 AND s.id = r.site_id AND s.workspace_id = $2 AND r.status = ANY($4::text[]) "
                              "RETURNING r.id, r.site_id", run_id, workspace_id, dst, src)


async def value_runs_for_run_transition(db, run_id, workspace_id):
    """Used by _run_transition."""
    return await db.fetchval("SELECT r.status FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def value_runs_for_retry_run(db, run_id, workspace_id):
    """Used by retry_run."""
    return await db.fetchval("SELECT r.site_id FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def get_runs_for_retry_run(db, site_id, run_id):
    """Used by retry_run."""
    return await db.fetchrow("SELECT id, status FROM runs WHERE site_id = $1 AND id <> $2 AND status IN "
                               "('queued','running','pausing','paused','cancelling')", site_id, run_id)


async def update_runs_for_retry_run(db, run_id):
    """Used by retry_run."""
    return await db.fetchrow("UPDATE runs SET status = 'queued', attempts = 0, error = NULL, finished_at = NULL, worker_id = NULL "
                              "WHERE id = $1 AND status = 'failed' RETURNING id", run_id)


async def value_runs_for_run_timeline(db, run_id, workspace_id):
    """Used by run_timeline."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def list_run_events_for_run_timeline(db, run_id):
    """Used by run_timeline."""
    return await db.fetch("SELECT kind, message, data, created_at FROM run_events WHERE run_id = $1 ORDER BY id DESC LIMIT 200", run_id)


async def list_run_minutes_for_run_timeline(db, run_id):
    """Used by run_timeline."""
    return await db.fetch("SELECT minute, pages, errors, CASE WHEN pages > 0 THEN round((latency_ms_sum / pages)::numeric, 0) END AS avg_ms "
                            "FROM run_minutes WHERE run_id = $1 ORDER BY minute DESC LIMIT 240", run_id)


async def value_url_lists_for_list_rejects(db, lid, workspace_id):
    """Used by list_rejects."""
    return await db.fetchval("SELECT 1 FROM url_lists WHERE id = $1 AND workspace_id = $2", lid, workspace_id)


async def list_list_rejects_for_list_rejects(db, lid):
    """Used by list_rejects."""
    return await db.fetch("SELECT source, ref, value, reason FROM list_rejects WHERE list_id = $1", lid)


async def count_runs_for_worker_status(db, workspace_id):
    """Used by worker_status."""
    return await db.fetchval("SELECT count(*) FROM runs r JOIN sites s ON s.id = r.site_id "
                                           "WHERE s.workspace_id = $1 AND r.status = 'queued'", workspace_id)



# ------------------------------------------------------------------ a check's crawl queue (its SQLite coverage.db; synchronous)
QUEUE_STATES = {"queued": "s.crawl_state = 'PENDING'", "completed": "s.crawl_state = 'COMPLETED'",
                "failed": "s.crawl_state IN ('FAILED','BLOCKED','TIMED_OUT')", "excluded": "s.crawl_state = 'EXPLICITLY_EXCLUDED'",
                "all": "1=1"}


def queue_counts(db, job):
    """Pages per crawl state."""
    return dict(db.execute("SELECT crawl_state, COUNT(*) FROM on_page_source_pages WHERE job_id = ? GROUP BY 1", (job,)).fetchall())


def queue_page(db, job, state, q, limit, offset):
    """One page of the queue in a state (QUEUE_STATES), optionally matching part of the address: (total, rows)."""
    where, args = ["s.job_id = ?", QUEUE_STATES[state]], [job]
    if q:
        where.append("s.source_page_url LIKE ?")
        args.append(f"%{q}%")
    w = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM on_page_source_pages s WHERE {w}", args).fetchone()[0]
    rows = db.execute(f"""SELECT s.source_page_id, s.source_page_url, s.crawl_state, COALESCE(s.attempts, 0), s.http_status,
                                 ROUND(s.response_time_ms), s.checked_at, COALESCE(NULLIF(s.error_message, ''), s.error_type, ''),
                                 s.source_sitemap, s.relationships_count
                            FROM on_page_source_pages s WHERE {w}
                           ORDER BY s.crawl_state = 'PENDING', s.checked_at DESC, s.source_page_id LIMIT ? OFFSET ?""",
                      args + [limit, offset]).fetchall()
    return total, rows


def failed_queue_urls(db, job):
    """Addresses that failed, were blocked or timed out, in queue order."""
    return [r[0] for r in db.execute("SELECT source_page_url FROM on_page_source_pages WHERE job_id = ? "
                                     "AND crawl_state IN ('FAILED','BLOCKED','TIMED_OUT') ORDER BY source_page_id", (job,))]
