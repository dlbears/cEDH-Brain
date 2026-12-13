"""The browser harness: a real Chromium driven by Playwright, one clean context per test.

A browser that is not installed FAILS the browser tests with the command that installs it; it never skips, because a
skipped page test would read as a pass.
"""
from __future__ import annotations

import pytest

INSTALL_HINT = (
    "Install the browser tests' dependencies, then run them again:\n"
    "    uv sync --extra dev                                  (Playwright is a dev dependency)\n"
    "    uv run python -m playwright install chromium         (downloads Chromium, about 130 MB, once)\n"
    "On Linux without Chromium's system libraries, use: uv run python -m playwright install --with-deps chromium"
)


class BrowserMissing(RuntimeError):
    """Playwright or its Chromium is not installed; the message carries the install command."""


def launch_chromium(start=None):
    """(playwright, browser) from ``start`` (``sync_playwright`` by default); the caller stops the playwright."""
    if start is None:
        try:
            from playwright.sync_api import sync_playwright as start
        except ImportError as error:
            raise BrowserMissing(f"Playwright is not installed ({error}).\n{INSTALL_HINT}") from error
    playwright = start().start()
    try:
        return playwright, playwright.chromium.launch()
    except Exception as error:
        playwright.stop()
        raise BrowserMissing(f"Chromium could not be started ({str(error).splitlines()[0]}).\n{INSTALL_HINT}") from error


@pytest.fixture(scope="session")
def browser():
    try:
        playwright, chromium = launch_chromium()
    except BrowserMissing as error:
        pytest.fail(str(error), pytrace=False)
    yield chromium
    chromium.close()
    playwright.stop()


@pytest.fixture
def page(browser, running):
    """A fresh page (its own storage) on the running workspace server; every request it makes is recorded."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.requests = []
    page.errors = []
    page.remote_kinds = []
    page.on("request", lambda request: page.requests.append((request.method, request.url)))
    page.on("request", lambda request: None if request.url.startswith(page.base) else page.remote_kinds.append(request.resource_type))
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.base = running.base
    # A loaded machine can make a screen's first data take a while; the waits stay as strict as ever.
    page.set_default_timeout(60000)
    page.goto(running.base)
    page.wait_for_selector("#load-form")
    yield page
    context.close()
