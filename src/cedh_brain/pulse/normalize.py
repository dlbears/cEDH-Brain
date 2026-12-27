"""Turn TopDeck and EDHTop16 payloads into Pulse events."""

from __future__ import annotations

from cedh_brain.pulse.models import PulseEntry, PulseEvent
from cedh_brain.pulse.privacy import public_player_name, strip_sensitive
from cedh_brain.pulse.schedule import FILTER_VERSION, MIN_PARTICIPANTS
from cedh_brain.snapshot import front_face


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _cards_from_deck(deck: object) -> tuple[tuple[str, int], ...] | None:
    if not isinstance(deck, dict) or not deck:
        return None
    main = deck.get("Mainboard") or deck.get("mainboard") or {}
    if not isinstance(main, dict) or not main:
        commanders = deck.get("Commanders") or deck.get("commanders") or {}
        if not commanders:
            return None
        main = {}
    cards: list[tuple[str, int]] = []
    for name, data in main.items():
        if not name:
            continue
        count = 1
        if isinstance(data, dict):
            raw = data.get("count")
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                count = raw
        elif isinstance(data, int) and not isinstance(data, bool) and data > 0:
            count = data
        cards.append((str(name), count))
    cards.sort()
    return tuple(cards) if cards else None


def _commanders_from_deck(deck: object, leader: object = None) -> tuple[str, ...]:
    names: list[str] = []
    if isinstance(deck, dict):
        commanders = deck.get("Commanders") or deck.get("commanders") or {}
        if isinstance(commanders, dict):
            names = [front_face(str(name)) for name in commanders if name]
    if not names and isinstance(leader, str) and leader.strip():
        names = [front_face(part.strip()) for part in leader.split("/") if part.strip()]
    return tuple(sorted(names))


def _cut_ids(rounds: list[dict]) -> frozenset[str]:
    ids: set[str] = set()
    for played in rounds:
        label = str(played.get("round", "")).lower()
        if not (label.startswith("top") or label == "finals"):
            continue
        for table in played.get("tables") or []:
            for player in table.get("players") or []:
                player_id = player.get("id")
                if player_id:
                    ids.add(str(player_id))
    return frozenset(ids)


def _has_top_round(rounds: list[dict]) -> bool:
    for played in rounds:
        label = str(played.get("round", "")).lower()
        if label.startswith("top") or label == "finals":
            return True
    return False


def competitive_label(item: dict) -> str:
    name = str(item.get("tournamentName") or item.get("name") or "").lower()
    fmt = str(item.get("format") or "")
    metadata = " ".join(
        str(item.get(key) or "") for key in ("bracket", "tier", "eventType", "rules", "description")
    ).lower()
    blob = f"{name} {fmt.lower()} {metadata}"
    if "casual" in blob:
        return "unknown"
    if "cedh" in blob or "competitive" in blob or str(item.get("tier") or "") in {
        "Bronze",
        "Silver",
        "Gold",
        "Platinum",
        "Diamond",
    }:
        return "confirmed"
    standings = item.get("standings") or []
    size = len(standings) if isinstance(standings, list) else 0
    if size >= MIN_PARTICIPANTS or (_int(item.get("participantCount")) or 0) >= MIN_PARTICIPANTS:
        return "likely"
    return "unknown"


def excluded_event(item: dict) -> str | None:
    if item.get("isLeague") is True:
        return "league"
    if item.get("isTeamEvent") is True:
        return "team"
    fmt = str(item.get("format") or "EDH")
    if fmt and fmt not in {"EDH", ""}:
        return "format"
    name = str(item.get("tournamentName") or item.get("name") or "").lower()
    if "casual" in name or fmt.lower().startswith("casual"):
        return "casual"
    return None


