"""QC V6 REST API (/api/v2) + live events (SSE) + the web app (blueprint §11).

Auth in this release: `QC6_AUTH=dev` (default) acts as the member named in the `X-QC-User` header (an e-mail), or the
workspace owner. OIDC via Keycloak replaces this in phase 6 (blueprint §12); every write already records the actor.
"""
from __future__ import annotations

import asyncio
import json
import zipfile
import os
import io
import re
import uuid
import traceback
import logging
import threading
import time
import urllib.parse
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

import anyio
import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from qc6 import fix_counts as fix_counts_mod
from qc6 import repo
from qc6 import services
from qc6.crawl import challenge
from qc6.logs import REQUEST_ID
from qc6.db.pool import close_pool, get_pool
from qc6.domain import rules as R
from qc6.settings import settings
from qc6 import sheet_safe

WEB_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "web", "dist")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from qc6 import logs
    logs.setup_file_logging("api")            # <data>/logs/api.log (QC6_LOG_FILES=0 turns it off)
    # The web app starts even while the database is away (a restart during an outage): requests then answer 503
    # "the database isn't answering", /api/v2/system/connection says so, and the pool is made on the first request
    # after the database is back.
    try:
        pool = await asyncio.wait_for(get_pool(), 15)
    except Exception as e:                    # noqa: BLE001
        pool = None
        logging.getLogger("qc6.api").warning("starting without the database (%s); it is connected when it answers",
                                             type(e).__name__)
    if pool is not None:
        try:
            from qc6 import jobs
            await jobs.recover(pool)
        except Exception:                     # before migration 010 has run, say
            pass
    from qc6 import runtime_config

    async def refresh() -> None:              # server settings saved by another API process
        while True:
            try:
                await runtime_config.apply(await asyncio.wait_for(get_pool(), 15))
            except Exception:                 # noqa: BLE001 - the database is away: try again next round
                pass
            await asyncio.sleep(60)
    task = asyncio.create_task(refresh())
    yield
    task.cancel()
    await close_pool()


app = FastAPI(title="QC V6", version="6.0.0a1", lifespan=lifespan)


CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; object-src 'none'; form-action 'self'")


UNSAFE = ("POST", "PUT", "PATCH", "DELETE")


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    """With cookie sign-in, a change must carry X-QC-Requested-With (other websites can't send custom headers)."""
    if (request.method in UNSAFE and request.url.path.startswith("/api/") and os.environ.get("QC6_AUTH", "dev").lower() == "local"
            and request.headers.get("x-qc-requested-with") != "qc6"):
        return JSONResponse({"title": "Refused", "detail": "Requests that change something must come from the QC app."},
                            status_code=403, media_type="application/problem+json")
    return await call_next(request)


@app.middleware("http")
async def host_origin_guard(request: Request, call_next):
    """SEC-1E: refuse other websites' names for this server (DNS rebinding) and cross-site changes (qc6.host_guard)."""
    from qc6 import host_guard
    host = request.headers.get("host")
    if not host_guard.host_allowed(host):
        return JSONResponse({"title": "Unknown host", "detail": "This server doesn't answer to that name. Add it to QC6_ALLOWED_HOSTS."},
                            status_code=400, media_type="application/problem+json")
    if request.method in UNSAFE and not host_guard.origin_allowed(request.headers.get("origin"), host):
        return JSONResponse({"title": "Refused", "detail": "Requests that change something must come from the QC app."},
                            status_code=403, media_type="application/problem+json")
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


ETAG_SKIP = ("/api/v2/stream", "/api/v2/objects/", "/metrics")


@app.middleware("http")
async def etag(request: Request, call_next):
    """ETag on JSON reads (blueprint §11): an API client that sends If-None-Match gets 304 when nothing changed.
    Cache-Control stays no-store, so browsers never keep workspace data on disk."""
    resp = await call_next(request)
    path = request.url.path
    if (request.method != "GET" or not path.startswith("/api/") or resp.status_code != 200 or path.startswith(ETAG_SKIP)
            or not resp.headers.get("content-type", "").startswith("application/json")):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    import hashlib
    tag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    headers["ETag"] = tag
    from fastapi import Response
    inm = request.headers.get("if-none-match", "")
    if tag in [t.strip() for t in inm.split(",")]:
        return Response(status_code=304, headers={k: v for k, v in headers.items() if k.lower() != "content-type"})
    return Response(body, status_code=200, headers=headers, media_type="application/json")


def problem(status: int, title: str, detail: str = "") -> HTTPException:
    return HTTPException(status, {"title": title, "detail": detail})


def _start_problem(e: Exception) -> HTTPException:
    """409 for 'another check of this site isn't finished', naming it so the screen can offer Resume / Cancel."""
    from qc6 import services as sv
    if isinstance(e, sv.Busy):
        return HTTPException(409, {"title": "Another check of this site isn't finished", "detail": str(e),
                                   "busy_run": e.run_id, "busy_status": e.status})
    return problem(409, "This check can't start", str(e))


def _superseded_problem(e: Exception) -> HTTPException:
    """409 for a change to a superseded fix (Phase 3.3): names the fix and the fixes that replaced it."""
    return HTTPException(409, {"title": "This fix was replaced", "detail": str(e), "code": "FIX_SUPERSEDED",
                               "fix_id": e.fix_id, "successor_ids": e.successor_ids})


async def _refuse_superseded(pool, f) -> None:
    """Before any write, page fetch, model call or request to the site: refuse a superseded fix with the 409."""
    from qc6 import services as sv
    try:
        await sv.refuse_superseded(pool, f)
    except sv.Superseded as e:
        raise _superseded_problem(e)


def _code(title: str, status: int) -> str:
    """A stable machine code for a problem, from its title: "Run not found" -> RUN_NOT_FOUND."""
    c = re.sub(r"[^A-Z0-9]+", "_", (title or "").upper()).strip("_")[:60]
    return c or f"HTTP_{status}"


@app.exception_handler(HTTPException)
async def _http_exc(request: Request, exc: HTTPException):
    body = dict(exc.detail) if isinstance(exc.detail, dict) else {"title": str(exc.detail)}
    body.setdefault("status", exc.status_code)
    body.setdefault("code", _code(body.get("title", ""), exc.status_code))
    body["request_id"] = getattr(request.state, "request_id", None)
    return JSONResponse(body, status_code=exc.status_code, media_type="application/problem+json")


@app.exception_handler(fix_counts_mod.FixCountsMissing)
async def _fix_counts_missing(request: Request, exc: Exception):
    """Phase 3.4: a check from 3.4 onwards without the count record of a fix. All or nothing: no partial list or
    report, and never a substituted number."""
    rid = getattr(request.state, "request_id", None)
    logging.getLogger("qc6.api").error("request %s: %s", rid, exc)
    return JSONResponse({"title": "A count record is missing", "status": 500, "code": "FIX_COUNTS_MISSING",
                         "detail": str(exc), "run_id": exc.run_id, "fix_ids": exc.fix_ids, "request_id": rid},
                        status_code=500, media_type="application/problem+json")


# ------------------------------------------------------------------ database outages (qc6.connectivity)
# When the database stops answering, a request gets a 503 that says so (never a bare 500), the screens show a
# "connection lost" banner fed by /api/v2/system/connection, and checks in progress pause and resume by themselves.
_DB_SEEN: Dict[str, float] = {"trouble_at": 0.0, "probe_at": 0.0, "probe_ok": 1.0}


async def _db_outage(exc: Exception) -> bool:
    from qc6 import connectivity
    if connectivity.is_db_connection_error(exc):
        return True
    if not connectivity.maybe_db_connection_error(exc):
        return False
    try:
        return not await connectivity.db_usable(await asyncio.wait_for(get_pool(), 2), timeout=2, expire=False)
    except Exception:
        return True


def _database_unavailable(rid: Optional[str]) -> JSONResponse:
    import time as _t
    _DB_SEEN["trouble_at"] = _t.time()
    return JSONResponse({"title": "The database isn't answering", "status": 503, "code": "DATABASE_UNAVAILABLE",
                         "detail": "QC lost its connection to the database. Checks in progress are paused and carry on by "
                                   "themselves when it is back; nothing already saved is lost.",
                         "retry_after": 5, "request_id": rid},
                        status_code=503, headers={"Retry-After": "5"}, media_type="application/problem+json")


async def _db_error(request: Request, exc: Exception):
    """Database errors are answered here, by handlers keyed on their classes, not only by the catch-all below:
    Starlette re-raises whatever reaches the catch-all after sending its response, and the server then closes the
    connection, so a page (or script) reusing it got 'connection reset' on its next request during an outage (found
    in the real-app scenario E). Anything that isn't a lost database goes on to the catch-all, as before."""
    if await _db_outage(exc):
        rid = getattr(request.state, "request_id", None)
        logging.getLogger("qc6.api").warning("request %s: the database isn't answering (%s)", rid, type(exc).__name__)
        return _database_unavailable(rid)
    raise exc


def _register_db_error_handlers() -> None:
    import asyncpg
    from qc6 import connectivity
    for cls in (OSError, asyncio.TimeoutError, asyncpg.InterfaceError, asyncpg.PostgresError, connectivity.ConnectionLost):
        app.add_exception_handler(cls, _db_error)


_register_db_error_handlers()


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    rid = getattr(request.state, "request_id", None)
    if await _db_outage(exc):
        logging.getLogger("qc6.api").warning("request %s: the database isn't answering (%s)", rid, type(exc).__name__)
        return _database_unavailable(rid)
    logging.getLogger("qc6.api").error("request %s failed: %s", rid, traceback.format_exc())
    return JSONResponse({"title": "Something went wrong on the server", "status": 500, "code": "INTERNAL_ERROR",
                         "detail": f"Quote this reference if you report it: {rid}", "request_id": rid},
                        status_code=500, media_type="application/problem+json")


@app.middleware("http")
async def request_id(request: Request, call_next):
    """Every request gets an id (kept from X-Request-ID when a proxy sent a sane one), returned in the X-Request-ID
    header and in every problem body, and stamped on every log line written while it runs."""
    given = request.headers.get("x-request-id", "")
    rid = given if re.fullmatch(r"[A-Za-z0-9._:-]{8,64}", given) else uuid.uuid4().hex[:16]
    request.state.request_id = rid
    token = REQUEST_ID.set(rid)
    try:
        resp = await call_next(request)
    finally:
        REQUEST_ID.reset(token)
    resp.headers["X-Request-ID"] = rid
    return resp


# ------------------------------------------------------------------ identity
async def current_member(request: Request) -> Dict[str, Any]:
    from qc6 import auth
    pool = await get_pool()
    try:
        if auth.mode() == "local":
            from qc6 import local_auth
            mode, email = "local", await local_auth.member_for(pool, request.cookies.get(local_auth.COOKIE))
            if not email:
                raise problem(401, "Sign in first", "auth=local")
        else:
            mode, email = await auth.caller_email(dict(request.headers), request.client.host if request.client else None,
                                                  dict(request.query_params))
    except auth.AuthError as e:
        raise problem(e.status, e.title, e.detail)
    if email:
        m = await repo.get_member_by_email(pool, email)
        if m is None:
            raise problem(403, "You're signed in but not a member here", f"Ask whoever runs QC to add {email}.")
    elif mode == "dev":
        m = await repo.get_first_owner(pool)
        if m is None and not await repo.any_members(pool):
            # first start on this machine: create a workspace and its owner so the app opens straight to "Add a site"
            await services.create_workspace(pool, os.environ.get("QC6_WORKSPACE", "My workspace"),
                                            os.environ.get("QC6_OWNER_EMAIL", "owner@localhost"),
                                            os.environ.get("QC6_OWNER_NAME", "Owner"))
            m = await repo.get_first_owner(pool)
    else:
        m = None
    if m is None:
        raise problem(401, "Sign in first", "No workspace member matches this session.")
    return dict(m)


async def site_for(site_id: int, me: Dict[str, Any]) -> Dict[str, Any]:
    pool = await get_pool()
    s = await repo.get_sites_for_site_for(pool, site_id, me["workspace_id"])
    if s is None:
        raise problem(404, "Site not found")
    return dict(s)


def can_edit(me) -> None:
    if me["role"] not in ("owner", "editor"):
        raise problem(403, "Viewers can't change this", "Ask an owner to make you an editor.")


def public_site(s: Dict[str, Any]) -> Dict[str, Any]:
    from qc6.notify import mask
    out = {k: v for k, v in s.items() if k != "access_token"}
    st = dict(out.get("settings") or {})
    if st.get("staging"):
        from qc6.site_access import public_staging
        st["staging"] = public_staging(st["staging"])          # never the login itself, not even encrypted
    if st.get("login"):
        from qc6.form_login import public as public_login
        st["login"] = public_login(st["login"])
    if st.get("alerts"):
        al = dict(st["alerts"])
        for ch in ("slack", "teams"):
            if al.get(f"{ch}_webhook"):
                al[f"{ch}_webhook"] = mask(al[f"{ch}_webhook"])
        st["alerts"] = al
    for k in ("github_token", "jira_token"):
        if st.get(k):
            st[k] = "set"
    out["settings"] = st
    return out


def fix_out(f) -> Dict[str, Any]:
    d = dict(f)
    d.pop("fix_key", None)
    return d


async def fixes_with_counts(pool, rows) -> List[Dict[str, Any]]:
    """Phase 3.4: each fix with `counts`, the count evidence of the check that last counted it (fixes.last_seen_run):
    pages checked / found / counted, how it was counted and the projection basis; null for a check before 3.4
    ("Count method not recorded") and for a fix whose check was deleted ("Count method unavailable (check deleted)").
    `counts_status` says which: "recorded", "not_recorded" or "check_deleted" (Phase 3.4.1). pages_affected is
    unchanged. A check from 3.4 onwards without its record raises FixCountsMissing (HTTP 500 FIX_COUNTS_MISSING):
    nothing is shown in its place."""
    from qc6 import fix_counts
    got = await fix_counts.lookup(pool, [(r["last_seen_run"], r["id"]) for r in rows])
    out = []
    for r in rows:
        rec = got[(r["last_seen_run"], r["id"])]
        out.append({**fix_out(r), "counts": fix_counts.public(rec), "counts_status": fix_counts.status(rec)})
    return out


# ------------------------------------------------------------------ me / members
@app.get("/api/v2/me")
async def me_(me=Depends(current_member)):
    pool = await get_pool()
    ws = await repo.get_workspaces_for_me_(pool, me["workspace_id"])
    return {"member": {k: me[k] for k in ("id", "name", "email", "role")}, "workspace": dict(ws)}


@app.get("/api/v2/members")
async def members(me=Depends(current_member)):
    pool = await get_pool()
    rows = await repo.list_members_for_members(pool, me["workspace_id"])
    return {"members": [dict(r) for r in rows]}


# ------------------------------------------------------------------ sites
class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=4, max_length=500)
    settings: Dict[str, Any] = {}


SITE_SORTS = ("name", "host", "last_check", "created")


@app.get("/api/v2/sites")
async def sites(q: str = Query("", max_length=200), sort: str = Query("name"), me=Depends(current_member)):
    """Every site of the workspace with its latest score, last check, open problems and (WP-3) next scheduled check.
    q filters by host or name; sort is name (default, as before), host, last_check (newest first) or created."""
    if sort not in SITE_SORTS:
        raise problem(400, "Unknown sort", f"Use one of: {', '.join(SITE_SORTS)}.")
    pool = await get_pool()
    rows = await repo.list_sites_for_sites(pool, me["workspace_id"], q.strip(), sort)
    from qc6 import schedules as sched
    nexts: Dict[int, Any] = {}
    for r in await repo.list_schedules_for_sites(pool, me["workspace_id"]):
        at = sched.next_at(dict(r))
        if at is not None and (r["site_id"] not in nexts or at < nexts[r["site_id"]]):
            nexts[r["site_id"]] = at
    out = []
    for r in rows:
        d = public_site(dict(r))
        at = nexts.get(d["id"])
        d["next_check_at"] = at.isoformat() if at else None
        out.append(d)
    return {"sites": out}


@app.get("/api/v2/sites/duplicates")
async def site_duplicates(me=Depends(current_member)):
    """WP-3 (W3-3): sites that are one site by the www rule, created before it applied everywhere. Owners only; read
    only: QC never merges them by itself."""
    if me["role"] != "owner":
        raise problem(403, "Only owners can see this", "Ask an owner of this workspace.")
    from qc6 import site_identity as ident
    pool = await get_pool()
    return {"groups": await ident.duplicates(pool, me["workspace_id"])}


@app.post("/api/v2/sites", status_code=201)
async def create_site(body: SiteIn, me=Depends(current_member)):
    can_edit(me)
    pool = await get_pool()
    try:
        sid = await services.create_site(pool, me["workspace_id"], body.name, body.base_url, body.settings, me["id"])
    except services.NotAllowed as e:
        raise problem(400, "Check the address", str(e))
    except services.Duplicate as e:              # WP-3: www. and the bare host are one site; say which one exists
        raise HTTPException(409, {"title": "This site is already set up", "detail": str(e),
                                  "existing_site_id": e.site_id, "existing_host": e.host})
    return public_site(await site_for(sid, me))


@app.get("/api/v2/sites/{site_id}")
async def site(site_id: int, me=Depends(current_member)):
    return public_site(await site_for(site_id, me))


class SitePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    rate_rps: Optional[float] = Field(default=None, gt=0, le=200)
    visitors: Optional[int] = Field(default=None, ge=1, le=20)
    mobile_share: Optional[float] = Field(default=None, ge=0, le=1)
    consent: Optional[str] = None
    check_schedule: Optional[str] = Field(default=None, max_length=60)
    sitemap: Optional[str] = Field(default=None, max_length=500)
    alerts: Optional[Dict[str, Any]] = None
    tickets: Optional[Dict[str, Any]] = None
    preset: Optional[str] = None
    gsc_property: Optional[str] = Field(default=None, max_length=300)
    ga4_property_id: Optional[str] = Field(default=None, max_length=20)
    gsc_days: Optional[int] = Field(default=None, ge=7, le=480)
    brand_terms: Optional[List[str]] = Field(default=None, max_length=50)
    auto_inspect: Optional[bool] = None
    auto_inspect_limit: Optional[int] = Field(default=None, ge=0, le=2000)
    striking_min_impressions: Optional[int] = Field(default=None, ge=1, le=10_000_000)
    cannibal_min_impressions: Optional[int] = Field(default=None, ge=1, le=10_000_000)
    scope: Optional[Dict[str, List[str]]] = None
    staging: Optional[Dict[str, Any]] = None
    login: Optional[Dict[str, Any]] = None
    max_pages: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    spider: Optional[bool] = None                                     # follow internal links (Phase 1 native spider)
    max_depth: Optional[int] = Field(default=None, ge=0, le=100)      # deepest crawl depth fetched when spider is on
    read_timeout: Optional[float] = Field(default=None, ge=2, le=120)
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)
    custom_search: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=50)
    custom_extract: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=50)
    segments: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=50)
    custom_js: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=50)
    custom_js_scope: Optional[str] = None
    js_max_pages: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    wi_per_template: Optional[int] = Field(default=None, ge=0, le=50)   # WI-2: browser sample per page type (0: off)
    wi_urls: Optional[List[str]] = Field(default=None, max_length=200)  # WI-2: addresses always in the browser sample
    wi_phone: Optional[bool] = None                                     # WI-8: the browser sample also on a phone screen
    wi_screenshots: Optional[bool] = None                               # WI-8: keep screenshots (500 MB per check)
    content_quality: Optional[Dict[str, Any]] = None                    # qc6.content_quality: locale, allowlist, bands


@app.patch("/api/v2/sites/{site_id}")
async def patch_site(site_id: int, body: SitePatch, me=Depends(current_member)):
    can_edit(me)
    s = await site_for(site_id, me)
    st = dict(s["settings"] or {})
    if body.consent is not None and body.consent not in ("accept", "reject"):
        raise problem(400, "Cookie banner choice must be accept or reject")
    if body.check_schedule is not None:
        from qc6.scheduler import ScheduleError, parse as parse_schedule
        try:
            parse_schedule(body.check_schedule)
        except ScheduleError as e:
            raise problem(400, "Check the schedule", str(e))
    if body.alerts is not None:
        from qc6.notify import valid_webhook
        al = dict(st.get("alerts") or {})
        for ch in ("slack", "teams"):
            v = body.alerts.get(f"{ch}_webhook")
            if v is None or (isinstance(v, str) and "…" in v):
                continue                                   # unchanged (the API only ever shows a masked value)
            if v == "":
                al.pop(f"{ch}_webhook", None)
            elif not valid_webhook(ch, v):
                raise problem(400, f"That isn't a {ch.title()} incoming webhook address",
                              "Copy the webhook URL from the channel's Incoming Webhooks setting.")
            else:
                al[f"{ch}_webhook"] = v
        if "on" in body.alerts:
            al["on"] = [k for k in body.alerts["on"] if k in ("summary", "regressed", "journey_failed", "access")]
        st["alerts"] = al
    if body.custom_search is not None:
        from qc6.seo_checks import validate_custom
        try:
            st["custom_search"] = validate_custom(body.custom_search)
        except ValueError as e:
            raise problem(400, "Check the custom search", str(e))
    if body.custom_extract is not None:
        from qc6.extraction import ExtractError, validate as validate_extract
        try:
            st["custom_extract"] = validate_extract(body.custom_extract)
        except ExtractError as e:
            raise problem(400, "Check the custom extraction", str(e))
    if body.segments is not None:
        from qc6.site_checks import SegmentError, validate_segments
        try:
            st["segments"] = validate_segments(body.segments)
        except SegmentError as e:
            raise problem(400, "Check the segments", str(e))
    if body.custom_js is not None:
        from qc6.custom_js import SnippetError, validate as validate_js
        try:
            st["custom_js"] = validate_js(body.custom_js)
        except SnippetError as e:
            raise problem(400, "Check the JavaScript snippets", str(e))
    if body.custom_js_scope is not None:
        from qc6.custom_js import SCOPES
        if body.custom_js_scope not in SCOPES:
            raise problem(400, "Run snippets on the visited pages or on every page", "custom_js_scope is visits or all.")
        st["custom_js_scope"] = body.custom_js_scope
    if body.js_max_pages is not None:
        st["js_max_pages"] = body.js_max_pages
    if body.content_quality is not None:
        from qc6 import content_quality as CQ
        err = CQ.validate_settings(body.content_quality)
        if err:
            raise problem(400, "Check the content quality settings", err)
        st["content_quality"] = body.content_quality
    if body.wi_per_template is not None:
        st["wi_per_template"] = body.wi_per_template
    for k in ("wi_phone", "wi_screenshots"):
        if getattr(body, k) is not None:
            st[k] = bool(getattr(body, k))
    if body.wi_urls is not None:
        clean_urls = []
        for u in body.wi_urls:
            u = (u or "").strip()
            if not u:
                continue
            if not re.match(r"^https?://[^\s/]+", u) or len(u) > 2000:
                raise problem(400, "Check the component sample addresses", f"'{u[:80]}' isn't a full http(s) address.")
            if u not in clean_urls:
                clean_urls.append(u)
        st["wi_urls"] = clean_urls
    if body.tickets is not None:
        from qc6.tickets import clean_config
        try:
            st["tickets"] = clean_config({**(st.get("tickets") or {}), **body.tickets})
        except ValueError as e:
            raise problem(400, "Check the ticket settings", str(e))
    from qc6.site_access import AccessError, clean_scope, clean_staging
    try:
        if body.scope is not None:
            st["scope"] = clean_scope(body.scope)
        if body.staging is not None:
            stg = clean_staging(body.staging, st.get("staging"))
            if stg is None:
                st.pop("staging", None)
            else:
                st["staging"] = stg
    except AccessError as e:
        raise problem(400, "Check the crawl scope / staging access", str(e))
    if body.login is not None:
        from qc6 import form_login
        try:
            lg = form_login.clean(body.login, st.get("login"), s)
        except (form_login.LoginError, AccessError) as e:
            raise problem(400, "Check the login", str(e))
        if lg is None:
            st.pop("login", None)
        else:
            st["login"] = lg
    if body.gsc_property is not None:
        g = body.gsc_property.strip()
        if g and not (g.startswith("sc-domain:") or re.match(r"^https?://[^/\s]+/$", g)):
            raise problem(400, "Check the Search Console property",
                          'Use "sc-domain:example.com" for a domain property or the full address ending in / for a URL-prefix property.')
        st["gsc_property"] = g
    if body.ga4_property_id is not None:
        if body.ga4_property_id and not body.ga4_property_id.isdigit():
            raise problem(400, "The GA4 property id is a number", "Find it in GA4 under Admin, Property details.")
        st["ga4_property_id"] = body.ga4_property_id
    if body.brand_terms is not None:
        terms = []
        for t in body.brand_terms:
            t = (t or "").strip()
            if len(t) > 80:
                raise problem(400, "A brand term is too long", "Keep each term under 80 characters.")
            if t and t.lower() not in [x.lower() for x in terms]:
                terms.append(t)
        st["brand_terms"] = terms
    if body.auto_inspect_limit is not None:
        if body.auto_inspect_limit == 0:
            st.pop("auto_inspect_limit", None)             # 0: back to the server's default
        else:
            st["auto_inspect_limit"] = body.auto_inspect_limit
    for k in ("gsc_days", "auto_inspect", "striking_min_impressions", "cannibal_min_impressions"):
        v = getattr(body, k)
        if v is not None:
            st[k] = v
    if body.preset is not None:
        from qc6.presets import PRESETS
        if body.preset not in PRESETS:
            raise problem(400, "Pick one of the speed presets", ", ".join(PRESETS))
        st["preset"] = body.preset
        if body.rate_rps is None:                          # choosing a preset sets its speed
            st["rate_rps"] = PRESETS[body.preset]["target_rps"]
    for k in ("rate_rps", "visitors", "mobile_share", "consent", "check_schedule", "sitemap", "max_pages", "read_timeout", "max_retries",
              "spider", "max_depth"):
        v = getattr(body, k)
        if v is not None:
            st[k] = v
    pool = await get_pool()
    await repo.update_sites_for_patch_site(pool, site_id, st, body.name)
    await services.log(pool, me["workspace_id"], me["id"], "site.update", f"site:{site_id}",
                       {k: v for k, v in body.model_dump(exclude_none=True).items() if k not in ("alerts", "tickets", "staging", "login")}
                       | ({"staging": "changed"} if body.staging is not None else {})
                       | ({"login": "changed"} if body.login is not None else {}))
    return public_site(await site_for(site_id, me))


# ------------------------------------------------------------------ Website Intelligence (WI-1): definitions, plans
class WIComponents(BaseModel):
    components: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=100)
    text: Optional[str] = Field(default=None, max_length=256_000)     # YAML or JSON, instead of components


@app.get("/api/v2/wi/model")
async def wi_model(me=Depends(current_member)):
    """The component types, statuses, priorities and WI weights (no site data)."""
    from qc6.wi import components as WC, status as WS, weights as WW
    return {"types": WC.TYPES, "statuses": [{"key": k, "label": WS.LABEL[k], "meaning": WS.MEANING[k]} for k in WS.STATUSES],
            "expectations": list(WS.EXPECTATIONS), "views": list(WS.VIEWS), "priorities": list(WC.PRIORITIES),
            "default_priority": WC.DEFAULT_PRIORITY, "weights": WW.WEIGHTS, "weights_version": WW.VERSION}


@app.get("/api/v2/sites/{site_id}/wi/components")
async def wi_components(site_id: int, format: Optional[str] = None, me=Depends(current_member)):
    s = await site_for(site_id, me)
    comps = (s["settings"] or {}).get("components") or []
    if format in ("yaml", "json"):
        from qc6.wi.components import export
        return Response(export(comps, format), media_type="application/json" if format == "json" else "application/yaml",
                        headers={"Content-Disposition": f'attachment; filename="components-site-{site_id}.{format}"'})
    return {"components": comps}


@app.put("/api/v2/sites/{site_id}/wi/components")
async def wi_put_components(site_id: int, body: WIComponents, me=Depends(current_member)):
    """Replace the site's component definitions, from a list or from YAML / JSON text (validated; nothing kept on
    an error)."""
    can_edit(me)
    s = await site_for(site_id, me)
    from qc6.wi.components import ComponentError, parse_import, validate
    if (body.components is None) == (body.text is None):
        raise problem(400, "Send the components as a list or as YAML / JSON text", "Give one of components or text.")
    try:
        comps = validate(body.components) if body.components is not None else parse_import(body.text or "")
    except ComponentError as e:
        raise problem(400, "Check the components", str(e))
    st = dict(s["settings"] or {})
    st["components"] = comps
    pool = await get_pool()
    await repo.update_sites_for_patch_site(pool, site_id, st, None)
    await services.log(pool, me["workspace_id"], me["id"], "site.wi_components", f"site:{site_id}",
                       {"components": len(comps), "keys": [c["key"] for c in comps][:100]})
    return {"components": comps}


