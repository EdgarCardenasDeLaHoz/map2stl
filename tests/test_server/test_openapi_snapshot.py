"""The app's OpenAPI schema is frozen in ``tests/fixtures/openapi.json`` (F-APICONTRACT)."""
import importlib.util
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dump_openapi.py"


def _dump_module():
    spec = importlib.util.spec_from_file_location("dump_openapi", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_openapi_matches_snapshot():
    mod = _dump_module()
    current = mod.render()
    saved = mod.FIXTURE.read_bytes().decode("utf-8")
    assert current == saved, (
        "OpenAPI schema changed. If deliberate, regenerate the fixture and the TS types: "
        "python scripts/dump_openapi.py, then npm run gen:api"
    )


def test_operation_ids_are_unique():
    import json

    schema = json.loads(_dump_module().FIXTURE.read_text(encoding="utf-8"))
    ids = [op["operationId"] for path in schema["paths"].values() for op in path.values() if isinstance(op, dict)]
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    assert not dupes, f"duplicate operation ids: {dupes}"


def test_every_operation_is_tagged_and_described():
    import json

    schema = json.loads(_dump_module().FIXTURE.read_text(encoding="utf-8"))
    bare = sorted(
        f"{method.upper()} {path}"
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if not op.get("tags") or not (op.get("description") or "").strip()
    )
    assert not bare, f"operations without a tag or description: {bare}"
