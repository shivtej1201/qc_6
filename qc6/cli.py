"""QC from the command line, for scripts, cron and CI. Runs on the QC machine (it uses QC6_DATABASE_URL directly).

    python -m qc6.cli sites
    python -m qc6.cli check --sitemap https://www.example.com/sitemap.xml --wait
    python -m qc6.cli check --url https://www.example.com/pricing --run-here
    python -m qc6.cli check --urls-file pages.txt --browser --wait --fail-on high
    python -m qc6.cli status 42
    python -m qc6.cli problems www.example.com --severity critical
    python -m qc6.cli page https://www.example.com/pricing
    python -m qc6.cli problem 17 --status in_progress --owner dev@example.com --comment "On it"
    python -m qc6.cli export 42 --as-file report --out reports/
    python -m qc6.cli export 42 --as-file crawl --out archive/       # save the check as a .qccrawl file
    python -m qc6.cli open archive/www.example.com-check42.qccrawl   # open a saved check (here or on another machine)

--as you@example.com (or QC6_AS) picks the member to act as; with one workspace it defaults to its owner.
--json prints machine-readable output. Exit codes: 0 done, 1 the check failed or --fail-on found problems, 2 bad input.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, List

from qc6 import automation as A


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m qc6.cli", description="QC from the command line.")
    p.add_argument("--as", dest="as_email", help="the member to act as (e-mail)")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sites", help="the sites in the workspace")
    c = sub.add_parser("check", help="start a check")
    src = c.add_mutually_exclusive_group(required=True)
    src.add_argument("--sitemap", help="a sitemap (or sitemap index) address")
    src.add_argument("--url", action="append", help="a page address (repeat for more)")
    src.add_argument("--urls-file", help="a text file with one address per line ('-' for stdin)")
    c.add_argument("--browser", action="store_true", help="also open sample pages in a real browser")
    c.add_argument("--speed", dest="preset", help="a speed preset (as on the Start screen)")
    c.add_argument("--wait", action="store_true", help="wait for a worker to finish the check")
    c.add_argument("--run-here", action="store_true", help="run the check in this process (no worker needed)")
    c.add_argument("--fail-on", choices=A.SEV, help="exit 1 if problems of this severity or worse were found")
    c.add_argument("--timeout", type=float, default=0, help="stop waiting after this many seconds")
    s = sub.add_parser("status", help="a check's progress and results")
    s.add_argument("check", type=int)
    s.add_argument("--wait", action="store_true")
    s.add_argument("--fail-on", choices=A.SEV)
    pr = sub.add_parser("problems", help="a site's open problems")
    pr.add_argument("site", help="site number or host name")
    pr.add_argument("--severity", choices=A.SEV)
    pr.add_argument("--limit", type=int, default=50)
    pg = sub.add_parser("page", help="what the latest check saw on one page")
    pg.add_argument("url")
    e = sub.add_parser("export", help="save a check's report or data")
    e.add_argument("check", type=int)
    e.add_argument("--as-file", dest="kind", choices=A.EXPORTS, default="report")
    e.add_argument("--out", default=".", help="a file name or a folder")
    u = sub.add_parser("problem", help="change a problem: status, owner, comment or ticket")
    u.add_argument("problem", type=int)
    u.add_argument("--status", choices=A.PROBLEM_STATES)
    u.add_argument("--owner", help="a member's e-mail, or nobody")
    u.add_argument("--comment")
    u.add_argument("--ticket", dest="ticket_url")
    o = sub.add_parser("open", help="open a saved .qccrawl file as a check")
    o.add_argument("file")
    return p


def _out(args, data: Any, text: str) -> None:
    print(json.dumps(data, indent=2, default=str) if args.json else text)


def _status_text(st) -> str:
    pg = st["pages"]
    f = st["problems_found"]
    lines = [f"Check {st['check']} of {st['site']}: {st['status']}"]
    if st.get("error"):
        lines.append(f"  {st['error']}")
    if pg["pages"]:
        lines.append(f"  {pg['pages']} pages: {pg['ok']} OK, {pg['redirects']} redirects, {pg['errors']} errors")
    if any(f.values()):
        lines.append("  Problems found: " + ", ".join(f"{f[k]} {k}" for k in A.SEV if f[k]))
    if st.get("health_score") is not None:
        lines.append(f"  Health score: {st['health_score']}")
    return "\n".join(lines)


def _failed(st, fail_on) -> bool:
    if st["status"] == "failed":
        return True
    if fail_on:
        worst = A.SEV[: A.SEV.index(fail_on) + 1]
        return any(st["problems_found"].get(k) for k in worst)
    return False


def _urls(args) -> List[str]:
    if args.url:
        return args.url
    f = sys.stdin if args.urls_file == "-" else open(args.urls_file, encoding="utf-8")
    with f:
        return [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]


async def main(argv) -> int:
    args = _parser().parse_args(argv)
    from qc6.db.migrate import migrate
    from qc6.db.pool import close_pool, get_pool
    await migrate()
    pool = await get_pool()
    try:
        me = await A.member(pool, args.as_email)
        if args.cmd == "sites":
            rows = await A.sites(pool, me)
            _out(args, rows, "\n".join(f"{r['id']:>4}  {r['primary_host']:<40} {r['open_problems']:>5} open problems   "
                                       f"last check {r['last_check'] or 'never'}" for r in rows) or "No sites yet.")
        elif args.cmd == "check":
            got = await A.start(pool, me, sitemap=args.sitemap, urls=None if args.sitemap else _urls(args),
                                browser=args.browser, preset=args.preset)
            rid = got["check"]
            if not args.json:
                print(f"Check {rid} started for {got['pages']} pages (URL list {got['list']}).")
            if args.run_here:
                if not await A.run_here(pool, rid):
                    print("A worker picked it up first; waiting for it.", file=sys.stderr)
            if args.run_here or args.wait:
                prog = None if args.json else (lambda st: print(f"  {st['status']} {json.dumps(st['progress'])}", file=sys.stderr))
                st = await A.wait(pool, me, rid, args.timeout, prog)
                _out(args, {**got, **st}, _status_text(st))
                return 1 if _failed(st, args.fail_on) else 0
            _out(args, got, f"Follow it with: python -m qc6.cli status {rid} --wait")
        elif args.cmd == "status":
            st = await (A.wait(pool, me, args.check) if args.wait else A.status(pool, me, args.check))
            _out(args, st, _status_text(st))
            return 1 if _failed(st, args.fail_on) and st["status"] in A.FINAL else 0
        elif args.cmd == "problems":
            got = await A.problems(pool, me, args.site, args.severity, args.limit)
            text = [f"{got['total']} open problems on {got['site']}" + (f" (showing {len(got['problems'])})" if got["total"] > len(got["problems"]) else "")]
            for r in got["problems"]:
                text.append(f"  [{r['severity']:<8}] {r['title']}  ({r['pages_affected']} pages)  e.g. {r['example_url'] or '-'}")
            _out(args, got, "\n".join(text))
        elif args.cmd == "page":
            got = await A.page(pool, me, args.url)
            text = [f"{got['url']}  {got['status']}  (check {got['check']})", f"  Title: {got['title'] or '-'}"]
            text += [f"  [{r['severity']:<8}] {r['title']}" for r in got["problems"]] or ["  No open problems on this page."]
            _out(args, got, "\n".join(text))
        elif args.cmd == "problem":
            got = await A.update_problem(pool, me, args.problem, status=args.status, owner=args.owner,
                                         comment=args.comment, ticket_url=args.ticket_url)
            _out(args, got, f"Problem {got['problem']} ({got['title']}): {got['status'].replace('_', ' ')}"
                            + (f", owner {got['owner']}" if got["owner"] else ", nobody assigned"))
        elif args.cmd == "open":
            got = await A.open_crawl(pool, me, args.file)
            _out(args, got, f"Opened as check {got['run_id']} of {got['site']}: {got['pages']} pages, {got['findings']} findings "
                            f"({got['new_problems']} problems QC didn't track yet).")
        elif args.cmd == "export":
            path = await A.export(pool, me, args.check, args.kind, args.out)
            _out(args, {"path": path}, f"Saved {path}")
        return 0
    except A.AutomationError as e:
        print(str(e), file=sys.stderr)
        return 2
    except OSError as e:
        print(f"Couldn't read or write a file: {e}", file=sys.stderr)
        return 2
    finally:
        await close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