# ------------------------------------------------------------------ visual image QC: the site's placeholder images
class PlaceholderIn(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    category: Optional[str] = None
    status: Optional[str] = None
    enabled: Optional[bool] = None
    image_url: Optional[str] = Field(default=None, max_length=2000)
    sha256: Optional[str] = Field(default=None, max_length=64)
    dhash: Optional[str] = Field(default=None, max_length=16)
    threshold: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None


def _placeholder_out(r) -> Dict[str, Any]:
    d = dict(r)
    for k in ("created_at", "updated_at"):
        if d.get(k) is not None:
            d[k] = d[k].isoformat()
    return d


@app.get("/api/v2/sites/{site_id}/image-placeholders")
async def image_placeholders(site_id: int, me=Depends(current_member)):
    """The site's placeholder images: confirmed by a person, suggested by QC (a picture repeated as the main image of
    many pages; never confirmed by QC itself), or marked as not a placeholder."""
    await site_for(site_id, me)
    from qc6 import image_placeholders as IP
    pool = await get_pool()
    return {"entries": [_placeholder_out(r) for r in await IP.load_registry(pool, site_id)],
            "categories": list(IP.CATEGORIES), "statuses": list(IP.STATUSES), "can_edit": me["role"] in ("owner", "editor")}


@app.post("/api/v2/sites/{site_id}/image-placeholders")
async def image_placeholder_add(site_id: int, body: PlaceholderIn, me=Depends(current_member)):
    """Add a placeholder image by its address, sha256 or dhash. Given only an address, its fingerprint comes from the
    site's latest check that read that image (nothing is downloaded here)."""
    can_edit(me)
    await site_for(site_id, me)
    from qc6 import image_placeholders as IP
    try:
        v = IP.clean(body.model_dump(exclude_none=True))
    except (IP.RegistryError, ValueError) as e:
        raise problem(400, "Check the placeholder", str(e))
    pool = await get_pool()
    if v.get("image_url") and not (v.get("sha256") or v.get("dhash")):
        run = await pool.fetchval("SELECT max(id) FROM runs WHERE site_id = $1 AND kind = 'coverage' AND status = 'completed'",
                                  site_id)
        f = await anyio.to_thread.run_sync(IP.facts_from_check, run, v["image_url"]) if run else None
        if f and f.get("sha256"):
            v.setdefault("sha256", f["sha256"])
            if f.get("dhash"):
                v.setdefault("dhash", f["dhash"])
            for k in ("width", "height"):
                if f.get(k):
                    v.setdefault(k, f[k])
    dup = await pool.fetchval(
        "SELECT id FROM image_placeholders WHERE site_id = $1 AND (sha256 = $2 OR image_url = $3 OR (dhash = $4 AND $5)) "
        "ORDER BY id LIMIT 1", site_id, v.get("sha256"), v.get("image_url"), v.get("dhash"), IP.detailed(v.get("dhash")))
    if dup:
        raise problem(409, "This picture is already in the list", f"Change entry {dup} instead.")
    cols = ["site_id", "created_by", "updated_by", *v.keys()]
    vals = [site_id, me["id"], me["id"], *v.values()]
    row = await pool.fetchrow(f"INSERT INTO image_placeholders ({', '.join(cols)}) VALUES "
                              f"({', '.join(f'${i}' for i in range(1, len(vals) + 1))}) RETURNING {', '.join(IP.COLS)}", *vals)
    await services.log(pool, me["workspace_id"], me["id"], "site.image_placeholder_add", f"site:{site_id}",
                       {"id": row["id"], "status": row["status"], "has_sha256": bool(row["sha256"]), "has_dhash": bool(row["dhash"])})
    return _placeholder_out(row)


@app.patch("/api/v2/sites/{site_id}/image-placeholders/{entry_id}")
async def image_placeholder_edit(site_id: int, entry_id: int, body: PlaceholderIn, me=Depends(current_member)):
    """Confirm a suggestion, mark a picture as not a placeholder, rename, recategorise, change the threshold or turn an
    entry off. Only a person changes an entry's status."""
    can_edit(me)
    await site_for(site_id, me)
    from qc6 import image_placeholders as IP
    try:
        v = IP.clean(body.model_dump(exclude_none=True), partial=True)
    except (IP.RegistryError, ValueError) as e:
        raise problem(400, "Check the placeholder", str(e))
    if not v:
        raise problem(400, "Nothing to change")
    pool = await get_pool()
    sets = ", ".join(f"{k} = ${i}" for i, k in enumerate(v, start=3))
    n = len(v) + 3
    row = await pool.fetchrow(f"UPDATE image_placeholders SET {sets}, updated_by = ${n}, updated_at = now() "
                              f"WHERE id = $1 AND site_id = $2 RETURNING {', '.join(IP.COLS)}",
                              entry_id, site_id, *v.values(), me["id"])
    if row is None:
        raise problem(404, "Placeholder entry not found")
    await services.log(pool, me["workspace_id"], me["id"], "site.image_placeholder_edit", f"site:{site_id}",
                       {"id": entry_id, "changed": sorted(v)})
    return _placeholder_out(row)


@app.delete("/api/v2/sites/{site_id}/image-placeholders/{entry_id}")
async def image_placeholder_delete(site_id: int, entry_id: int, me=Depends(current_member)):
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    got = await pool.fetchval("DELETE FROM image_placeholders WHERE id = $1 AND site_id = $2 RETURNING id", entry_id, site_id)
    if got is None:
        raise problem(404, "Placeholder entry not found")
    await services.log(pool, me["workspace_id"], me["id"], "site.image_placeholder_delete", f"site:{site_id}", {"id": entry_id})
    return {"deleted": entry_id}


# ------------------------------------------------------------------ Image QC: one summary, and a person's review per image
class ImageReviewIn(BaseModel):
    decision: str = Field(max_length=20)
    note: Optional[str] = Field(default="", max_length=2000)


class ImageReviewManyIn(ImageReviewIn):
    fix_ids: List[int] = Field(min_length=1, max_length=200)


async def _image_qc_run(pool, site_id: int, run: Optional[int]) -> Optional[int]:
    if run is not None:
        ok = await pool.fetchval("SELECT 1 FROM runs WHERE id = $1 AND site_id = $2", run, site_id)
        if not ok:
            raise problem(404, "Check not found")
        return run
    return await pool.fetchval("""SELECT r.id FROM runs r WHERE r.site_id = $1 AND r.status = 'completed'
                                  AND r.kind IN ('coverage', 'full', 'visit') ORDER BY r.id DESC LIMIT 1""", site_id)


@app.get("/api/v2/sites/{site_id}/image-qc")
async def image_qc_summary(site_id: int, run: Optional[int] = None, rule: str = Query("", max_length=40),
                           verdict: str = Query("", pattern="^(|confirmed|needs_review)$"),
                           decision: str = Query("", pattern="^(|none|confirmed|false_positive|intentional|needs_review|resolved)$"),
                           me=Depends(current_member)):
    """A check's image problems (latest completed check by default): per rule, confirmed by QC and needs manual review
    counted separately, a person's decisions beside them, and each image problem (filtered by rule, verdict, decision)."""
    await site_for(site_id, me)
    from qc6 import image_review as IRV
    pool = await get_pool()
    run_id = await _image_qc_run(pool, site_id, run)
    if run_id is None:
        return {"run_id": None, "rules": [], "totals": None, "items": [], "items_total": 0, "decisions": list(IRV.DECISIONS),
                "can_edit": me["role"] in ("owner", "editor")}
    s = await IRV.summary(pool, site_id, run_id, items=True)
    items = IRV.filter_items(s["items"], rule, verdict, decision)
    rs = await pool.fetchval("SELECT summary FROM runs WHERE id = $1", run_id)
    notes = IRV.check_notes(json.loads(rs) if isinstance(rs, str) else rs)
    return {**s, "items": items, "items_shown": len(items), "headline": IRV.headline(s), "decisions": list(IRV.DECISIONS),
            "can_edit": me["role"] in ("owner", "editor"), "notes": notes}


@app.post("/api/v2/sites/{site_id}/image-qc/{fix_id}/review")
async def image_qc_review(site_id: int, fix_id: int, body: ImageReviewIn, me=Depends(current_member)):
    """A person's decision on an image problem: confirmed, false positive, intentional, needs review or resolved. It is
    kept for the picture (by content where known) across checks; the fix moves as qc6.image_review describes."""
    can_edit(me)
    await site_for(site_id, me)
    from qc6 import image_review as IRV
    pool = await get_pool()
    try:
        out = await IRV.decide(pool, site_id, me["id"], fix_id, body.decision, body.note or "")
    except IRV.ReviewError as e:
        raise problem(400, "Check the review", str(e))
    except KeyError:
        raise problem(404, "Image problem not found")
    await services.log(pool, me["workspace_id"], me["id"], "site.image_review", f"site:{site_id}",
                       {"fix_id": fix_id, "rule": out["rule"], "decision": out["decision"], "moved": len(out["fixes_moved"])})
    return out


@app.post("/api/v2/sites/{site_id}/image-qc/reviews")
async def image_qc_review_many(site_id: int, body: ImageReviewManyIn, me=Depends(current_member)):
    """The same decision for many image problems at once (at most 200), in one transaction. Each picture is decided
    once; an id that isn't an image problem of this site is refused and listed, the rest go ahead."""
    can_edit(me)
    await site_for(site_id, me)
    from qc6 import image_review as IRV
    pool = await get_pool()
    try:
        out = await IRV.decide_many(pool, site_id, me["id"], body.fix_ids, body.decision, body.note or "")
    except IRV.ReviewError as e:
        raise problem(400, "Check the review", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "site.image_review", f"site:{site_id}",
                       {"fix_ids": len(body.fix_ids), "images": len(out["images"]), "refused": len(out["refused"]),
                        "decision": out["decision"], "moved": len(out["fixes_moved"])})
    return out


async def _wi_run(pool, site_id: int, run: Optional[int]) -> Optional[int]:
    if run is not None:
        ok = await pool.fetchval("SELECT 1 FROM wi_observations WHERE run_id = $1 AND site_id = $2 LIMIT 1", run, site_id)
        if not ok:
            raise problem(404, "That check has no component results")
        return run
    return await pool.fetchval("SELECT max(run_id) FROM wi_observations WHERE site_id = $1", site_id)


@app.get("/api/v2/sites/{site_id}/wi/status")
async def wi_status(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """Per component: how many pages are in each status (one status per page), how many were opened in the
    browser, found only after scripts ran, or found but not shown; and the WI components score (qc6.wi.weights)."""
    s = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    from qc6.wi import status as WS, weights as WW
    from qc6.wi.observe import enabled
    defs = {c["key"]: c for c in enabled(s["settings"])}
    if rid is None:
        return {"run_id": None, "components": [], "score": WW.score({})}
    rows = await pool.fetch(
        """SELECT component_key, status, count(*) AS pages,
                  count(*) FILTER (WHERE (evidence->>'sampled')::boolean) AS sampled,
                  count(*) FILTER (WHERE (evidence->>'client_only')::boolean) AS client_only,
                  count(*) FILTER (WHERE (evidence->>'hidden')::boolean) AS hidden
           FROM wi_observations WHERE run_id = $1 AND site_id = $2 AND view = 'ssr'
           GROUP BY component_key, status""", rid, site_id)
    phone: Dict[str, Dict[str, int]] = {}             # WI-8: the sample pages read on a phone, one status per page
    for r in await pool.fetch("""SELECT component_key, status, count(*) AS n FROM wi_observations
                                 WHERE run_id = $1 AND site_id = $2 AND device = 'mobile' AND view = 'hydrated'
                                 GROUP BY 1, 2""", rid, site_id):
        phone.setdefault(r["component_key"], {})[r["status"]] = r["n"]
    by: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        d = by.setdefault(r["component_key"], {"key": r["component_key"], "counts": {k: 0 for k in WS.STATUSES},
                                               "pages": 0, "sampled": 0, "client_only": 0, "hidden": 0})
        d["counts"][r["status"]] += r["pages"]
        for k in ("pages", "sampled", "client_only", "hidden"):
            d[k] += r[k]
    out = []
    for key, d in by.items():
        c = defs.get(key) or {}
        out.append({**d, "label": c.get("label", key), "type": c.get("type"), "expectation": c.get("expectation"),
                    "priority": c.get("priority"), "owner_team": c.get("owner_team"), "defined": key in defs,
                    "phone": phone.get(key)})
    statuses = (st for d in by.values() for st, n in d["counts"].items() for _ in range(n))
    return {"run_id": rid, "components": sorted(out, key=lambda x: x["key"]),
            "score": WW.score({"components": statuses})}


@app.get("/api/v2/sites/{site_id}/wi/observations")
async def wi_observations(site_id: int, component: str, run: Optional[int] = None, status: Optional[str] = None,
                          offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), me=Depends(current_member)):
    """One component's pages: status, each view (found or not, None when not observed), short value and evidence."""
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    from qc6.wi import status as WS
    if status is not None and status not in WS.STATUSES:
        raise problem(400, "Unknown status", ", ".join(WS.STATUSES))
    if rid is None:
        return {"run_id": None, "total": 0, "pages": []}
    total = await pool.fetchval("SELECT count(*) FROM wi_observations WHERE run_id = $1 AND site_id = $2 AND "
                                "component_key = $3 AND view = 'ssr' AND ($4::text IS NULL OR status = $4)",
                                rid, site_id, component, status)
    urls = [r["page_url"] for r in await pool.fetch(
        "SELECT page_url FROM wi_observations WHERE run_id = $1 AND site_id = $2 AND component_key = $3 AND view = 'ssr' "
        "AND ($4::text IS NULL OR status = $4) ORDER BY page_url OFFSET $5 LIMIT $6",
        rid, site_id, component, status, offset, limit)]
    rows = await pool.fetch("SELECT page_url, device, view, found, status, value, evidence FROM wi_observations WHERE run_id = $1 "
                            "AND site_id = $2 AND component_key = $3 AND page_url = ANY($4::text[])", rid, site_id, component, urls)
    pages: Dict[str, Dict[str, Any]] = {u: {"url": u, "views": {v: None for v in WS.VIEWS}} for u in urls}
    for r in rows:
        p = pages[r["page_url"]]
        if r["device"] == "mobile":                    # WI-8: the same page read on a phone
            ph = p.setdefault("phone", {"views": {v: None for v in WS.VIEWS if v != "ssr"}})
            ph["views"][r["view"]] = r["found"]
            if r["view"] == "hydrated":
                ph.update(status=r["status"], label=WS.LABEL[r["status"]], evidence=r["evidence"],
                          text=(r["value"] or {}).get("text"))
            continue
        p["views"][r["view"]] = r["found"]
        if r["view"] == "ssr":
            p["status"], p["label"] = r["status"], WS.LABEL[r["status"]]
            p["evidence"] = r["evidence"]
            p["ssr_text"] = (r["value"] or {}).get("text")
        elif r["view"] == "hydrated":
            p["browser_text"] = (r["value"] or {}).get("text")
    return {"run_id": rid, "total": total, "pages": [pages[u] for u in urls]}


@app.get("/api/v2/sites/{site_id}/wi/api")
async def wi_api(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """The page API calls the site's components depend on, as observed on the browser sample (observe only): per
    component and endpoint, calls by outcome, time taken, and which allowlisted fields came back or were missing."""
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    if rid is None:
        return {"run_id": None, "endpoints": []}
    rows = await pool.fetch("SELECT page_url, component_key, method, endpoint, status, ms, outcome, fields FROM wi_api_calls "
                            "WHERE run_id = $1 ORDER BY component_key, endpoint, page_url", rid)
    from qc6.wi.capture import OUTCOMES
    by: Dict[Any, Dict[str, Any]] = {}
    for r in rows:
        d = by.setdefault((r["component_key"], r["method"], r["endpoint"]), {
            "component": r["component_key"], "method": r["method"], "endpoint": r["endpoint"], "calls": 0,
            "pages": set(), "outcomes": {o: 0 for o in OUTCOMES}, "statuses": {}, "ms": [], "fields_seen": {},
            "fields_missing": {}, "example": None})
        d["calls"] += 1
        d["pages"].add(r["page_url"])
        d["outcomes"][r["outcome"]] = d["outcomes"].get(r["outcome"], 0) + 1
        d["statuses"][str(r["status"])] = d["statuses"].get(str(r["status"]), 0) + 1
        if r["ms"] is not None:
            d["ms"].append(r["ms"])
        f = r["fields"] or {}
        for k in f:
            if not k.startswith("_"):
                d["fields_seen"][k] = d["fields_seen"].get(k, 0) + 1
        for k in f.get("_missing") or []:
            d["fields_missing"][k] = d["fields_missing"].get(k, 0) + 1
        if d["example"] is None and r["outcome"] == "ok":
            d["example"] = {"page_url": r["page_url"], "fields": {k: v for k, v in f.items() if not k.startswith("_")}}
    out = []
    for d in by.values():
        ms = sorted(d.pop("ms"))
        out.append({**d, "pages": len(d["pages"]), "ms_median": ms[len(ms) // 2] if ms else None,
                    "ms_max": ms[-1] if ms else None})
    return {"run_id": rid, "endpoints": out}


@app.get("/api/v2/sites/{site_id}/wi/analytics")
async def wi_analytics(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """The dataLayer on the browser sample: on how many pages it was present, and which event names and keys were
    pushed (names only, never values)."""
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    if rid is None:
        return {"run_id": None, "pages": 0}
    rows = await pool.fetch("SELECT url, facts->'wi_browser'->'datalayer' AS dl FROM pages WHERE run_id = $1 "
                            "AND facts->'wi_browser' ? 'datalayer'", rid)
    events: Dict[str, int] = {}
    keys: Dict[str, int] = {}
    present = 0
    missing = []
    for r in rows:
        dl = r["dl"] or {}
        if dl.get("present"):
            present += 1
        else:
            missing.append(r["url"])
        for e in dl.get("events") or []:
            events[e] = events.get(e, 0) + 1
        for k in dl.get("keys") or []:
            keys[k] = keys.get(k, 0) + 1
    return {"run_id": rid, "pages": len(rows), "with_datalayer": present, "without_datalayer": missing[:200],
            "events": dict(sorted(events.items(), key=lambda kv: (-kv[1], kv[0]))),
            "keys": dict(sorted(keys.items(), key=lambda kv: (-kv[1], kv[0])))}


@app.get("/api/v2/sites/{site_id}/wi/pricing")
async def wi_pricing(site_id: int, run: Optional[int] = None, offset: int = Query(0, ge=0),
                     limit: int = Query(100, ge=1, le=500), me=Depends(current_member)):
    """Price / EMI components: per page, the amount each source shows (server HTML, page after scripts, JSON-LD
    Offer, page API) and whether they agree. Pages with fewer than two readable sources are 'not compared'."""
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    if rid is None:
        return {"run_id": None, "components": {}, "mismatches": [], "total_mismatches": 0}
    rows = await pool.fetch("""SELECT component_key, (evidence->'prices'->>'consistent') AS c, count(*) AS n
                               FROM wi_observations WHERE run_id = $1 AND site_id = $2 AND view = 'ssr'
                                 AND evidence ? 'prices' GROUP BY 1, 2""", rid, site_id)
    comps: Dict[str, Dict[str, int]] = {}
    for r in rows:
        d = comps.setdefault(r["component_key"], {"consistent": 0, "mismatch": 0, "not_compared": 0})
        d["consistent" if r["c"] == "true" else "mismatch" if r["c"] == "false" else "not_compared"] += r["n"]
    total = sum(d["mismatch"] for d in comps.values())
    mm = await pool.fetch("""SELECT component_key, page_url, evidence->'prices' AS prices FROM wi_observations
                             WHERE run_id = $1 AND site_id = $2 AND view = 'ssr'
                               AND evidence->'prices'->>'consistent' = 'false'
                             ORDER BY component_key, page_url OFFSET $3 LIMIT $4""", rid, site_id, offset, limit)
    from qc6.wi.pricing import LABEL
    return {"run_id": rid, "components": comps, "total_mismatches": total, "sources": LABEL,
            "mismatches": [{"component": r["component_key"], "url": r["page_url"], **(r["prices"] or {})} for r in mm]}


@app.get("/api/v2/sites/{site_id}/wi/finance")
async def wi_finance(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """Finance components: the auto-lead flag per page (YES / NO from the configured signal, UNKNOWN otherwise:
    never inferred) and the plans the page's API returned."""
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    if rid is None:
        return {"run_id": None, "components": []}
    rows = await pool.fetch("""SELECT component_key, page_url, evidence FROM wi_observations
                               WHERE run_id = $1 AND site_id = $2 AND view = 'ssr' AND evidence ? 'auto_lead'
                               ORDER BY component_key, page_url""", rid, site_id)
    by: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        ev = r["evidence"] or {}
        d = by.setdefault(r["component_key"], {"component": r["component_key"], "auto_lead": {"YES": 0, "NO": 0, "UNKNOWN": 0},
                                               "unknown_why": {}, "pages_with_plans": 0, "pages": []})
        d["auto_lead"][ev["auto_lead"]] += 1
        if ev.get("auto_lead_why"):
            d["unknown_why"][ev["auto_lead_why"]] = d["unknown_why"].get(ev["auto_lead_why"], 0) + 1
        if ev.get("plans"):
            d["pages_with_plans"] += 1
        if len(d["pages"]) < 200:
            d["pages"].append({"url": r["page_url"], "auto_lead": ev["auto_lead"], "plans": ev.get("plans")})
    return {"run_id": rid, "components": list(by.values())}


@app.get("/api/v2/sites/{site_id}/wi/data")
async def wi_data(site_id: int, run: Optional[int] = None, problems_only: bool = True, component: Optional[str] = None,
                  offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), me=Depends(current_member)):
    """WI-9: the values read inside components (price, EMI amount, tenure, rate...) and the checks on them. Per
    component: pages read, pages each value was read on, check results (ok / mismatch / not checked, per plan) and
    pages with a problem; then the pages (by default only those with a problem), with every value and where it was
    read. An expected EMI is calculated for the check from values the page showed, and labelled so."""
    from qc6.wi import fields as WFD
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _wi_run(pool, site_id, run)
    empty = {"run_id": rid, "components": [], "pages": [], "total_pages": 0,
             "labels": {n: WFD.label(n) for n in WFD.KNOWN}, "sources": WFD.VIEW_LABEL}
    if rid is None:
        return empty
    base = "FROM wi_observations WHERE run_id = $1 AND site_id = $2 AND view = 'ssr' AND evidence ? 'data'"
    head = await pool.fetch(f"""SELECT component_key, count(*) AS pages,
                                       count(*) FILTER (WHERE jsonb_array_length(evidence->'data'->'problems') > 0) AS mismatch,
                                       count(*) FILTER (WHERE jsonb_array_length(evidence->'data'->'missing') > 0) AS missing,
                                       bool_or((evidence->'data'->>'auto')::boolean) AS auto
                                {base} GROUP BY 1 ORDER BY 1""", rid, site_id)
    if not head:
        return empty
    got = await pool.fetch(f"""SELECT component_key, k AS field, count(DISTINCT page_url) AS n
                               {base.replace('FROM wi_observations', 'FROM wi_observations, jsonb_array_elements(evidence->'
                                                                    "'data'->'plans') p, jsonb_object_keys(p->'fields') k")}
                               GROUP BY 1, 2""", rid, site_id)
    chk = await pool.fetch(f"""SELECT component_key, c->>'check' AS chk, c->>'result' AS res, count(*) AS n
                               {base.replace('FROM wi_observations', 'FROM wi_observations, jsonb_array_elements(evidence->'
                                                                    "'data'->'plans') p, jsonb_array_elements(p->'checks') c")}
                               GROUP BY 1, 2, 3""", rid, site_id)
    comps = {r["component_key"]: {"component": r["component_key"], "pages": r["pages"], "auto": bool(r["auto"]),
                                  "pages_with_mismatch": r["mismatch"], "pages_missing_values": r["missing"],
                                  "values_read": {}, "checks": {}} for r in head}
    for r in got:
        comps[r["component_key"]]["values_read"][r["field"]] = r["n"]
    for r in chk:
        d = comps[r["component_key"]]["checks"].setdefault(r["chk"], {"ok": 0, "mismatch": 0, "not_checked": 0})
        d[r["res"]] = d.get(r["res"], 0) + r["n"]
    where = base + (" AND (jsonb_array_length(evidence->'data'->'problems') > 0 OR "
                    "jsonb_array_length(evidence->'data'->'missing') > 0)" if problems_only else "") + \
        (" AND component_key = $3" if component else "")
    args = [rid, site_id] + ([component] if component else [])
    total = await pool.fetchval(f"SELECT count(*) {where}", *args)
    rows = await pool.fetch(f"""SELECT component_key, page_url, status, evidence->'data' AS data {where}
                                ORDER BY component_key, page_url OFFSET ${len(args) + 1} LIMIT ${len(args) + 2}""",
                            *args, offset, limit)
    return {**empty, "components": list(comps.values()), "total_pages": total,
            "pages": [{"component": r["component_key"], "url": r["page_url"], "status": r["status"],
                       "summary": WFD.summary_line(r["data"] or {}), **(r["data"] or {})} for r in rows]}


class WIPlan(BaseModel):
    priority: Optional[str] = Field(default=None, max_length=20)
    owner_team: Optional[str] = Field(default=None, max_length=60)
    sprint: Optional[str] = Field(default=None, max_length=40)
    effort: Optional[str] = Field(default=None, max_length=20)
    verification_gate: Optional[str] = Field(default=None, max_length=300)


@app.get("/api/v2/fixes/{fix_id}/plan")
async def wi_get_plan(fix_id: int, me=Depends(current_member)):
    pool = await get_pool()
    if not await repo.value_fixes_for_patch_fix(pool, fix_id, me["workspace_id"]):
        raise problem(404, "Fix not found")
    from qc6.wi import plans
    return await plans.get(pool, fix_id)


@app.put("/api/v2/fixes/{fix_id}/plan")
async def wi_put_plan(fix_id: int, body: WIPlan, me=Depends(current_member)):
    """Planning fields for a fix (priority, owner team, sprint, effort, verification gate). Only the fields sent
    change; an empty value clears one. The fix itself (status, severity, identity, score) is not touched."""
    can_edit(me)
    pool = await get_pool()
    if not await repo.value_fixes_for_patch_fix(pool, fix_id, me["workspace_id"]):
        raise problem(404, "Fix not found")
    from qc6.wi import plans
    try:
        values = plans.clean(body.model_dump(exclude_unset=True))
    except plans.PlanError as e:
        raise problem(400, "Check the plan", str(e))
    out = await plans.put(pool, fix_id, values, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "fix.plan", f"fix:{fix_id}", values)
    return out


@app.post("/api/v2/sites/{site_id}/login-test")
async def test_login(site_id: int, me=Depends(current_member)):
    """Sign in with the saved login form details, the way a check would, and say whether it worked."""
    can_edit(me)
    s = await site_for(site_id, me)
    from qc6 import form_login
    try:
        cookie = await form_login.sign_in(dict(s))
    except form_login.LoginError as e:
        raise problem(400, "Signing in didn't work", str(e))
    return {"ok": True, "cookies": len([x for x in cookie.split("; ") if x])}


@app.post("/api/v2/sites/{site_id}/alerts/test")
async def test_alert(site_id: int, me=Depends(current_member)):
    can_edit(me)
    s = await site_for(site_id, me)
    from qc6 import notify
    cfg = (s["settings"] or {}).get("alerts") or {}
    sent = []
    for ch in ("slack", "teams"):
        url = cfg.get(f"{ch}_webhook")
        if url and notify.valid_webhook(ch, url):
            try:
                status = await notify._post(ch, url, f"{s['name']}: test alert from QC", ["If you can read this, alerts work."])
                sent.append({"channel": ch, "ok": 200 <= status < 300, "status": status})
            except httpx.HTTPError as e:
                sent.append({"channel": ch, "ok": False, "error": type(e).__name__})
    if not sent:
        raise problem(400, "No alert channel set", "Add a Slack or Teams webhook first.")
    await services.log(await get_pool(), me["workspace_id"], me["id"], "alerts.test", f"site:{site_id}",
                       {"sent": [x["channel"] for x in sent]})
    return {"sent": sent}


class RecordingIn(BaseModel):
    code: str = Field(min_length=10, max_length=50_000)
    name: str = Field(min_length=1, max_length=120)
    device: str = "desktop"


@app.post("/api/v2/sites/{site_id}/journeys/convert")
async def convert_recording(site_id: int, body: RecordingIn, me=Depends(current_member)):
    await site_for(site_id, me)
    from qc6.recorder import convert
    from qc6.workers.journey import SpecError
    try:
        return convert(body.code, body.name, body.device)
    except SpecError as e:
        raise problem(400, "The recording couldn't be turned into a journey", str(e))


# ------------------------------------------------------------------ today
_RUN_SEED_LISTS = ("_urls", "_sm_idx")    # the seed list and each seed's sitemap number: one entry per page


def _client_run(row) -> Dict[str, Any]:
    """A check as the screens get it: the whole row, without the two per-page lists the worker keeps in its options
    (_RUN_SEED_LISTS). They stay in the database for the worker and a resume; on a 10K check they are ~360 KB, sent
    again on every poll of the check screen and every visit to Today, and no screen reads them."""
    run = dict(row)
    if isinstance(run.get("options"), dict):
        run["options"] = {k: v for k, v in run["options"].items() if k not in _RUN_SEED_LISTS}
        sm = run["options"].get("_sitemap_audit")
        if isinstance(sm, dict) and "details" in sm:    # per-file details (up to ~50 KB): no screen reads them; counts stay
            run["options"]["_sitemap_audit"] = {k: v for k, v in sm.items() if k != "details"}
    return run


def _ago_sentence(run) -> str:
    if not run:
        return "No checks yet."
    s = run["summary"] or {}
    parts = []
    if s.get("pages"):
        parts.append(f"Checked {R.format_count(int(s['pages']))} pages")
    if s.get("visited"):
        parts.append(f"visited {R.format_count(int(s['visited']))} of them in a real browser")
    if s.get("journeys"):
        parts.append(f"walked {s['journeys']} journey{'s' if s['journeys'] != 1 else ''}")
    return (", ".join(parts) + ".") if parts else "The last check finished."


@app.get("/api/v2/sites/{site_id}/today")
async def today(site_id: int, me=Depends(current_member)):
    s = await site_for(site_id, me)
    pool = await get_pool()
    last = await repo.get_runs_for_today(pool, site_id)
    done = await repo.get_last_completed_run(pool, site_id)
    cards: List[Dict[str, Any]] = []
    for f in await repo.list_fixes_for_today(pool, site_id):
        cards.append({"kind": "regressed", "fix_id": f["id"], "title": f["title"], "text": "It was fixed and verified before; the last check found it again.",
                      "action": "Open fix"})
    for j in await repo.list_journeys_for_today(pool, site_id):
        cards.append({"kind": "journey", "journey_run_id": j["id"], "title": f"\"{j['name']}\" fails", "text": j["failure_text"] or "",
                      "action": "See the step"})
    hb = await repo.get_host_budget_for_today(pool, s["primary_host"])
    if hb:
        cards.append({"kind": "access", "title": f"{s['primary_host']} paused our visitors", "text": hb["pause_reason"],
                      "action": "Copy the rule"})
    for f in await repo.list_unassigned_open_fixes(pool, site_id):
        cards.append({"kind": "unassigned", "fix_id": f["id"], "title": f["title"], "text": "Nobody owns this yet.", "action": "Assign"})
    scores = await repo.list_score_snapshots_for_today(pool, site_id)
    counts = await repo.get_fixes_for_today(pool, site_id)
    first = me["name"].split()[0] if me["name"] else ""
    n = len(cards[:5])
    if last and last["status"] in ("running", "queued"):
        lede = "A check is running now. You can watch it live."
    elif done:
        lede = (f"The last check finished {done['finished_at']:%d %b at %H:%M}. " +
                (f"{n} thing{'s' if n != 1 else ''} need{'s' if n == 1 else ''} you." if n else "Nothing needs you right now."))
    else:
        lede = "Run the first check to see how the site is doing."
    sev = {r["severity"]: r["n"] for r in await repo.count_open_fixes_by_severity(pool, site_id)}
    jr = await repo.get_journeys_for_today(pool, site_id)
    flow_runs = await repo.list_runs_for_today(pool, site_id)
    ev = {(r["run_id"], r["kind"]): r["n"] for r in await repo.list_fix_events_for_today(pool, site_id, [r["id"] for r in flow_runs])}
    flow = [{"run_id": r["id"], "at": r["finished_at"], "new": ev.get((r["id"], "found"), 0), "verified": ev.get((r["id"], "verified"), 0),
             "regressed": ev.get((r["id"], "regressed"), 0)} for r in reversed(flow_runs)]
    summ = (done["summary"] if done else None) or {}
    kpis = {"open_by_severity": {k: sev.get(k, 0) for k in ("critical", "high", "medium", "low")},
            "pages": summ.get("pages"), "visited": summ.get("visited"),
            "journeys": {"total": jr["total"], "passed": jr["passed"]} if jr else {"total": 0, "passed": 0},
            "score_change": round(scores[0]["score"] - scores[1]["score"], 1) if len(scores) > 1 else None}
    return {"greeting": f"Hello, {first}" if first else "Hello", "lede": lede, "cards": cards[:5], "kpis": kpis, "flow": flow,
            "score": scores[0]["score"] if scores else None,
            "trend": [{"score": r["score"], "at": r["created_at"]} for r in reversed(scores)],
            "checked": _ago_sentence(done), "last_run": _client_run(last) if last else None, "fixes": dict(counts),
            "site": public_site(s)}


@app.get("/api/v2/sites/{site_id}/insights")
async def insights(site_id: int, runs: int = Query(12, ge=2, le=60), me=Depends(current_member)):
    from qc6.insights import site_insights
    await site_for(site_id, me)
    return await site_insights(await get_pool(), site_id, runs)


@app.get("/api/v2/sites/{site_id}/presets")
async def presets(site_id: int, me=Depends(current_member)):
    """V5 speed presets with how long the page check would take for this site (from its last check's size)."""
    from qc6.presets import DEFAULT_PRESET, PRESETS, estimate
    s = await site_for(site_id, me)
    pool = await get_pool()
    pages = await repo.value_runs_for_presets(pool, site_id)
    st = s["settings"] or {}
    return {"current": st.get("preset", DEFAULT_PRESET), "rate_rps": st.get("rate_rps"), "pages": pages,
            "presets": [{"id": k, **v, "estimate": estimate(pages, v["target_rps"]) if pages else None} for k, v in PRESETS.items()]}


# ------------------------------------------------------------------ fixes


from qc6.domain.score_scope import scored  # noqa: E402  (SEO-1c "Not scored")


@app.get("/api/v2/sites/{site_id}/fixes")
async def list_fixes(site_id: int, view: str = "needs", q: str = "", limit: int = Query(100, le=500), offset: int = 0,
                     category: str = "", seo_status: str = "", me=Depends(current_member)):
    """Problems of one view. category: one SEO element (qc6.seo_status.CATEGORIES); seo_status: only problems whose
    SEO status in the site's latest finished check is this one (derived, never stored); counts follow both filters."""
    from qc6 import seo_status as SS
    await site_for(site_id, me)
    if view not in repo.FIX_VIEWS:
        raise problem(400, "Unknown view")
    if category and category not in SS.CATEGORY_KEYS:
        raise problem(400, "Unknown SEO element")
    if seo_status and seo_status not in SS.STATES:
        raise problem(400, "Unknown SEO status")
    only = SS.rules_of_category(category) if category else None
    pool = await get_pool()
    if seo_status:                                     # derived per problem: filter and count here, page in SQL
        every = [dict(r) for r in await repo.list_fixes_for_seo_status_counts(pool, site_id, only)]
        st = await SS.fix_states(pool, site_id, every, settings.data_dir)
        keep = {i for i, (state, _) in st["states"].items() if state == seo_status}
        counts = {v: sum(1 for r in every if r["id"] in keep and repo.fix_in_view(v, r["status"])) for v in repo.FIX_VIEWS}
        rows = await repo.list_fixes(pool, site_id, view, q, limit, offset, only, ids=sorted(keep))
    else:
        rows = await repo.list_fixes(pool, site_id, view, q, limit, offset, only)
        counts = dict(await repo.count_fixes_by_view(pool, site_id, only))
        st = await SS.fix_states(pool, site_id, [dict(r) for r in rows], settings.data_dir)
    out = await fixes_with_counts(pool, rows)
    for f in out:
        f["seo_status"], f["seo_reason"] = st["states"].get(f["id"], (None, None))
        f["scored"] = scored(f["rule"])                # SEO-1c: shown, not counted in the health score
    return {"fixes": out, "counts": counts, "seo_check": st["run_id"], "categories": SS.category_list(),
            "seo_states": list(SS.STATES)}


@app.get("/api/v2/fixes/{fix_id}")
async def get_fix(fix_id: int, me=Depends(current_member)):
    pool = await get_pool()
    f = await repo.get_fixes_for_get_fix(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    pages = await repo.list_findings_for_get_fix(pool, fix_id, f["last_seen_run"])
    from qc6 import history
    hist = await history.for_run(pool, f["last_seen_run"], [fix_id], [r["page_url"] for r in pages]) if f["last_seen_run"] else {}
    shots = await repo.list_fix_screenshots(pool, fix_id)
    if not shots and f["template_id"] is not None:
        shots = await repo.list_visits_for_get_fix(pool, f["template_id"])
    events = await repo.list_fix_events_for_get_fix(pool, fix_id)
    meas = await repo.list_fix_measurements(pool, fix_id, f["last_seen_run"]) if f["last_seen_run"] else []
    from qc6 import evidence as E, fix_tools
    return {"fix": (await fixes_with_counts(pool, [f]))[0], "pages": [r["page_url"] for r in pages],
            "measurements": [{"page_url": r["page_url"], **r["measurement"],
                              "type_label": E.LABELS.get(r["measurement"].get("type"), "")} for r in meas],
            "page_history": {r["page_url"]: history.remark(hist.get((fix_id, r["page_url"]))) for r in pages},
            "examples": [dict(r) for r in shots if r["screenshot"]], "events": [dict(e) for e in events],
            "verification": await fix_tools.verification(pool, dict(f))}


class FixPatch(BaseModel):
    status: Optional[str] = None
    owner_id: Optional[int] = None
    unassign: bool = False
    comment: Optional[str] = Field(default=None, max_length=4000)
    ticket_url: Optional[str] = Field(default=None, max_length=500)


@app.patch("/api/v2/fixes/{fix_id}")
async def patch_fix(fix_id: int, body: FixPatch, me=Depends(current_member)):
    can_edit(me)
    pool = await get_pool()
    ok = await repo.value_fixes_for_patch_fix(pool, fix_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Fix not found")
    if body.ticket_url and not re.match(r"^https://", body.ticket_url):
        raise problem(400, "Ticket links must start with https://")
    try:
        f = await services.update_fix(pool, fix_id, me["id"], body.status, body.owner_id, body.unassign, body.comment, body.ticket_url)
    except services.Superseded as e:
        raise _superseded_problem(e)
    except services.NotAllowed as e:
        raise problem(409, "That change isn't possible", str(e))
    return fix_out(f)


@app.post("/api/v2/fixes/{fix_id}/ticket")
async def create_ticket(fix_id: int, request: Request, me=Depends(current_member)):
    """Create a GitHub issue / Jira ticket for a fix. When the ticket is closed there, the fix moves to
    'fixed — waiting for check' (see /ticket/sync); only the next check can verify it."""
    can_edit(me)
    pool = await get_pool()
    f = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    await _refuse_superseded(pool, f)
    if f["ticket_url"]:
        raise problem(409, "This fix already has a ticket", f["ticket_url"])
    # claim the fix first (one atomic UPDATE): a double click or two people at once can't create two tickets. The
    # claim also refuses a superseded fix, so one superseded since the check above is still refused.
    claimed = await repo.update_fixes_for_create_ticket(pool, fix_id)
    if not claimed:
        now = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
        if now is not None:
            await _refuse_superseded(pool, now)
        raise problem(409, "A ticket for this fix is already being created", "Refresh in a moment to see it.")
    s = dict(await repo.get_sites_for_create_ticket(pool, f["site_id"]))
    pages = [r["page_url"] for r in await repo.list_findings_for_create_ticket(pool, fix_id, f["last_seen_run"])]
    from qc6 import tickets
    link = str(request.base_url).rstrip("/") + f"/#/fixes?fix={fix_id}"
    try:
        t = await tickets.create((s["settings"] or {}).get("tickets") or {}, dict(f), s, pages, link)
    except (ValueError, httpx.HTTPError) as e:
        await repo.clear_pending_ticket_key(pool, fix_id)
        if isinstance(e, ValueError):
            raise problem(400, "The ticket wasn't created", str(e))
        raise problem(502, "The ticket service didn't answer", type(e).__name__)
    except BaseException:
        await repo.clear_pending_ticket_key(pool, fix_id)
        raise
    await repo.set_ticket_key(pool, fix_id, t["key"])
    await services.update_fix(pool, fix_id, me["id"], ticket_url=t["url"])
    return t


# ------------------------------------------------------------------ internal tickets (one per issue type)
@app.get("/api/v2/sites/{site_id}/internal-tickets")
async def internal_tickets(site_id: int, request: Request, view: str = "to_raise", q: str = "",
                           limit: Optional[int] = Query(None, ge=1, le=500), offset: int = Query(0, ge=0, le=1_000_000),
                           me=Depends(current_member)):
    """One ticket per issue type (all redirecting links, all broken links...), written from the site's ticket template.
    limit / offset (optional, PERF-FU-03): one page of the list, in the same order, with total; without them, all."""
    from qc6 import internal_tickets as it
    s = await site_for(site_id, me)
    if view not in it.VIEWS:
        raise problem(400, "Unknown view")
    return await it.list_for_site(await get_pool(), s, view, q.strip()[:200], str(request.base_url).rstrip("/") + "/",
                                  limit=limit, offset=offset)


async def _issue_ticket(site_id: int, tid: int, me, request: Request):
    from qc6 import internal_tickets as it
    s = await site_for(site_id, me)
    pool = await get_pool()
    key = await repo.value_issue_tickets_for_issue_ticket(pool, tid, site_id)
    if key is None:
        raise problem(404, "Ticket not found")
    data = await it.list_for_site(pool, s, "all", "", str(request.base_url).rstrip("/") + "/", tid=tid)   # FU-03: that one
    t = next((x for x in data["tickets"] if x["id"] == tid), None)
    if t is None:
        raise problem(404, "Ticket not found", "This issue is no longer reported.")
    return s, pool, key, t


@app.get("/api/v2/sites/{site_id}/internal-tickets/{tid}/attachment.xlsx")
async def internal_ticket_attachment(site_id: int, tid: int, request: Request, me=Depends(current_member)):
    """The sheet to attach to the Ops ticket: every affected address (or page), its status, and where it was found."""
    from starlette.background import BackgroundTask
    from qc6 import internal_tickets as it
    s, pool, key, t = await _issue_ticket(site_id, tid, me, request)
    addrs, pairs = await it.attachment_rows(pool, site_id, key)
    path = await asyncio.to_thread(it.write_attachment, t, addrs, pairs)
    return FileResponse(path, filename=t["attachment"], background=BackgroundTask(os.unlink, path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/v2/sites/{site_id}/internal-tickets.csv")
async def internal_tickets_csv(site_id: int, request: Request, view: str = "to_raise", me=Depends(current_member)):
    """The tickets as a sheet: one row per issue ticket with its full text."""
    import io
    from qc6 import internal_tickets as it
    s = await site_for(site_id, me)
    if view not in it.VIEWS:
        raise problem(400, "Unknown view")
    data = await it.list_for_site(await get_pool(), s, view, "", str(request.base_url).rstrip("/") + "/")
    buf = io.StringIO()
    w = sheet_safe.writer(buf)                                    # SEC-1B
    w.writerow(["Ticket", "Issue", "Title", "Priority", "Type", "Affected", "URLs", "Pages", "State", "Raised as", "Attachment", "Ticket text"])
    for t in data["tickets"]:
        w.writerow([t["ticket_id"], t["issue"], t["title"], t["priority"], t["type"], t["affected"], t["urls"], t["pages"],
                    t["state"], t["raised_ref"] or "", t["attachment"], t["text"]])
    name = f"qc-tickets-{re.sub(r'[^a-z0-9.-]+', '-', s['primary_host'].lower())}-{view}.csv"
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class TicketTemplateIn(BaseModel):
    title: str = Field("", max_length=300)
    body: str = Field("", max_length=20_000)


@app.put("/api/v2/sites/{site_id}/ticket-template")
async def put_ticket_template(site_id: int, body: TicketTemplateIn, me=Depends(current_member)):
    """Save the site's ticket template; send both empty to go back to QC's own."""
    from qc6 import internal_tickets as it
    can_edit(me)
    await site_for(site_id, me)
    try:
        it.check_template(body.title, body.body)
    except ValueError as e:
        raise problem(400, "Check the template", str(e))
    pool = await get_pool()
    await repo.update_sites_for_put_ticket_template(pool, site_id, {"title": body.title.strip(), "body": body.body.strip()})
    await services.log(pool, me["workspace_id"], me["id"], "ticket_template.save", f"site:{site_id}", {"default": not (body.title or body.body)})
    return it.template_of({"ticket_template": {"title": body.title, "body": body.body}})


class GroupingIn(BaseModel):
    mode: str = Field(pattern="^(template_component|issue_type)$")


@app.put("/api/v2/sites/{site_id}/ticket-grouping")
async def put_ticket_grouping(site_id: int, body: GroupingIn, me=Depends(current_member)):
    """How tickets are grouped: template_component (Template + Component + Issue) or issue_type (one per issue)."""
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    await repo.update_sites_for_put_ticket_grouping(pool, site_id, body.mode)
    await services.log(pool, me["workspace_id"], me["id"], "ticket_grouping.save", f"site:{site_id}", {"mode": body.mode})
    return {"mode": body.mode}


class RaisedIn(BaseModel):
    ref: str = Field("", max_length=120)


@app.post("/api/v2/sites/{site_id}/internal-tickets/{tid}/raised")
async def mark_raised(site_id: int, tid: int, body: RaisedIn, me=Depends(current_member)):
    """Record the number the Ops team's tool gave this ticket (empty: not raised after all)."""
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    ref = body.ref.strip() or None
    done = await repo.update_issue_tickets_for_mark_raised(pool, tid, site_id, ref, me["id"])
    if done == "UPDATE 0":
        raise problem(404, "Ticket not found")
    await services.log(pool, me["workspace_id"], me["id"], "ticket.raised", f"issue_ticket:{tid}", {"raised_as": ref})
    return {"ok": True, "raised_ref": ref}


@app.post("/api/v2/sites/{site_id}/tickets/sync")
async def sync_tickets(site_id: int, me=Depends(current_member)):
    """Read the state of every linked ticket; closed ones move their fix to 'fixed — waiting for check'."""
    can_edit(me)
    s = await site_for(site_id, me)
    pool = await get_pool()
    from qc6 import tickets
    rows = await repo.list_fixes_for_sync_tickets(pool, site_id)
    st = await tickets.states((s["settings"] or {}).get("tickets") or {}, [f["ticket_key"] for f in rows])
    moved = 0
    for f in rows:
        if st.get(f["ticket_key"]) == "done":
            await services.update_fix(pool, f["id"], me["id"], status="fixed_pending_check",
                                      comment=f"Ticket {f['ticket_key']} was closed.")
            moved += 1
    unread = sum(1 for k in set(f["ticket_key"] for f in rows) if st.get(k) is None)
    return {"moved_to_waiting": moved, "checked": len(st), "unread": unread}


# ------------------------------------------------------------------ e-mail (SMTP settings, crawl summary)
class MailIn(BaseModel):
    enabled: bool = False
    host: str = Field("", max_length=253)
    port: int = 587
    security: str = "starttls"
    username: str = Field("", max_length=320)
    password: Optional[str] = Field(None, max_length=512)       # None: keep the saved one; "": remove it
    sender: str = Field("", max_length=320)
    recipients: List[str] = Field(default_factory=list, max_length=50)
    attach_report: bool = True


def _owner(me) -> None:
    if me["role"] != "owner":
        raise problem(403, "Only an owner can change e-mail settings", "The SMTP login is shared by the whole workspace.")


@app.get("/api/v2/mail")
async def mail_settings(me=Depends(current_member)):
    from qc6 import mailer
    out = mailer.public(await mailer.load(await get_pool(), me["workspace_id"]))
    out["can_edit"] = me["role"] == "owner"
    if me["role"] != "owner":                         # others see whether it's on, not the server details
        out = {k: out[k] for k in ("enabled", "attach_report", "can_edit", "last_result")}
    return out


@app.put("/api/v2/mail")
async def put_mail_settings(body: MailIn, me=Depends(current_member)):
    _owner(me)
    from qc6 import mailer
    try:
        out = await mailer.save(await get_pool(), me["workspace_id"], me["id"], body.model_dump())
    except mailer.MailError as e:
        raise problem(400, "The e-mail settings weren't saved", str(e))
    await services.log(await get_pool(), me["workspace_id"], me["id"], "mail.update", "workspace",
                       {"enabled": out["enabled"], "host": out["host"], "recipients": len(out["recipients"])})
    return {**out, "can_edit": True}


@app.post("/api/v2/mail/test")
async def test_mail(body: MailIn, me=Depends(current_member)):
    """Send a test e-mail with what's in the form (saved password used when the form leaves it empty)."""
    _owner(me)
    from qc6 import mailer
    pool = await get_pool()
    saved = await mailer.load(pool, me["workspace_id"]) or {}
    try:
        clean = mailer.validate({**body.model_dump(), "enabled": True}, bool(saved.get("password_sealed")))
    except mailer.MailError as e:
        raise problem(400, "Check the settings", str(e))
    cfg = {**clean, "password_sealed": saved.get("password_sealed")}
    if not clean.get("password"):
        cfg.pop("password", None)
    try:
        await asyncio.to_thread(mailer.send_now, cfg, clean["recipients"], "[QC] Test e-mail",
                                "This is a test from QC. When a check finishes, the crawl summary will arrive like this, "
                                "with the Management report attached.\n")
    except mailer.MailError as e:
        raise problem(502, "The test e-mail wasn't sent", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "mail.test", "workspace", {"to": len(clean["recipients"])})
    return {"ok": True, "to": clean["recipients"]}


@app.post("/api/v2/runs/{run_id}/send-summary")
async def send_run_summary(run_id: int, me=Depends(current_member)):
    """Send (again) the summary e-mail of one check to the saved recipients."""
    can_edit(me)
    pool = await get_pool()
    row = await repo.get_runs_for_send_run_summary(pool, run_id, me["workspace_id"])
    if row is None:
        raise problem(404, "Check not found")
    from qc6 import mailer
    try:
        return await mailer.send_summary(pool, run_id, dict(row))
    except mailer.MailError as e:
        raise problem(502, "The summary e-mail wasn't sent", str(e))


# ------------------------------------------------------------------ scheduled checks (repeat a sitemap / list, e-mail alerts)
class ScheduleIn(BaseModel):
    sitemap_url: Optional[str] = Field(None, max_length=2000)
    list_id: Optional[int] = None
    fixed_pages: bool = False                 # a list read from a sitemap: check those same pages, not the sitemap again
    label: Optional[str] = Field(None, max_length=200)
    schedule: Optional[str] = Field(None, max_length=60)
    timezone: Optional[str] = Field(None, max_length=64)
    preset: Optional[str] = Field(None, max_length=40)
    email: Optional[str] = Field(None, max_length=10)
    recipients: Optional[List[str]] = Field(None, max_length=50)
    alerts: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None


def _sched_body(body: ScheduleIn) -> Dict[str, Any]:
    return {k: v for k, v in body.model_dump().items() if v is not None or k == "preset" and "preset" in body.model_fields_set}


@app.get("/api/v2/schedules")
async def list_schedules(me=Depends(current_member)):
    from qc6 import mailer, schedules
    from qc6.presets import PRESETS
    pool = await get_pool()
    cfg = await mailer.load(pool, me["workspace_id"]) or {}
    lists = await repo.list_url_lists_for_list_schedules(pool, me["workspace_id"])
    return {"schedules": await schedules.listing(pool, me["workspace_id"]),
            "mail": {"ready": bool(cfg.get("host") and cfg.get("sender")), "recipients": len(cfg.get("recipients") or [])},
            "lists": sorted([dict(r) for r in lists], key=lambda r: -r["id"])[:30],
            "presets": [{"id": k, "label": v["label"], "rps": v["target_rps"]} for k, v in PRESETS.items()],
            "defaults": schedules.DEFAULT_ALERTS, "max": schedules.MAX_SCHEDULES, "can_edit": me["role"] in ("owner", "editor")}


@app.post("/api/v2/schedules")
async def create_schedule(body: ScheduleIn, me=Depends(current_member)):
    can_edit(me)
    from qc6 import schedules
    pool = await get_pool()
    try:
        sid = await schedules.create(pool, me, _sched_body(body))
    except schedules.ScheduleError as e:
        raise problem(400, "The schedule wasn't saved", str(e))
    except LookupError:
        raise problem(404, "URL list not found")
    await services.log(pool, me["workspace_id"], me["id"], "schedule.create", f"check_schedule:{sid}", {"schedule": body.schedule})
    return {"id": sid}


@app.patch("/api/v2/schedules/{sid}")
async def update_schedule(sid: int, body: ScheduleIn, me=Depends(current_member)):
    can_edit(me)
    from qc6 import schedules
    pool = await get_pool()
    try:
        await schedules.update(pool, me, sid, _sched_body(body))
    except schedules.ScheduleError as e:
        raise problem(400, "The schedule wasn't saved", str(e))
    except LookupError:
        raise problem(404, "Schedule not found")
    await services.log(pool, me["workspace_id"], me["id"], "schedule.update", f"check_schedule:{sid}",
                       {k: v for k, v in _sched_body(body).items() if k != "recipients"})
    return {"ok": True}


@app.delete("/api/v2/schedules/{sid}")
async def delete_schedule(sid: int, me=Depends(current_member)):
    can_edit(me)
    from qc6 import schedules
    pool = await get_pool()
    try:
        await schedules.delete(pool, me, sid)
    except LookupError:
        raise problem(404, "Schedule not found")
    await services.log(pool, me["workspace_id"], me["id"], "schedule.delete", f"check_schedule:{sid}", {})
    return {"ok": True}


@app.post("/api/v2/schedules/{sid}/run")
async def run_schedule_now(sid: int, me=Depends(current_member)):
    """Start the schedule's check now. A daily / weekly schedule keeps its usual time; "every N hours" counts from now."""
    can_edit(me)
    from qc6 import schedules
    pool = await get_pool()
    try:
        out = await schedules.run_now(pool, me, sid)
    except schedules.ScheduleError as e:
        raise problem(409, "Not started", str(e))
    except LookupError:
        raise problem(404, "Schedule not found")
    await services.log(pool, me["workspace_id"], me["id"], "schedule.run", f"check_schedule:{sid}", {})
    return out


# ------------------------------------------------------------------ runs + live stream
class RunIn(BaseModel):
    kind: str = "full"
    options: Dict[str, Any] = {}


@app.post("/api/v2/sites/{site_id}/runs", status_code=201)
async def start_run(site_id: int, body: RunIn, me=Depends(current_member)):
    can_edit(me)
    await site_for(site_id, me)
    allowed = {"urls", "sitemap", "max_pages", "rate_rps", "preset", "per_template", "visitors", "images", "fast_visits", "fast_journeys",
               "spider", "max_depth"}
    opts = {k: v for k, v in body.options.items() if k in allowed}
    if "spider" in opts and not isinstance(opts["spider"], bool):
        raise problem(400, "spider is true or false")
    if "max_depth" in opts and (not isinstance(opts["max_depth"], int) or isinstance(opts["max_depth"], bool)
                                or not 0 <= opts["max_depth"] <= 100):
        raise problem(400, "max_depth is a whole number from 0 to 100")
    if "urls" in opts:
        from qc6.url_lists import ListError, for_site
        if not isinstance(opts["urls"], list):
            raise problem(400, "urls must be a list of addresses")
        try:
            opts["urls"] = for_site([str(u) for u in opts["urls"]], await site_for(site_id, me))["urls"]
        except ListError as e:
            raise problem(400, "Check the addresses", str(e))
    pool = await get_pool()
    try:
        rid = await services.start_run(pool, site_id, body.kind, opts, me["id"])
    except services.NotAllowed as e:
        raise _start_problem(e)
    return {"run_id": rid}


class SpotIn(BaseModel):
    text: str = Field(max_length=20_000_000)
    kind: str = "coverage"
    whole_site: bool = False


async def _start_list_check(site_id: int, me, urls: List[str], kind: str, whole_site: bool, source: str, name: str = ""):
    can_edit(me)
    s = await site_for(site_id, me)
    if kind not in ("coverage", "full"):
        raise problem(400, "Pick a page check or a full check")
    from qc6 import intake as _intake
    it = _intake.Intake(s["primary_host"], (s.get("settings") or {}).get("scope"))
    src = _intake.source_label("sheet" if source == "sheet" else "list", name)
    for u in urls:
        it.add(u, src)
    if not it.urls:
        other = [v for _, _, v, why in it.rejects if why.startswith("Another site")]
        raise problem(400, "Check the addresses", f"None of the addresses are on {s['primary_host']}." +
                      (f" For example: {other[0]}" if other else " No address starting with http:// or https:// was found."))
    summ = it.summary()
    got = {"urls": it.urls, "other_hosts": summ["other_hosts"], "duplicates": summ["duplicates"],
           "other_examples": [v for _, _, v, why in it.rejects if why.startswith("Another site")][:5]}
    n = len(got["urls"])
    label = (got["urls"][0] if n == 1 else f"{n:,} pages" + (f" from {name}" if name else ""))
    opts: Dict[str, Any] = {"urls": got["urls"]}
    if not whole_site:
        opts["spot"] = {"label": label, "source": source, "file": name or None, "count": n}
    pool = await get_pool()
    try:
        rid = await services.start_run(pool, site_id, kind, opts, me["id"])
    except services.NotAllowed as e:
        raise _start_problem(e)
    await services.log(pool, me["workspace_id"], me["id"], "run.start_list", f"run:{rid}", {"source": source, "file": name, "urls": n})
    return {"run_id": rid, "urls": n, "other_hosts": got["other_hosts"], "other_examples": got["other_examples"],
            "duplicates": got["duplicates"], "spot": not whole_site, "label": label}


@app.post("/api/v2/sites/{site_id}/checks/urls", status_code=201)
async def check_urls(site_id: int, body: SpotIn, me=Depends(current_member)):
    """Check one address or a pasted list. A spot check: results of its own, site-wide figures untouched."""
    from qc6.url_lists import from_text
    urls = from_text(body.text)
    return await _start_list_check(site_id, me, urls, body.kind, body.whole_site, "single" if len(urls) == 1 else "list")


@app.post("/api/v2/sites/{site_id}/checks/upload", status_code=201)
async def check_upload(site_id: int, request: Request, me=Depends(current_member)):
    """Check the URLs in an uploaded sheet (.csv, .tsv, .txt or .xlsx; the URL column or any http(s) cell)."""
    from qc6.url_lists import ListError, MAX_BYTES, from_upload
    form = await request.form()
    f = form.get("file")
    if f is None or not hasattr(f, "read"):
        raise problem(400, "Choose a file to upload")
    data = await f.read(MAX_BYTES + 1)
    name = os.path.basename(getattr(f, "filename", "") or "list")[:120]
    try:
        urls = from_upload(data, name)
    except ListError as e:
        raise problem(400, "That file can't be used", str(e))
    return await _start_list_check(site_id, me, urls, str(form.get("kind") or "coverage"),
                                   str(form.get("whole_site") or "").lower() in ("1", "true", "on", "yes"), "sheet", name)


@app.get("/api/v2/sites/{site_id}/runs")
async def runs(site_id: int, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rows = await repo.list_runs_for_runs(pool, site_id)
    return {"runs": [dict(r) for r in rows]}


@app.get("/api/v2/runs/{run_id}")
async def run(run_id: int, me=Depends(current_member)):
    pool = await get_pool()
    r = await repo.get_runs_for_run(pool, run_id, me["workspace_id"])
    if r is None:
        raise problem(404, "Run not found")
    visits = await repo.list_visits_for_run(pool, run_id)
    found = await repo.list_findings_for_run(pool, run_id)
    return {"run": _client_run(r), "recent_visits": [dict(v) for v in visits], "found": [dict(x) for x in found]}


async def _run_transition(run_id: int, me, src: tuple, dst: str, title: str, detail: str):
    can_edit(me)
    pool = await get_pool()
    await _recover_stale_when_settled(pool)   # a check left 'pausing' by a closed worker becomes 'paused' first
    row = await repo.update_runs_for_run_transition(pool, run_id, me["workspace_id"], dst, list(src))
    if row is None:
        cur = await repo.value_runs_for_run_transition(pool, run_id, me["workspace_id"])
        if cur is None:
            raise problem(404, "Check not found")
        raise problem(409, title, detail or f"It is {cur} now.")
    await services.log(pool, me["workspace_id"], me["id"], f"run.{dst}", f"run:{run_id}", {})
    from qc6 import events
    who = me.get("name") or me["email"]
    await events.record(pool, run_id, f"asked_{dst}", {
        "pausing": f"Pause asked by {who}; finishing the pages in hand", "paused": f"Paused by {who} before it started",
        "queued": f"Resumed by {who}", "cancelling": f"Cancel asked by {who}; stopping", "cancelled": f"Cancelled by {who}"}.get(dst, dst))
    if dst in ("cancelled", "paused"):
        async with pool.acquire() as conn:
            from qc6.workers.analysis import notify
            await notify(conn, run_id, dst)
    return {"status": dst}


@app.post("/api/v2/runs/{run_id}/pause")
async def pause_run(run_id: int, me=Depends(current_member)):
    """Running: finish what's in hand, then stop ('pausing' -> 'paused'). Waiting to start: paused at once."""
    try:
        return await _run_transition(run_id, me, ("queued",), "paused", "", "")
    except HTTPException:
        return await _run_transition(run_id, me, ("running",), "pausing", "Only a running or waiting check can be paused", "")


@app.post("/api/v2/runs/{run_id}/resume")
async def resume_run(run_id: int, me=Depends(current_member)):
    return await _run_transition(run_id, me, ("paused",), "queued", "Only a paused check can be resumed", "")


@app.post("/api/v2/runs/{run_id}/stop")
async def stop_run(run_id: int, me=Depends(current_member)):
    """Cancel at any point before it finishes. Waiting or paused: cancelled at once. Running: 'cancelling' while the
    worker stops at its checkpoint (seconds), then 'cancelled'. Pages already checked stay."""
    try:
        return await _run_transition(run_id, me, ("queued", "paused"), "cancelled", "", "")
    except HTTPException:
        return await _run_transition(run_id, me, ("running", "pausing"), "cancelling", "This check has already finished", "")


@app.post("/api/v2/runs/{run_id}/retry")
async def retry_run(run_id: int, me=Depends(current_member)):
    """A failed check back in the queue (CrawlPulse: FAILED -> QUEUED by an operator). It resumes from its checkpoint:
    pages already checked aren't fetched again."""
    can_edit(me)
    pool = await get_pool()
    site_id = await repo.value_runs_for_retry_run(pool, run_id, me["workspace_id"])
    if site_id is None:
        raise problem(404, "Check not found")
    busy = await repo.get_runs_for_retry_run(pool, site_id, run_id)
    if busy:
        raise _start_problem(services.Busy(f"Check {busy['id']} of this site isn't finished. Let it finish, or cancel it first.",
                                           busy["id"], busy["status"]))
    row = await repo.update_runs_for_retry_run(pool, run_id)
    if row is None:
        raise problem(409, "Only a check that stopped with an error can be retried")
    await services.log(pool, me["workspace_id"], me["id"], "run.retry", f"run:{run_id}", {})
    from qc6 import events
    await events.record(pool, run_id, "retry", f"Retried by {me.get('name') or me['email']}; it resumes from its checkpoint")
    return {"status": "queued"}


@app.get("/api/v2/runs/{run_id}/timeline")
async def run_timeline(run_id: int, me=Depends(current_member)):
    """What happened to a check (events) and how fast it went (pages, errors and response time per minute)."""
    pool = await get_pool()
    ok = await repo.value_runs_for_run_timeline(pool, run_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Check not found")
    ev = await repo.list_run_events_for_run_timeline(pool, run_id)
    mins = await repo.list_run_minutes_for_run_timeline(pool, run_id)
    return {"events": [dict(e) for e in ev], "minutes": [dict(m) for m in reversed(mins)]}


# ------------------------------------------------------------------ the simple flow: URL list -> Start crawling -> report
class ListIn(BaseModel):
    source: str = Field(pattern="^(sitemap|single|list)$")
    url: str = Field(default="", max_length=4000)
    text: str = Field(default="", max_length=20_000_000)


def _list_out(j: Dict[str, Any]) -> Dict[str, Any]:
    j = dict(j)
    for k in ("created_at", "updated_at", "run_started", "run_finished"):
        if j.get(k) is not None:
            j[k] = j[k].isoformat()
    return j


@app.post("/api/v2/lists", status_code=201)
async def make_list(body: ListIn, me=Depends(current_member)):
    """A URL list from a sitemap (read in the background, with live progress), one address, or a pasted list."""
    from qc6 import jobs
    from qc6.url_lists import ListError
    can_edit(me)
    pool = await get_pool()
    try:
        if body.source == "sitemap":
            url = body.url.strip()
            if url and "://" not in url:
                url = "https://" + url
            lid = await jobs.from_sitemap(pool, me, url)
        elif body.source == "single":
            lid = await jobs.from_text(pool, me, body.url.strip(), "single", body.url.strip())
        else:
            lid = await jobs.from_text(pool, me, body.text, "list")
    except ListError as e:
        raise problem(400, "Check the address", str(e))
    except services.NotAllowed as e:
        raise problem(400, "Check the address", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "list.create", f"list:{lid}", {"source": body.source})
    return _list_out(await jobs.get(pool, me["workspace_id"], lid))


async def _save_uploads(request: Request) -> List[Tuple[str, str]]:
    """Uploaded files copied to disk in 1 MB pieces (never whole in memory), up to QC6_MAX_UPLOAD_MB each."""
    from qc6.intake import MAX_UPLOAD_BYTES
    form = await request.form()
    files = [f for f in form.getlist("file") if hasattr(f, "read")][:200]
    if not files:
        raise problem(400, "Choose a file to upload")
    import tempfile
    out: List[Tuple[str, str]] = []
    up_dir = os.path.join(settings.data_dir, "uploads")
    os.makedirs(up_dir, exist_ok=True)
    try:
        for f in files:
            name = os.path.basename(getattr(f, "filename", "") or "file")[:120]
            fd, path = tempfile.mkstemp(dir=up_dir, suffix="-" + re.sub(r"[^A-Za-z0-9._-]+", "_", name)[-60:])
            size = 0
            with os.fdopen(fd, "wb") as w:
                while True:
                    chunk = await f.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        w.close()
                        os.unlink(path)
                        raise problem(400, "That file is too big", f"{name} is over {MAX_UPLOAD_BYTES // 1048576} MB. Split it, "
                                      "or keep only the URL column (QC6_MAX_UPLOAD_MB raises the limit).")
                    w.write(chunk)
            out.append((path, name))
    except BaseException:
        for p, _ in out:
            if os.path.exists(p):
                os.unlink(p)
        raise
    return out


@app.post("/api/v2/lists/upload", status_code=201)
async def upload_list(request: Request, me=Depends(current_member)):
    """A URL list from uploaded files: sheets (.csv, .tsv, .txt, .xlsx; the URL column or any http cell) or sitemap
    files saved from a browser (.xml, .xml.gz). Several files at once are combined into one list. Read in the
    background in chunks with live progress (status 'extracting'), like a sitemap."""
    from qc6 import jobs
    from qc6.url_lists import ListError
    can_edit(me)
    files = await _save_uploads(request)
    pool = await get_pool()
    try:
        lid = await jobs.from_files(pool, me, files)
    except (ListError, services.NotAllowed) as e:
        for p, _ in files:
            if os.path.exists(p):
                os.unlink(p)
        raise problem(400, "That file can't be used" if len(files) == 1 else "Those files can't be used", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "list.create", f"list:{lid}",
                       {"source": "sheet", "files": [n for _, n in files][:20]})
    return _list_out(await jobs.get(pool, me["workspace_id"], lid))


class AddIn(BaseModel):
    source: str = Field(pattern="^(sitemap|list)$")
    url: str = Field(default="", max_length=4000)
    text: str = Field(default="", max_length=20_000_000)


@app.post("/api/v2/lists/{lid}/add")
async def add_to_list(lid: int, body: AddIn, me=Depends(current_member)):
    """Add URLs from another source (a sitemap or typed addresses) to a list that hasn't started: deduplicated
    against everything already in it; each URL keeps every source that listed it."""
    from qc6 import jobs
    from qc6.url_lists import ListError
    can_edit(me)
    pool = await get_pool()
    try:
        if body.source == "sitemap":
            url = body.url.strip()
            if url and "://" not in url:
                url = "https://" + url
            await jobs.from_sitemap(pool, me, url, add_to=lid)
        else:
            await jobs.from_text(pool, me, body.text, add_to=lid)
    except LookupError:
        raise problem(404, "URL list not found")
    except ListError as e:
        raise problem(409 if "started" in str(e) or "still being read" in str(e) else 400, "URLs not added", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "list.add", f"list:{lid}", {"source": body.source})
    return _list_out(await jobs.get(pool, me["workspace_id"], lid))


@app.post("/api/v2/lists/{lid}/add-upload")
async def add_upload_to_list(lid: int, request: Request, me=Depends(current_member)):
    from qc6 import jobs
    from qc6.url_lists import ListError
    can_edit(me)
    pool = await get_pool()
    if await jobs.get(pool, me["workspace_id"], lid) is None:
        raise problem(404, "URL list not found")
    files = await _save_uploads(request)
    try:
        await jobs.from_files(pool, me, files, add_to=lid)
    except (ListError, LookupError) as e:
        for p, _ in files:
            if os.path.exists(p):
                os.unlink(p)
        raise problem(409, "URLs not added", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "list.add", f"list:{lid}",
                       {"source": "sheet", "files": [n for _, n in files][:20]})
    return _list_out(await jobs.get(pool, me["workspace_id"], lid))


@app.get("/api/v2/lists/{lid}/rejected.csv")
async def list_rejects(lid: int, me=Depends(current_member)):
    """Rows that couldn't be used, with the reason (not an address, another site, outside the scope, repeats aren't here)."""
    pool = await get_pool()
    if not await repo.value_url_lists_for_list_rejects(pool, lid, me["workspace_id"]):
        raise problem(404, "URL list not found")
    rows = await repo.list_list_rejects_for_list_rejects(pool, lid)

    def gen():
        import json as _json
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # SEC-1B: uploaded values
        buf.write("\ufeff")
        w.writerow(["Source", "Row / line", "Value", "Reason"])
        for r in rows:
            ref = r["ref"] if isinstance(r["ref"], dict) else _json.loads(r["ref"] or "{}")
            w.writerow([r["source"], ref.get("row") or ref.get("line") or "", r["value"], r["reason"]])
        yield buf.getvalue().encode()
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="rejected-rows-{lid}.csv"'})


@app.get("/api/v2/lists")
async def list_jobs(me=Depends(current_member)):
    from qc6 import jobs
    pool = await get_pool()
    await _recover_stale_when_settled(pool)
    return {"jobs": [_list_out(j) for j in await jobs.jobs(pool, me["workspace_id"])]}


@app.get("/api/v2/lists/{lid}")
async def get_list(lid: int, me=Depends(current_member)):
    from qc6 import jobs
    j = await jobs.get(await get_pool(), me["workspace_id"], lid)
    if j is None:
        raise problem(404, "URL list not found")
    return _list_out(j)


@app.post("/api/v2/lists/{lid}/cancel")
async def cancel_list(lid: int, me=Depends(current_member)):
    from qc6 import jobs
    can_edit(me)
    pool = await get_pool()
    if await jobs.get(pool, me["workspace_id"], lid) is None:
        raise problem(404, "URL list not found")
    await jobs.cancel(pool, lid)
    return {"ok": True}


@app.delete("/api/v2/lists/{lid}")
async def delete_list(lid: int, me=Depends(current_member)):
    """Remove the URL list from the Start screen. Its check (if any) stays; delete that from Live."""
    from qc6 import jobs
    can_edit(me)
    if not await jobs.delete(await get_pool(), me["workspace_id"], lid):
        raise problem(404, "URL list not found")
    return {"ok": True}


class CrawlIn(BaseModel):
    reuse: bool = True                  # links that answered 200 in this site's last check (within QC6_REUSE_HOURS) aren't fetched again
    browser: bool = False
    preset: Optional[str] = None        # speed: conservative | target | max_tested | enterprise_150k; None = picked by list size


@app.post("/api/v2/lists/{lid}/start", status_code=201)
async def start_list(lid: int, body: CrawlIn, me=Depends(current_member)):
    """Start crawling every URL in the list: the full page QC, then the report."""
    from qc6 import jobs
    from qc6.url_lists import ListError
    can_edit(me)
    pool = await get_pool()
    try:
        rid = await jobs.start_crawl(pool, me, lid, body.browser, body.preset, body.reuse)
    except LookupError:
        raise problem(404, "URL list not found")
    except ListError as e:
        raise problem(409, "Not ready", str(e))
    except services.NotAllowed as e:
        raise _start_problem(e)
    return {"run_id": rid}


@app.get("/api/v2/lists/{lid}/urls.{fmt}")
async def list_sheet(lid: int, fmt: str, me=Depends(current_member)):
    """The URL list as a sheet: CSV or Excel, one column of addresses."""
    from qc6 import jobs
    if fmt not in ("csv", "xlsx"):
        raise problem(404, "Not found")
    pool = await get_pool()
    r = await jobs.urls_of(pool, me["workspace_id"], lid)
    if r is None:
        raise problem(404, "URL list not found or not ready")
    rows = await jobs.url_rows(pool, lid, r)
    name = f"urls-{re.sub(r'[^a-z0-9.-]+', '-', r['primary_host'].lower())}-{lid}.{fmt}"
    if fmt == "csv":
        return StreamingResponse(jobs.urls_csv(rows), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})
    from starlette.background import BackgroundTask
    path = await asyncio.to_thread(jobs.urls_xlsx, rows, r["label"])
    return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/v2/system/connection")
async def system_connection(request: Request):
    """Is the database answering, and which operations are paused because it wasn't? Works while the database is
    down (no sign-in lookup, no database read): the state of paused operations comes from the workers' local status
    files. Operation details are shown to the callers QC already trusts without sign-in (this machine, or the dev-mode
    clients); everyone else gets only whether the database answers. Never a connection string or credential."""
    import time as _t
    from qc6 import auth, connectivity
    from qc6.host_guard import dev_client_allowed
    now = _t.time()
    if now - _DB_SEEN["probe_at"] > 2:                 # at most one probe every 2 s, however many screens poll
        try:
            ok = await connectivity.db_usable(await asyncio.wait_for(get_pool(), 3), timeout=2, expire=False)
        except Exception:
            ok = False
        _DB_SEEN.update(probe_at=now, probe_ok=1.0 if ok else 0.0)
        if not ok:
            _DB_SEEN["trouble_at"] = now
    ok = bool(_DB_SEEN["probe_ok"])
    client = request.client.host if request.client else ""
    try:
        trusted = client in ("127.0.0.1", "::1") or (auth.mode() == "dev" and dev_client_allowed(client))
    except Exception:
        trusted = False
    ops = []
    if trusted:
        for st in connectivity.read_statuses(settings.data_dir):
            if st.get("state") in ("RUNNING", "COMPLETED"):
                continue
            ops.append({k: st.get(k) for k in ("state", "connection", "operation", "reason", "paused_at", "checkpoint",
                                               "attempts", "next_attempt_at", "window_exceeded", "updated_at")})
    return {"database": "ok" if ok else "unavailable", "checked_at": connectivity._now_iso(now), "operations": ops,
            "details_shown": trusted}


HEALTH_CACHE_S = 2.0                          # one set of probes per 2 s, however many monitors ask
LOW_DISK_BYTES = 1024 ** 3                   # twice the screenshot evidence cap (500 MB)
_HEALTH: Dict[str, Any] = {"at": 0.0, "code": 200, "body": None}


async def _health_probe() -> Tuple[int, Dict[str, Any]]:
    import shutil
    import time as _t
    from qc6 import connectivity
    from qc6.db import migrate as migrate_mod
    checks: Dict[str, Dict[str, Any]] = {}
    t0 = _t.monotonic()
    pool = None
    try:
        pool = await asyncio.wait_for(get_pool(), 3)
        db_ok = await connectivity.db_usable(pool, timeout=2, expire=False)
    except Exception:                         # noqa: BLE001 - the database is away
        db_ok = False
    checks["database"] = {"status": "ok" if db_ok else "unavailable", "ms": round((_t.monotonic() - t0) * 1000)}
    if db_ok:
        try:
            done = {r["version"] for r in await pool.fetch("SELECT version FROM schema_migrations")}
            want = {f for f in os.listdir(migrate_mod.HERE) if f.endswith(".sql")}
            missing = sorted(want - done)
            checks["migrations"] = {"status": "ok" if not missing else "behind", "applied": len(want & done),
                                    "expected": len(want), "missing": missing[:20]}
        except Exception as e:                # noqa: BLE001 - no schema_migrations table yet
            checks["migrations"] = {"status": "behind", "error": type(e).__name__}
        try:
            from qc6.workers import runner
            counts = await runner.worker_counts(pool)
            checks["worker"] = {"status": "ok" if counts["total"] else "none", **counts,
                                "quiet_after_s": runner.WORKER_QUIET_S}
        except Exception as e:                # noqa: BLE001 - no workers table yet
            checks["worker"] = {"status": "unknown", "error": type(e).__name__}
    else:
        checks["migrations"] = {"status": "unknown"}
        checks["worker"] = {"status": "unknown"}
    try:
        du = shutil.disk_usage(settings.data_dir if os.path.isdir(settings.data_dir) else ".")
        checks["disk"] = {"status": "ok" if du.free >= LOW_DISK_BYTES else "low", "free_bytes": du.free,
                          "total_bytes": du.total, "min_free_bytes": LOW_DISK_BYTES}
    except OSError as e:
        checks["disk"] = {"status": "unknown", "error": type(e).__name__}
    ready = db_ok and checks["migrations"]["status"] == "ok"
    status = "unavailable" if not ready else ("ok" if all(c["status"] == "ok" for c in checks.values()) else "degraded")
    return (200 if ready else 503), {"status": status, "version": app.version, "checks": checks,
                                     "checked_at": connectivity._now_iso(_t.time())}


@app.get("/api/v2/health")
async def health(request: Request):
    """For uptime monitors, load balancers and container health checks; no sign-in. 200 while QC can serve (the
    database answers and every migration is applied), 503 while it can't. "degraded" (still 200): no worker has
    reported in the last 45 s (checks would wait in the queue) or the data folder has under 1 GB free.
    Callers QC already trusts without sign-in (this machine, or the dev-mode clients) also see the figures; everyone
    else sees only each check's status. Never a host name, path, address or credential."""
    import time as _t
    from qc6 import auth
    from qc6.host_guard import dev_client_allowed
    now = _t.monotonic()
    if _HEALTH["body"] is None or now - _HEALTH["at"] > HEALTH_CACHE_S:
        code, body = await _health_probe()
        _HEALTH.update(at=_t.monotonic(), code=code, body=body)
    code, body = _HEALTH["code"], _HEALTH["body"]
    client = request.client.host if request.client else ""
    try:
        trusted = client in ("127.0.0.1", "::1") or (auth.mode() == "dev" and dev_client_allowed(client))
    except Exception:                         # noqa: BLE001
        trusted = False
    if not trusted:
        body = {"status": body["status"], "checks": {k: {"status": v["status"]} for k, v in body["checks"].items()},
                "checked_at": body["checked_at"]}
    return JSONResponse({**body, "details_shown": trusted}, status_code=code)


async def _recover_stale_when_settled(pool) -> None:
    """Take checks back from workers that stopped answering, but not just after a database outage: then every
    heartbeat is old, also those of workers reconnecting right now. No worker is judged gone until they have had one
    stale window to beat again (this web app saw the outage that long ago, or the server itself has been up that long).
    Checks whose local worker reports it is waiting for the database are never taken (runner.waiting_checks)."""
    import time as _t
    from qc6.workers.runner import STALE_S, recover_stale
    recent_outage = _t.time() - _DB_SEEN["trouble_at"] < STALE_S
    young_server = await pool.fetchval("SELECT now() - pg_postmaster_start_time() < make_interval(secs => $1)", float(STALE_S))
    if not (recent_outage or young_server):
        await recover_stale(pool)


@app.get("/api/v2/worker")
async def worker_status(me=Depends(current_member)):
    """Is a QC worker running? Checks wait in the queue until one is."""
    from qc6.workers.runner import worker_alive, worker_counts
    pool = await get_pool()
    await _recover_stale_when_settled(pool)
    return {"alive": await worker_alive(pool),
            "waiting": await repo.count_runs_for_worker_status(pool, me["workspace_id"]),
            "workers": await worker_counts(pool)}


# ------------------------------------------------------------------ built-in sign-in (QC6_AUTH=local)
class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)


class CodeIn(BaseModel):
    code: str = Field(max_length=40)


class PasswordIn(BaseModel):
    current: str = Field(max_length=500)
    new: str = Field(max_length=500)


class TwoFactorEnable(BaseModel):
    secret: str = Field(max_length=64)
    code: str = Field(max_length=10)


def _local_only():
    from qc6 import auth
    if auth.mode() != "local":
        raise problem(404, "Not found", "QC's own sign-in is off (QC6_AUTH is not 'local').")


def _set_cookie(resp, token: str, max_age: int) -> None:
    from qc6 import local_auth
    resp.set_cookie(local_auth.COOKIE, token, max_age=max_age, httponly=True, samesite="strict", path="/",
                    secure=os.environ.get("QC6_COOKIE_SECURE", "true").lower() != "false")


@app.get("/api/v2/auth/mode")
async def auth_mode(request: Request):
    from qc6 import auth, local_auth
    try:
        m = auth.mode()
    except auth.AuthError as e:
        raise problem(e.status, e.title, e.detail)
    signed = None
    if m == "local":
        signed = bool(await local_auth.member_for(await get_pool(), request.cookies.get(local_auth.COOKIE)))
    signup = m == "local" and local_auth.signup_open()
    return {"mode": m, "signed_in": signed, "signup": signup,
            "signup_domains": local_auth.signup_domains() if signup else []}


@app.post("/api/v2/auth/login")
async def auth_login(body: LoginIn, request: Request):
    from fastapi.responses import JSONResponse as J
    from qc6 import local_auth
    _local_only()
    pool = await get_pool()
    try:
        out = await local_auth.login(pool, body.email, body.password, request.client.host if request.client else "",
                                     request.headers.get("user-agent", ""))
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    resp = J({"two_factor": out["two_factor"]})
    _set_cookie(resp, out["token"], int((local_auth.PENDING if out["two_factor"] else local_auth.MAX_AGE).total_seconds()))
    if not out["two_factor"]:
        await services.log(pool, None, out["member_id"], "auth.login", f"member:{out['member_id']}", {})
    return resp


@app.post("/api/v2/auth/2fa")
async def auth_second_factor(body: CodeIn, request: Request):
    from fastapi.responses import JSONResponse as J
    from qc6 import local_auth
    _local_only()
    token = request.cookies.get(local_auth.COOKIE)
    try:
        out = await local_auth.second_factor(await get_pool(), token, body.code)
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    resp = J(out)
    _set_cookie(resp, token, int(local_auth.MAX_AGE.total_seconds()))
    return resp


@app.post("/api/v2/auth/logout")
async def auth_logout(request: Request):
    from fastapi.responses import JSONResponse as J
    from qc6 import local_auth
    _local_only()
    await local_auth.logout(await get_pool(), request.cookies.get(local_auth.COOKIE))
    resp = J({"ok": True})
    resp.delete_cookie(local_auth.COOKIE, path="/")
    return resp


@app.get("/api/v2/auth/account")
async def auth_account(me=Depends(current_member)):
    _local_only()
    m = await repo.get_members_for_auth_account(await get_pool(), me["id"])
    return {"email": me["email"], "two_factor": m["two_factor"], "recovery_codes_left": len(m["recovery_codes"] or [])}


@app.post("/api/v2/auth/password")
async def auth_password(body: PasswordIn, request: Request, me=Depends(current_member)):
    from qc6 import local_auth
    _local_only()
    pool = await get_pool()
    stored = await repo.value_members_for_auth_password(pool, me["id"])
    if not local_auth.check_password(body.current, stored):
        raise problem(400, "Your current password isn't right")
    try:
        await local_auth.set_password(pool, me["id"], body.new, end_other_sessions_except=request.cookies.get(local_auth.COOKIE))
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    await services.log(pool, me["workspace_id"], me["id"], "auth.password", f"member:{me['id']}", {})
    return {"ok": True, "other_sessions_ended": True}


class ForgotIn(BaseModel):
    email: str = Field(max_length=320)


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=500)


@app.post("/api/v2/auth/forgot")
async def auth_forgot(body: ForgotIn, request: Request):
    """Send a reset link if the e-mail has an account and mail is set up. The answer is the same either way."""
    from qc6 import local_auth
    _local_only()
    try:
        await local_auth.request_reset(await get_pool(), body.email, request.client.host if request.client else "")
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    return {"ok": True, "mail": local_auth.mail_configured()}


class SignupIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)


class VerifyIn(BaseModel):
    token: str = Field(max_length=200)


@app.post("/api/v2/auth/signup")
async def auth_signup(body: SignupIn, request: Request):
    """Self sign-up, off unless QC6_SIGNUP_DOMAINS is set and mail works. Sends a confirmation link; the answer is the
    same whether or not the address already has an account."""
    from qc6 import local_auth
    _local_only()
    try:
        await local_auth.request_signup(await get_pool(), body.email, body.password, request.client.host if request.client else "")
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    return {"ok": True}


@app.post("/api/v2/auth/verify")
async def auth_verify(body: VerifyIn):
    """The e-mailed sign-up link: makes the account. The person then signs in with the password they chose."""
    from qc6 import local_auth
    _local_only()
    pool = await get_pool()
    try:
        out = await local_auth.verify_signup(pool, body.token)
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    await services.log(pool, out["workspace_id"], out["member_id"], "auth.signup", f"member:{out['member_id']}", {"role": out["role"]})
    return {"ok": True, "email": out["email"], "role": out["role"]}


@app.post("/api/v2/auth/reset")
async def auth_reset(body: ResetIn):
    from qc6 import local_auth
    _local_only()
    try:
        await local_auth.reset_password(await get_pool(), body.token, body.password)
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    return {"ok": True}


@app.post("/api/v2/auth/2fa/setup")
async def auth_2fa_setup(me=Depends(current_member)):
    from qc6 import local_auth
    _local_only()
    if not os.environ.get("QC6_SECRET_KEY"):
        raise problem(400, "Two-factor needs QC6_SECRET_KEY", "Set QC6_SECRET_KEY on the server first; QC encrypts the two-factor key with it.")
    return await local_auth.start_two_factor(await get_pool(), me["id"], me["email"])


@app.post("/api/v2/auth/2fa/enable")
async def auth_2fa_enable(body: TwoFactorEnable, me=Depends(current_member)):
    from qc6 import local_auth
    _local_only()
    pool = await get_pool()
    try:
        codes = await local_auth.enable_two_factor(pool, me["id"], body.secret, body.code)
    except local_auth.AuthFailed as e:
        raise problem(e.status, e.title, e.detail)
    await services.log(pool, me["workspace_id"], me["id"], "auth.2fa_on", f"member:{me['id']}", {})
    return {"recovery_codes": codes}


@app.post("/api/v2/auth/2fa/disable")
async def auth_2fa_disable(body: PasswordIn, me=Depends(current_member)):
    from qc6 import local_auth
    _local_only()
    pool = await get_pool()
    if not local_auth.check_password(body.current, await repo.value_members_for_auth_password(pool, me["id"])):
        raise problem(400, "Your password isn't right")
    await local_auth.disable_two_factor(pool, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "auth.2fa_off", f"member:{me['id']}", {})
    return {"ok": True}


# ------------------------------------------------------------------ AI drafts (local model)
@app.get("/api/v2/ai/status")
async def ai_status(me=Depends(current_member)):
    from qc6 import ai
    return await ai.status()


class AIDraftIn(BaseModel):
    page_url: Optional[str] = Field(default=None, max_length=2000)


async def _fix_row(pool, fix_id: int, me) -> Dict[str, Any]:
    f = await repo.get_fixes_for_fix_row(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    return dict(f)


@app.post("/api/v2/fixes/{fix_id}/ai", status_code=201)
async def ai_draft(fix_id: int, body: AIDraftIn, me=Depends(current_member)):
    """Ask the local model for a draft (fix steps, or a title and description). Saved as a draft for a person to review."""
    from qc6 import ai
    from qc6.linkgraph import main_text_words
    from qc6.workers.extras import fetch_html
    can_edit(me)
    pool = await get_pool()
    f = await _fix_row(pool, fix_id, me)
    await _refuse_superseded(pool, f)                   # before the page fetch and the model call
    url = body.page_url or await repo.value_findings_for_ai_draft(pool, fix_id)
    page = await repo.get_pages_for_ai_draft(pool, f["sid"], url) if url else None
    site = {"id": f["sid"], "base_url": f["base_url"], "primary_host": f["primary_host"], "access_token": f["access_token"],
            "settings": f["site_settings"]}
    text = ""
    if url:
        try:
            html = await fetch_html(url, site)
            text = " ".join(main_text_words(html or ""))[:1800]
        except httpx.HTTPError:
            text = ""
    kind = "title_description" if ai.wants_title(f) else "fix_steps"
    ev = ai.evidence_for(f, dict(page) if page else None, text)
    try:
        out = await ai.generate(kind, ev)
    except ai.AIUnavailable as e:
        raise problem(503, "The local AI isn't available", str(e))
    row = await repo.insert_ai_suggestions_for_ai_draft(pool, f["sid"], fix_id, url, kind, out.pop("model"), ev, out, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "ai.draft", f"fix:{fix_id}", {"kind": kind, "suggestion": row["id"]})
    return dict(row)


# ------------------------------------------------------------------ AI content briefs (local model)
class BriefIn(BaseModel):
    url: str = Field(max_length=2000)


class SectionIn(BaseModel):
    text: str = Field(max_length=20000)


async def _brief_row(pool, brief_id: int, me) -> Dict[str, Any]:
    b = await repo.get_content_briefs_for_brief_row(pool, brief_id, me["workspace_id"])
    if b is None:
        raise problem(404, "Brief not found")
    return dict(b)


def _brief_out(b: Dict[str, Any]) -> Dict[str, Any]:
    from qc6 import briefs
    return {k: b[k] for k in ("id", "site_id", "url", "model", "sections", "status", "created_at", "updated_at")} | {
        "order": list(briefs.SECTIONS), "labels": briefs.LABELS}


async def _page_text(site: Dict[str, Any], url: str) -> str:
    from qc6.linkgraph import main_text_words
    from qc6.workers.extras import fetch_html
    try:
        return " ".join(main_text_words(await fetch_html(url, site) or ""))[:2500]
    except httpx.HTTPError:
        return ""


@app.post("/api/v2/sites/{site_id}/briefs", status_code=201)
async def make_brief(site_id: int, body: BriefIn, me=Depends(current_member)):
    """Write a content brief for one page with the local model. Saved as a draft; every section can be edited."""
    from qc6 import ai, briefs
    can_edit(me)
    s = await site_for(site_id, me)
    pool = await get_pool()
    try:
        ev = await briefs.evidence(pool, site_id, body.url, await _page_text(s, body.url))
    except LookupError:
        raise problem(404, "QC hasn't checked that page", "Briefs are written for pages from a check of this site.")
    try:
        written = await briefs.write(ev)
    except ai.AIUnavailable as e:
        raise problem(503, "The local AI isn't available", str(e))
    secs = {k: {"text": v, "edited": False, "written_at": briefs.now()} for k, v in written.items()}
    row = await repo.insert_content_briefs_for_make_brief(pool, site_id, body.url, ai.config()["model"], secs, ev, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "brief.create", f"brief:{row['id']}", {"url": body.url})
    return _brief_out(dict(row))


@app.get("/api/v2/sites/{site_id}/briefs")
async def list_briefs(site_id: int, url: str = "", me=Depends(current_member)):
    await site_for(site_id, me)
    rows = await repo.list_content_briefs_for_list_briefs(await get_pool(), site_id, url)
    return {"briefs": [_brief_out(dict(r)) for r in rows]}


@app.get("/api/v2/briefs/{brief_id}")
async def get_brief(brief_id: int, me=Depends(current_member)):
    return _brief_out(await _brief_row(await get_pool(), brief_id, me))


@app.get("/api/v2/briefs/{brief_id}/brief.md")
async def brief_markdown(brief_id: int, me=Depends(current_member)):
    from fastapi import Response
    from qc6 import briefs
    b = await _brief_row(await get_pool(), brief_id, me)
    return Response(briefs.markdown(b), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="content-brief-{brief_id}.md"'})


@app.put("/api/v2/briefs/{brief_id}/sections/{name}")
async def edit_brief_section(brief_id: int, name: str, body: SectionIn, me=Depends(current_member)):
    """A person's edit. Marked as edited, so writing other sections again never touches it."""
    from qc6 import briefs
    can_edit(me)
    if name not in briefs.SECTIONS:
        raise problem(404, "No such section")
    pool = await get_pool()
    await _brief_row(pool, brief_id, me)
    row = await repo.update_content_briefs_for_edit_brief_section(pool, brief_id, name, {"text": body.text.strip(), "edited": True, "written_at": briefs.now(), "edited_by": me.get("name") or me["email"]})
    return _brief_out(dict(row))


@app.post("/api/v2/briefs/{brief_id}/sections/{name}/rewrite")
async def rewrite_brief_section(brief_id: int, name: str, me=Depends(current_member)):
    """Write one section again with the local model; the other sections (and their hand edits) stay as they are."""
    from qc6 import ai, briefs
    can_edit(me)
    if name not in briefs.SECTIONS:
        raise problem(404, "No such section")
    pool = await get_pool()
    b = await _brief_row(pool, brief_id, me)
    keep = {k: v.get("text", "") for k, v in (b["sections"] or {}).items() if k != name}
    try:
        out = await briefs.write(dict(b["evidence"] or {}), only=name, keep=keep)
    except ai.AIUnavailable as e:
        raise problem(503, "The local AI isn't available", str(e))
    row = await repo.update_content_briefs_for_edit_brief_section(pool, brief_id, name, {"text": out.get(name, ""), "edited": False, "written_at": briefs.now()})
    return _brief_out(dict(row))


@app.delete("/api/v2/briefs/{brief_id}")
async def delete_brief(brief_id: int, me=Depends(current_member)):
    can_edit(me)
    pool = await get_pool()
    await _brief_row(pool, brief_id, me)
    await repo.delete_content_briefs_for_delete_brief(pool, brief_id)
    return {"ok": True}


@app.get("/api/v2/fixes/{fix_id}/ai")
async def ai_list(fix_id: int, me=Depends(current_member)):
    pool = await get_pool()
    await _fix_row(pool, fix_id, me)
    rows = await repo.list_ai_suggestions_for_ai_list(pool, fix_id)
    return {"suggestions": [dict(r) for r in rows]}


class AIDecision(BaseModel):
    status: str
    final: Optional[Dict[str, Any]] = None


@app.patch("/api/v2/ai/{sid}")
async def ai_decide(sid: int, body: AIDecision, me=Depends(current_member)):
    """Approve (optionally with edits) or reject a draft. Approving adds a note to the fix's history."""
    from qc6 import ai
    can_edit(me)
    if body.status not in ("approved", "rejected"):
        raise problem(400, "Approve or reject the draft")
    pool = await get_pool()
    a = await repo.get_ai_suggestions_for_ai_decide(pool, sid, me["workspace_id"])
    if a is None:
        raise problem(404, "Draft not found")
    final = None
    if body.status == "approved":
        merged = {**(a["draft"] or {}), **(body.final or {})}
        final = ai.clean(a["kind"], merged)                     # edited text is plain text too, with the same length checks
    approve_fix = body.status == "approved" and a["fix_id"]
    try:
        # one transaction: the draft's decision and the fix's note are written together or not at all. Approving a
        # draft of a superseded fix is refused before either write; rejecting one only touches the draft.
        async with pool.acquire() as conn:
            async with conn.transaction():
                if approve_fix:
                    await services.lock_fix_unless_superseded(conn, a["fix_id"])
                row = await repo.update_ai_suggestions_for_ai_decide(conn, sid, body.status, final, me["id"])
                if approve_fix:
                    await services.update_fix_in(conn, a["fix_id"], me["id"], comment="Approved an AI draft: " +
                                                 (f"title \"{final.get('title')}\"" if final.get("title") else "; ".join(final.get("steps", [])[:2]))[:500])
    except services.Superseded as e:
        raise _superseded_problem(e)
    await services.log(pool, me["workspace_id"], me["id"], f"ai.{body.status}", f"ai:{sid}", {})
    return dict(row)


# ------------------------------------------------------------------ delete
@app.delete("/api/v2/runs/{run_id}")
async def delete_run(run_id: int, me=Depends(current_member)):
    """Delete a check (full or spot) with its pages, findings, visits, scores and files. Not while it runs."""
    from qc6 import deletion
    can_edit(me)
    pool = await get_pool()
    if not await repo.value_runs_for_delete_run(pool, run_id, me["workspace_id"]):
        raise problem(404, "Check not found")
    try:
        out = await deletion.delete_check(pool, run_id)
    except deletion.Refused as e:
        raise problem(409, "This check can't be deleted now", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "run.delete", f"run:{run_id}", out)
    return out


@app.delete("/api/v2/journeys/{journey_id}")
async def delete_journey(journey_id: int, me=Depends(current_member)):
    from qc6 import deletion
    can_edit(me)
    pool = await get_pool()
    if not await repo.value_journeys_for_delete_journey(pool, journey_id, me["workspace_id"]):
        raise problem(404, "Journey not found")
    out = await deletion.delete_journey(pool, journey_id)
    await services.log(pool, me["workspace_id"], me["id"], "journey.delete", f"journey:{journey_id}", out)
    return out


class SiteDelete(BaseModel):
    confirm: str


@app.delete("/api/v2/sites/{site_id}")
async def delete_site(site_id: int, body: SiteDelete, me=Depends(current_member)):
    """Delete a site and everything QC stored about it. Owners only; type the site's name to confirm."""
    from qc6 import deletion
    if me["role"] != "owner":
        raise problem(403, "Only an owner can delete a site")
    s = await site_for(site_id, me)
    if body.confirm.strip() != s["name"]:
        raise problem(400, "Type the site's name to confirm", f'Type "{s["name"]}" exactly.')
    pool = await get_pool()
    try:
        out = await deletion.delete_site(pool, site_id)
    except deletion.Refused as e:
        raise problem(409, "The site can't be deleted now", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "site.delete", f"site:{site_id}", out)
    return out


class ClearIn(BaseModel):
    confirm: str = ""


@app.post("/api/v2/workspace/clear-data")
async def clear_data(body: ClearIn, me=Depends(current_member)):
    """Clear all data: every site, check, list, problem and ticket of the workspace, and their files. Owners only;
    type DELETE to confirm. Accounts and the audit log stay."""
    from qc6 import deletion
    if me["role"] != "owner":
        raise problem(403, "Only an owner can clear all data")
    if body.confirm.strip() != deletion.CLEAR_WORD:
        raise problem(400, "Type DELETE to confirm", f'Type "{deletion.CLEAR_WORD}" in capitals.')
    pool = await get_pool()
    try:
        out = await deletion.clear_workspace_data(pool, me["workspace_id"])
    except deletion.Refused as e:
        raise problem(409, "The data can't be cleared now", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "workspace.clear_data", f"workspace:{me['workspace_id']}", out)
    return out


def _listener_gone(conn) -> bool:
    """The pooled connection a stream LISTENs on has died. asyncpg then detaches it from us: every call on it raises
    InterfaceError ("released back to the pool"), which counts as gone too."""
    import asyncpg
    try:
        return conn.is_closed()
    except asyncpg.InterfaceError:
        return True


@app.get("/api/v2/stream")
async def stream(run: int, request: Request, me=Depends(current_member)):
    """Server-Sent Events for one run: progress, visitor steps, journeys, completion."""
    pool = await get_pool()
    ok = await repo.value_runs_for_stream(pool, run, me["workspace_id"])
    if not ok:
        raise problem(404, "Run not found")
    queue: asyncio.Queue = asyncio.Queue(maxsize=1000)

    def on_msg(conn, pid, channel, payload):
        try:
            data = json.loads(payload)
        except ValueError:
            return
        if data.get("run") == run and not queue.full():
            queue.put_nowait(data)

    conn = await pool.acquire()
    await conn.add_listener("qc6", on_msg)

    async def gen():
        try:
            yield "retry: 3000\n\n"
            last_beat = time.monotonic()
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=1.0)
                    yield f"event: {ev.get('event', 'message')}\ndata: {json.dumps(ev, default=str)}\n\n"
                    if ev.get("event") in ("completed", "failed"):
                        break
                except asyncio.TimeoutError:
                    if _listener_gone(conn):
                        # the database connection behind LISTEN is gone (outage, server restart): end the stream
                        # rather than keep it open in silence; the page opens a new one when the database is back
                        break
                    if time.monotonic() - last_beat > 15:
                        yield ": keep-alive\n\n"
                        last_beat = time.monotonic()
        finally:
            # When the browser goes away Starlette cancels this stream, and inside that cancellation every await is
            # cancelled again before it finishes: the connection was never given back, and after ten closed Live
            # pages (the pool's size) no request could get one. Shielded, and bounded by the release timeout (after
            # which asyncpg closes the connection).
            with anyio.CancelScope(shield=True):
                if not _listener_gone(conn):
                    await conn.remove_listener("qc6", on_msg)
                    await pool.release(conn, timeout=10)
                # else: asyncpg has already taken the dead connection back from us (and will replace it)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ templates, pages, visits
@app.get("/api/v2/sites/{site_id}/templates")
async def templates_(site_id: int, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rows = await repo.list_templates_for_templates_(pool, site_id)
    return {"templates": [dict(r) for r in rows]}


@app.get("/api/v2/sites/{site_id}/page")
async def page(site_id: int, url: str, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    p = await repo.get_pages_for_page(pool, site_id, url)
    if p is None:
        raise problem(404, "We haven't checked this page yet")
    v = await repo.get_visits_for_page(pool, site_id, url)
    fixes = await repo.list_findings_for_page(pool, site_id, url)
    return {"page": dict(p), "visit": dict(v) if v else None, "fixes": [dict(f) for f in fixes]}


@app.get("/api/v2/sites/{site_id}/page/seo")
async def page_seo(site_id: int, url: str, run: Optional[int] = None, me=Depends(current_member)):
    """SEO-1a: one status per SEO element of one page in one check (the latest that has it, or ?run=), derived on read
    from that check's findings and its judged record (qc6.seo_status). Read-only."""
    from qc6 import seo_status as SS
    await site_for(site_id, me)
    pool = await get_pool()
    checks = [dict(r) for r in await repo.list_runs_for_page_seo(pool, site_id, url)]
    if not checks:
        raise problem(404, "We haven't checked this page yet")
    if run is None:
        run = checks[0]["id"]
    elif run not in {c["id"] for c in checks}:
        raise problem(404, "That check doesn't have this page")
    status = await SS.page_status(pool, run, url, os.path.join(settings.data_dir, "runs", str(run), "coverage.db"))
    if status is None:
        raise problem(404, "That check doesn't have this page")
    return {**status, "checks": checks}


@app.get("/api/v2/sites/{site_id}/pages")
async def pages(site_id: int, q: str = "", limit: int = Query(50, le=500), me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await repo.value_runs_for_pages(pool, site_id)
    rows = await repo.list_pages_for_pages(pool, rid, q, limit)
    return {"pages": [dict(r) for r in rows]}


INVENTORY_FILTERS = ("status", "template", "segment", "topic", "indexable", "indexability", "reason", "canonical", "depth_min",
                     "crawl_depth", "crawl_depth_max", "source", "crawlability", "fixes", "change", "q")


async def _inventory_run(site_id: int, run: Optional[int], pool) -> int:
    from qc6.inventory import checks_with_pages
    checks = await checks_with_pages(pool, site_id)
    if not checks:
        raise problem(404, "No finished check yet", "Pages appear here after the first check.")
    if run is None:                                   # the latest check of the whole site, not a spot check
        return next((c["id"] for c in checks if not c["spot"]), checks[0]["id"])
    if run not in {c["id"] for c in checks}:
        raise problem(404, "That check isn't one of this site's finished checks")
    return run


@app.get("/api/v2/sites/{site_id}/inventory")
async def inventory(site_id: int, request: Request, run: Optional[int] = None, sort: str = "url", desc: bool = False,
                    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), me=Depends(current_member)):
    """Every page of a check, filterable: status, page type, indexable, canonical, depth, open fixes, new / gone / changed."""
    from qc6.inventory import checks_with_pages, list_pages
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    f = {k: request.query_params.get(k) for k in INVENTORY_FILTERS if request.query_params.get(k)}
    try:
        out = await list_pages(pool, site_id, rid, f, sort, desc, limit, offset)
    except ValueError:
        raise problem(400, "Check the filters", "template, depth_min, crawl_depth and crawl_depth_max are numbers.")
    out["checks"] = await checks_with_pages(pool, site_id)
    return out


@app.get("/api/v2/sites/{site_id}/inventory.csv")
async def inventory_csv(site_id: int, request: Request, run: Optional[int] = None, me=Depends(current_member)):
    from qc6.inventory import csv_rows
    s = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    f = {k: request.query_params.get(k) for k in INVENTORY_FILTERS if request.query_params.get(k)}
    name = re.sub(r"[^a-z0-9.-]+", "-", s["primary_host"].lower())
    return StreamingResponse(csv_rows(pool, site_id, rid, f), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="pages-{name}-check-{rid}.csv"'})


@app.get("/api/v2/runs/{run_id}/ops-ticket")
async def run_ops_ticket(run_id: int, me=Depends(current_member)):
    """The check's URL QC in plain numbers (pages, broken links, redirects, broken images, each with the pages they are
    on) and a ready-to-paste ticket for the Ops team."""
    from qc6 import ops_ticket
    pool = await get_pool()
    run = await repo.get_runs_for_run_ops_ticket(pool, run_id, me["workspace_id"])
    if run is None:
        raise problem(404, "Check not found")
    site = dict(await repo.get_sites_for_run_ops_ticket(pool, run["site_id"]))
    source = await repo.value_url_lists_for_run_ops_ticket(pool, run_id) or ""
    q = await asyncio.to_thread(ops_ticket.collect, run_id, ops_ticket.LIST_TOP)
    if q is None:
        raise problem(404, "No URL data for this check", "It is made when a page check runs.")
    t = ops_ticket.ticket(q, dict(run), site, source)
    return {"run_id": run_id, "status": run["status"], "qc": q, "ticket": t}


@app.get("/api/v2/runs/{run_id}/anchors")
async def run_anchors(run_id: int, me=Depends(current_member)):
    """Internal anchor text: generic anchors ("click here"), links without text, most used anchors, and pages every
    link names the same way (or never the same way twice)."""
    from qc6 import facts
    pool = await get_pool()
    if not await repo.value_runs_for_run_anchors(pool, run_id, me["workspace_id"]):
        raise problem(404, "Check not found")
    try:
        return await asyncio.to_thread(facts.anchors, run_id)
    except FileNotFoundError:
        raise problem(404, "No link data for this check", "It is made when a page check finishes.")


_inspect_gate = asyncio.Semaphore(4)


class ExtractTestIn(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    rules: List[Dict[str, Any]] = Field(max_length=50)


@app.post("/api/v2/sites/{site_id}/extract/test")
async def extract_test(site_id: int, body: ExtractTestIn, me=Depends(current_member)):
    """Try extraction rules on one page, fetched now (one request, the way QC always identifies itself)."""
    can_edit(me)
    site = await site_for(site_id, me)
    from qc6 import extraction, inspector
    try:
        ex = extraction.Extractor(extraction.validate(body.rules))
    except extraction.ExtractError as e:
        raise problem(400, "Check the custom extraction", str(e))
    if _inspect_gate.locked():
        raise problem(429, "Other pages are being fetched", "Try again in a few seconds.")
    async with _inspect_gate:
        try:
            got = await inspector.fetch(site, body.url.strip())
        except ValueError as e:
            raise problem(400, "Can't fetch that address", str(e))
        except Exception as e:                                         # network trouble: say what happened
            from qcv5.core.request_errors import describe_request_exception
            raise problem(502, "The page couldn't be fetched", describe_request_exception(e))
    values = await asyncio.to_thread(ex.run, got["html"] or "")
    return {"url": body.url, "final_url": got["final_url"], "status": got["status"], "values": values}


@app.get("/api/v2/sites/{site_id}/extract")
async def extract_results(site_id: int, run: Optional[int] = None, q: str = Query("", max_length=200), offset: int = 0,
                          limit: int = Query(100, le=500), me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    if run is not None and not await repo.value_runs_for_extract_results(pool, run, site_id):
        raise problem(404, "Check not found")
    from qc6 import extraction
    return await extraction.results(pool, site_id, run, q.strip(), max(0, offset), limit)


@app.get("/api/v2/sites/{site_id}/extract.csv")
async def extract_csv(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    site = await site_for(site_id, me)
    pool = await get_pool()
    from qc6 import extraction
    rid = run if run is not None else await extraction.latest_run(pool, site_id)
    if rid is None or not await repo.value_runs_for_extract_results(pool, rid, site_id):
        raise problem(404, "No extracted data yet", "Add extraction rules, then run a check.")
    res = await extraction.results(pool, site_id, rid, limit=1)
    names = [r["name"] for r in (site["settings"] or {}).get("custom_extract") or []]
    names += [n for n in res["names"] if n not in names]

    async def gen():
        async for chunk in extraction.csv_rows(pool, rid, names):
            yield chunk.encode("utf-8")
    host = (site["primary_host"] or "site").replace(":", "_")
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="extraction-{host}-check{rid}.csv"'})


async def _custom_js_rows(site: Dict[str, Any], run: Optional[int]):
    pool = await get_pool()
    rid = run or await repo.value_visits_for_custom_js_rows(pool, site["id"])
    if run and not await repo.value_runs_for_extract_results(pool, run, site["id"]):
        raise problem(404, "No such check for this site")
    rows = [] if rid is None else await repo.list_visits_for_custom_js_rows(pool, rid)
    names = [r["name"] for r in (site["settings"] or {}).get("custom_js") or []]
    for r in rows:
        for n in r["js"] or {}:
            if n not in names:
                names.append(n)
    return rid, names, [{"url": r["page_url"], "device": r["device"], "values": dict(r["js"] or {})} for r in rows]


@app.get("/api/v2/sites/{site_id}/custom-js")
async def custom_js_results(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """What your JavaScript snippets returned on each page the last full check opened in a browser."""
    site = await site_for(site_id, me)
    rid, names, rows = await _custom_js_rows(site, run)
    flagged = {n: sum(1 for r in rows if (r["values"].get(n) or {}).get("flag")) for n in names}
    errors = {n: sum(1 for r in rows if "error" in (r["values"].get(n) or {})) for n in names}
    return {"run_id": rid, "names": names, "rows": rows[:2000], "total": len(rows), "flagged": flagged, "errors": errors}


@app.get("/api/v2/sites/{site_id}/custom-js.csv")
async def custom_js_csv(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    import csv as _csv
    import io as _io
    from qc6.inventory import _cell
    site = await site_for(site_id, me)
    rid, names, rows = await _custom_js_rows(site, run)
    if rid is None:
        raise problem(404, "No JavaScript results yet", "Run a full check (with the browser) after saving a snippet.")
    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["URL", "Device"] + names)
    for r in rows:
        cells = []
        for n in names:
            v = r["values"].get(n) or {}
            x = ("Error: " + v["error"]) if "error" in v else v.get("value")
            cells.append(_cell(x if isinstance(x, str) or x is None else json.dumps(x, ensure_ascii=False)))
        w.writerow([_cell(r["url"]), r["device"]] + cells)
    host = (site["primary_host"] or "site").replace(":", "_")
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="javascript-{host}-check{rid}.csv"'})


@app.get("/api/v2/sites/{site_id}/runs/{run_id}/crawl-file")
async def save_crawl_file(site_id: int, run_id: int, me=Depends(current_member)):
    """The check as one .qccrawl file (pages, problems on each page, the summary), to keep or open elsewhere."""
    from starlette.background import BackgroundTask
    from qc6 import crawl_file
    site = await site_for(site_id, me)
    pool = await get_pool()
    st = await repo.value_runs_for_save_crawl_file(pool, run_id, site_id)
    if st is None:
        raise problem(404, "No such check for this site")
    if st not in ("completed", "cancelled", "paused"):
        raise problem(409, "This check hasn't finished", "Save it once it has finished.")
    path = await crawl_file.save(pool, site, run_id)
    host = (site["primary_host"] or "site").replace(":", "_")
    return FileResponse(path, filename=f"{host}-check{run_id}{crawl_file.EXT}", media_type="application/zip",
                        background=BackgroundTask(os.unlink, path))


@app.post("/api/v2/crawl-files")
async def open_crawl_file(request: Request, me=Depends(current_member)):
    """Open a saved .qccrawl file: it becomes a check of its site (made if new), with its own results."""
    from qc6 import crawl_file
    can_edit(me)
    saved = await _save_uploads(request)
    pool = await get_pool()
    try:
        path, name = saved[0]
        try:
            return await crawl_file.open_file(pool, me, path, name)
        except crawl_file.CrawlFileError as e:
            raise problem(400, "That crawl file can't be opened", str(e))
        except (ValueError, KeyError, TypeError) as e:
            raise problem(400, "That crawl file can't be opened", f"Part of it is damaged ({type(e).__name__}).")
    finally:
        for p, _ in saved:
            if os.path.exists(p):
                os.unlink(p)


# ------------------------------------------------------------------ log file analysis
LOG_VIEWS = ("all", "not_in_check", "not_crawled", "errors", "redirects")


async def _log_analysis(site_id: int, aid: int, pool) -> Dict[str, Any]:
    row = await repo.get_log_analyses_for_log_analysis(pool, aid, site_id)
    if row is None:
        raise problem(404, "No such log analysis")
    return dict(row)


@app.post("/api/v2/sites/{site_id}/logs", status_code=201)
async def upload_logs(site_id: int, request: Request, me=Depends(current_member)):
    """Upload server access logs (Apache / Nginx combined, IIS / W3C; plain, .gz or .zip). Counts what search engine
    bots requested and compares it with the site's latest check. Only the counts are kept, not the log."""
    from qc6 import log_files
    can_edit(me)
    site = await site_for(site_id, me)
    saved = await _save_uploads(request)
    form = await request.form()
    verify = str(form.get("verify") or "").lower() in ("1", "true", "on", "yes")
    pool = await get_pool()
    try:
        try:
            got = await asyncio.to_thread(log_files.analyse, saved, site, verify)
        except log_files.LogError as e:
            raise problem(400, "That log can't be read", str(e))
        except (zipfile.BadZipFile, OSError, EOFError) as e:
            raise problem(400, "That log can't be read", f"The file is damaged or not a log ({type(e).__name__}).")
    finally:
        for p_, _ in saved:
            if os.path.exists(p_):
                os.unlink(p_)
    if not got["rows"]:
        raise problem(400, "No search engine bot requests in that log",
                      f"QC read {got['summary']['lines']:,} lines and found no requests from known bots to {site['primary_host']}.")
    try:
        rid = await _inventory_run(site_id, None, pool)
    except HTTPException:
        rid = None
    async with pool.acquire() as conn:
        async with conn.transaction():
            aid = await repo.insert_log_analyses_for_upload_logs(conn, site_id, rid, [n for _, n in saved], got["summary"], me["id"])
            rows = got["rows"]
            for i in range(0, len(rows), 5000):
                part = rows[i:i + 5000]
                await repo.insert_log_urls_for_upload_logs(conn, aid, [r[0] for r in part], [r[1] for r in part], [r[2] for r in part], [r[3] for r in part], [json.dumps(r[4]) for r in part], [r[5] for r in part])
    await services.log(pool, me["workspace_id"], me["id"], "logs.upload", f"site:{site_id}",
                       {"files": len(saved), "bot_requests": got["summary"]["bot_requests"]})
    return await log_summary(site_id, aid, me)


@app.get("/api/v2/sites/{site_id}/logs")
async def list_logs(site_id: int, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rows = await repo.list_log_analyses_for_list_logs(pool, site_id)
    return {"analyses": [dict(r) for r in rows]}


@app.get("/api/v2/sites/{site_id}/logs/{aid}")
async def log_summary(site_id: int, aid: int, me=Depends(current_member)):
    """An analysis: bots, statuses, requests per day, and how the log compares with the check."""
    await site_for(site_id, me)
    pool = await get_pool()
    a = await _log_analysis(site_id, aid, pool)
    rid = a["run_id"]
    cmp = {"run_id": rid}
    if rid:
        from qc6.log_files import SEARCH_BOTS
        bots = list(SEARCH_BOTS)
        cmp.update(dict(await repo.get_log_urls_for_log_summary(pool, aid, rid, bots)))
    cmp["errors"] = await repo.count_log_urls_for_log_summary(pool, aid)
    cmp["redirects"] = await repo.count_redirected_log_urls(pool, aid)
    return {**{k: a[k] for k in ("id", "run_id", "file_names", "summary", "created_at")}, "compare": cmp}


async def _log_rows(site_id: int, aid: int, view: str, bot: Optional[str], limit: int, offset: int, pool):
    a = await _log_analysis(site_id, aid, pool)
    rid = a["run_id"] or 0
    if view == "not_crawled":
        from qc6.log_files import SEARCH_BOTS
        rows = await repo.list_pages_for_log_rows(pool, rid, aid, list(SEARCH_BOTS), limit, offset)
        total = await repo.count_pages_for_log_rows(pool, rid, aid, list(SEARCH_BOTS))
        return total, [dict(r) for r in rows]
    rows = await repo.list_log_urls(pool, aid, rid, bot, view, limit, offset)
    total = await repo.count_log_urls(pool, aid, rid, bot, view)
    return total, [dict(r) for r in rows]


@app.get("/api/v2/sites/{site_id}/logs/{aid}/urls")
async def log_urls(site_id: int, aid: int, view: str = "all", bot: Optional[str] = None,
                   limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), me=Depends(current_member)):
    if view not in LOG_VIEWS:
        raise problem(400, "Unknown view", ", ".join(LOG_VIEWS))
    await site_for(site_id, me)
    pool = await get_pool()
    total, rows = await _log_rows(site_id, aid, view, bot or None, limit, offset, pool)
    return {"total": total, "rows": rows}


@app.get("/api/v2/sites/{site_id}/logs/{aid}/urls.csv")
async def log_urls_csv(site_id: int, aid: int, view: str = "all", bot: Optional[str] = None, me=Depends(current_member)):
    if view not in LOG_VIEWS:
        raise problem(400, "Unknown view", ", ".join(LOG_VIEWS))
    await site_for(site_id, me)
    pool = await get_pool()
    _, rows = await _log_rows(site_id, aid, view, bot or None, 1_000_000, 0, pool)
    import io
    buf = io.StringIO()
    w = sheet_safe.writer(buf)                                    # SEC-1B: URLs from server logs
    w.writerow(["URL", "Bot", "Requests", "Last request", "Last status", "Status in the check"])
    for r in rows:
        w.writerow([r["url"], r["bot"] or "", r["hits"], r["last_at"].isoformat() if r["last_at"] else "", r["last_status"] or "",
                    r["check_status"] or ""])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="log-{aid}-{view}.csv"'})


@app.delete("/api/v2/sites/{site_id}/logs/{aid}")
async def delete_log(site_id: int, aid: int, me=Depends(current_member)):
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    await _log_analysis(site_id, aid, pool)
    await repo.delete_log_analyses_for_delete_log(pool, aid)
    await services.log(pool, me["workspace_id"], me["id"], "logs.delete", f"log:{aid}", {})
    return {"deleted": aid}


@app.get("/api/v2/connections")
async def connections(me=Depends(current_member)):
    """Which optional services this QC machine is set up for (switched on by the person running it, in its settings)."""
    from qc6 import backlinks
    from qc6.workers import extras
    return {"checks": extras.configured(), "backlinks": backlinks.configured(), "backlinks_provider": backlinks.provider()}


class BacklinksIn(BaseModel):
    pages: int = Field(default=100, ge=1, le=5000)


@app.post("/api/v2/sites/{site_id}/backlinks")
async def get_backlinks(site_id: int, body: BacklinksIn, me=Depends(current_member)):
    """Ask the configured backlink service (Moz, Majestic or Ahrefs) about the strongest pages of the latest check and
    keep the numbers on those pages (All pages shows them, sortable)."""
    from qc6 import backlinks
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, None, pool)
    urls = [r["url"] for r in await repo.list_pages_for_get_backlinks(pool, rid, body.pages)]
    if not urls:
        raise problem(404, "No pages to ask about", "The latest check has no page that answered 200.")
    try:
        got = await backlinks.fetch(urls)
    except backlinks.BacklinkError as e:
        raise problem(400, "The backlink service didn't answer", str(e))
    except httpx.HTTPError as e:
        raise problem(502, "The backlink service can't be reached", type(e).__name__)
    await repo.update_pages_for_get_backlinks(pool, rid, list(got), [json.dumps(v) for v in got.values()])
    await services.log(pool, me["workspace_id"], me["id"], "backlinks.fetch", f"site:{site_id}",
                       {"pages": len(got), "provider": backlinks.provider()})
    return {"run_id": rid, "pages": len(got), "provider": backlinks.provider()}


@app.get("/api/v2/sites/{site_id}/feed")
async def feed_info(site_id: int, me=Depends(current_member)):
    """Is the Looker Studio / Sheets data feed on? (The secret link is shown only when it is made.)"""
    from qc6 import feed
    site = await site_for(site_id, me)
    return feed.public_meta(site["settings"])


@app.post("/api/v2/sites/{site_id}/feed")
async def feed_create(site_id: int, request: Request, me=Depends(current_member)):
    """Make (or replace) the site's secret feed link. Returned once."""
    from qc6 import feed
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    token = await feed.create(pool, site_id)
    await services.log(pool, me["workspace_id"], me["id"], "feed.create", f"site:{site_id}", {})
    base = str(request.base_url).rstrip("/")
    return {"token": token, "urls": {n: f"{base}/api/v2/feed/{token}/{n}.csv" for n in feed.FILES}}


@app.delete("/api/v2/sites/{site_id}/feed")
async def feed_delete(site_id: int, me=Depends(current_member)):
    from qc6 import feed
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    await feed.remove(pool, site_id)
    await services.log(pool, me["workspace_id"], me["id"], "feed.remove", f"site:{site_id}", {})
    return {"ok": True}


@app.get("/api/v2/feed/{token}/{name}.csv")
async def feed_csv(token: str, name: str):
    """The feed itself: no sign-in, the secret link is the key (for Looker Studio, Google Sheets IMPORTDATA, Excel)."""
    from qc6 import feed
    if name not in feed.FILES:
        raise problem(404, "No such feed file", "checks.csv, problems.csv or segments.csv")
    pool = await get_pool()
    site = await feed.site_for_token(pool, token)
    if site is None:
        raise problem(404, "This feed link doesn't work", "It was replaced or turned off. Ask an editor for the new link.")

    async def gen():
        async for chunk in feed.rows(pool, site, name):
            yield chunk.encode("utf-8")
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'inline; filename="{name}.csv"', "Cache-Control": "no-store",
                                      "X-Robots-Tag": "noindex"})


@app.get("/api/v2/sites/{site_id}/segments")
async def segments_summary(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """Per segment of the latest (or a given) check: pages, OK / redirect / error pages, noindex pages and open problems."""
    site = await site_for(site_id, me)
    pool = await get_pool()
    rules = (site["settings"] or {}).get("segments") or []
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "segments": [], "rules": rules}
    rows = await repo.list_pages_for_segments_summary(pool, rid, site_id)
    by = {r["segment"]: dict(r) for r in rows}
    order = [r["name"] for r in rules] + sorted(k for k in by if k and k not in {r["name"] for r in rules}) + [""]
    out = [{**by[k], "segment": k or None} for k in order if k in by]
    return {"run_id": rid, "segments": out, "rules": rules}


@app.get("/api/v2/sites/{site_id}/structure")
async def site_structure(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """The site's shape in the latest (or a given) check: a folder tree three levels deep (pages, OK / redirect / error
    pages and pages with open problems per folder), pages per click depth, and the topics found in the text."""
    await site_for(site_id, me)                       # workspace check: 404 for a site outside it
    pool = await get_pool()
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "tree": None, "depth": [], "topics": []}
    rows = await repo.list_folder_counts_for_site_structure(pool, rid, site_id)
    keys = ("pages", "ok", "redirects", "errors", "with_problems")

    def node(name, path, page=False):
        return {"name": name, "path": path, "page": page, **{k: 0 for k in keys}, "children": {}}
    root = node("/", "/")
    for r in rows:
        cur, path = root, "/"
        for k in keys:
            cur[k] += r[k]
        for i, part in enumerate((r["a"], r["b"], r["c"])):
            if not part:
                break
            leaf = i == r["nseg"] - 1 and not r["slash"]          # the page itself, not a folder
            path = path + part + ("" if leaf else "/")
            key = part + ("" if leaf else "/")
            cur = cur["children"].setdefault(key, node(part, path, leaf))
            for k in keys:
                cur[k] += r[k]

    def finish(n, level=0):
        kids = sorted(n["children"].values(), key=lambda x: (x["page"], -x["pages"], x["name"]))   # folders first
        shown = [finish(k, level + 1) for k in kids[:25]]
        rest = kids[25:]
        if rest:
            shown.append({"name": f"{len(rest)} more", "path": None, "page": False, "children": [],
                          **{k: sum(x[k] for x in rest) for k in keys}})
        n["children"] = shown
        return n
    depth = await repo.list_depth_counts_for_site_structure(pool, rid, site_id)
    summ = await repo.value_runs_for_site_structure(pool, rid) or {}
    lg = (summ.get("link_graph") or {}) if isinstance(summ, dict) else {}
    return {"run_id": rid, "tree": finish(root), "depth": [dict(r) for r in depth], "topics": lg.get("topics") or [],
            "semantic_method": lg.get("semantic_method"), "low_relevance": lg.get("low_relevance"),
            "semantic_similar": lg.get("semantic_similar")}


@app.get("/api/v2/sites/{site_id}/crawl-graph")
async def crawl_graph(site_id: int, run: Optional[int] = None, nodes: int = Query(150, ge=10, le=400), me=Depends(current_member)):
    """The pages that matter most in a check (the home page and the strongest by internal links) and the internal links
    between them, for the crawl diagrams. Each page also names its parent in the crawl tree: a page that links to it,
    one step closer to the home page (the first page listed)."""
    from qc6 import facts as facts_mod, linkgraph
    await site_for(site_id, me)
    pool = await get_pool()
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "root": None, "nodes": [], "edges": [], "total_pages": 0}
    # PERF-1G: the ranking, the page count and the redirect map come from the database, and only the links that start
    # on a chosen page are read, instead of every page and every link of the check (a million of each at 1M pages).
    chosen = await repo.list_top_pages_for_crawl_graph(pool, rid, site_id, nodes)
    total_pages = await repo.count_pages_for_crawl_graph(pool, rid)
    index = {r["url"]: i for i, r in enumerate(chosen)}
    final_of = await repo.redirects_for_crawl_graph(pool, rid)
    links = os.path.join(facts_mod.facts_dir(rid), "links.parquet")
    src, dst = await asyncio.to_thread(linkgraph.load_edges, links, index, final_of, True)
    edges = [[int(a), int(b)] for a, b in zip(src.tolist(), dst.tolist())]
    # The crawl tree: breadth first from the home page along the links between the pages shown, so each page hangs
    # under a page that links to it, one step closer to the root. Without the home page in the check, the root is the
    # strong page that reaches the most of the others.
    out_links: Dict[int, List[int]] = {}
    for a, b in edges:
        out_links.setdefault(a, []).append(b)

    def bfs(root: int) -> Dict[int, int]:
        par, seen, frontier = {}, {root}, [root]
        while frontier:
            nxt = []
            for a in frontier:
                for b in sorted(out_links.get(a, ())):
                    if b not in seen:
                        seen.add(b)
                        par[b] = a
                        nxt.append(b)
            frontier = nxt
        return par
    root = next((i for i, r in enumerate(chosen) if r["depth"] == 0), None)
    if root is None and chosen:
        root = max(range(min(len(chosen), 25)), key=lambda i: (len(bfs(i)), -i))
    parent: Dict[int, int] = bfs(root) if root is not None else {}
    out = [{"id": i, "url": r["url"], "path": r["path"], "status": r["http_status"], "template": r["template"],
            "depth": r["depth"], "authority": r["authority"], "inlinks": r["inlinks"], "problems": r["problems"],
            "topic": r["topic"], "parent": parent.get(i)} for i, r in enumerate(chosen)]
    return {"run_id": rid, "root": root, "nodes": out, "edges": edges[:4000], "total_pages": total_pages, "total_edges": len(edges)}


@app.get("/api/v2/sites/{site_id}/sitemap.xml")
async def generate_sitemap(site_id: int, run: Optional[int] = None, images: bool = False, me=Depends(current_member)):
    """An XML sitemap made from a check: pages that answered 200 without a redirect, are indexable and canonical to
    themselves. Over 50,000 addresses: a ZIP of sitemap files plus a sitemap index."""
    from qc6 import site_checks
    site = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    rows = await repo.list_pages_for_generate_sitemap(pool, rid)
    urls = site_checks.sitemap_urls([dict(r) for r in rows])
    if not urls:
        raise problem(404, "No pages for a sitemap", "The check found no page that answered 200, is indexable and canonical to itself.")
    fin = await repo.value_runs_for_generate_sitemap(pool, rid)
    lastmod = fin.date().isoformat() if fin else None
    imgs = None
    if images:
        from qc6 import facts
        path = os.path.join(facts.facts_dir(rid), "images.parquet")
        if os.path.exists(path):
            def load():
                import duckdb
                con = duckdb.connect()
                try:
                    return repo.run_read_parquet_for_generate_sitemap(con, path=path).fetchall()
                finally:
                    con.close()
            want = set(urls)
            imgs = {u: list(v)[:1000] for u, v in await asyncio.to_thread(load) if u in want}
    host = re.sub(r"[^a-z0-9.-]+", "-", (site["primary_host"] or "site").lower())
    if len(urls) <= site_checks.SITEMAP_MAX:
        return Response(site_checks.sitemap_xml(urls, lastmod, imgs), media_type="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="sitemap-{host}-check{rid}.xml"'})
    import io
    import zipfile
    buf = io.BytesIO()
    base = site["base_url"].rstrip("/")
    names = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(0, len(urls), site_checks.SITEMAP_MAX):
            name = f"sitemap-{i // site_checks.SITEMAP_MAX + 1}.xml"
            names.append(name)
            z.writestr(name, site_checks.sitemap_xml(urls[i:i + site_checks.SITEMAP_MAX], lastmod, imgs))
        z.writestr("sitemap_index.xml", site_checks.sitemap_index([f"{base}/{n}" for n in names], lastmod))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="sitemaps-{host}-check{rid}.zip"'})


@app.get("/api/v2/sites/{site_id}/inspect")
async def inspect_page(site_id: int, url: str, live: bool = False, run_id: Optional[int] = None, me=Depends(current_member)):
    """The 11-tab HTML inspector for one page (qc6.inspector). Uses the HTML saved by a check when there is one;
    otherwise, only when asked (live=true), fetches the page once, from the site's own hosts."""
    import gzip
    import hashlib
    from qc6 import inspector
    site = await site_for(site_id, me)
    pool = await get_pool()
    row = await repo.get_pages_for_inspect_page(pool, site_id, url, run_id)
    rid = row["run_id"] if row else None
    run_dir = os.path.join(settings.data_dir, "runs", str(rid)) if rid else ""
    saved = os.path.join(run_dir, "html", hashlib.sha256(url.encode()).hexdigest()[:40] + ".html.gz") if rid else ""
    crawl = await asyncio.to_thread(inspector.crawl_facts, os.path.join(run_dir, "coverage.db"), url) if rid else {}
    if not live and saved and os.path.exists(saved):
        def read() -> str:
            with gzip.open(saved, "rb") as f:
                return f.read(inspector.MAX_HTML).decode("utf-8", "replace")
        html = await asyncio.to_thread(read)
        res = await asyncio.to_thread(inspector.analyse, html, url, status=row["http_status"], final_url=row["final_url"] or url,
                                      primary_host=site["primary_host"], crawl=crawl, source=f"saved in check {rid}")
        return {**res, "run_id": rid}
    if not live:
        raise problem(409, "No saved HTML for this page",
                      "Fetch the page now to inspect it (one request to your site, made the way QC always identifies itself).")
    if _inspect_gate.locked():
        raise problem(429, "Other pages are being inspected", "Try again in a few seconds.")
    async with _inspect_gate:
        try:
            got = await inspector.fetch(site, url)
        except ValueError as e:
            raise problem(400, "Can't inspect that address", str(e))
        except Exception as e:                                         # network trouble: say what happened
            from qcv5.core.request_errors import describe_request_exception
            raise problem(502, "The page couldn't be fetched", describe_request_exception(e))
    res = await asyncio.to_thread(inspector.analyse, got["html"], url, status=got["status"], final_url=got["final_url"],
                                  headers=got["headers"], redirects=got["redirects"], ms=got["ms"],
                                  primary_host=site["primary_host"], robots_text=got["robots_text"], crawl=crawl,
                                  source="fetched now")
    return {**res, "run_id": rid}


@app.get("/api/v2/runs/{run_id}/html")
async def run_html(run_id: int, url: str, download: bool = False, me=Depends(current_member)):
    """The HTML QC received for one page in this check (kept only when QC6_KEEP_HTML=true). Sent as plain text,
    never as a page, so nothing in it runs in QC's own window."""
    import gzip
    import hashlib
    from fastapi import Response
    pool = await get_pool()
    if not await repo.value_runs_for_run_html(pool, run_id, me["workspace_id"]):
        raise problem(404, "Check not found")
    hdir = os.path.join(settings.data_dir, "runs", str(run_id), "html")
    path = os.path.join(hdir, hashlib.sha256(url.encode()).hexdigest()[:40] + ".html.gz")
    if not os.path.exists(path):
        from qc6 import html_store
        raise problem(404, "No saved HTML for this page",
                      "QC keeps page HTML only when QC6_KEEP_HTML=true is set on the server; checks made after that have it."
                      if not html_store.enabled() else "This page wasn't fetched in this check, or the check was made before HTML was kept.")
    def read() -> bytes:
        with gzip.open(path, "rb") as f:
            return f.read(8 * 1024 * 1024 + 1)
    data = await asyncio.to_thread(read)
    truncated = len(data) > 8 * 1024 * 1024
    headers = {"X-Truncated": "1" if truncated else "0", "Content-Security-Policy": "default-src 'none'; sandbox"}
    if download:
        host = re.sub(r"[^a-z0-9.-]+", "-", urllib.parse.urlsplit(url).netloc.lower())
        headers["Content-Disposition"] = f'attachment; filename="{host}-check-{run_id}.html.txt"'
    return Response(data[:8 * 1024 * 1024], media_type="text/plain; charset=utf-8", headers=headers)


async def _run_site(run_id: int, me) -> Dict[str, Any]:
    pool = await get_pool()
    r = await repo.get_runs_for_run_site(pool, run_id, me["workspace_id"])
    if r is None:
        raise problem(404, "Check not found")
    return dict(r)


def _report_out(r: Dict[str, Any]) -> Dict[str, Any]:
    from qc6.report_centre import KINDS
    d = r.get("detail") or {}
    kind = r.get("kind") or "package"
    return {"id": r["id"], "run_id": r["run_id"], "kind": kind, "label": KINDS.get(kind, {}).get("label", kind),
            "file_name": r["file_name"], "status": r["status"], "size_bytes": r["size_bytes"],
            "files": r["files"], "rows": d.get("rows") or {}, "seconds": d.get("seconds"), "error": r["error"],
            "downloads": r["downloads"], "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "finished_at": r["finished_at"].isoformat() if r["finished_at"] else None,
            "download": f"/api/v2/reports/{r['id']}/download" if r["status"] == "ready" else None}


@app.get("/api/v2/runs/{run_id}/reports")
async def run_reports(run_id: int, me=Depends(current_member)):
    """The stored reports of a check (newest first) with their files, size and status: report packages and, since
    Phase 3.5, the Excel and PDF reports built in the Report Centre (each has `kind`; packages are kind 'package')."""
    await _run_site(run_id, me)
    rows = await repo.list_reports_for_run_reports(await get_pool(), run_id)
    return {"reports": [_report_out(dict(r)) for r in rows]}


class BuildReportBody(BaseModel):
    kind: str = Field("package", max_length=40)


@app.post("/api/v2/runs/{run_id}/reports", status_code=202)
async def build_run_report(run_id: int, body: Optional[BuildReportBody] = None, me=Depends(current_member)):
    """(Re)build a report of a check, queued for the worker's report loop. Without a body: the complete report package
    (as before). {"kind": ...} (Phase 3.5, Report Centre): one of the Excel or PDF reports; asking again while one
    waits returns the same job."""
    from qc6 import report_centre
    can_edit(me)
    site = await _run_site(run_id, me)
    pool = await get_pool()
    kind = body.kind if body else "package"
    if kind not in report_centre.KINDS:
        raise problem(400, "Unknown report", f"Use one of: {', '.join(report_centre.KINDS)}.")
    if kind == "package":
        st = await repo.value_runs_for_build_run_report(pool, run_id)
        if st not in ("completed", "cancelled", "paused", "failed"):
            raise problem(409, "The check is still running", "The report package is made when it finishes.")
        from qc6 import report_package
        await report_package.enqueue(pool, run_id, site)          # built by the worker's report loop
        await services.log(pool, me["workspace_id"], me["id"], "report.build", f"run:{run_id}", {})
        return {"building": True}
    why = await report_centre.why_not(pool, run_id, kind)
    if why:
        raise problem(409, "This check can't give that report", why)
    rid = await report_centre.enqueue(pool, run_id, site, kind, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "report.build", f"run:{run_id}", {"kind": kind, "report": rid})
    return {"building": True, "id": rid, "kind": kind}


@app.get("/api/v2/sites/{site_id}/reports")
async def site_reports(site_id: int, me=Depends(current_member)):
    """The Reports screen: the site's checks, newest first (50), each with which reports it can give and the state of
    its stored report package. Read-only: nothing is built here."""
    await site_for(site_id, me)
    pool = await get_pool()
    runs = [dict(r) for r in await repo.list_runs_for_site_reports(pool, site_id)]
    stored: Dict[int, Dict[str, Any]] = {}
    pending: Dict[int, str] = {}
    for r in await repo.list_reports_for_site_reports(pool, site_id, [r["id"] for r in runs]):
        if r["status"] == "ready":
            stored.setdefault(r["run_id"], dict(r))
        elif r["status"] in ("queued", "building"):
            pending.setdefault(r["run_id"], r["status"])
        elif r["status"] == "failed" and r["run_id"] not in stored:
            stored.setdefault(r["run_id"], dict(r))
    out = []
    for r in runs:
        done = r["status"] == "completed"
        pkg = stored.get(r["id"])
        out.append({
            "id": r["id"], "kind": r["kind"], "status": r["status"], "spot": r["spot"], "pages": r["pages"], "score": r["score"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "finished_at": r["finished_at"].isoformat() if r["finished_at"] else None,
            # what this check can give (the same rules the download endpoints apply)
            "can": {"summary": done and not r["is_spot"],           # report.html / report.pdf ?run= : completed whole-site checks
                    "page_reports": done and r["has_pages"],        # export.* / non-domain / crawl file: a finished page list
                    "package": r["status"] in ("completed", "cancelled", "paused", "failed"),
                    # the component workbook (WI-6): a finished check with component results
                    "components": r["status"] in ("completed", "cancelled", "paused", "failed") and r["has_components"]},
            "package": None if pkg is None else _report_out({**pkg, "detail": {}}),
            "package_pending": pending.get(r["id"]),
        })
    return {"checks": out}


@app.get("/api/v2/reports/{report_id}/download")
async def download_report(report_id: int, me=Depends(current_member)):
    pool = await get_pool()
    r = await repo.get_reports_for_download_report(pool, report_id, me["workspace_id"])
    if r is None or r["status"] != "ready":
        raise problem(404, "Report not found", "It may still be building, or it was replaced by a newer one.")
    base = os.path.realpath(os.path.join(settings.data_dir, "runs", str(r["run_id"])))
    if not os.path.realpath(r["path"]).startswith(base + os.sep) or not os.path.exists(r["path"]):
        raise problem(404, "The report file is missing", "Build it again from the check.")
    from qc6.report_centre import KINDS
    await repo.update_reports_for_download_report(pool, report_id)
    await services.log(pool, me["workspace_id"], me["id"], "report.download", f"report:{report_id}", {})
    # the type comes from the kind (a fixed list), never from the stored row; the name was made from the host only
    media = KINDS.get(r["kind"], {}).get("type", "application/octet-stream")
    return FileResponse(r["path"], filename=r["file_name"], media_type=media,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@app.get("/api/v2/runs/{run_id}/report.zip")
async def run_report_zip(run_id: int, me=Depends(current_member)):
    """The latest complete report package of a check (Download complete report ZIP)."""
    await _run_site(run_id, me)
    rid = await repo.value_reports_for_run_report_zip(await get_pool(), run_id)
    if rid is None:
        raise problem(404, "No report package yet", "It is made when the check finishes; or build it now from the check.")
    return await download_report(rid, me)


@app.get("/api/v2/sites/{site_id}/sitemap-files")
async def sitemap_files(site_id: int, run: Optional[int] = None, show: str = "all", q: str = Query("", max_length=300),
                        offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000), me=Depends(current_member)):
    """The sitemap inventory of a check (default: the latest one that read the sitemaps): every sitemap file with its
    answer, size, addresses, time, redirects, attempts, validation and findings (qc6.sitemap_inventory). Read-only."""
    await site_for(site_id, me)
    from qc6 import sitemap_inventory
    if show not in sitemap_inventory.FILTERS:
        raise problem(400, "Unknown filter", f"Use one of: {', '.join(sitemap_inventory.FILTERS)}.")
    out = await sitemap_inventory.inventory(await get_pool(), site_id, settings.data_dir, run, show, q, offset, limit)
    if out is None:
        raise problem(404, "Check not found", "This site has no check with that number.")
    return out


@app.get("/api/v2/runs/{run_id}/queue")
async def run_queue(run_id: int, state: str = "all", q: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                    limit: int = Query(100, ge=1, le=500), me=Depends(current_member)):
    """The check's crawl queue: every page with its state, attempts, status, time taken and error; counts by state."""
    await _run_site(run_id, me)
    if state not in repo.QUEUE_STATES:
        raise problem(400, "Unknown state")
    from qc6.sqlite_ro import ro_uri
    import sqlite3
    path = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if not os.path.exists(path):
        raise problem(404, "No crawl queue for this check")
    pool = await get_pool()
    run = await repo.get_runs_for_run_queue(pool, run_id)
    srcs = {}
    lid = await repo.value_url_lists_for_run_queue(pool, run_id)

    def read():
        c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
        try:
            job = f"RUN{run_id}"
            counts = repo.queue_counts(c, job)
            total, rows = repo.queue_page(c, job, state, q, limit, offset)
            return counts, total, rows
        finally:
            c.close()
    counts, total, rows = await asyncio.to_thread(read)
    if lid and rows:
        srcs = {r["url"]: list(r["sources"]) for r in await repo.list_list_urls_for_run_queue(pool, lid, [r[1] for r in rows])}
    st = {"QUEUED": counts.get("PENDING", 0), "COMPLETED": counts.get("COMPLETED", 0),
          "FAILED": sum(counts.get(k, 0) for k in ("FAILED", "BLOCKED", "TIMED_OUT")), "EXCLUDED": counts.get("EXPLICITLY_EXCLUDED", 0)}
    st["TOTAL"] = sum(counts.values())
    names = {"PENDING": "QUEUED", "EXPLICITLY_EXCLUDED": "EXCLUDED"}
    return {"run_status": run["status"], "started_at": run["started_at"].isoformat() if run["started_at"] else None,
            "finished_at": run["finished_at"].isoformat() if run["finished_at"] else None, "counts": st, "by_state": counts,
            "total": total, "offset": offset, "limit": limit,
            "rows": [{"id": i, "url": u, "state": names.get(s_, s_), "attempts": a, "status": h, "ms": ms, "done_at": at,
                      "error": e, "sitemap": sm, "links": lk, "sources": srcs.get(u) or ([sm] if sm else [])}
                     for i, u, s_, a, h, ms, at, e, sm, lk in rows]}


@app.post("/api/v2/runs/{run_id}/queue/retry-failed", status_code=201)
async def retry_failed(run_id: int, me=Depends(current_member)):
    """A new URL list of this check's failed / blocked / timed-out pages (through the common intake), ready to start."""
    can_edit(me)
    await _run_site(run_id, me)
    from qc6.sqlite_ro import ro_uri
    import sqlite3
    path = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if not os.path.exists(path):
        raise problem(404, "No crawl queue for this check")

    def failed():
        c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
        try:
            return repo.failed_queue_urls(c, f"RUN{run_id}")
        finally:
            c.close()
    urls = await asyncio.to_thread(failed)
    if not urls:
        raise problem(409, "Nothing failed in this check")
    from qc6 import jobs
    pool = await get_pool()
    lid = await jobs.from_text(pool, me, "\n".join(urls), "list", f"{len(urls):,} failed pages of check {run_id}")
    await services.log(pool, me["workspace_id"], me["id"], "queue.retry_failed", f"run:{run_id}", {"urls": len(urls), "list": lid})
    return {"list_id": lid, "urls": len(urls)}


@app.get("/api/v2/runs/{run_id}/non-domain.xlsx")
async def non_domain_report(run_id: int, me=Depends(current_member)):
    """Non-Domain / environment URL audit of a check, on its own (also inside the report ZIP)."""
    site = await _run_site(run_id, me)
    pool = await get_pool()
    templates = {r["url"]: r["name"] for r in await repo.list_pages_for_non_domain_report(pool, run_id)}
    from qc6 import host_audit, report_cache
    import tempfile

    def make() -> bytes:                     # depends only on the check's crawl file, its templates and the host policy
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            host_audit.write_report(run_id, site, templates, tmp)
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)
    db = os.path.join(settings.data_dir, "runs", str(int(run_id)), "coverage.db")
    body = await report_cache.cached("non_domain_xlsx", [db], [run_id, templates, host_audit.policy_for(site).describe()], make)
    await services.log(pool, me["workspace_id"], me["id"], "report.non_domain", f"run:{run_id}", {})
    host = re.sub(r"[^a-z0-9.-]+", "-", site["primary_host"].lower())
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="qc-non-domain-urls-{host}-check{run_id}.xlsx"'})


@app.get("/api/v2/runs/{run_id}/package.zip")
async def run_package(run_id: int, me=Depends(current_member)):
    """Every data file of a check as CSV, in one ZIP (the V5 package: all link relationships, unique URLs, broken,
    redirect and external URLs, images, SEO page audit, sitemap audit, issues, reconciliation)."""
    pool = await get_pool()
    r = await repo.get_runs_for_run_package(pool, run_id, me["workspace_id"])
    if r is None:
        raise problem(404, "Check not found")
    path = (r["summary"] or {}).get("zip")
    base = os.path.realpath(os.path.join(settings.data_dir, "runs", str(run_id)))
    if not path or not os.path.realpath(path).startswith(base + os.sep) or not os.path.exists(path):
        # newer checks: the CSVs are inside the complete report ZIP (data/), made once
        rid = await repo.value_reports_for_run_package(pool, run_id)
        if rid is not None:
            return await download_report(rid, me)
        raise problem(404, "No data package for this check", "It is made when a page check finishes.")
    await services.log(pool, me["workspace_id"], me["id"], "report.package", f"run:{run_id}", {})
    host = re.sub(r"[^a-z0-9.-]+", "-", r["primary_host"].lower())
    return FileResponse(path, filename=f"qc-data-{host}-check-{run_id}.zip", media_type="application/zip")


@app.get("/api/v2/sites/{site_id}/export.{fmt}")
async def export_report(site_id: int, fmt: str, run: Optional[int] = None, me=Depends(current_member)):
    """The whole report of one check in one sheet: summary, problems, every page x problem with 'seen before' remarks."""
    from qc6 import export as ex
    if fmt not in ("csv", "xlsx", "zip", "workbook.xlsx", "report.xlsx"):
        raise problem(404, "Not found")
    s = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    name = f"qc-report-{re.sub(r'[^a-z0-9.-]+', '-', s['primary_host'].lower())}-check-{rid}.{fmt}"
    await services.log(pool, me["workspace_id"], me["id"], f"report.{fmt}", f"run:{rid}", {})
    if fmt == "csv":
        await ex.run_counts(pool, rid)   # Phase 3.4: a missing count record fails here, before any byte is streamed
        return StreamingResponse(ex.csv_stream(pool, s, rid), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})
    from starlette.background import BackgroundTask
    if fmt == "zip":
        path = await ex.zip_file(pool, s, rid, name[:-4] + ".csv")
        return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path), media_type="application/zip")
    if fmt == "report.xlsx":                    # the management report: dashboard, pivot summary, non-200 links, tickets
        from qc6 import smt_report
        path = await smt_report.report_file(pool, s, rid, cache=True)   # crawl-file figures reused (report_cache)
        if path is None:
            raise problem(404, "No link data for this check", "The management report needs a page check.")
        name = name.replace("qc-report-", "qc-management-report-").replace(".report.xlsx", ".xlsx")
    else:                                       # the full workbook (V5 layout) or the one-sheet report: reused while
        if fmt == "workbook.xlsx":              # every input is the same (R2), written off the event loop (R3)
            body = await ex.workbook_bytes(pool, s, rid)
            name = name.replace("qc-report-", "qc-audit-workbook-").replace(".workbook.xlsx", ".xlsx")
        else:
            body = await ex.xlsx_bytes(pool, s, rid)
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/v2/sites/{site_id}/compare")
async def compare_checks(site_id: int, a: int, b: int, me=Depends(current_member)):
    """Two checks side by side: pages added / gone / changed status, fixes new / confirmed / back again, score."""
    from qc6 import compare as cmp
    from qc6.inventory import compare
    await site_for(site_id, me)
    pool = await get_pool()
    try:
        out = await compare(pool, site_id, a, b)
    except ValueError as e:
        raise problem(400, str(e))
    except LookupError as e:
        raise problem(404, str(e))
    return {**out, **await cmp.details(pool, site_id, out["a"]["id"], out["b"]["id"])}


async def _compare_pair(site_id: int, a: int, b: int, pool) -> Tuple[int, int]:
    if a == b:
        raise problem(400, "Pick two different checks.")
    a, b = min(a, b), max(a, b)
    n = await repo.count_runs_for_compare_pair(pool, site_id, [a, b])
    if n != 2:
        raise problem(404, "Both checks must be finished checks of this site.")
    return a, b


@app.get("/api/v2/sites/{site_id}/compare/pages")
async def compare_pages(site_id: int, a: int, b: int, change: str, q: str = "", limit: int = Query(100, ge=1, le=500),
                        offset: int = Query(0, ge=0), me=Depends(current_member)):
    """The pages behind one change count (title changed, new issues, ...), with the value before and after."""
    from qc6 import compare as cmp
    await site_for(site_id, me)
    pool = await get_pool()
    a, b = await _compare_pair(site_id, a, b, pool)
    if change not in cmp.LABELS:
        raise problem(400, "Unknown change", f"Use one of: {', '.join(cmp.LABELS)}.")
    return await cmp.pages(pool, a, b, change, q, limit, offset)


@app.get("/api/v2/sites/{site_id}/compare/pages.csv")
async def compare_pages_csv(site_id: int, a: int, b: int, change: str, q: str = "", me=Depends(current_member)):
    from qc6 import compare as cmp
    s = await site_for(site_id, me)
    pool = await get_pool()
    a, b = await _compare_pair(site_id, a, b, pool)
    if change not in cmp.LABELS:
        raise problem(400, "Unknown change", f"Use one of: {', '.join(cmp.LABELS)}.")
    name = re.sub(r"[^a-z0-9.-]+", "-", s["primary_host"].lower())
    return StreamingResponse(cmp.csv_rows(pool, a, b, change, q), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="compare-{name}-{a}-vs-{b}-{change}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/opportunities")
async def opportunities(site_id: int, bucket: str = "", review: str = "", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                        min_impressions: int = Query(2500, ge=1), me=Depends(current_member)):
    """Pages ranked by QC's opportunity score, with the reasons in words and an action bucket (CrawlPulse FEAT-15)."""
    from qc6.opportunity import explain, page_opportunities
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, None, pool)
    d = await page_opportunities(pool, site_id, rid, min_impressions, with_reasons=0)
    reviews = {r["url"]: dict(r) for r in await repo.list_opportunity_reviews_for_opportunities(pool, site_id)}
    rows = [p for p in d["pages"] if (not bucket or p["bucket"] == bucket)
            and (not review or (reviews.get(p["url"], {}).get("status") or "open") == review)]
    page = explain(d, rows[offset:offset + limit])
    for p in page:
        p["review"] = reviews.get(p["url"])
    counts: Dict[str, int] = {}
    for p in d["pages"]:
        k = (reviews.get(p["url"], {}).get("status") or "open")
        counts[k] = counts.get(k, 0) + 1
    return {**{k: v for k, v in d.items() if k not in ("pages", "_explain")}, "total": len(rows), "review_counts": counts,
            "parts_labels": OPP_PARTS, "pages": page}


OPP_PARTS = {"T": "Problems on the page", "P": "Search demand close to page 1", "C": "Clicks below what its position earns",
             "R": "Visits (GA4)", "Q": "Content quality", "L": "Hard to reach by links"}


class ReviewIn(BaseModel):
    url: str = Field(max_length=2000)
    status: str = Field(pattern="^(accepted|dismissed|done|open)$")
    note: str = Field(default="", max_length=2000)
    score: Optional[float] = None


@app.post("/api/v2/sites/{site_id}/growth/opportunities/review", status_code=201)
async def review_opportunity(site_id: int, body: ReviewIn, me=Depends(current_member)):
    """Accept, dismiss or mark done an opportunity; every decision is kept (history), the latest one counts."""
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await repo.insert_opportunity_reviews_for_review_opportunity(pool, site_id, body.url, body.status, body.note.strip(), body.score, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], f"opportunity.{body.status}", f"site:{site_id}", {"url": body.url})
    return {"id": rid, "status": body.status}


@app.get("/api/v2/sites/{site_id}/growth/opportunities/review")
async def opportunity_history(site_id: int, url: str, me=Depends(current_member)):
    await site_for(site_id, me)
    rows = await repo.list_opportunity_reviews_for_opportunity_history(await get_pool(), site_id, url)
    return {"history": [dict(r) for r in rows]}


# ------------------------------------------------------------------ fix tools: check now, impact
class RecheckBody(BaseModel):
    whole_site: bool = False


@app.post("/api/v2/fixes/{fix_id}/recheck", status_code=201)
async def recheck_fix(fix_id: int, body: Optional[RecheckBody] = None, me=Depends(current_member)):
    """Check this fix now. A problem on its own pages: a spot check of those pages, which confirms the fix when every
    page is clean. A problem judged over the whole site (sitemap files, links between pages, duplicates): a spot check
    can't confirm it, so this answers 409 (needs: site_check) unless whole_site is true; then it starts a whole-site
    check, or joins the whole-site check of the site already under way."""
    from qc6 import fix_tools
    can_edit(me)
    pool = await get_pool()
    f = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    await _refuse_superseded(pool, f)                   # before a check is created or the site is asked anything
    try:
        return await fix_tools.recheck(pool, dict(f), me["id"], whole_site=bool(body and body.whole_site))
    except services.Busy as e:
        raise _start_problem(e)
    except fix_tools.NeedsSiteCheck as e:
        raise HTTPException(409, {"title": "This fix needs a whole-site check", "detail": str(e), "needs": "site_check"})
    except services.NotAllowed as e:
        raise problem(409, "This fix can't be checked on its own", str(e))


@app.get("/api/v2/fixes/{fix_id}/impact")
async def fix_impact(fix_id: int, me=Depends(current_member)):
    from qc6 import fix_tools
    pool = await get_pool()
    f = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    return await fix_tools.impact(pool, dict(f))


@app.get("/api/v2/sites/{site_id}/growth/search")
async def search_insights(site_id: int, striking_min: Optional[int] = Query(None, ge=1), cannibal_min: Optional[int] = Query(None, ge=1),
                          me=Depends(current_member)):
    from qc6 import search_console as sc
    s = await site_for(site_id, me)
    st = s["settings"] or {}
    striking_min = striking_min or int(st.get("striking_min_impressions") or 2500)
    cannibal_min = cannibal_min or int(st.get("cannibal_min_impressions") or 1000)
    pool = await get_pool()
    return {**await sc.status(pool, s), "striking": await sc.striking_distance(pool, site_id, striking_min),
            "cannibalisation": await sc.cannibalisation(pool, site_id, cannibal_min),
            "thresholds": {"striking_min_impressions": striking_min, "cannibal_min_impressions": cannibal_min}}


@app.post("/api/v2/sites/{site_id}/growth/sync")
async def search_sync(site_id: int, me=Depends(current_member)):
    from qc6 import search_console as sc
    can_edit(me)
    s = await site_for(site_id, me)
    pool = await get_pool()
    try:
        out = await sc.sync(pool, s)
    except (RuntimeError, ValueError) as e:
        await sc.record_error(pool, site_id, str(e))
        raise problem(400, "Search Console sync didn't work", str(e))
    except httpx.HTTPError as e:
        await sc.record_error(pool, site_id, f"Google didn't answer ({type(e).__name__}).")
        raise problem(502, "Google didn't answer", type(e).__name__)
    await services.log(pool, me["workspace_id"], me["id"], "search.sync", f"site:{site_id}", {"rows": out["rows"]})
    return out


async def _search_scope(site_id: int, me) -> Dict[str, Any]:
    """The site, the latest completed check and the synced Search Console range, for the per-URL report."""
    from qc6 import search_console as sc
    s = await site_for(site_id, me)
    pool = await get_pool()
    st = await sc.status(pool, s)
    run = await repo.get_last_completed_run(pool, site_id)
    ls = st["last_sync"] or {}
    return {"site": s, "pool": pool, "status": st, "run_id": run["id"] if run else None,
            "run_at": run["finished_at"] if run else None, "start": ls.get("start_date"), "end": ls.get("end_date")}


def _search_args(show: str, sort: str, dir: str) -> None:
    if show not in repo.URL_SHOW:
        raise problem(400, "Unknown 'show'", f"Use one of: {', '.join(repo.URL_SHOW)}.")
    if sort not in repo.URL_SORT:
        raise problem(400, "Unknown 'sort'", f"Use one of: {', '.join(repo.URL_SORT)}.")
    if dir not in ("asc", "desc"):
        raise problem(400, "Unknown 'dir'", "Use asc or desc.")


@app.get("/api/v2/sites/{site_id}/growth/urls")
async def search_urls(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                      dir: str = "desc", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                      me=Depends(current_member)):
    """Search Console detail for every URL: each page of the latest check and each page Search Console knows,
    with clicks, impressions, CTR, average position, number of queries and the top query."""
    _search_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q = x["pool"], q.strip()
    rows = await repo.list_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], show, q, sort, dir == "desc", limit, offset)
    c = await repo.count_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], q)
    from qc6 import url_inspection
    return {**x["status"], "run_id": x["run_id"], "run_at": x["run_at"], "counts": dict(c), "rows": [dict(r) for r in rows],
            "inspect": {"per_day": url_inspection.per_day(), "used_today": await url_inspection.used_today(pool, site_id)},
            "show": show, "sort": sort, "dir": dir, "limit": limit, "offset": offset,
            "basis": "Clicks, impressions and position come from Search Console's page totals for the synced days "
                     "(day-by-day data); queries and the top query from the query rows, where Google leaves out rare queries. "
                     "Position is averaged, weighted by impressions. Pages are matched on their exact address."}


@app.get("/api/v2/sites/{site_id}/growth/urls.csv")
async def search_urls_csv(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                          dir: str = "desc", me=Depends(current_member)):
    """The same report as a sheet: every matching URL, no paging."""
    _search_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q = x["pool"], q.strip()

    async def gen():
        yield "\ufeff"
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # SEC-1B: crawled titles
        w.writerow(["URL", "Crawled", "HTTP status", "Title", "Noindex", "Clicks", "Impressions", "CTR %", "Average position",
                    "Queries", "Top query", "Google index", "Google's canonical", "Inspected"])
        offset, step = 0, 5000
        while True:
            rows = await repo.list_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], show, q, sort,
                                               dir == "desc", step, offset)
            for r in rows:
                w.writerow([r["url"], "yes" if r["crawled"] else "no", r["http_status"] or "", r["title"] or "",
                            "" if r["noindex"] is None else ("yes" if r["noindex"] else "no"), r["clicks"], r["impressions"],
                            "" if r["ctr"] is None else round(r["ctr"] * 100, 2),
                            "" if r["position"] is None else round(r["position"], 1), r["queries"], r["top_query"] or "",
                            r["coverage_state"] or r["verdict"] or "", r["google_canonical"] or "",
                            r["inspected_at"].date().isoformat() if r["inspected_at"] else ""])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
            if len(rows) < step:
                break
            offset += step
    name = re.sub(r"[^a-z0-9.-]+", "-", x["site"]["primary_host"].lower())
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="search-console-urls-{name}-{show}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/url")
async def search_url_queries(site_id: int, url: str = Query(..., min_length=1, max_length=2000),
                             limit: int = Query(100, ge=1, le=1000), me=Depends(current_member)):
    """One URL in detail: the queries it was shown for and its clicks and impressions day by day."""
    x = await _search_scope(site_id, me)
    pool = x["pool"]
    queries = await repo.list_search_url_queries(pool, site_id, url, limit)
    days = await repo.list_search_url_days(pool, site_id, url, x["start"], x["end"]) if x["start"] else []
    ins = await repo.get_search_url_inspection(pool, site_id, url)
    return {"url": url, "queries": [dict(r) for r in queries], "total_queries": await repo.count_search_url_queries(pool, site_id, url),
            "days": [{**dict(r), "day": r["day"].isoformat()} for r in days],
            "inspection": {k: v for k, v in dict(ins).items() if k != "site_id"} if ins else None}


