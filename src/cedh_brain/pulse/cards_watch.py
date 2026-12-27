"""Watch Scryfall Oracle text, Commander legality, previews and release dates.

Search and collection stay at most two requests a second. A partial page never
replaces the last complete snapshot. Reprints keep their known mechanics.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping

from cedh_brain.fetch import USER_AGENT
from cedh_brain.pulse.rules import Clock, Coverage, RulesWatch, utcnow
from cedh_brain.snapshot import front_face

SCRYFALL_SEARCH = "https://api.scryfall.com/cards/search"
SCRYFALL_MANIFEST = "https://api.scryfall.com/cards/manifest"
SCRYFALL_BULK = "https://api.scryfall.com/bulk-data"
SCRYFALL_COLLECTION = "https://api.scryfall.com/cards/collection"
SCRYFALL_NAMED = "https://api.scryfall.com/cards/named"
COLLECTION_LIMIT = 75
SEARCH_SECONDS = 0.5
MANIFEST_SECONDS = 6.0
BANNED_QUERY = "banned:commander"
GAME_CHANGER_QUERY = "is:gamechanger"

Fetcher = Callable[[str, dict[str, str], bytes | None], bytes]
Wait = Callable[[float], None]


class CardsWatchError(Exception):
    """A card or legality snapshot could not be accepted."""


class PartialSearch(CardsWatchError):
    """A Scryfall search ended before every page or card was collected."""


@dataclass(frozen=True)
class CatalogCard:
    oracle_id: str
    name: str
    oracle_text: str
    keywords: tuple[str, ...]
    mana_cost: str
    color_identity: tuple[str, ...]
    legalities: Mapping[str, str]
    faces: tuple[str, ...]
    aliases: tuple[str, ...]
    released_at: str | None
    reprint: bool
    previewed_at: str | None
    games: tuple[str, ...]
    game_changer: bool
    layout: str
    set_code: str = ""
    scryfall_id: str = ""


@dataclass(frozen=True)
class IntakeEvent:
    oracle_id: str
    name: str
    kind: str
    new_mechanics: tuple[str, ...]
    confirmed_playable: bool
    first_paper_release: bool
    preview: bool
    reprint: bool


@dataclass(frozen=True)
class CatalogDelta:
    events: tuple[IntakeEvent, ...]
    changed_oracle_ids: tuple[str, ...]
    invalidated_names: tuple[str, ...]
    new_mechanics: tuple[str, ...]


@dataclass
class CardsWatch:
    root: Path
    fetch: Fetcher
    clock: Clock = utcnow
    wait: Wait = time.sleep
    rules: RulesWatch | None = None
    _last_search: float | None = field(default=None, init=False)
    _last_manifest: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.state_path = self.root / "pulse" / "cards-state.json"
        self.catalog_path = self.root / "pulse" / "catalog.json"
        self._state = self._load(self.state_path, {"banned": [], "game_changers": [], "bulk": {}, "manifest_ids": []})
        self._catalog = self._load(self.catalog_path, {"cards": {}, "mechanics": [], "printings": {}})

    def _load(self, path: Path, default: dict) -> dict:
        if not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(path)

    def _now(self) -> datetime:
        now = self.clock()
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        return {"User-Agent": USER_AGENT, "Accept": accept}

    def _pace(self, last: float | None, gap: float) -> float:
        now = time.monotonic()
        if last is not None:
            remaining = gap - (now - last)
            if remaining > 0:
                self.wait(remaining)
        return time.monotonic()

    def _get(self, url: str, *, manifest: bool = False) -> bytes:
        if manifest:
            self._last_manifest = self._pace(self._last_manifest, MANIFEST_SECONDS)
        else:
            self._last_search = self._pace(self._last_search, SEARCH_SECONDS)
        return self.fetch(url, self._headers(), None)

    def _post(self, url: str, body: bytes) -> bytes:
        self._last_search = self._pace(self._last_search, SEARCH_SECONDS)
        headers = {**self._headers(), "Content-Type": "application/json"}
        return self.fetch(url, headers, body)

    def collect_search(self, query: str, *, unique: str = "cards") -> tuple[dict, ...]:
        """Paginate a Scryfall search; reject a partial result without returning it."""
        url = SCRYFALL_SEARCH + "?" + urllib.parse.urlencode({"q": query, "unique": unique})
        collected: list[dict] = []
        total = None
        seen_pages = 0
        while url:
            seen_pages += 1
            if seen_pages > 50:
                raise PartialSearch("Scryfall search exceeded the page budget")
            try:
                payload = json.loads(self._get(url))
            except (OSError, ValueError, TypeError) as error:
                raise PartialSearch(f"Scryfall search page failed: {error}") from error
            if not isinstance(payload, dict) or payload.get("object") != "list" or not isinstance(payload.get("data"), list):
                raise PartialSearch("Scryfall search did not return a card list")
            if payload.get("warnings"):
                raise PartialSearch("Scryfall search returned warnings for a partial result")
            if total is None:
                total = payload.get("total_cards")
            collected.extend(payload["data"])
            has_more = bool(payload.get("has_more"))
            next_page = payload.get("next_page")
            if has_more and not next_page:
                raise PartialSearch("Scryfall search said more pages exist but gave no next page")
            url = next_page if has_more else None
        if total is not None and len(collected) != total:
            raise PartialSearch(f"Scryfall search collected {len(collected)} of {total} cards")
        return tuple(collected)

    def refresh_banned(self) -> tuple[str, ...]:
        """Replace the banned snapshot only after a complete search and individual checks."""
        previous = tuple(self._state.get("banned") or ())
        try:
            cards = self.collect_search(BANNED_QUERY)
        except PartialSearch:
            raise
        names = []
        for card in cards:
            name = card.get("name")
            if not name:
                raise PartialSearch("banned search returned a card without a name")
            status = (card.get("legalities") or {}).get("commander")
            if status != "banned":
                confirmed = self.individual_commander_status(name)
                if confirmed != "banned":
                    raise PartialSearch(f"{name} appeared in banned:commander but is not banned on the card")
            names.append(name)
        disappeared = [name for name in previous if name not in names]
        still_banned = []
        for name in disappeared:
            status = self.individual_commander_status(name)
            if status == "banned":
                still_banned.append(name)
            elif self.rules is not None:
                self.rules.observe_scryfall(name, status or "legal")
        accepted = tuple(dict.fromkeys([*names, *still_banned]))
        if self.rules is not None:
            for name in names:
                if name not in previous:
                    self.rules.observe_scryfall(name, "banned")
        self._state["banned"] = list(accepted)
        self._save(self.state_path, self._state)
        return accepted

    def refresh_game_changers(self) -> tuple[str, ...]:
        cards = self.collect_search(GAME_CHANGER_QUERY)
        names = tuple(card["name"] for card in cards if card.get("name"))
        self._state["game_changers"] = list(names)
        self._save(self.state_path, self._state)
        if self.rules is not None:
            for name in names:
                self.rules.observe_scryfall(name, (self._catalog.get("cards") or {}).get(name, {}).get("legalities", {}).get("commander", "legal"), game_changer=True)
        return names

    def individual_commander_status(self, name: str) -> str | None:
        url = SCRYFALL_NAMED + "?" + urllib.parse.urlencode({"exact": front_face(name)})
        payload = json.loads(self._get(url))
        if not isinstance(payload, dict):
            raise CardsWatchError(f"Scryfall card lookup for {name} was not an object")
        return (payload.get("legalities") or {}).get("commander")

    def banned_names(self) -> tuple[str, ...]:
        return tuple(self._state.get("banned") or ())

    def refresh_manifest(self, *, pages: int = 2, overlap: int = 1) -> tuple[str, ...]:
        """Read the newest English manifest pages, overlapping the previous window."""
        known = set(self._state.get("manifest_ids") or ())
        found: list[str] = []
        page = 1
        last_page = pages + overlap
        while page <= last_page:
            url = SCRYFALL_MANIFEST + "?" + urllib.parse.urlencode({"lang": "en", "page": page, "order": "released"})
            payload = json.loads(self._get(url, manifest=True))
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise PartialSearch("Scryfall manifest did not return a list")
            if payload.get("has_more") and not payload.get("next_page") and page < last_page:
                raise PartialSearch("Scryfall manifest page was partial")
            for item in payload["data"]:
                ident = item.get("id")
                if ident:
                    found.append(ident)
            if not payload.get("has_more"):
                break
            page += 1
        new_ids = tuple(ident for ident in found if ident not in known)
        merged = list(dict.fromkeys([*found, *known]))
        self._state["manifest_ids"] = merged
        self._save(self.state_path, self._state)
        return new_ids

    def hydrate(self, ids: Iterable[str]) -> tuple[dict, ...]:
        wanted = [ident for ident in dict.fromkeys(ids) if ident]
        cards = []
        for start in range(0, len(wanted), COLLECTION_LIMIT):
            chunk = wanted[start : start + COLLECTION_LIMIT]
            body = json.dumps({"identifiers": [{"id": ident} for ident in chunk]}).encode()
            payload = json.loads(self._post(SCRYFALL_COLLECTION, body))
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise PartialSearch("Scryfall collection did not return a card list")
            if payload.get("not_found"):
                raise PartialSearch("Scryfall collection left requested ids unresolved")
            cards.extend(payload["data"])
        return tuple(cards)

    def refresh_bulk_if_changed(self) -> CatalogDelta | None:
        payload = json.loads(self._get(SCRYFALL_BULK))
        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise CardsWatchError("Scryfall bulk metadata was not a list")
        wanted = {item.get("type"): item for item in items if item.get("type") in {"oracle_cards", "rulings"}}
        previous = self._state.get("bulk") or {}
        changed = False
        for kind, item in wanted.items():
            stamp = {"updated_at": item.get("updated_at"), "jsonl_download_uri": item.get("jsonl_download_uri")}
            if previous.get(kind) != stamp:
                changed = True
        if not changed:
            return None
        oracle = wanted.get("oracle_cards") or {}
        uri = oracle.get("jsonl_download_uri")
        if not uri:
            raise CardsWatchError("Oracle Cards bulk metadata has no jsonl_download_uri")
        raw = self._get(uri)
        cards = tuple(_read_jsonl(raw))
        delta = self.ingest_cards(cards)
        rulings = wanted.get("rulings") or {}
        self._state["bulk"] = {
            kind: {"updated_at": item.get("updated_at"), "jsonl_download_uri": item.get("jsonl_download_uri")}
            for kind, item in wanted.items()
        }
        if rulings.get("jsonl_download_uri") and previous.get("rulings") != self._state["bulk"].get("rulings"):
            self._state["rulings_uri"] = rulings["jsonl_download_uri"]
        self._save(self.state_path, self._state)
        return delta

    def ingest_cards(self, cards: Iterable[Mapping]) -> CatalogDelta:
        events = []
        changed = []
        invalidated = []
        new_mechanics: list[str] = []
        known_mechanics = set(self._catalog.get("mechanics") or ())
        catalog = dict(self._catalog.get("cards") or {})
        printings = dict(self._catalog.get("printings") or {})
        now = self._now()
        for raw in cards:
            parsed = catalog_card(raw)
            for key in _catalog_keys(parsed):
                prior = catalog.get(key)
                printing_key = parsed.oracle_id or parsed.name
                seen_printings = list(printings.get(printing_key) or [])
                paper_before = any(item.get("paper") for item in seen_printings)
                kind, mechanics = classify_intake(prior, parsed, known_mechanics, now, paper_before)
                event = IntakeEvent(
                    oracle_id=parsed.oracle_id,
                    name=parsed.name,
                    kind=kind,
                    new_mechanics=mechanics,
                    confirmed_playable=kind == "confirmed_playable" or (
                        not _is_preview(parsed, now) and (parsed.legalities.get("commander") != "banned") and "paper" in parsed.games
                    ),
                    first_paper_release=kind == "first_paper_release",
                    preview=kind == "preview",
                    reprint=kind == "reprint",
                )
                events.append(event)
                if mechanics:
                    new_mechanics.extend(mechanics)
                    known_mechanics.update(mechanics)
                gameplay_changed = prior is None or _gameplay_tuple(prior) != _gameplay_tuple_card(parsed)
                if gameplay_changed:
                    changed.append(parsed.oracle_id or parsed.name)
                    invalidated.extend(_catalog_keys(parsed))
                catalog[key] = _card_record(parsed)
                seen_printings.append(
                    {
                        "id": parsed.scryfall_id,
                        "set": parsed.set_code,
                        "released_at": parsed.released_at,
                        "paper": "paper" in parsed.games,
                        "reprint": parsed.reprint,
                    }
                )
                printings[printing_key] = seen_printings
        self._catalog = {"cards": catalog, "mechanics": sorted(known_mechanics), "printings": printings}
        self._save(self.catalog_path, self._catalog)
        return CatalogDelta(
            events=tuple(events),
            changed_oracle_ids=tuple(dict.fromkeys(changed)),
            invalidated_names=tuple(dict.fromkeys(invalidated)),
            new_mechanics=tuple(dict.fromkeys(new_mechanics)),
        )

    def lookup(self, name: str) -> dict | None:
        cards = self._catalog.get("cards") or {}
        return cards.get(name) or cards.get(front_face(name)) or cards.get(name.casefold())

    def coverage_for_unban(self, card: str, events: Iterable[datetime]) -> Coverage:
        if self.rules is None:
            return Coverage("unavailable", "no legality watch is attached")
        return self.rules.coverage_after_change(card, events)

    def invalidate_caches(self, names: Iterable[str], card_cache: Path, combo_cache: Path | None = None) -> tuple[str, ...]:
        removed = []
        for name in dict.fromkeys(names):
            for candidate in {name, front_face(name)}:
                digest = hashlib.sha256(candidate.encode()).hexdigest()
                for path in (card_cache / f"{digest}.json", card_cache / "rulings" / f"{digest}.json"):
                    if path.is_file():
                        path.unlink()
                        removed.append(str(path))
        if combo_cache is not None and combo_cache.is_dir():
            for path in combo_cache.glob("find-my-combos-*.json"):
                path.unlink()
                removed.append(str(path))
        stamp = self.root / "pulse" / "card-revision.json"
        self._save(stamp, {"invalidated": list(dict.fromkeys(names)), "at": self._now().isoformat()})
        return tuple(removed)


def catalog_card(raw: Mapping) -> CatalogCard:
    faces = tuple(face.get("name") for face in (raw.get("card_faces") or ()) if face.get("name"))
    aliases = []
    for value in (raw.get("flavor_name"), raw.get("printed_name"), raw.get("name"), *faces):
        if value and value not in aliases:
            aliases.append(value)
    oracle_id = raw.get("oracle_id") or ""
    if not oracle_id and raw.get("card_faces"):
        oracle_id = next((face.get("oracle_id") for face in raw["card_faces"] if face.get("oracle_id")), "") or ""
    oracle_text = raw.get("oracle_text")
    if oracle_text is None and raw.get("card_faces"):
        oracle_text = "\n".join(face.get("oracle_text") or "" for face in raw["card_faces"])
    mana_cost = raw.get("mana_cost")
    if not mana_cost and raw.get("card_faces"):
        mana_cost = raw["card_faces"][0].get("mana_cost") or ""
    preview = raw.get("preview") or {}
    return CatalogCard(
        oracle_id=oracle_id,
        name=raw.get("name") or "",
        oracle_text=oracle_text or "",
        keywords=tuple(raw.get("keywords") or ()),
        mana_cost=mana_cost or "",
        color_identity=tuple(raw.get("color_identity") or ()),
        legalities=dict(raw.get("legalities") or {}),
        faces=faces or ((raw.get("name") or ""),),
        aliases=tuple(aliases),
        released_at=raw.get("released_at"),
        reprint=bool(raw.get("reprint")),
        previewed_at=preview.get("previewed_at") or raw.get("previewed_at"),
        games=tuple(raw.get("games") or ()),
        game_changer=bool(raw.get("game_changer")),
        layout=raw.get("layout") or "",
        set_code=raw.get("set") or "",
        scryfall_id=raw.get("id") or "",
    )


def _catalog_keys(card: CatalogCard) -> tuple[str, ...]:
    keys = [card.name, front_face(card.name), *card.faces, *card.aliases]
    if card.oracle_id:
        keys.append(card.oracle_id)
    return tuple(dict.fromkeys(key for key in keys if key))


def _card_record(card: CatalogCard) -> dict:
    return {
        "oracle_id": card.oracle_id,
        "name": card.name,
        "oracle_text": card.oracle_text,
        "keywords": list(card.keywords),
        "mana_cost": card.mana_cost,
        "color_identity": list(card.color_identity),
        "legalities": dict(card.legalities),
        "faces": list(card.faces),
        "aliases": list(card.aliases),
        "released_at": card.released_at,
        "reprint": card.reprint,
        "previewed_at": card.previewed_at,
        "games": list(card.games),
        "game_changer": card.game_changer,
        "layout": card.layout,
    }


def _gameplay_tuple(record: Mapping) -> tuple:
    return (
        record.get("oracle_text") or "",
        tuple(record.get("keywords") or ()),
        record.get("mana_cost") or "",
        tuple(record.get("color_identity") or ()),
        tuple(sorted((record.get("legalities") or {}).items())),
    )


def _gameplay_tuple_card(card: CatalogCard) -> tuple:
    return (
        card.oracle_text,
        card.keywords,
        card.mana_cost,
        card.color_identity,
        tuple(sorted(card.legalities.items())),
    )


def _parse_day(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def _is_preview(card: CatalogCard, now: datetime) -> bool:
    released = _parse_day(card.released_at)
    if card.previewed_at and (released is None or released > now):
        return True
    return released is not None and released > now


def classify_intake(
    prior: Mapping | None,
    card: CatalogCard,
    known_mechanics: set[str],
    now: datetime,
    paper_before: bool,
) -> tuple[str, tuple[str, ...]]:
    preview = _is_preview(card, now)
    same_oracle = prior is not None and (prior.get("oracle_id") == card.oracle_id or prior.get("name") == card.name)
    gameplay_same = prior is not None and _gameplay_tuple(prior) == _gameplay_tuple_card(card)
    fresh_keywords = tuple(keyword for keyword in card.keywords if keyword not in known_mechanics)
    paper_now = "paper" in card.games
    released = _parse_day(card.released_at)
    if preview:
        mechanics = () if (same_oracle and gameplay_same) or card.reprint else fresh_keywords
        return "preview", mechanics
    if paper_now and not paper_before:
        mechanics = () if same_oracle and gameplay_same else fresh_keywords
        return "first_paper_release", mechanics
    if card.reprint or (same_oracle and gameplay_same):
        return "reprint", ()
    playable = paper_now and released is not None and released <= now and card.legalities.get("commander") != "banned"
    if playable:
        return "confirmed_playable", fresh_keywords
    return "new_card", fresh_keywords


def _read_jsonl(raw: bytes) -> Iterable[dict]:
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    for line in data.decode("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def ignore_price_art_churn(before: Mapping, after: Mapping) -> bool:
    """True when only price, art or set dressing changed."""
    return _gameplay_tuple(before) == _gameplay_tuple(after)
