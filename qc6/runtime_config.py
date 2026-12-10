"""Server settings changed from the web app (Settings > Server), on top of the QC6_* environment variables.

Only the settings listed in REGISTRY can be changed this way: each is read by QC when it is used (never only at start),
so a change applies within a minute in the web server and in every worker, with no restart. Secrets (API keys,
passwords), addresses of the database and settings that change how people sign in stay in the environment.

A value saved here wins over the environment variable; "Reset" removes it so the environment (or the built-in default)
applies again. Values live in the `app_config` table; `apply()` copies them into os.environ for this process and puts
back the original environment values of settings that were reset. Only owners of the server's first workspace may
change them, and each change is in the audit log."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

# key (without QC6_), group, label, type, default, help, limits / choices
REGISTRY: List[Dict[str, Any]] = [
    # Search Console
    {"key": "GSC_SYNC_MAX_AGE_HOURS", "group": "Search Console", "label": "Sync before the search checks when the last sync is older than (hours)",
     "type": "float", "default": "20", "min": 0, "max": 720,
     "help": "0 syncs before every check."},
    {"key": "GSC_INSPECT_PER_DAY", "group": "Search Console", "label": "URL Inspection allowance per property per day",
     "type": "int", "default": "2000", "min": 0, "max": 2000, "help": "Google allows about 2,000 a day."},
    {"key": "GSC_INSPECT_AUTO", "group": "Search Console", "label": "URLs QC asks Google about by itself each day",
     "type": "int", "default": "1000", "min": 0, "max": 2000, "help": "0 turns the daily run off for every site."},
    {"key": "GSC_INSPECT_AGAIN_DAYS", "group": "Search Console", "label": "Ask Google about the same URL again after (days)",
     "type": "int", "default": "7", "min": 0, "max": 365, "help": ""},
    # Checks
    {"key": "REUSE_HOURS", "group": "Checks", "label": "Reuse link results younger than (hours)",
     "type": "float", "default": "24", "min": 0, "max": 720, "help": "Links that answered 200 this recently aren't fetched again. 0 checks every link."},
    {"key": "LINK_TARGET_SAMPLE", "group": "Checks", "label": "Example pages kept per linked-to page",
     "type": "int", "default": "200", "min": 1, "max": 100000, "help": "Fixes still count every page."},
    {"key": "EMBED_SIMILAR_AT", "group": "Checks", "label": "Similar pages from this similarity (AI embeddings)",
     "type": "float", "default": "0.95", "min": 0.5, "max": 1, "help": ""},
    {"key": "EMBED_MAX", "group": "Checks", "label": "Pages embedded per check (AI embeddings)",
     "type": "int", "default": "20000", "min": 0, "max": 1000000, "help": ""},
    {"key": "PSI", "group": "Checks", "label": "Ask PageSpeed Insights about sample pages",
     "type": "bool", "default": "false", "help": "Free; a key (Connections) raises the daily quota."},
    # Free tools and AI
    {"key": "NU_URL", "group": "Tools and AI", "label": "W3C Nu Html Checker address", "type": "url", "default": "",
     "help": "Your own copy, for example http://nu:8888. Empty: off."},
    {"key": "LANGUAGETOOL_URL", "group": "Tools and AI", "label": "LanguageTool address", "type": "url", "default": "",
     "help": "Your own copy, for example http://lt:8010. Empty: off."},
    {"key": "AI_PROVIDER", "group": "Tools and AI", "label": "AI provider for recommendations", "type": "choice", "default": "ollama",
     "choices": ["ollama", "openai", "gemini", "anthropic"], "help": "Cloud providers need their key in the environment."},
    {"key": "AI_MODEL", "group": "Tools and AI", "label": "AI model", "type": "text", "default": "", "help": "Empty: the provider's default."},
    {"key": "OLLAMA_URL", "group": "Tools and AI", "label": "Ollama address", "type": "url", "default": "http://127.0.0.1:11434", "help": ""},
    {"key": "EMBED_PROVIDER", "group": "Tools and AI", "label": "Embeddings provider", "type": "choice", "default": "ollama",
     "choices": ["ollama", "openai", "gemini"], "help": ""},
    {"key": "EMBED_MODEL", "group": "Tools and AI", "label": "Embeddings model", "type": "text", "default": "",
     "help": "Empty: word counts only (free, local)."},
    {"key": "BACKLINKS", "group": "Tools and AI", "label": "Backlink service when several keys are set", "type": "choice", "default": "",
     "choices": ["", "moz", "majestic", "ahrefs"], "help": "Empty: the first one with a key."},
    # Data kept
    {"key": "KEEP_HTML", "group": "Data kept", "label": "Keep each page's HTML", "type": "bool", "default": "false",
     "help": "Needed by the HTML viewer; uses disk."},
    {"key": "KEEP_FULL_DATA", "group": "Data kept", "label": "Checks per site that keep full link and crawl data",
     "type": "int", "default": "5", "min": 1, "max": 1000, "help": "Older checks keep their report ZIP."},
    # Accounts
    {"key": "SIGNUP_DOMAINS", "group": "Accounts", "label": "E-mail domains allowed to sign up", "type": "text", "default": "",
     "help": "Comma-separated, for example example.com, example.in. Empty: sign-up is off. Needs mail set up."},
    {"key": "SIGNUP_ROLE", "group": "Accounts", "label": "Role of new sign-ups", "type": "choice", "default": "viewer",
     "choices": ["viewer", "editor"], "help": "A sign-up never makes an owner."},
]
BY_KEY = {r["key"]: r for r in REGISTRY}

_ORIGINAL: Dict[str, Optional[str]] = {}          # the environment value a saved setting replaced, per overridden key


class ConfigError(ValueError):
    pass


def clean(key: str, value: Any) -> str:
    """The value as it will be stored, or ConfigError with a plain reason."""
    r = BY_KEY.get(key)
    if r is None:
        raise ConfigError(f"{key} can't be changed from the web app.")
    t = r["type"]
    v = "" if value is None else str(value).strip()
    if t == "bool":
        if v.lower() in ("1", "true", "yes", "on"):
            return "true"
        if v.lower() in ("0", "false", "no", "off", ""):
            return "false"
        raise ConfigError(f"{r['label']}: use on or off.")
    if t in ("int", "float"):
        try:
            n = int(v) if t == "int" else float(v)
        except ValueError:
            raise ConfigError(f"{r['label']}: enter a {'whole ' if t == 'int' else ''}number.")
        if n < r["min"] or n > r["max"]:
            raise ConfigError(f"{r['label']}: use {r['min']} to {r['max']}.")
        return str(n)
    if t == "choice":
        if v not in r["choices"]:
            raise ConfigError(f"{r['label']}: use one of {', '.join(c or '(automatic)' for c in r['choices'])}.")
        return v
    if t == "url":
        if v and not (v.startswith("http://") or v.startswith("https://")) or any(c.isspace() for c in v) or len(v) > 300:
            raise ConfigError(f"{r['label']}: enter an address starting with http:// or https://.")
        return v.rstrip("/")
    if len(v) > 500 or "\n" in v:
        raise ConfigError(f"{r['label']}: keep it to one line under 500 characters.")
    return v


async def load(pool) -> Dict[str, str]:
    return {r["key"]: r["value"] for r in await pool.fetch("SELECT key, value FROM app_config")}


def _apply(saved: Dict[str, str]) -> None:
    """Only settings saved in the app are touched: each one replaces its environment value, and when it is reset the
    value it replaced comes back. Settings never saved here are left exactly as the environment has them."""
    for r in REGISTRY:
        name = "QC6_" + r["key"]
        if r["key"] in saved:
            if name not in _ORIGINAL:
                _ORIGINAL[name] = os.environ.get(name)
            os.environ[name] = saved[r["key"]]
        elif name in _ORIGINAL:
            orig = _ORIGINAL.pop(name)
            if orig is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = orig


async def apply(pool) -> Dict[str, str]:
    """Copy the saved values into this process's environment (call at start and every minute)."""
    try:
        saved = await load(pool)
    except Exception:                                  # noqa: BLE001  table missing during an upgrade: keep the environment
        return {}
    _apply(saved)
    return saved


