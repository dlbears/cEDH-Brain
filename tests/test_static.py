"""The page's files: served from the package, by name only, with nothing that needs the internet."""
import re
from importlib import resources
from pathlib import Path

import pytest

from tests.test_api_safety import raw

WEB = resources.files("cedh_brain").joinpath("web")


@pytest.mark.parametrize(
    "name, content_type",
    [("app.css", "text/css"), ("ui.js", "text/javascript"), ("charts.js", "text/javascript"), ("deck.js", "text/javascript"),
     ("work.js", "text/javascript"), ("analyses.js", "text/javascript"), ("pulse.js", "text/javascript")],
)
def test_the_page_files_are_served_with_their_types(running, name, content_type):
    status, headers, body = raw(running, "GET", f"/static/{name}")
    assert status == 200 and headers["Content-Type"].startswith(content_type)
    assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"
    assert body == WEB.joinpath(name).read_text()


def test_the_front_page_is_the_workspace(running):
    status, headers, body = raw(running, "GET", "/")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    assert body == WEB.joinpath("index.html").read_text()
    for name in re.findall(r'(?:src|href)="/static/([^"]+)"', body):
        assert raw(running, "GET", f"/static/{name}")[0] == 200, name


@pytest.mark.parametrize(
    "path",
    ["/static/", "/static", "/static/nope.js", "/static/index.html", "/static/..%2Fserver.py", "/static/%2e%2e/server.py",
     "/static/../server.py", "/static/ui.js/", "/static/deck.js%00.css", "/static/.hidden"],
)
def test_other_names_under_static_are_404(running, path):
    status, headers, body = raw(running, "GET", path)
    assert status == 404 and body["error"] == "not found"


def test_static_files_are_read_only(running):
    assert raw(running, "POST", "/static/ui.js", headers={"Origin": running.base, "Content-Type": "application/json", "Content-Length": "2"}, body=b"{}")[0] == 405
    assert raw(running, "DELETE", "/static/ui.js")[0] == 405


def test_the_page_uses_nothing_from_outside_this_server():
    for path in WEB.iterdir():
        text = path.read_text().replace("http://www.w3.org/2000/svg", "")  # the SVG namespace names no host to contact
        assert not re.search(r"https?://|//cdn|@import|url\(", text), path.name
        assert "<script src" not in text or all(src.startswith("/static/") for src in re.findall(r'<script src="([^"]+)"', text))


def test_the_package_data_lists_the_page_files():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert re.search(r'\[tool\.setuptools\.package-data\]\s+cedh_brain = \[[^\]]*"web/\*"', pyproject)
