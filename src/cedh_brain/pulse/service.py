"""Local Pulse read service: timeline, health, settings, query and optional MCP."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from cedh_brain.pulse.clock import Clock, SystemClock, format_et
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.delivery import Delivery
from cedh_brain.pulse.effective import apply_effective_dates, invalidated_cards
from cedh_brain.pulse.keys import commander_key
from cedh_brain.pulse.mcp import McpDenied, McpDisabled, PulseMCP
from cedh_brain.pulse.profiles import build_profile
from cedh_brain.pulse.query import QueryContext, answer_question, personal_report
from cedh_brain.pulse.retrieval import load_local_encoder
from cedh_brain.pulse.schedule import BATCH_SECONDS
from cedh_brain.pulse.settings import apply_settings, load_settings, save_settings
from cedh_brain.pulse.store import PulseStore
from cedh_brain.pulse.watchlist import load_watchlist, save_watchlist, watchlist_path
from cedh_brain.snapshot import Snapshot


class PulseService:
    def __init__(
        self,
        workspace: Any,
        *,
        clock: Clock | None = None,
        corpus: Corpus | None = None,
        encoder: Any = None,
    ) -> None:
        self.workspace = workspace
        self.clock = clock if clock is not None else SystemClock()
        self.store = PulseStore(workspace.data_dir)
        self.delivery = Delivery(self.store)
        self.corpus = corpus if corpus is not None else _open_corpus(workspace.data_dir)
        self.encoder = encoder if encoder is not None else load_local_encoder()
        self.history: list[dict[str, Any]] = []

    def close(self) -> None:
        if self.corpus is not None:
            self.corpus.close()
        self.store.close()

    def snapshot(self) -> Snapshot:
        return self.workspace.snapshot()

    def settings(self):
        return load_settings(self.store)

    def watchlist(self):
        return load_watchlist(watchlist_path(self.workspace.data_dir), self.snapshot())

    def timeline(
        self,
        *,
        commander: str | None = None,
        deck: str | None = None,
        as_of: int | None = None,
    ) -> dict[str, Any]:
        now = self.clock.now()
        apply_effective_dates(self.store, now)
        settings = self.settings()
        watches = self.watchlist()
        snapshot = self.snapshot()
        cutoff = as_of if as_of is not None else _cutoff(snapshot, now)
        selected = []
        for watch in watches.all():
            if commander and commander_key(commander) != watch.commander_key:
                continue
            if not watch.enabled:
                continue
            profile = build_profile(snapshot, watch.commander_key, as_of=cutoff, min_players=watch.min_players)
            reports = []
            pins = watches.pins(watch.commander_key)
            if deck:
                pins = tuple(pin for pin in pins if pin.deck_id == deck) or pins
            if deck and not pins:
                try:
                    loaded = self.workspace.decks.load(deck)
                    pins = ()
                    reports.append(
                        personal_report(
                            snapshot,
                            loaded.deck,
                            deck_id=deck,
                            version=loaded.number,
                            as_of=cutoff,
                            spellbook=_spellbook(self.workspace.data_dir),
                            profile=profile,
                        )
                    )
                except Exception:
                    reports = []
            for pin in pins:
                try:
                    loaded = self.workspace.decks.load(pin.deck_id, pin.version)
                except Exception:
                    continue
                reports.append(
                    personal_report(
                        snapshot,
                        loaded.deck,
                        deck_id=pin.deck_id,
                        version=loaded.number,
                        as_of=cutoff,
                        spellbook=_spellbook(self.workspace.data_dir),
                        profile=profile,
                    )
                )
            selected.append(
                {
                    "watch": watch.to_dict(),
                    "profile": profile.to_dict(),
                    "reports": reports,
                    "paused": watch.paused,
                }
            )
        decks = [{"id": item.id, "name": item.name, "commanders": item.commanders} for item in self.workspace.decks.list_decks()]
        return {
            "enabled": settings.enabled,
            "paused": settings.paused,
            "chat": "on" if settings.chat and self.corpus is not None else "off",
            "revision": self.revision(),
            "as_of": cutoff,
            "as_of_et": format_et(cutoff),
            "next_due": self.store.next_due(),
            "next_due_et": format_et(self.store.next_due()),
            "watches": [watch.to_dict() for watch in watches.all()],
            "timelines": selected,
            "decks": decks,
            "inbox": self.delivery.inbox(),
            "digest": self.delivery.last_digest(),
            "effective": list(apply_effective_dates(self.store, now)),
            "invalidated": list(invalidated_cards(self.store, now)),
            "notifications": settings.notifications,
            "mcp_enabled": settings.mcp_enabled,
            "results_status": self._results_status(),
            "batch_seconds": BATCH_SECONDS,
        }

    def health(self) -> dict[str, Any]:
        now = self.clock.now()
        apply_effective_dates(self.store, now)
        settings = self.settings()
        due = self.store.next_due()
        status = self._results_status()
        overdue = bool(settings.active and due is not None and now >= due)
        return {
            "enabled": settings.enabled,
            "paused": settings.paused,
            "active": settings.active,
            "next_due": due,
            "next_due_et": format_et(due),
            "revision": self.revision(),
            "results_status": "overdue" if overdue and status == "fresh" else status,
            "overdue": overdue,
            "stale": status == "stale",
            "mcp_enabled": settings.mcp_enabled,
            "notifications": settings.notifications,
            "chat": settings.chat,
            "model_status": self.store.get_meta("model_status") or "idle",
            "sources": {
                "topdeck": self.store.source("topdeck").__dict__,
                "edhtop16": self.store.source("edhtop16").__dict__,
            },
            "inbox": len(self.delivery.inbox()),
            "now": now,
            "now_et": format_et(now),
        }

    def update_settings(self, body: Mapping[str, Any]) -> dict[str, Any]:
        current = self.settings()
        updated = apply_settings(current, body)
        save_settings(self.store, updated)
        if "watch" in body and isinstance(body["watch"], Mapping):
            watches = self.watchlist()
            action = body["watch"].get("action")
            name = body["watch"].get("commander")
            if action == "pause" and name:
                watches.pause(str(name))
            elif action == "add" and name:
                watches.add(str(name))
            elif action == "remove" and name:
                watches.remove(str(name))
            save_watchlist(watches, watchlist_path(self.workspace.data_dir))
        return {"settings": updated.to_dict(), "health": self.health()}

    def query(self, body: Mapping[str, Any]) -> dict[str, Any]:
        context = self._context(public_only=False)
        request = dict(body)
        if request.get("as_of") is None:
            request["as_of"] = _cutoff(self.snapshot(), self.clock.now())
        payload = answer_question(request, context)
        self.history = context.history
        return payload

    def mcp_call(self, body: Mapping[str, Any]) -> dict[str, Any]:
        settings = self.settings()
        surface = PulseMCP(
            self._context(public_only=True),
            enabled=settings.mcp_enabled,
            client_authorized=bool(body.get("client_authorized")),
            outbound_authorized=bool(body.get("outbound_authorized")),
        )
        tool = body.get("tool")
        if not isinstance(tool, str):
            raise ValueError("tool must be text")
        arguments = body.get("arguments") if isinstance(body.get("arguments"), Mapping) else {
            key: value for key, value in body.items() if key not in {"tool", "client_authorized", "outbound_authorized"}
        }
        try:
            result = surface.call(tool, arguments)
        except McpDisabled as error:
            raise PermissionError(str(error)) from error
        except McpDenied as error:
            raise PermissionError(str(error)) from error
        return {"enabled": True, "tool": tool, "result": result}

    def revision(self) -> str:
        parts = [
            self.store.current_revision() or "none",
            self.store.get_meta("effective.revision") or "0",
            self.store.get_meta("last_digest_at") or "0",
            str(self.corpus.revision() if self.corpus is not None else 0),
            self.workspace.revision(),
        ]
        return ":".join(parts)

    def _results_status(self) -> str:
        topdeck = self.store.source("topdeck")
        edh = self.store.source("edhtop16")
        healthy = [item for item in (topdeck, edh) if item.last_ok and not item.disabled]
        if not self.store.current_revision() and not healthy:
            return "archive"
        if not healthy:
            return "stale"
        if self.store.gaps():
            return "partial"
        return "fresh"

    def _context(self, *, public_only: bool) -> QueryContext:
        settings = self.settings()
        corpus = self.corpus if settings.chat or public_only else self.corpus
        return QueryContext(
            snapshot=self.snapshot(),
            audience="public" if public_only else "owner",
            as_of=self.clock.now(),
            corpus=corpus if (settings.chat or public_only or corpus is not None) else None,
            encoder=self.encoder,
            decks=self.workspace.decks,
            spellbook=_spellbook(self.workspace.data_dir),
            history=self.history,
            public_only=public_only,
        )


def _cutoff(snapshot: Snapshot, now: int) -> int:
    span = snapshot.span()
    if span and span[1] is not None:
        return min(now, int(span[1])) if now else int(span[1])
    return now


def _open_corpus(data_dir: Path) -> Corpus | None:
    path = Path(data_dir) / "pulse" / "corpus.duckdb"
    if not path.exists():
        return None
    return Corpus(path)


def _spellbook(data_dir: Path) -> dict[str, Any] | None:
    path = Path(data_dir) / "combos" / "variants.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