class InspectBody(BaseModel):
    limit: int = Field(default=100, ge=1, le=500)


@app.post("/api/v2/sites/{site_id}/growth/inspect")
async def search_inspect(site_id: int, body: InspectBody, me=Depends(current_member)):
    """Ask Google's URL Inspection API about the next `limit` pages (most impressions first, then the check's indexable
    pages), within the property's daily allowance. Answers how many were inspected and what is left today."""
    from qc6 import url_inspection
    can_edit(me)
    x = await _search_scope(site_id, me)
    try:
        out = await url_inspection.inspect(x["pool"], x["site"], x["run_id"], body.limit)
    except RuntimeError as e:
        raise problem(400, "URL Inspection didn't work", str(e))
    except httpx.HTTPError as e:
        raise problem(502, "Google didn't answer", type(e).__name__)
    await services.log(x["pool"], me["workspace_id"], me["id"], "search.inspect", f"site:{site_id}", {"inspected": out["inspected"]})
    return out


def _brand(site) -> List[str]:
    return [t for t in ((site["settings"] or {}).get("brand_terms") or []) if isinstance(t, str) and t.strip()]


def _pct(cur, prev):
    if cur is None or prev is None:
        return None
    if not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


@app.get("/api/v2/sites/{site_id}/growth/overview")
async def search_overview(site_id: int, me=Depends(current_member)):
    """Search Console in detail for the synced period against the period before it: totals, the trend day by day,
    devices, countries, search types, branded queries, position bands, biggest movers and the sitemaps."""
    x = await _search_scope(site_id, me)
    pool, ls = x["pool"], x["status"]["last_sync"] or {}
    base = {**x["status"], "period": None}
    if not ls.get("start_date"):
        return base
    start, end, ps, pe = ls["start_date"], ls["end_date"], ls.get("prev_start"), ls.get("prev_end")
    cur = dict(await repo.search_period_totals(pool, site_id, start, end))
    prev = dict(await repo.search_period_totals(pool, site_id, ps, pe)) if ps else None
    change = {k: (_pct(cur[k], prev[k]) if k in ("clicks", "impressions") else
                  (None if cur[k] is None or prev[k] is None else round(cur[k] - prev[k], 4)))
              for k in ("clicks", "impressions", "ctr", "position")} if prev and prev["days"] else None
    days = [{**dict(r), "day": r["day"].isoformat()} for r in await repo.list_search_site_days(pool, site_id, start, end)]
    pdays = [{**dict(r), "day": r["day"].isoformat()} for r in await repo.list_search_site_days(pool, site_id, ps, pe)] if ps else []
    brand = _brand(x["site"])
    split = {}
    if brand:
        for r in await repo.search_brand_split(pool, site_id, brand):
            split.setdefault(r["period"], {})["branded" if r["branded"] else "other"] = {k: r[k] for k in ("clicks", "impressions", "queries")}
    bands: Dict[str, Dict[str, Any]] = {}
    for r in await repo.search_position_bands(pool, site_id):
        bands.setdefault(r["band"], {})[r["period"]] = {"queries": r["queries"], "clicks": r["clicks"]}
    churn = await repo.search_query_churn(pool, site_id)
    return {**base, "period": {"start": start, "end": end, "prev_start": ps, "prev_end": pe,
                               "days": (end - start).days + 1},
            "detail": bool(days), "detail_error": ls.get("detail_error"),
            "totals": {"cur": cur, "prev": prev, "change": change}, "days": days, "prev_days": pdays,
            "devices": [dict(r) for r in await repo.list_search_dim(pool, site_id, "device", 10)],
            "countries": [dict(r) for r in await repo.list_search_dim(pool, site_id, "country", 15)],
            "types": [dict(r) for r in await repo.list_search_dim(pool, site_id, "type", 10)],
            "brand_terms": brand, "brand": split or None,
            "bands": [{"band": b, **bands.get(b, {})} for b in ("1-3", "4-10", "11-20", "21-50", "51+")],
            "churn": dict(churn) if churn else None,
            "movers": {"queries_up": [dict(r) for r in await repo.list_search_movers(pool, site_id, "query", True, 10)],
                       "queries_down": [dict(r) for r in await repo.list_search_movers(pool, site_id, "query", False, 10)],
                       "pages_up": [dict(r) for r in await repo.list_search_movers(pool, site_id, "page", True, 10)],
                       "pages_down": [dict(r) for r in await repo.list_search_movers(pool, site_id, "page", False, 10)]},
            "sitemaps": [dict(r) for r in await repo.list_search_sitemaps(pool, site_id)],
            "basis": "Site totals, devices, countries, search types and the change per query or page are Search Console's own "
                     "aggregates for each period, so they match the Search Console screens. The previous period is the same "
                     "number of days just before. Position is averaged, weighted by impressions."}


