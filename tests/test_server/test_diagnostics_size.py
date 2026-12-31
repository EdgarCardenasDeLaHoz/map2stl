"""The diagnostics cache size must not hold the panel on "Loading..." (UI audit 2026-12-24)."""
import time

from app.server.routers import diagnostics


def test_dir_size_counts_files(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.bin").write_bytes(b"0" * (1024 * 1024))
    mb, complete = diagnostics._dir_size(tmp_path)
    assert complete and mb == 1.0


def test_dir_size_gives_up_on_a_huge_tree(tmp_path):
    for i in range(200):
        (tmp_path / f"f{i}").write_bytes(b"1")
    t0 = time.monotonic()
    mb, complete = diagnostics._dir_size(tmp_path, budget_s=0.0)
    assert not complete
    assert time.monotonic() - t0 < 1.0


def test_dir_size_missing_path(tmp_path):
    assert diagnostics._dir_size(tmp_path / "nope") == (0.0, True)
