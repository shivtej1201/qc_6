"""The committed web app build (web/dist) is whole: its page loads one script and one stylesheet, and every file they
name exists.

start.bat / start.command and the macOS and Windows CI jobs serve web/dist as committed (only Linux CI rebuilds it),
so a hand-merged index.html that names a file from another build breaks the app for users while Linux CI stays green.
This happened once: a merge kept both sides of a conflict in index.html (two entry scripts, two stylesheets, one of
them missing). See docs/handbook/02_SOP.md, "Built files".
"""

import re
from pathlib import Path

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"


def _index():
    return (DIST / "index.html").read_text(encoding="utf-8")


def test_the_page_loads_exactly_one_entry_script_and_one_stylesheet():
    html = _index()
    scripts = re.findall(r'<script[^>]+type="module"[^>]+src="([^"]+)"', html)
    styles = re.findall(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', html)
    assert len(scripts) == 1, f"web/dist/index.html loads {len(scripts)} entry scripts: {scripts}; rebuild web/dist"
    assert len(styles) == 1, f"web/dist/index.html loads {len(styles)} stylesheets: {styles}; rebuild web/dist"


def test_every_file_the_page_and_its_entry_script_name_exists():
    html = _index()
    named = re.findall(r'(?:src|href)="/(assets/[^"]+)"', html)
    assert named, "web/dist/index.html names no assets"
    missing = [n for n in named if not (DIST / n).is_file()]
    assert not missing, f"web/dist/index.html names files that are not in web/dist: {missing}; rebuild web/dist"
    entry = next(n for n in named if n.endswith(".js"))
    chunks = set(re.findall(r'"\./([\w.-]+\.(?:js|css))"', (DIST / entry).read_text(encoding="utf-8")))
    assert chunks, "the entry script names no lazily loaded screens"
    missing = sorted(c for c in chunks if not (DIST / "assets" / c).is_file())
    assert not missing, f"the entry script names files that are not in web/dist/assets: {missing}; rebuild web/dist"
