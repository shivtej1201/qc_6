"""Custom JavaScript: your own snippets run in the real browser on every page a full check opens (after it has loaded,
settled and been scrolled), like a desktop crawler's custom JavaScript.

Each snippet is the body of an async function, run in the page: `return document.querySelectorAll('.price').length`.

* mode "value": what it returns is kept per page (shown on the Custom search screen, JavaScript tab, and in its CSV);
* mode "flag":  a truthy answer (true, a non-empty text or list, a number other than 0) is reported as a problem named
                after the snippet, on that page;
* mode "action": runs first, to change the page before the others read it (click a tab, open a menu, scroll to the
                end); it needs no return, and only an error is kept.

Where: by default on the pages a full check opens in its real-visitor browser (a sample per page type); with the
site setting custom_js_scope = "all", on every page of every check (qc6.workers.js_stage).

A snippet gets 5 seconds; an error or timeout is kept as that page's answer, and never stops the check. Snippets run
with the page's own permissions in the visitor's browser and can't reach QC. Only editors can save them.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

MAX_SNIPPETS = 10
MAX_CODE = 20_000
MAX_VALUE = 2_000
TIMEOUT_S = 5.0


class SnippetError(ValueError):
    pass


SCOPES = ("visits", "all")


def validate(rules: Any) -> List[Dict[str, str]]:
    if not isinstance(rules, list):
        raise SnippetError("Snippets must be a list.")
    if len(rules) > MAX_SNIPPETS:
        raise SnippetError(f"Up to {MAX_SNIPPETS} snippets.")
    out = []
    for r in rules:
        if not isinstance(r, dict):
            raise SnippetError("Each snippet needs a name and some JavaScript.")
        name = " ".join(str(r.get("name") or "").split())[:40]
        code = str(r.get("code") or "").strip()
        mode = r.get("mode") or "value"
        if not name or not code:
            raise SnippetError("Each snippet needs a name and some JavaScript.")
        if len(code) > MAX_CODE:
            raise SnippetError(f"{name}: keep a snippet under {MAX_CODE:,} characters.")
        if mode not in ("value", "flag", "action"):
            raise SnippetError(f"{name}: a snippet keeps a value, flags a problem or acts on the page.")
        if mode != "action" and "return" not in code:
            raise SnippetError(f"{name}: the snippet must return something, e.g. return document.title")
        out.append({"name": name, "code": code, "mode": mode})
    if len({r["name"].lower() for r in out}) != len(out):
        raise SnippetError("Give each snippet its own name.")
    return out


def _norm(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v[:MAX_VALUE]
    s = json.dumps(v, ensure_ascii=False, default=str)
    return v if len(s) <= MAX_VALUE else s[:MAX_VALUE]


def flagged(v: Any) -> bool:
    if isinstance(v, str):
        return bool(v.strip()) and v.strip().lower() not in ("false", "0", "no")
    if isinstance(v, (list, dict)):
        return len(v) > 0
    return bool(v)


async def run(page, rules: List[Dict[str, str]]) -> Dict[str, Dict[str, Any]]:
    """{name: {"value": ...} | {"error": "..."}} for one open Playwright page."""
    out: Dict[str, Dict[str, Any]] = {}
    ordered = [r for r in rules or [] if r.get("mode") == "action"] + [r for r in rules or [] if r.get("mode") != "action"]
    for r in ordered:
        try:
            v = await asyncio.wait_for(page.evaluate("async () => {\n" + r["code"] + "\n}"), TIMEOUT_S)
            if r.get("mode") == "action":
                out[r["name"]] = {"done": True}
                continue
            out[r["name"]] = {"value": _norm(v)}
            if r.get("mode") == "flag":
                out[r["name"]]["flag"] = flagged(v)
        except asyncio.TimeoutError:
            out[r["name"]] = {"error": f"took longer than {int(TIMEOUT_S)} s"}
        except Exception as e:                                  # noqa: BLE001  a broken snippet never stops the visit
            out[r["name"]] = {"error": str(e).splitlines()[0][:200] if str(e) else type(e).__name__}
    return out