async def listing(pool) -> List[Dict[str, Any]]:
    saved = await load(pool)
    _apply(saved)
    meta = {r["key"]: r for r in await pool.fetch("SELECT key, updated_at, updated_by FROM app_config")}
    out = []
    for r in REGISTRY:
        name = "QC6_" + r["key"]
        env = _ORIGINAL.get(name) if name in _ORIGINAL else os.environ.get(name)
        src = "app" if r["key"] in saved else ("environment" if env is not None else "default")
        m = meta.get(r["key"])
        out.append({**{k: r[k] for k in r if k != "key"}, "key": r["key"], "env_name": name,
                    "value": saved.get(r["key"], env if env is not None else r["default"]), "source": src,
                    "environment": env, "updated_at": m["updated_at"] if m else None, "updated_by": m["updated_by"] if m else None})
    return out


async def save(pool, changes: Dict[str, Any], who: Optional[str]) -> Dict[str, str]:
    """Store several settings at once (None or "__reset__" removes one). All are checked before any is saved."""
    cleaned: Dict[str, Optional[str]] = {}
    for k, v in changes.items():
        if k not in BY_KEY:
            raise ConfigError(f"{k} can't be changed from the web app.")
        cleaned[k] = None if v is None or v == "__reset__" else clean(k, v)
    async with pool.acquire() as conn:
        async with conn.transaction():
            for k, v in cleaned.items():
                if v is None:
                    await conn.execute("DELETE FROM app_config WHERE key = $1", k)
                else:
                    await conn.execute("""INSERT INTO app_config (key, value, updated_at, updated_by) VALUES ($1, $2, now(), $3)
                                          ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = now(), updated_by = $3""", k, v, who)
    await apply(pool)
    return {k: v for k, v in cleaned.items() if v is not None}
