"""index.html must load every script and stylesheet from this server (works offline)."""
import re
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "app" / "client" / "templates" / "index.html"


def test_index_has_no_external_script_or_stylesheet_hosts():
    html = INDEX.read_text(encoding="utf-8")
    refs = re.findall(r"<script\b[^>]*\bsrc=[\"']([^\"']+)", html, re.I)
    for tag in re.findall(r"<link\b[^>]*>", html, re.I):
        if re.search(r"rel=[\"']?(stylesheet|modulepreload|preload)", tag, re.I):
            refs += re.findall(r"href=[\"']([^\"']+)", tag, re.I)
    assert refs, "no script/stylesheet references found"
    external = [r for r in refs if re.match(r"(https?:)?//", r)]
    assert external == []


def test_three_is_served_locally():
    html = INDEX.read_text(encoding="utf-8")
    assert "/static/vendor/three.min.js" in html
    assert (INDEX.parents[1] / "static" / "vendor" / "three.min.js").is_file()
