"""Serve the page and the local JSON API over HTTP on the loopback address only."""
from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cedh_brain.workspace.api import Api, to_api_error
from cedh_brain.workspace.refs import Query, filters_from
from cedh_brain.workspace.errors import (
    ApiError,
    bad_input,
    forbidden,
    length_required,
    method_not_allowed,
    no_route,
    payload_too_large,
    unsupported_media,
)
from cedh_brain.workspace.service import Workspace
from cedh_brain.workspace.static import front_page, static_file

MAX_BODY_BYTES = 1 << 20
LOOPBACK = "127.0.0.1"

class Handler(BaseHTTPRequestHandler):
    api: Api
    allowed_hosts: frozenset[str]

    def do_GET(self) -> None:
        self._serve("GET")

    def do_POST(self) -> None:
        self._serve("POST")

    def do_PUT(self) -> None:
        self._serve("PUT")

    def do_DELETE(self) -> None:
        self._serve("DELETE")

    def do_PATCH(self) -> None:
        self._serve("PATCH")

    def _serve(self, method: str) -> None:
        try:
            self._route(method)
        except ApiError as error:
            self._send_error(error)
        except ConnectionError:
            return  # the browser went away; there is nobody to answer
        except Exception as error:  # the cause goes to the owner's log, never to the page
            self._send_error(to_api_error(error))

    def _route(self, method: str) -> None:
        self._check_host()
        parsed = urllib.parse.urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self._page(method, parsed.path)
        elif parsed.path in PLAN_TWO:
            if method != "GET":
                raise method_not_allowed(method, ["GET"])
            self._send_json(PLAN_TWO[parsed.path](self, parsed.query))
        else:
            body = self._body() if method == "POST" else None
            status, payload = self.api.handle(method, parsed.path, parsed.query, body)
            self._send_json(payload, status)

    def _page(self, method: str, path: str) -> None:
        if path == "/":
            allowed = ["GET"]
        elif path.startswith("/static/"):
            allowed = ["GET"]
        else:
            raise no_route(path)
        if method not in allowed:
            raise method_not_allowed(method, allowed)
        if path == "/":
            self._send(200, front_page(), "text/html; charset=utf-8")
        else:
            body, content_type = static_file(path[len("/static/"):])
            self._send(200, body, content_type)

    def _check_host(self) -> None:
        if self.headers.get("Host") not in self.allowed_hosts:
            raise forbidden("this server answers requests addressed to 127.0.0.1 or localhost on its own port only")

    def _body(self) -> dict[str, Any]:
        """The JSON object of a POST: it comes from this server's own origin, as JSON, within the size limit."""
        if self.headers.get("Origin") not in {f"http://{host}" for host in self.allowed_hosts}:
            raise forbidden("a change must come from this server's own page (a matching Origin)")
        if self.headers.get_content_type() != "application/json":
            raise unsupported_media()
        length = self._content_length()
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise bad_input("the body is not valid JSON") from None
        if not isinstance(data, dict):
            raise bad_input("the body must be a JSON object")
        return data

    def _content_length(self) -> int:
        text = self.headers.get("Content-Length")
        if text is None:
            raise length_required()
        try:
            length = int(text)
        except ValueError:
            raise bad_input("Content-Length must be a whole number") from None
        if length < 0:
            raise bad_input("Content-Length must not be negative")
        if length > MAX_BODY_BYTES:
            raise payload_too_large(MAX_BODY_BYTES)
        return length

    def _send_error(self, error: ApiError) -> None:
        self._send_json(error.to_dict(), error.status, error.headers)

    def _send_json(self, data: object, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(data).encode(), "application/json", headers)

    def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _summary(self, query: str) -> object:
        parsed = Query(query, self.api.workspace.default_window_days)
        return self.api.workspace.legacy_summary(filters_from(parsed))

    def _commander(self, query: str) -> object:
        parsed = Query(query, self.api.workspace.default_window_days)
        name = parsed.one("name") or ""
        return self.api.workspace.legacy_commander(name, filters_from(parsed))


PLAN_TWO = {"/api/summary": Handler._summary, "/api/commander": Handler._commander}


class LocalServer(ThreadingHTTPServer):
    """A tab that closes while its answer is being written is not an error worth a traceback."""

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def create_server(
    snapshot_path: Path, port: int = 0, since_days: int | None = None, *, workspace: Workspace | None = None
) -> ThreadingHTTPServer:
    """A server on 127.0.0.1 over the snapshot; ``workspace`` carries the saved decks and the analyses."""
    if workspace is None:
        workspace = Workspace(
            snapshot_path,
            default_window_days=since_days if since_days is not None else 180,
        )
    elif since_days is not None:
        workspace.default_window_days = since_days
    server = LocalServer((LOOPBACK, port), Handler)
    bound = server.server_address[1]
    handler = type(
        "Bound",
        (Handler,),
        {
            "api": Api(workspace),
            "allowed_hosts": frozenset({f"{LOOPBACK}:{bound}", f"localhost:{bound}"}),
        },
    )
    server.RequestHandlerClass = handler
    return server
