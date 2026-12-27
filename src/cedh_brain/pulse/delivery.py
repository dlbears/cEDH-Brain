"""Local digests, inbox and alerts. One digest per successful batch; empty digests stay silent."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from cedh_brain.pulse.clock import format_et
from cedh_brain.pulse.store import PulseStore
from cedh_brain.windows import DAY_SECONDS

COOLDOWN_SECONDS = 7 * DAY_SECONDS
LEADS_PER_COMMANDER = 3
KIND_RANK = {"ban": 0, "broken_line": 0, "one_away": 1, "recurring": 2}
LEGALITY_KINDS = frozenset({"ban", "legality", "broken_line"})


@dataclass(frozen=True)
class Lead:
    commander_key: str
    topic: str
    state: str
    kind: str
    title: str
    source_cutoff: int | None = None
    discovered_at: int | None = None
    stale: bool = False
    contradicted: bool = False
    correction: bool = False
    legality: bool = False
    cards: tuple[str, ...] = ()

    def key(self) -> tuple[str, str, str]:
        return (self.commander_key, self.topic, self.state)

    def to_dict(self) -> dict[str, Any]:
        return {
            "commander_key": self.commander_key,
            "topic": self.topic,
            "state": self.state,
            "kind": self.kind,
            "title": self.title,
            "source_cutoff": self.source_cutoff,
            "source_cutoff_et": format_et(self.source_cutoff),
            "discovered_at": self.discovered_at,
            "discovered_at_et": format_et(self.discovered_at),
            "stale": self.stale,
            "contradicted": self.contradicted,
            "correction": self.correction,
            "legality": self.legality or self.kind in LEGALITY_KINDS,
            "cards": list(self.cards),
        }


def lead_from_mapping(row: Mapping[str, Any]) -> Lead:
    cards = row.get("cards") or ()
    return Lead(
        commander_key=str(row["commander_key"]),
        topic=str(row["topic"]),
        state=str(row.get("state") or "open"),
        kind=str(row.get("kind") or "recurring"),
        title=str(row.get("title") or row["topic"]),
        source_cutoff=row.get("source_cutoff"),
        discovered_at=row.get("discovered_at"),
        stale=bool(row.get("stale")),
        contradicted=bool(row.get("contradicted")),
        correction=bool(row.get("correction")),
        legality=bool(row.get("legality")) or str(row.get("kind") or "") in LEGALITY_KINDS,
        cards=tuple(str(card) for card in cards),
    )


def rank_leads(leads: Sequence[Lead]) -> list[Lead]:
    return sorted(leads, key=lambda item: (KIND_RANK.get(item.kind, 9), item.commander_key, item.topic, item.state))


def qualify_digest(leads: Sequence[Lead], *, deck_cards: Mapping[str, Iterable[str]] | None = None) -> dict[str, list[Lead]]:
    owned = {key: {str(card) for card in cards} for key, cards in (deck_cards or {}).items()}
    grouped: dict[str, list[Lead]] = {}
    for lead in rank_leads(leads):
        if lead.stale or lead.contradicted:
            continue
        held = owned.get(lead.commander_key) or set()
        if lead.cards and held and set(lead.cards) <= held and lead.kind not in LEGALITY_KINDS:
            continue
        grouped.setdefault(lead.commander_key, [])
        if len(grouped[lead.commander_key]) >= LEADS_PER_COMMANDER:
            continue
        grouped[lead.commander_key].append(lead)
    return {key: rows for key, rows in grouped.items() if rows}


class Delivery:
    def __init__(self, store: PulseStore) -> None:
        self.store = store
        self._ensure()

    def _ensure(self) -> None:
        self.store.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS inbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                commander_key TEXT,
                topic TEXT,
                state TEXT,
                title TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                withdrawn INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS delivery (
                commander_key TEXT NOT NULL,
                topic TEXT NOT NULL,
                state TEXT NOT NULL,
                transition TEXT NOT NULL,
                sent_at INTEGER NOT NULL,
                payload TEXT,
                PRIMARY KEY (commander_key, topic, state, transition, sent_at)
            );
            CREATE TABLE IF NOT EXISTS digest (
                batch_started_at INTEGER PRIMARY KEY,
                created_at INTEGER NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notification (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                commander_key TEXT,
                topic TEXT,
                state TEXT,
                title TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        self.store.db.commit()

    def inbox(self, *, include_withdrawn: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM inbox"
        if not include_withdrawn:
            sql += " WHERE withdrawn = 0"
        sql += " ORDER BY created_at DESC, id DESC"
        rows = []
        for row in self.store.db.execute(sql).fetchall():
            payload = json.loads(row["payload"])
            rows.append(
                {
                    **payload,
                    "id": row["id"],
                    "kind": row["kind"],
                    "commander_key": row["commander_key"],
                    "topic": row["topic"],
                    "state": row["state"],
                    "title": row["title"],
                    "created_at": row["created_at"],
                    "created_at_et": format_et(row["created_at"]),
                    "withdrawn": bool(row["withdrawn"]),
                }
            )
        return rows

    def last_digest(self) -> dict[str, Any] | None:
        row = self.store.db.execute("SELECT payload FROM digest ORDER BY batch_started_at DESC LIMIT 1").fetchone()
        return None if row is None else json.loads(row["payload"])

    def notifications(self) -> list[dict[str, Any]]:
        rows = self.store.db.execute("SELECT * FROM notification ORDER BY created_at, id").fetchall()
        return [dict(row) for row in rows]

    def issue_digest(
        self,
        leads: Sequence[Lead],
        *,
        now: int,
        batch_started_at: int,
        notifications: bool,
        source_cutoff: int | None = None,
        deck_cards: Mapping[str, Iterable[str]] | None = None,
        catch_up: bool = False,
        intermediate: bool = False,
    ) -> dict[str, Any] | None:
        if intermediate:
            return None
        existing = self.store.db.execute(
            "SELECT payload FROM digest WHERE batch_started_at = ?", (batch_started_at,)
        ).fetchone()
        if existing:
            return json.loads(existing["payload"])
        grouped = qualify_digest(leads, deck_cards=deck_cards)
        if not grouped:
            return None
        commanders = []
        for commander, rows in grouped.items():
            commanders.append({"commander_key": commander, "leads": [lead.to_dict() for lead in rows]})
            for lead in rows:
                self._record_inbox("digest", lead, now)
                self._maybe_alert(lead, now, notifications=notifications, deck_cards=deck_cards)
        payload = {
            "batch_started_at": batch_started_at,
            "created_at": now,
            "created_at_et": format_et(now),
            "source_cutoff": source_cutoff,
            "source_cutoff_et": format_et(source_cutoff),
            "discovered_at": now,
            "discovered_at_et": format_et(now),
            "catch_up": catch_up,
            "commanders": commanders,
        }
        self.store.db.execute(
            "INSERT INTO digest(batch_started_at, created_at, payload) VALUES (?, ?, ?)",
            (batch_started_at, now, json.dumps(payload, sort_keys=True)),
        )
        self.store.db.commit()
        self.store.set_meta("last_digest_at", str(now))
        return payload

    def recompute(
        self,
        leads: Sequence[Lead],
        *,
        now: int,
        notifications: bool,
        deck_cards: Mapping[str, Iterable[str]] | None = None,
    ) -> list[dict[str, Any]]:
        kept = []
        current = {(lead.commander_key, lead.topic, lead.state): lead for lead in leads}
        for item in self.inbox():
            key = (item.get("commander_key"), item.get("topic"), item.get("state"))
            lead = current.get(key)
            drop = lead is None or lead.stale or lead.contradicted
            if lead is not None and deck_cards and lead.cards:
                held = set(deck_cards.get(lead.commander_key) or ())
                if set(lead.cards) <= held and lead.kind not in LEGALITY_KINDS:
                    drop = True
            if drop:
                self.store.db.execute("UPDATE inbox SET withdrawn = 1 WHERE id = ?", (item["id"],))
            else:
                kept.append(item)
        self.store.db.commit()
        for lead in leads:
            if lead.contradicted or lead.stale:
                continue
            self._maybe_alert(lead, now, notifications=notifications, deck_cards=deck_cards)
        return kept

    def withdraw_topic(self, commander_key: str, topic: str, *, now: int, reason: str) -> None:
        self.store.db.execute(
            "UPDATE inbox SET withdrawn = 1 WHERE commander_key = ? AND topic = ? AND withdrawn = 0",
            (commander_key, topic),
        )
        self.store.db.commit()
        self._record_inbox(
            "correction",
            Lead(commander_key, topic, "withdrawn", "recurring", reason, discovered_at=now, correction=True),
            now,
        )

    def _maybe_alert(
        self,
        lead: Lead,
        now: int,
        *,
        notifications: bool,
        deck_cards: Mapping[str, Iterable[str]] | None,
    ) -> bool:
        if lead.stale or lead.contradicted:
            return False
        if deck_cards and lead.cards and lead.kind not in LEGALITY_KINDS:
            held = set(deck_cards.get(lead.commander_key) or ())
            if set(lead.cards) <= held:
                return False
        previous = self.store.db.execute(
            """
            SELECT sent_at, transition FROM delivery
            WHERE commander_key = ? AND topic = ? AND state = ?
            ORDER BY sent_at DESC LIMIT 1
            """,
            (lead.commander_key, lead.topic, lead.state),
        ).fetchone()
        bypass = lead.correction or lead.legality or lead.kind in LEGALITY_KINDS
        if previous is not None and not bypass and now - int(previous["sent_at"]) < COOLDOWN_SECONDS:
            return False
        if previous is not None and previous["transition"] == lead.state and not bypass:
            if now - int(previous["sent_at"]) < COOLDOWN_SECONDS:
                return False
        self.store.db.execute(
            """
            INSERT INTO delivery(commander_key, topic, state, transition, sent_at, payload)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (lead.commander_key, lead.topic, lead.state, lead.state, now, json.dumps(lead.to_dict(), sort_keys=True)),
        )
        self._record_inbox("alert", lead, now)
        if notifications:
            already = self.store.db.execute(
                """
                SELECT 1 FROM notification
                WHERE commander_key = ? AND topic = ? AND state = ? AND created_at = ?
                """,
                (lead.commander_key, lead.topic, lead.state, now),
            ).fetchone()
            if already is None:
                self.store.db.execute(
                    """
                    INSERT INTO notification(commander_key, topic, state, title, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (lead.commander_key, lead.topic, lead.state, lead.title, now),
                )
        self.store.db.commit()
        return True

    def _record_inbox(self, kind: str, lead: Lead, now: int) -> None:
        duplicate = self.store.db.execute(
            """
            SELECT 1 FROM inbox
            WHERE kind = ? AND commander_key = ? AND topic = ? AND state = ? AND withdrawn = 0
            """,
            (kind, lead.commander_key, lead.topic, lead.state),
        ).fetchone()
        if duplicate and kind != "correction":
            return
        self.store.db.execute(
            """
            INSERT INTO inbox(kind, commander_key, topic, state, title, payload, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (kind, lead.commander_key, lead.topic, lead.state, lead.title, json.dumps(lead.to_dict(), sort_keys=True), now),
        )
        self.store.db.commit()