def _query_args(show: str, sort: str, dir: str) -> None:
    if show not in repo.QUERY_SHOW:
        raise problem(400, "Unknown 'show'", f"Use one of: {', '.join(repo.QUERY_SHOW)}.")
    if sort not in repo.QUERY_SORT:
        raise problem(400, "Unknown 'sort'", f"Use one of: {', '.join(repo.QUERY_SORT)}.")
    if dir not in ("asc", "desc"):
        raise problem(400, "Unknown 'dir'", "Use asc or desc.")


@app.get("/api/v2/sites/{site_id}/growth/queries")
async def search_queries(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                         dir: str = "desc", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                         me=Depends(current_member)):
    """Every query Search Console reports, with its change against the previous period and the pages it shows."""
    _query_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q, brand = x["pool"], q.strip(), _brand(x["site"])
    rows = await repo.list_search_queries(pool, site_id, brand, show, q, sort, dir == "desc", limit, offset)
    c = await repo.count_search_queries(pool, site_id, brand, q)
    ls = x["status"]["last_sync"] or {}
    return {**x["status"], "counts": dict(c), "rows": [dict(r) for r in rows], "brand_terms": brand,
            "detail": bool(ls.get("prev_start")) and not ls.get("detail_error"),
            "show": show, "sort": sort, "dir": dir, "limit": limit, "offset": offset,
            "basis": "Clicks, impressions, CTR and position are Search Console's totals per query for the synced period; "
                     "Change compares clicks with the period before. Pages come from the query x page rows."}


