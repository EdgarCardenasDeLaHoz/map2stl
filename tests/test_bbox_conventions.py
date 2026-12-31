"""A bounding box annotated as a bare 4-float tuple must name its order (F-BBOX step 9).

``geo2stl.geo.NSEW`` is (north, south, east, west) and ``WSEN`` is (west, south, east, north); both
are the same ``tuple[float, float, float, float]``, so only the alias says which one a function
expects. This guard fails on a parameter, field or ``*bbox*`` return annotated with the bare tuple.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("app", "geo2stl", "city2stl")
BARE = r"tuple\[float, float, float, float\]"
# ``bbox: tuple[...]``, ``extents: list[tuple[...]]``, ``bounds: dict[str, tuple[...]] = ...``
PARAM = re.compile(r"\b(?:\w*bbox\w*|bounds|extents?|view|US_EXTENTS)\s*:[^=\n]*" + BARE, re.I)
# ``def footprint_bbox(...) -> tuple[...]`` (single-line signatures)
RETURN = re.compile(r"def \w*bbox\w*\(.*\)\s*->\s*[^:]*" + BARE)


def _offenders():
    for pkg in PACKAGES:
        for path in sorted((ROOT / pkg).rglob("*.py")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if BARE in line and (PARAM.search(line) or RETURN.search(line)):
                    yield f"{path.relative_to(ROOT).as_posix()}:{n}: {line.strip()}"


def test_no_bare_bbox_tuple_annotation():
    bad = list(_offenders())
    assert not bad, "use geo2stl.geo.NSEW or WSEN instead of a bare 4-float tuple:\n" + "\n".join(bad)
