#!/usr/bin/env python3
"""Pulse tick: check local 48-hour deadlines and refresh authorized result feeds when due.

The hourly LaunchAgent should call ``scripts/pulse.py tick``. A tick does not contact
a feed until a batch is due. Secrets stay in the environment or the secrets file and
are never printed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cedh_brain.config import TOPDECK_KEY, MissingSecret, data_dir, load_secret
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.pulse.effective import apply_effective_dates
from cedh_brain.pulse.feeds.base import HttpResponse
from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.scheduler import PulseScheduler
from cedh_brain.tournaments.edh_api import TOKEN_ENV


def _transport(url, headers, body=None):
    import urllib.error

    try:
        payload = default_fetch(url, headers, body)
        return HttpResponse(200, payload, {})
    except urllib.error.HTTPError as error:
        return HttpResponse(error.code, error.read(), error.headers or {})


def _optional_secret(name: str) -> str | None:
    try:
        return load_secret(name)
    except MissingSecret:
        return None


def build_worker(folder: Path | None = None) -> RefreshWorker:
    root = data_dir() if folder is None else Path(folder)
    topdeck_key = _optional_secret(TOPDECK_KEY)
    edh_token = _optional_secret(TOKEN_ENV)
    topdeck = TopDeckAdapter(topdeck_key, _transport) if topdeck_key else TopDeckAdapter(None, _transport)
    edh = EdhTop16Adapter(edh_token, _transport) if edh_token else EdhTop16Adapter(None, _transport)
    return RefreshWorker(root, topdeck=topdeck, edhtop16=edh)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("enable", "tick", "status"))
    parser.add_argument("--data", type=Path, default=None)
    args = parser.parse_args(argv)
    worker = build_worker(args.data)
    try:
        if args.command == "enable":
            result = worker.enable()
            print(json.dumps({"ran": result.ran, "reason": result.reason, "results_status": result.results_status}))
        elif args.command == "tick":
            apply_effective_dates(worker.store, worker.clock.now())
            result = PulseScheduler(worker).tick()
            print(json.dumps({"ran": result.ran, "reason": result.reason, "feed_checks": result.feed_checks, "catch_up": result.catch_up}))
        else:
            print(json.dumps(worker.status(), default=str))
    finally:
        worker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