@app.get("/api/v2/sites/{site_id}/growth/queries.csv")
async def search_queries_csv(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                             dir: str = "desc", me=Depends(current_member)):
    _query_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q, brand = x["pool"], q.strip(), _brand(x["site"])

    async def gen():
        yield "\ufeff"
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # SEC-1B: Search Console queries
        w.writerow(["Query", "Branded", "Clicks", "Impressions", "CTR %", "Average position", "Previous clicks",
                    "Previous impressions", "Previous position", "Change in clicks", "Pages", "Top page"])
        offset, step = 0, 5000
        while True:
            rows = await repo.list_search_queries(pool, site_id, brand, show, q, sort, dir == "desc", step, offset)
            for r in rows:
                w.writerow([r["query"], "yes" if r["branded"] else "no", r["clicks"], r["impressions"],
                            "" if r["ctr"] is None else round(r["ctr"] * 100, 2),
                            "" if r["position"] is None else round(r["position"], 1),
                            "" if r["prev_clicks"] is None else r["prev_clicks"],
                            "" if r["prev_impressions"] is None else r["prev_impressions"],
                            "" if r["prev_position"] is None else round(r["prev_position"], 1),
                            "" if r["change"] is None else r["change"], r["pages"], r["top_page"] or ""])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
            if len(rows) < step:
                break
            offset += step
    name = re.sub(r"[^a-z0-9.-]+", "-", x["site"]["primary_host"].lower())
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="search-console-queries-{name}-{show}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/query")
async def search_query_pages(site_id: int, query: str = Query(..., min_length=1, max_length=500),
                             limit: int = Query(50, ge=1, le=500), me=Depends(current_member)):
    """One query in detail: the pages Google showed for it."""
    x = await _search_scope(site_id, me)
    return {"query": query, "pages": [dict(r) for r in await repo.list_search_query_pages(x["pool"], site_id, query, limit)]}


