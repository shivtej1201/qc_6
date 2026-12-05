"""A Model Context Protocol server over stdio, so an AI assistant (Claude Desktop, Claude Code, Cursor, ...) can use QC:
list sites, start a check, follow it, read the open problems and what a page's check found, and move a problem
along (status, owner, comment, ticket).

    python -m qc6.mcp_server            # speaks JSON-RPC 2.0, one message per line, on stdin / stdout

Register it in the assistant's MCP settings with that command, the working directory of this project and
QC6_DATABASE_URL (and QC6_AS=you@example.com when there is more than one workspace). It runs on the QC machine with
the same trust as the worker; what it does is recorded in the audit log under that member. Checks it starts are
queued for the worker as usual. Nothing here deletes anything; a viewer can only read.
"""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, Optional

from qc6 import automation as A

PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")

_SITE = {"type": "string", "description": "The site's number or host name, e.g. www.example.com"}
TOOLS = [
    {"name": "list_sites", "description": "The sites in the QC workspace, with when each was last checked and how many problems are open.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "start_check",
     "description": "Start a QC check of a website from its sitemap, or of a few page addresses. Returns the check number; "
                    "the worker runs it (follow it with check_status). Honours the site's robots.txt and crawl speed.",
     "inputSchema": {"type": "object", "properties": {
         "sitemap": {"type": "string", "description": "A sitemap or sitemap index address (https://...)"},
         "urls": {"type": "array", "items": {"type": "string"}, "description": "Page addresses, when there is no sitemap"},
         "browser": {"type": "boolean", "description": "Also open sample pages in a real browser (slower)"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}},
    {"name": "check_status", "description": "Progress and results of a check: pages by status, problems found by severity, health score.",
     "inputSchema": {"type": "object", "properties": {"check": {"type": "integer"}}, "required": ["check"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "list_problems", "description": "A site's open problems, worst first, with pages affected, an example page and how to fix.",
     "inputSchema": {"type": "object", "properties": {
         "site": _SITE, "severity": {"type": "string", "enum": list(A.SEV)},
         "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, "required": ["site"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "page_info", "description": "What the latest check saw on one page (status, title, facts) and its open problems.",
     "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "update_problem",
     "description": "Change one open problem (its id comes from list_problems): set its status (open, in_progress, "
                    "fixed_pending_check, wont_fix), assign it to a member by e-mail (\"nobody\" to unassign), add a comment "
                    "or link a ticket. Only a later check can mark a problem verified. Nothing is deleted; the change is in the "
                    "problem's history and the audit log.",
     "inputSchema": {"type": "object", "properties": {
         "problem": {"type": "integer", "description": "The problem's id"},
         "status": {"type": "string", "enum": list(A.PROBLEM_STATES)},
         "owner": {"type": "string", "description": "A member's e-mail, or nobody"},
         "comment": {"type": "string", "maxLength": 4000},
         "ticket_url": {"type": "string", "description": "https://... link to the ticket"}}, "required": ["problem"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}},
]


class Server:
    def __init__(self, pool, me: Dict[str, Any]):
        self.pool, self.me = pool, me

    async def call(self, name: str, args: Dict[str, Any]) -> Any:
        p, me = self.pool, self.me
        if name == "list_sites":
            return await A.sites(p, me)
        if name == "start_check":
            urls = args.get("urls") or None
            if urls is not None and (not isinstance(urls, list) or not all(isinstance(u, str) for u in urls)):
                raise A.AutomationError("urls is a list of addresses.")
            return await A.start(p, me, sitemap=args.get("sitemap") or None, urls=urls, browser=bool(args.get("browser")))
        if name == "check_status":
            return await A.status(p, me, int(args["check"]))
        if name == "list_problems":
            return await A.problems(p, me, args["site"], args.get("severity"), int(args.get("limit") or 25))
        if name == "page_info":
            return await A.page(p, me, str(args["url"]))
        if name == "update_problem":
            return await A.update_problem(p, me, int(args["problem"]), status=args.get("status"), owner=args.get("owner"),
                                          comment=args.get("comment"), ticket_url=args.get("ticket_url"))
        raise KeyError(name)

    async def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:                       # a notification (initialized, cancelled): nothing to answer
            return None

        def ok(result):
            return {"jsonrpc": "2.0", "id": mid, "result": result}

        def err(code, text):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

        if method == "initialize":
            asked = params.get("protocolVersion")
            return ok({"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "capabilities": {"tools": {}},
                       "serverInfo": {"name": "qc6", "title": "QC website checks", "version": "6"},
                       "instructions": "Use list_sites first. Checks take minutes to hours: start_check, then check_status."})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOLS})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in {t["name"] for t in TOOLS}:
                return err(-32602, f"Unknown tool: {name}")
            try:
                data = await self.call(name, args)
            except (A.AutomationError, KeyError, ValueError, TypeError) as e:
                text = str(e) if isinstance(e, A.AutomationError) else f"Check the arguments: {e}"
                return ok({"content": [{"type": "text", "text": text}], "isError": True})
            body = data if isinstance(data, dict) else {"items": data}
            return ok({"content": [{"type": "text", "text": json.dumps(data, default=str, indent=1)}],
                       "structuredContent": json.loads(json.dumps(body, default=str)), "isError": False})
        return err(-32601, f"Method not found: {method}")


async def serve(reader=None, writer=None) -> None:
    from qc6.db.migrate import migrate
    from qc6.db.pool import close_pool, get_pool
    await migrate()
    pool = await get_pool()
    try:
        me = await A.member(pool)
        srv = Server(pool, me)
        loop = asyncio.get_running_loop()
        read = reader or (lambda: loop.run_in_executor(None, sys.stdin.readline))
        real_out = sys.stdout
        sys.stdout = sys.stderr                    # stray prints never mix into the protocol
        write = writer or (lambda s: (real_out.write(s + "\n"), real_out.flush()))
        while True:
            line = await read()
            if not line:
                return
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}))
                continue
            batch = msg if isinstance(msg, list) else [msg]
            out = [r for r in [await srv.handle(m) for m in batch if isinstance(m, dict)] if r is not None]
            if out:
                write(json.dumps(out if isinstance(msg, list) else out[0], default=str))
    finally:
        await close_pool()


if __name__ == "__main__":
    import logging
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)      # stdout is the protocol channel
    asyncio.run(serve())
