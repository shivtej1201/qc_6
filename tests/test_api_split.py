"""B6: qc6/api/app.py split into route modules (qc6/api/routes_*.py) with no change in behaviour.

The route table (path, methods, name, in registration order: FastAPI serves the first route that matches) must equal
the snapshot taken from main before the split, and every name a moved module defines must still be reachable as
qc6.api.app.<name>, where other code and the tests look for it.
"""
import importlib
import json
import os

HERE = os.path.dirname(__file__)
MODULES = ("routes_logs", "routes_fix_tools", "routes_content_quality", "routes_data_explorer")


def test_the_route_table_is_the_same_as_before_the_split():
    from qc6.api.app import app
    now = [[getattr(r, "path", ""), sorted(getattr(r, "methods", None) or []), getattr(r, "name", "")] for r in app.routes]
    before = json.load(open(os.path.join(HERE, "data", "api_routes.json")))
    assert len(now) == len(before)
    for i, (a, b) in enumerate(zip(now, before)):
        assert a == b, f"route {i} differs: {a} != {b}"


def test_every_moved_name_is_still_reachable_from_the_app_module():
    import qc6.api.app as A
    for m in MODULES:
        mod = importlib.import_module(f"qc6.api.{m}")
        assert mod.__all__, m
        for name in mod.__all__:
            assert getattr(A, name) is getattr(mod, name), f"{m}.{name}"


def test_each_moved_route_is_served_by_its_module():
    from qc6.api.app import app
    where = {getattr(r, "endpoint", None).__module__ for r in app.routes if getattr(r, "endpoint", None)}
    for m in MODULES:
        assert f"qc6.api.{m}" in where, m