# ------------------------------------------------------------------ Settings > Server
async def _server_admin(me) -> None:
    """Server settings apply to every workspace, so only owners of the server's first workspace may change them."""
    if me["role"] != "owner":
        raise problem(403, "Only an owner can change server settings")
    first = await repo.get_first_workspace_id(await get_pool())
    if first is not None and me["workspace_id"] != first:
        raise problem(403, "Only owners of the server's first workspace can change server settings",
                      "These settings apply to every workspace on this server.")


@app.get("/api/v2/server-settings")
async def server_settings(me=Depends(current_member)):
    from qc6 import runtime_config
    pool = await get_pool()
    try:
        await _server_admin(me)
        can = True
    except HTTPException:
        can = False
    return {"can_edit": can, "settings": await runtime_config.listing(pool),
            "basis": "A value saved here wins over the server's QC6_ environment variable and applies within a minute, "
                     "with no restart. Reset brings back the environment value (or the built-in default). Keys, passwords "
                     "and sign-in settings stay in the server's environment."}


class ServerSettingsBody(BaseModel):
    values: Dict[str, Optional[str]] = Field(default_factory=dict)


@app.put("/api/v2/server-settings")
async def save_server_settings(body: ServerSettingsBody, me=Depends(current_member)):
    from qc6 import runtime_config
    await _server_admin(me)
    pool = await get_pool()
    if len(body.values) > len(runtime_config.REGISTRY):
        raise problem(400, "Too many settings at once")
    try:
        saved = await runtime_config.save(pool, body.values, me.get("name") or me.get("email"))
    except runtime_config.ConfigError as e:
        raise problem(400, "Check the setting", str(e))
    await services.log(pool, me["workspace_id"], me["id"], "server.settings", "server",
                       {k: ("reset" if v in (None, "__reset__") else v) for k, v in body.values.items()})
    return {"saved": saved, "settings": await runtime_config.listing(pool)}


REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


@app.get("/api/v2/sites/{site_id}/report.{fmt}")
async def report(site_id: int, fmt: str, run: Optional[int] = Query(None, ge=1), me=Depends(current_member)):
    """Executive summary (CrawlPulse FEAT-18-02) as a self-contained page, or the same page printed to PDF.
    run: report on that completed whole-site check as it was (Phase 3.2); without it, the latest check and today's fixes."""
    from fastapi.responses import HTMLResponse, Response
    from qc6 import report as rep
    if fmt not in ("html", "pdf"):
        raise problem(404, "Not found")
    s = await site_for(site_id, me)
    pool = await get_pool()
    if not await repo.value_runs_for_report(pool, site_id):
        raise problem(404, "No finished check yet", "The report needs at least one finished check.")
    try:
        data = await rep.gather(pool, s, run_id=run)
    except ValueError:
        raise problem(404, "No such check", "Reports are made for completed whole-site checks of this site.")
    doc = rep.render_html(data)
    name = re.sub(r"[^a-z0-9.-]+", "-", s["primary_host"].lower()) + (f"-check-{run}" if run else "")
    if fmt == "html":
        return HTMLResponse(doc, headers={"Content-Security-Policy": REPORT_CSP})
    try:
        pdf = await rep.to_pdf(doc, rep.running(data))
    except Exception as e:                              # Chromium missing or failed: say so, offer the HTML
        raise problem(503, "The PDF couldn't be made", f"Chromium isn't available on the server ({type(e).__name__}). "
                      "The same report is at report.html; your browser can print it to PDF.")
    await services.log(pool, me["workspace_id"], me["id"], "report.pdf", f"site:{site_id}", {})
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="qc-report-{name}.pdf"'})


# ------------------------------------------------------------------ SEO-1d: SEO reports (qc6.seo_report)
async def _seo_run(run_id: int, me) -> tuple:
    """(run, site) of a check in the member's workspace; 404 otherwise."""
    pool = await get_pool()
    run = await repo.get_run_for_seo_report(pool, run_id, me["workspace_id"])
    if run is None:
        raise problem(404, "Check not found")
    return dict(run), await site_for(run["site_id"], me)


async def _seo_summary(run: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    from qc6 import seo_report as SR
    try:
        return await SR.summary(await get_pool(), run, detail)
    except SR.NotFinished:
        raise problem(409, "The check hasn't finished", "The SEO report is made when the check ends (it is "
                      f"{run['status']} now). Reports of earlier checks are under the site's SEO report history.")


_SEO_WORKBOOK_BUILDS = threading.BoundedSemaphore(1)


def _seo_workbook(site: Dict[str, Any], summ: Dict[str, Any], run_id: int) -> bytes:
    """The SEO workbook's bytes (blocking; run by report_cache in its thread pool). XlsxWriter is pure Python and holds
    the GIL while it writes: several builds at once starve the event loop (measured: 4 at once at 10K pages delayed other
    requests by up to 1.2 s), so one is built at a time, and report_cache makes each check's workbook once."""
    import tempfile
    from qc6 import seo_report as SR, seo_report_render as RR
    with _SEO_WORKBOOK_BUILDS:
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            RR.write_xlsx(tmp, site, summ, SR.db_path(run_id))
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)


_SCORECARD_VERSION = "scorecard-1"      # the SEO workbook's cache key: it carries the scorecard sheets