def from_topdeck(item: dict, rounds: list[dict] | None = None, *, min_players: int = MIN_PARTICIPANTS) -> PulseEvent | None:
    raw = strip_sensitive(item)
    if not isinstance(raw, dict):
        return None
    if excluded_event(raw):
        return None
    tid = raw.get("TID") or raw.get("tid")
    if not tid:
        return None
    standings = raw.get("standings") or []
    if not isinstance(standings, list):
        return None
    if min_players and len(standings) < min_players:
        return None
    round_rows = rounds if rounds is not None else (raw.get("rounds") or [])
    if not isinstance(round_rows, list):
        round_rows = []
    cut_ids = _cut_ids(round_rows)
    top_cut = _int(raw.get("topCut"))
    cut_known = top_cut == 0 or (top_cut is not None and _has_top_round(round_rows) and bool(cut_ids))
    entries = []
    any_list = False
    for index, row in enumerate(standings):
        if not isinstance(row, dict):
            continue
        row = strip_sensitive(row)
        entry_id = str(row.get("id") or f"entry-{index}")
        deck = row.get("deckObj")
        cards = _cards_from_deck(deck)
        if cards is not None:
            any_list = True
        deleted = public_player_name(row.get("name")) == "Deleted User"
        in_cut = None
        if cut_known:
            in_cut = entry_id in cut_ids if top_cut else False
        entries.append(
            PulseEntry(
                entry_id=entry_id,
                standing=_int(row.get("standing")) or (index + 1),
                wins=_int(row.get("wins")),
                draws=_int(row.get("draws")),
                losses=_int(row.get("losses")),
                commanders=_commanders_from_deck(deck, row.get("leader")),
                cards=cards,
                in_cut=in_cut,
                deleted_user=deleted,
            )
        )
    results_only = not any_list
    venue = None
    event_data = raw.get("eventData") if isinstance(raw.get("eventData"), dict) else {}
    if event_data:
        venue = event_data.get("city") or event_data.get("address")
    return PulseEvent(
        tid=str(tid),
        name=str(raw.get("tournamentName") or raw.get("name") or ""),
        started_at=_int(raw.get("startDate") or raw.get("started_at")),
        top_cut=top_cut,
        source="topdeck",
        competitive=competitive_label(raw),
        filter_version=FILTER_VERSION,
        entries=tuple(entries),
        cut_known=bool(cut_known),
        results_only=results_only,
        source_revision=str(raw.get("updatedAt") or raw.get("TID") or tid),
        canonical_tid=str(tid),
        venue=str(venue) if venue else None,
    )


def from_edhtop16(payload: dict, *, tid: str, min_players: int = MIN_PARTICIPANTS) -> PulseEvent | None:
    raw = strip_sensitive(payload)
    tournament = (raw.get("data") or {}).get("tournament") if isinstance(raw, dict) else None
    if not isinstance(tournament, dict):
        return None
    standings = tournament.get("entries") or tournament.get("standings") or []
    if not isinstance(standings, list):
        return None
    if min_players and len(standings) < min_players:
        return None
    entries = []
    any_list = False
    top_cut_ids = set()
    for index, row in enumerate(standings):
        if not isinstance(row, dict):
            continue
        row = strip_sensitive(row)
        player = row.get("player") if isinstance(row.get("player"), dict) else {}
        commander = row.get("commander") if isinstance(row.get("commander"), dict) else {}
        entry_id = str(player.get("id") or row.get("id") or f"entry-{index}")
        cards = None
        deck_items = row.get("decklistItems") or row.get("cards")
        if isinstance(deck_items, list) and deck_items:
            parsed = []
            for item in deck_items:
                if not isinstance(item, dict):
                    continue
                card = item.get("card") if isinstance(item.get("card"), dict) else item
                name = card.get("name") if isinstance(card, dict) else None
                count = _int(item.get("count")) or 1
                if isinstance(name, str) and name:
                    parsed.append((name, count))
            if parsed:
                cards = tuple(sorted(parsed))
                any_list = True
        commanders = ()
        if isinstance(commander.get("name"), str):
            commanders = tuple(sorted(front_face(part.strip()) for part in commander["name"].split("/") if part.strip()))
        standing = _int(row.get("standing")) or (index + 1)
        made_cut = row.get("topCut")
        in_cut = bool(made_cut) if isinstance(made_cut, bool) else None
        if in_cut:
            top_cut_ids.add(entry_id)
        deleted = public_player_name(player.get("name") or row.get("name")) == "Deleted User"
        entries.append(
            PulseEntry(
                entry_id=entry_id,
                standing=standing,
                wins=_int(row.get("wins")),
                draws=_int(row.get("draws")),
                losses=_int(row.get("losses")),
                commanders=commanders,
                cards=cards,
                in_cut=in_cut,
                deleted_user=deleted,
            )
        )
    verified = tournament.get("topdeckTid") or tournament.get("organizerTid")
    return PulseEvent(
        tid=str(tid),
        name=str(tournament.get("name") or tournament.get("tournamentName") or ""),
        started_at=_int(tournament.get("startDate") or tournament.get("startedAt")),
        top_cut=_int(tournament.get("topCut")),
        source="edhtop16",
        competitive=competitive_label(
            {
                "tournamentName": tournament.get("name"),
                "format": "EDH",
                "standings": standings,
            }
        ),
        filter_version=FILTER_VERSION,
        entries=tuple(entries),
        cut_known=bool(top_cut_ids) or tournament.get("topCut") == 0,
        results_only=not any_list,
        source_revision=str(tournament.get("updatedAt") or tid),
        canonical_tid=str(verified) if verified else None,
        venue=None,
    )
