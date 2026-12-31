"""Write the normalised OpenAPI schema to ``tests/fixtures/openapi.json``.

    python scripts/dump_openapi.py            # rewrite the fixture
    python scripts/dump_openapi.py --stdout   # print instead

``tests/test_server/test_openapi_snapshot.py`` fails when the fixture differs from this output.
Normalisation: sorted keys, ``info.version`` removed, LF line ends, two-space indent.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "openapi.json"


def render() -> str:
    """The normalised schema of the running app as JSON text (trailing newline, LF)."""
    sys.path.insert(0, str(REPO_ROOT))
    from app.server.server import app  # lazy: script entry point, imports the app only when run

    schema = json.loads(json.dumps(app.openapi()))
    schema.get("info", {}).pop("version", None)
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--stdout" in argv:
        sys.stdout.write(text)
    else:
        FIXTURE.write_bytes(text.encode("utf-8"))
        sys.stdout.write(f"wrote {FIXTURE}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