async def _seo_scores(pool, run: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The check's SEO / GEO / AEO scorecard for the SEO reports; None when it can't be counted (the reports go on)."""
    from qc6 import search_scorecard as SC, seo_report as SR
    try:
        return await SC.scorecard(pool, int(run["id"]), SR.db_path(int(run["id"])))
    except Exception:                                  # noqa: BLE001
        logging.getLogger("qc6.api").warning("SEO / GEO / AEO scorecard of run %s not made: %s", run["id"],
                                             traceback.format_exc())
        return None


def _seo_name(site: Dict[str, Any], run_id: int, what: str, ext: str) -> str:
    return f"qc-{what}-{re.sub(r'[^a-z0-9.-]+', '-', site['primary_host'].lower())}-check-{run_id}.{ext}"


@app.get("/api/v2/runs/{run_id}/seo/summary")
async def seo_summary(run_id: int, pages: bool = False, issues: bool = False, me=Depends(current_member)):
    """SEO-1d: the check's SEO summary: coverage, pages per state per element and rule, canonical / mobile / hreflang
    patterns, top problems and their own advice. Counted from the same per-page states as the page screen.
    The per-page states (`pages=true`) and every SEO problem (`issues=true`; `top_issues` and `issue_count` are always
    there) are left out unless asked for: at 10K pages they are most of the summary's size (they feed the workbook)."""
    run, _ = await _seo_run(run_id, me)
    out = await _seo_summary(run, detail=pages or issues)
    drop = {k for k, keep in (("pages", pages), ("issues", issues)) if not keep}
    return {k: v for k, v in out.items() if k not in drop}


@app.get("/api/v2/runs/{run_id}/seo/scorecard")
async def seo_scorecard(run_id: int, me=Depends(current_member)):
    """The check's SEO, GEO and AEO scores (qc6.search_scorecard): three separate, informational scores with each
    rule's pass / partly / fail / not applicable / not tested, the critical and high problems to fix first and the AI
    crawler registry. Read-only; the health score is unchanged."""
    from qc6 import search_scorecard as SC, seo_report as SR
    run, _ = await _seo_run(run_id, me)
    if run["status"] in SR.NOT_FINISHED:
        raise problem(409, "The check hasn't finished", "The scores are counted when the check ends.")
    return await SC.scorecard(await get_pool(), run_id, SR.db_path(run_id))


@app.get("/api/v2/runs/{run_id}/seo/report.{fmt}")
async def seo_report_file(run_id: int, fmt: str, audience: str = Query("executive", pattern="^(executive|technical)$"),
                          me=Depends(current_member)):
    """SEO-1d: the executive or technical SEO report as a self-contained page or PDF, or the SEO workbook (xlsx)."""
    from fastapi.responses import HTMLResponse
    from qc6 import report as rep, seo_report as SR, seo_report_render as RR
    if fmt not in ("html", "pdf", "xlsx"):
        raise problem(404, "Not found")
    run, site = await _seo_run(run_id, me)
    summ = await _seo_summary(run)
    pool = await get_pool()
    if fmt == "xlsx":
        from qc6 import report_cache
        loop = asyncio.get_running_loop()

        def make() -> bytes:                 # only on a cache miss: the summary's detail is read for the build alone
            full = asyncio.run_coroutine_threadsafe(SR.summary(pool, run, detail=True), loop).result()
            full["scorecard"] = asyncio.run_coroutine_threadsafe(_seo_scores(pool, run), loop).result()
            return _seo_workbook(site, full, run_id)
        body = await report_cache.cached("seo_xlsx", [SR.db_path(run_id)],
                                         [SR.VERSION, RR.XLSX_VERSION, _SCORECARD_VERSION, run_id, run["status"], summ["inputs"], site["name"],
                                          site.get("base_url")],
                                         make)
        await services.log(pool, me["workspace_id"], me["id"], "seo_report.xlsx", f"run:{run_id}", {})
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "seo-workbook", "xlsx")}"'})
    # Phase 3.2: the report groups every SEO problem by rule (the detail summary, cached with the check) and adds the
    # check's own stored score, indexability and non-SEO problems; the summary JSON is unchanged
    full = await _seo_summary(run, detail=True)
    extra = await SR.report_extra(pool, run, full, technical=audience == "technical")
    extra["scorecard"] = await _seo_scores(pool, run)
    doc = await asyncio.to_thread(RR.render_site_html, site, full, audience, extra)
    if fmt == "html":
        return HTMLResponse(doc, headers={"Content-Security-Policy": REPORT_CSP})
    try:
        pdf = await rep.to_pdf(doc, RR.running(site, run_id, "SEO report" if audience == "executive" else "Technical SEO report"))
    except Exception as e:
        raise problem(503, "The PDF couldn't be made", f"Chromium isn't available on the server ({type(e).__name__}). "
                      "The same report is at report.html; your browser can print it to PDF.")
    await services.log(pool, me["workspace_id"], me["id"], f"seo_report.{audience}.pdf", f"run:{run_id}", {})
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "seo-" + audience, "pdf")}"'})


@app.get("/api/v2/runs/{run_id}/seo/data-workbook.xlsx")
async def seo_data_workbook(run_id: int, me=Depends(current_member)):
    """The detailed SEO data workbook (qc6.data_workbook): what each page contains, element by element (metadata,
    every heading, image, link and structured-data value), each with its status from the check's findings and what to
    do; issues by SEO / GEO / AEO, duplicates, fix priority P0-P4, rule reference. Read-only, built from the check's
    own records; cached with the check and rebuilt when its fixes change status."""
    from qc6 import data_workbook as DW, report_cache, seo_extract, seo_report as SR
    run, site = await _seo_run(run_id, me)
    if run["status"] in SR.NOT_FINISHED:
        raise problem(409, "The check hasn't finished", "The data workbook is made when the check ends.")
    pool = await get_pool()
    fixes_at = await pool.fetchval("""SELECT coalesce(max(f.updated_at)::text, '') || ':' || count(*) FROM fixes f
                                      WHERE f.id IN (SELECT fix_id FROM findings WHERE run_id = $1)""", run_id)
    loop = asyncio.get_running_loop()

    def make() -> bytes:
        inp = asyncio.run_coroutine_threadsafe(DW.inputs(pool, run, site, SR.db_path(run_id)), loop).result()
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            with _SEO_WORKBOOK_BUILDS:                 # one XlsxWriter build at a time (see _seo_workbook)
                DW.write(tmp, inp)
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            DW.cleanup(inp)
            os.unlink(tmp)
    body = await report_cache.cached("seo_data_xlsx", [SR.db_path(run_id)],
                                     [DW.VERSION, seo_extract.VERSION, _SCORECARD_VERSION, run_id, run["status"], fixes_at,
                                      site["name"], site.get("base_url")], make)
    await services.log(pool, me["workspace_id"], me["id"], "seo_data_workbook.xlsx", f"run:{run_id}", {})
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "seo-data-workbook", "xlsx")}"'})


@app.get("/api/v2/runs/{run_id}/seo/data-links.csv")
async def seo_data_links(run_id: int, me=Depends(current_member)):
    """Every link of the check, with the data workbook's 06 Link Details columns (qc6.data_workbook.links_csv). The
    workbook's sheet lists only the links with a problem when there are more than one sheet holds; this has them all."""
    from qc6 import data_workbook as DW, seo_report as SR
    run, site = await _seo_run(run_id, me)
    if run["status"] in SR.NOT_FINISHED:
        raise problem(409, "The check hasn't finished", "The links CSV is made when the check ends.")
    pool = await get_pool()
    inp = await DW.inputs(pool, run, site, SR.db_path(run_id))
    await services.log(pool, me["workspace_id"], me["id"], "seo_data_links.csv", f"run:{run_id}", {})

    def gen():
        try:
            yield from DW.links_csv(inp)
        finally:
            DW.cleanup(inp)
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "seo-links", "csv")}"'})


# ------------------------------------------------------------------ content quality (qc6.content_quality / content_report)
class ContentReviewIn(BaseModel):
    ids: List[str] = Field(min_length=1, max_length=5000)
    state: str = Field(max_length=20)
    approved_correction: Optional[str] = Field(default=None, max_length=600)
    owner: Optional[str] = Field(default=None, max_length=120)
    note: Optional[str] = Field(default=None, max_length=2000)
    fix_date: Optional[str] = Field(default=None, max_length=10)


async def _content_spill(run: Dict[str, Any]) -> str:
    """The check's content spill (qc6.content_report.cached_spill), with page types and the previous check."""
    from qc6 import content_quality as CQ, content_report as CR, report_package as RP
    pool = await get_pool()
    rd = RP.run_dir(run["id"])
    if not os.path.exists(CQ.db_path(rd)):
        raise problem(404, "No content analysis for this check",
                      "Content quality is recorded by checks made since it was added (and not turned off in the site's "
                      "settings). Run a new check.")
    prev_db = None
    for r in await pool.fetch("""SELECT id FROM runs WHERE site_id = $1 AND id < $2 AND status = 'completed'
                                 ORDER BY id DESC LIMIT 10""", run["site_id"], run["id"]):
        cand = CQ.db_path(RP.run_dir(r["id"]))
        if os.path.exists(cand):
            prev_db = cand
            break
    templates = {r["url"]: r["name"] for r in await pool.fetch(
        """SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1""", run["id"])}
    spill = await asyncio.to_thread(CR.cached_spill, rd, templates, prev_db)
    if spill is None:
        raise problem(404, "No content analysis for this check")
    return spill


def _content_filters(cat, sev, band, lang, tag, section, prio, rule, url, change) -> Dict[str, str]:
    return {"cat": cat, "sev": sev, "band": band, "lang": lang, "tag": tag, "section": section, "prio": prio,
            "rule": rule, "url": url, "change": change}


@app.get("/api/v2/runs/{run_id}/content-quality")
async def content_quality_summary(run_id: int, me=Depends(current_member)):
    """Content quality of a check: pages and words analysed, spelling / grammar / punctuation / style / language /
    duplicate findings by severity and confidence, languages, top repeated mistakes, most affected pages, duplicate
    groups, spelling conventions, review states, and what changed since the previous check."""
    from qc6 import content_quality as CQ, content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    out = await asyncio.to_thread(CR.summary, spill, reviews)
    cfg = CQ.config(site.get("settings"))
    return {**out, "run_id": run_id, "site_id": site["id"], "bands": cfg["bands"], "locale": cfg["locale"],
            "states": [{"key": k, "label": CR.STATE_LABEL[k]} for k in CR.STATES],
            "categories": CR.CAT_LABEL, "languages_label": CQ.LANGS, "can_edit": me["role"] in ("owner", "editor")}


@app.get("/api/v2/runs/{run_id}/content-quality/issues")
async def content_quality_issues(run_id: int, cat: str = Query("", max_length=20), sev: str = Query("", max_length=10),
                                 band: str = Query("", max_length=10), lang: str = Query("", max_length=10),
                                 tag: str = Query("", max_length=60), section: str = Query("", max_length=30),
                                 prio: str = Query("", max_length=4), rule: str = Query("", max_length=60),
                                 url: str = Query("", max_length=4000), change: str = Query("", max_length=30),
                                 state: str = Query("", max_length=20), q: str = Query("", max_length=200),
                                 min_conf: int = Query(0, ge=0, le=100), sort: str = Query("prio", max_length=10),
                                 offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000),
                                 me=Depends(current_member)):
    """A page of findings (every occurrence), filtered by category, severity, confidence band, language, element,
    section, priority, rule, page, change since the last check and review state; q searches the text."""
    from qc6 import content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    if state and state not in CR.STATES:
        raise problem(400, "Unknown review state")
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    return await asyncio.to_thread(CR.issues, spill, _content_filters(cat, sev, band, lang, tag, section, prio, rule,
                                                                      url, change), offset, limit, sort, q, (), reviews,
                                   state, min_conf)


@app.get("/api/v2/runs/{run_id}/content-quality/issues.csv")
async def content_quality_issues_csv(run_id: int, cat: str = Query("", max_length=20), sev: str = Query("", max_length=10),
                                     band: str = Query("", max_length=10), lang: str = Query("", max_length=10),
                                     tag: str = Query("", max_length=60), section: str = Query("", max_length=30),
                                     prio: str = Query("", max_length=4), rule: str = Query("", max_length=60),
                                     url: str = Query("", max_length=4000), change: str = Query("", max_length=30),
                                     state: str = Query("", max_length=20), q: str = Query("", max_length=200),
                                     min_conf: int = Query(0, ge=0, le=100), ids: str = Query("", max_length=200_000),
                                     me=Depends(current_member)):
    """The filtered findings, or the selected ones (ids, comma separated), as CSV: every matching row, never cut."""
    from qc6 import content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    sel = [x for x in ids.split(",") if re.fullmatch(r"[0-9a-f]{20}", x)]
    filters = _content_filters(cat, sev, band, lang, tag, section, prio, rule, url, change)
    head = ["Issue ID", "URL", "Category", "Rule", "Original", "Suggestion", "Sentence", "Suggested sentence", "Element",
            "DOM path", "Section", "Language", "Confidence", "Band", "Severity", "Priority", "Reason", "Recommendation",
            "Occurrences on site", "Pages on site", "Since last check", "Review state", "Approved correction", "Owner"]

    def gen():
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # crawled text: never a formula
        buf.write("\ufeff")
        w.writerow(head)
        off = 0
        while True:
            page = CR.issues(spill, filters, off, 1000, "prio", q, sel, reviews, state, min_conf)
            for r in page["items"]:
                rv = r["review"]
                w.writerow([r["id"], r["url"], CR.CAT_LABEL.get(r["cat"], r["cat"]), r["rule"], r["orig"], r["sugg"],
                            r["sentence"], r["sugg_sentence"], r["tag"], r["path"], r["section"], r["lang"], r["conf"],
                            CR.BAND_LABEL.get(r["band"], r["band"]), CR.SEV_LABEL.get(r["sev"], r["sev"]),
                            CR.PRIO_LABEL.get(r["prio"], r["prio"]), r["why"], r["rec"], r["site_occurrences"],
                            r["site_pages"], r["change"], CR.STATE_LABEL.get(rv.get("state") or "detected"),
                            rv.get("approved_correction") or "", rv.get("owner") or ""])
            yield buf.getvalue().encode()
            buf.seek(0)
            buf.truncate()
            off += len(page["items"])
            if not page["items"] or off >= page["total"]:
                break
    await services.log(await get_pool(), me["workspace_id"], me["id"], "content_quality.csv", f"run:{run_id}",
                       {"selected": len(sel)})
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="content-quality-{run_id}.csv"'})


@app.get("/api/v2/runs/{run_id}/content-quality.xlsx")
async def content_quality_workbook(run_id: int, me=Depends(current_member)):
    """Website_Content_Quality_Intelligence_Report.xlsx: 12 sheets (summary, pages, spelling, grammar, punctuation,
    duplicates, languages, repeated mistakes, every extracted block, content quality, fix tracker, rules)."""
    from qc6 import content_quality as CQ, content_report as CR, content_review as CRV, report_cache
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    pool = await get_pool()
    reviews = await CRV.for_site(pool, site["id"])
    total = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", run_id)
    meta = {"site": site.get("name") or site.get("primary_host") or "", "run_id": run_id,
            "started_at": run["started_at"].strftime("%Y-%m-%d %H:%M") if run.get("started_at") else "",
            "finished_at": run["finished_at"].strftime("%Y-%m-%d %H:%M") if run.get("finished_at") else "",
            "total_urls": int(total or 0)}
    cfg = CQ.config(site.get("settings"))
    rev_sig = json.dumps(sorted((k, v.get("state"), v.get("decided_at"), v.get("revalidation")) for k, v in reviews.items()))

    def make() -> bytes:
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            with _SEO_WORKBOOK_BUILDS:                 # one XlsxWriter build at a time (see _seo_workbook)
                CR.write(tmp, spill, meta, reviews, cfg)
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)
    body = await report_cache.cached("content_quality_xlsx", [spill],
                                     [CR.VERSION, CQ.VERSION, run_id, rev_sig, json.dumps(cfg, sort_keys=True),
                                      meta["site"], meta["total_urls"]], make)
    await services.log(pool, me["workspace_id"], me["id"], "content_quality.xlsx", f"run:{run_id}", {})
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{CR.FILENAME}"'})


@app.post("/api/v2/runs/{run_id}/content-reviews")
async def content_review_decide(run_id: int, body: ContentReviewIn, me=Depends(current_member)):
    """Move findings of this check through review: under review, approved (with the approved correction), fixed (with
    the fix date), rejected, false positive, back to detected. Revalidation is a check's, not a person's. The website
    is never changed."""
    from qc6 import content_report as CR, content_review as CRV
    can_edit(me)
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    sel = list(dict.fromkeys(x for x in body.ids if re.fullmatch(r"[0-9a-f]{20}", x)))
    found = await asyncio.to_thread(CR.issues, spill, {}, 0, len(sel) or 1, "prio", "", sel or ["-"])
    items = {r["id"]: r for r in found["items"]}
    if not items:
        raise problem(404, "Those findings aren't in this check")
    pool = await get_pool()
    try:
        out = await CRV.decide(pool, site["id"], me["id"], [items[k] for k in sel if k in items], body.state,
                               body.approved_correction, body.owner, body.note, body.fix_date, run_id)
    except CRV.ReviewError as e:
        raise problem(400, "Check the review", str(e))
    out["not_found"] = [k for k in sel if k not in items]
    await services.log(pool, me["workspace_id"], me["id"], "site.content_review", f"site:{site['id']}",
                       {"run_id": run_id, "state": body.state, "changed": len(out["changed"]), "refused": len(out["refused"])})
    return out


@app.post("/api/v2/runs/{run_id}/content-reviews/revalidate")
async def content_review_revalidate(run_id: int, me=Depends(current_member)):
    """Check the site's reviewed findings against this check's evidence: fixed -> revalidated only when the page was
    analysed again, the finding and the original text are gone and the approved correction is there; found again ->
    reopened. Every other reviewed finding gets the result as a note."""
    from qc6 import content_report as CR, content_review as CRV
    can_edit(me)
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    pool = await get_pool()
    reviews = await CRV.for_site(pool, site["id"])

    def work():
        c = CR._con(spill)
        try:
            return CR.revalidate(c, reviews)
        finally:
            c.close()
    results = await asyncio.to_thread(work)
    moved = await CRV.apply_revalidation(pool, site["id"], run_id, results)
    await services.log(pool, me["workspace_id"], me["id"], "site.content_revalidate", f"site:{site['id']}",
                       {"run_id": run_id, **moved})
    return {"run_id": run_id, "checked": len(results), **moved}


@app.get("/api/v2/sites/{site_id}/content-reviews/{issue_key}/history")
async def content_review_history(site_id: int, issue_key: str, me=Depends(current_member)):
    from qc6 import content_review as CRV
    await site_for(site_id, me)
    if not re.fullmatch(r"[0-9a-f]{20}", issue_key):
        raise problem(404, "Not found")
    return {"history": await CRV.history(await get_pool(), site_id, issue_key)}


@app.get("/api/v2/runs/{run_id}/seo/page-report.{fmt}")
async def seo_page_report(run_id: int, fmt: str, url: str = Query(..., min_length=1, max_length=4000), me=Depends(current_member)):
    """SEO-1d: one page's SEO report (its elements, rules, evidence and related pages) in one check."""
    from fastapi.responses import HTMLResponse
    from qc6 import report as rep, seo_report as SR, seo_report_render as RR, seo_status as SS
    if fmt not in ("html", "pdf"):
        raise problem(404, "Not found")
    run, site = await _seo_run(run_id, me)
    if run["status"] in SR.NOT_FINISHED:
        raise problem(409, "The check hasn't finished", "The page's SEO report is made when the check ends.")
    ps = await SS.page_status(await get_pool(), run_id, url, SR.db_path(run_id))
    if ps is None:
        raise problem(404, "That check doesn't have this page")
    doc = RR.render_page_html(site, ps, {"id": run_id, "status": run["status"], "finished_at": SR._iso(run.get("finished_at"))})
    if fmt == "html":
        return HTMLResponse(doc, headers={"Content-Security-Policy": REPORT_CSP})
    try:
        pdf = await rep.to_pdf(doc, RR.running(site, run_id, "Page SEO report"))
    except Exception as e:
        raise problem(503, "The PDF couldn't be made", f"Chromium isn't available on the server ({type(e).__name__}).")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "page-seo", "pdf")}"'})


@app.get("/api/v2/sites/{site_id}/seo/history")
async def seo_history(site_id: int, limit: int = Query(10, ge=1, le=30), me=Depends(current_member)):
    """SEO-1d: the site's finished page checks, newest first, each with its SEO state totals per element (computed
    once per check and kept next to its crawl file)."""
    from qc6 import seo_report as SR
    await site_for(site_id, me)
    pool = await get_pool()
    out = []
    for r in await repo.list_runs_for_seo_history(pool, site_id, limit):
        s = await SR.summary(pool, dict(r))
        out.append({"check": s["check"], "totals": s["totals"], "issue_count": s["issue_count"],
                    "categories": [{"key": c["key"], "label": c["label"], "counts": c["counts"]} for c in s["categories"]]})
    return {"checks": out}


@app.get("/api/v2/sites/{site_id}/seo/compare")
async def seo_compare(site_id: int, a: int = Query(..., ge=1), b: int = Query(..., ge=1), me=Depends(current_member)):
    """SEO-1d: two finished checks of the site side by side: pages in each state per element and rule, and the change in
    problem pages. The older check is A whichever order they are given in."""
    from qc6 import seo_report as SR
    await site_for(site_id, me)
    if a == b:
        raise problem(400, "Pick two different checks")
    runs = []
    for rid in sorted((a, b)):
        run, site = await _seo_run(rid, me)
        if run["site_id"] != site_id:
            raise problem(404, "Check not found")
        runs.append(run)
    sa, sb = await _seo_summary(runs[0]), await _seo_summary(runs[1])
    return SR.compare(sa, sb)


@app.get("/api/v2/runs/{run_id}/facts/{dataset}")
async def facts_query(run_id: int, dataset: str, filter: str = "", q: str = Query("", max_length=300), page_url: str = "",
                      sort: str = "page", desc: bool = False, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
                      me=Depends(current_member)):
    """Every link / image relationship of a run (Parquet + DuckDB): filter, search, sort, page."""
    pool = await get_pool()
    ok = await repo.value_runs_for_facts_query(pool, run_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Run not found")
    from qc6 import facts
    try:
        return await asyncio.to_thread(facts.query, run_id, dataset, filter, q, page_url, sort, desc, offset, limit)
    except FileNotFoundError:
        raise problem(404, "No link data for this check", "Link data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")
    except ValueError as e:
        raise problem(400, "Check the filter", str(e))


@app.get("/api/v2/runs/{run_id}/export/{dataset}.csv")
async def facts_csv(run_id: int, dataset: str, filter: str = "", me=Depends(current_member)):
    pool = await get_pool()
    ok = await repo.value_runs_for_facts_query(pool, run_id, me["workspace_id"])
    if not ok or dataset not in ("links", "images"):
        raise problem(404, "Not found")
    from qc6 import facts
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        await asyncio.to_thread(facts.export_csv, run_id, dataset, tmp, filter)
    except Exception:
        os.unlink(tmp)
        raise problem(404, "No link data for this check")
    from starlette.background import BackgroundTask
    return FileResponse(tmp, media_type="text/csv", filename=f"run{run_id}_{dataset}{'_' + filter if filter else ''}.csv",
                        background=BackgroundTask(os.unlink, tmp))


# ------------------------------------------------------------------ data explorer (read-only SQL on a check's crawl data)
class ExploreIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)
    offset: int = Field(0, ge=0)
    limit: int = Field(100, ge=1, le=500)


async def _explore_run(run_id: int, me) -> None:
    pool = await get_pool()
    ok = await repo.value_runs_for_explore_run(pool, run_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Check not found")


@app.get("/api/v2/runs/{run_id}/explore/schema")
async def explore_schema(run_id: int, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    try:
        return await asyncio.to_thread(data_explorer.schema, run_id)
    except FileNotFoundError:
        raise problem(404, "No crawl data for this check", "The crawl data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")


@app.post("/api/v2/runs/{run_id}/explore")
async def explore(run_id: int, body: ExploreIn, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    try:
        out = await asyncio.to_thread(data_explorer.run, run_id, body.sql, body.offset, body.limit)
    except FileNotFoundError:
        raise problem(404, "No crawl data for this check", "The crawl data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")
    except data_explorer.QueryError as e:
        raise problem(400, "The query couldn't run", str(e))
    if body.offset == 0:
        await services.log(await get_pool(), me["workspace_id"], me["id"], "explore.query", f"run:{run_id}",
                           {"sql": body.sql[:2000], "ms": out["elapsed_ms"]})
    return out


@app.post("/api/v2/runs/{run_id}/explore.csv")
async def explore_csv(run_id: int, body: ExploreIn, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        n = await asyncio.to_thread(data_explorer.export_csv, run_id, body.sql, tmp)
    except FileNotFoundError:
        os.unlink(tmp)
        raise problem(404, "No crawl data for this check")
    except data_explorer.QueryError as e:
        os.unlink(tmp)
        raise problem(400, "The query couldn't run", str(e))
    await services.log(await get_pool(), me["workspace_id"], me["id"], "explore.export", f"run:{run_id}",
                       {"sql": body.sql[:2000], "rows": n})
    from starlette.background import BackgroundTask
    return FileResponse(tmp, media_type="text/csv", filename=f"qc-run{run_id}-query.csv",
                        headers={"X-Row-Count": str(n)}, background=BackgroundTask(os.unlink, tmp))


# ------------------------------------------------------------------ journeys
class JourneyIn(BaseModel):
    yaml: str = Field(min_length=10, max_length=20_000)


@app.get("/api/v2/sites/{site_id}/journeys")
async def journeys(site_id: int, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rows = await repo.list_journeys_for_journeys(pool, site_id)
    return {"journeys": [dict(r) for r in rows]}


@app.post("/api/v2/sites/{site_id}/journeys", status_code=201)
async def save_journey(site_id: int, body: JourneyIn, me=Depends(current_member)):
    can_edit(me)
    await site_for(site_id, me)
    from qc6.workers.journey import SpecError
    try:
        jid = await services.save_journey(await get_pool(), site_id, body.yaml)
    except SpecError as e:
        raise problem(400, "The journey can't be saved", str(e))
    await services.log(await get_pool(), me["workspace_id"], me["id"], "journey.save", f"journey:{jid}", {"site_id": site_id})
    return {"journey_id": jid}


@app.get("/api/v2/journey-runs/{jr_id}")
async def journey_run(jr_id: int, me=Depends(current_member)):
    pool = await get_pool()
    jr = await repo.get_journey_runs_for_journey_run(pool, jr_id, me["workspace_id"])
    if jr is None:
        raise problem(404, "Journey run not found")
    steps = await repo.list_step_results_for_journey_run(pool, jr_id)
    return {"journey_run": dict(jr), "steps": [dict(s) for s in steps]}


# ------------------------------------------------------------------ crawler access (allowlisting)
@app.get("/api/v2/sites/{site_id}/access")
async def access(site_id: int, me=Depends(current_member)):
    s = await site_for(site_id, me)
    can_edit(me)                       # the token is only for people who can act on it
    return {"header": settings.access_header, "token": s["access_token"], "ua_suffix": settings.ua_suffix,
            "rules": {v: challenge.allowlist_rule(v, settings.access_header, s["access_token"], []) for v in ("akamai", "cloudflare")}}


@app.post("/api/v2/sites/{site_id}/access/test")
async def access_test(site_id: int, me=Depends(current_member)):
    """20 paced requests to the homepage with our honest identity; reports any challenge in words."""
    can_edit(me)
    s = await site_for(site_id, me)
    from qcv5.crawler.url_normalizer import URLNormalizer
    if not settings.allow_private_targets and not URLNormalizer.is_safe_url(s["base_url"]):
        raise problem(400, "This address points to a private network")
    results = []
    from qc6.site_access import AccessError, httpx_hook
    try:
        hook = httpx_hook(s)
    except AccessError as e:
        raise problem(400, "The staging login can't be used", str(e))
    from qcv5.crawler.safe_net import safe_transport
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": f"Mozilla/5.0 {settings.ua_suffix}"},
                                 event_hooks={"request": [hook]}, transport=safe_transport(settings.allow_private_targets)) as c:
        for i in range(20):
            try:
                r = await c.get(s["base_url"] + "/")
                results.append(challenge.detect(r.status_code, dict(r.headers), r.text[:20000]) or "ok")
            except httpx.HTTPError as e:
                results.append(f"error: {type(e).__name__}")
            await asyncio.sleep(0.5)
    bad = [x for x in results if x != "ok"]
    text = ("All 20 requests got through. Real-visitor checks can run." if not bad else
            f"{len(bad)} of 20 requests were stopped ({bad[0]}). Send the allow rule to your CDN team.")
    return {"ok": not bad, "text": text, "results": results}


# ------------------------------------------------------------------ objects (screenshots)
@app.get("/api/v2/objects/{name}")
async def objects(name: str, me=Depends(current_member)):
    if not re.fullmatch(r"(visit|journey)-[0-9]+(-[0-9]+)?\.jpg|wi-[0-9]+-[0-9]+-[12]\.jpg", name):   # wi-: WI-8
        raise problem(404, "Not found")
    path = os.path.join(settings.objects_dir, name)
    if not os.path.isfile(path):
        raise problem(404, "Not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


# ------------------------------------------------------------------ integrations (free; from QC V5)
@app.get("/api/v2/integrations")
async def integrations(me=Depends(current_member)):
    from qcv5.integrations import catalogue
    return catalogue()


class IntegrationRun(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    params: Dict[str, Any] = {}


@app.post("/api/v2/integrations/{iid}/run")
async def integration_run(iid: str, body: IntegrationRun, me=Depends(current_member)):
    from qcv5.integrations import BY_ID, run_integration
    if iid not in BY_ID:
        raise problem(404, "Unknown integration")
    await services.log(await get_pool(), me["workspace_id"], me["id"], "integration.run", f"integration:{iid}", {"url": body.url})
    return await run_integration(iid, body.url, **{k: v for k, v in body.params.items() if isinstance(v, (str, int, float, bool, list))})


# ------------------------------------------------------------------ metrics (blueprint §13)
@app.get("/metrics", include_in_schema=False)
async def metrics_(request: Request):
    """Prometheus text format. With QC6_METRICS_TOKEN set, scrapers send `Authorization: Bearer <token>`;
    without it, only this machine may read it (no workspace data beyond counts is exposed either way)."""
    import hmac
    from fastapi.responses import PlainTextResponse
    from qc6 import metrics
    token = os.environ.get("QC6_METRICS_TOKEN", "")
    if token:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise problem(401, "Metrics need the scrape token")
    elif (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise problem(403, "Metrics are only served to this machine", "Set QC6_METRICS_TOKEN to let a remote Prometheus scrape them.")
    return PlainTextResponse(await metrics.render(await get_pool()), media_type="text/plain; version=0.0.4")


# ------------------------------------------------------------------ web app
if os.path.isdir(WEB_DIST):
    app.mount("/assets", StaticFiles(directory=os.path.join(WEB_DIST, "assets")), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            raise problem(404, "Not found")
        f = os.path.join(WEB_DIST, path)
        if path and os.path.isfile(f) and os.path.realpath(f).startswith(os.path.realpath(WEB_DIST)):
            return FileResponse(f)
        return FileResponse(os.path.join(WEB_DIST, "index.html"))
