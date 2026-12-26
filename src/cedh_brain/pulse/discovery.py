"""Match new mechanics, Spellbook lines, emerging packages and card choices to commander variants.

A text match is a hypothesis, not an infinite loop. A reviewed Spellbook line
supports mechanics only after quantities, templates, commander zone, costs,
prerequisites, color identity and legality all check out. Qualifying
registrations change adoption on their own. Saved lists stay local.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from cedh_brain.fetch import USER_AGENT
from cedh_brain.pulse.keys import commander_key, commander_tuple
from cedh_brain.pulse.lists import Registration, inclusion
from cedh_brain.pulse.movement import card_movement
from cedh_brain.pulse.variants import Variant, cluster_variants, detect_signatures
from cedh_brain.snapshot import front_face

SPELLBOOK_EXPORT = "https://json.commanderspellbook.com/variants.json.gz"
SPELLBOOK_COMBO = "https://commanderspellbook.com/combo/{}"

WIN_MARKERS = ("win the game", "each opponent loses", "lose the game")
INFINITE_MARKERS = ("infinite",)
TRANSFORM_CARDS = frozenset(
    {
        "Polymorph",
        "Mass Polymorph",
        "Proteus Staff",
        "Reality Scramble",
        "Synthetic Destiny",
        "Transmogrify",
    }
)
COLOR_ORDER = ("W", "U", "B", "R", "G")
MANA_TOKEN = re.compile(r"\{([^}]+)\}")

KNOWN_KEYWORDS = frozenset(
    {
        "Deathtouch",
        "Defender",
        "Double Strike",
        "Enchant",
        "Equip",
        "First Strike",
        "Flash",
        "Flying",
        "Haste",
        "Hexproof",
        "Indestructible",
        "Lifelink",
        "Menace",
        "Protection",
        "Reach",
        "Trample",
        "Vigilance",
        "Ward",
        "Treasure",
        "Food",
        "Clue",
        "Blood",
        "Map",
        "Powerstone",
        "Investigate",
        "Explore",
        "Scry",
        "Surveil",
        "Mill",
        "Cycling",
        "Flashback",
        "Kicker",
        "Madness",
        "Cascade",
        "Storm",
        "Convoke",
        "Delve",
        "Affinity",
        "Landfall",
        "Magecraft",
        "Prowess",
        "Crew",
        "Partner",
        "Companion",
    }
)

ENGINE_PROFILES: dict[str, dict[str, object]] = {
    "Kinnan, Bonder Prodigy": {
        "colors": frozenset({"G", "U"}),
        "wants": ("nonland_mana", "untap"),
        "relevant": ("Kinnan, Bonder Prodigy",),
    },
    "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept": {
        "colors": frozenset({"U", "B", "R"}),
        "wants": ("cheap_token", "cheap_effect", "transform"),
        "relevant": ("Polymorph", "Transmogrify", "Reality Scramble"),
    },
}

Clock = Callable[[], datetime]
Fetcher = Callable[[str, dict[str, str], bytes | None], "FetchResult | bytes"]


class DiscoveryError(Exception):
    """A discovery snapshot could not be accepted."""


class TruncatedExport(DiscoveryError):
    """The Spellbook export is incomplete or the wrong document."""


@dataclass(frozen=True)
class FetchResult:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CardTags:
    name: str
    oracle_id: str
    actions: tuple[str, ...]
    triggers: tuple[str, ...]
    zones: tuple[str, ...]
    permanent_types: tuple[str, ...]
    mana_restriction: str | None
    once_per_turn: bool
    keywords: tuple[str, ...]
    unknown_keywords: tuple[str, ...]
    color_identity: tuple[str, ...]
    mana_value: int
    nonland_mana: bool
    untap: bool
    cheap_token: bool
    cheap_effect: bool
    preview_url: str | None
    oracle_text: str
    type_line: str
    legal_commander: str


@dataclass(frozen=True)
class MechanicLink:
    commander_key: str
    variant_key: str | None
    card: str
    oracle_id: str
    kind: str
    certainty: str
    certain_win: bool
    reason: str
    role: str
    rank: int
    preview_url: str | None
    spellbook_id: str | None
    spellbook_url: str | None
    revisit: bool
    tags: tuple[str, ...]


@dataclass(frozen=True)
class SpellbookPiece:
    name: str
    quantity: int
    must_be_commander: bool
    oracle_id: str = ""


@dataclass(frozen=True)
class SpellbookTemplate:
    name: str
    quantity: int
    query: str = ""


@dataclass(frozen=True)
class SpellbookLine:
    id: str
    canonical_id: str
    pieces: tuple[SpellbookPiece, ...]
    templates: tuple[SpellbookTemplate, ...]
    produces: tuple[str, ...]
    prerequisites: str
    mana_needed: str
    identity: str
    status: str
    legal_commander: bool
    description: str = ""

    @property
    def cards(self) -> tuple[str, ...]:
        return tuple(piece.name for piece in self.pieces)

    @property
    def url(self) -> str:
        return SPELLBOOK_COMBO.format(self.canonical_id)


@dataclass(frozen=True)
class SpellbookExport:
    timestamp: str
    version: str
    lines: tuple[SpellbookLine, ...]
    aliases: Mapping[str, str]
    digest: str


@dataclass(frozen=True)
class Board:
    commander_key: str
    commanders: tuple[str, ...]
    cards: frozenset[str]
    quantities: Mapping[str, int]
    color_identity: frozenset[str]
    commander_zone: frozenset[str]
    templates: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    mana_available: Mapping[str, int] | None = None
    prerequisites_fulfilled: bool | None = None
    legalities: Mapping[str, str] = field(default_factory=dict)
    variant_key: str | None = None
    label: str = "list"


@dataclass(frozen=True)
class LineMatch:
    line_id: str
    canonical_id: str
    url: str
    status: str
    certain_win: bool
    missing: tuple[str, ...]
    reasons: tuple[str, ...]
    produces: tuple[str, ...]
    board: str


@dataclass(frozen=True)
class LineReport:
    included: tuple[LineMatch, ...]
    one_piece_away: tuple[LineMatch, ...]
    invalidated: tuple[LineMatch, ...]
    unresolved: tuple[LineMatch, ...]


@dataclass(frozen=True)
class LineDelta:
    gained: tuple[str, ...]
    lost: tuple[str, ...]
    outputs_gained: tuple[str, ...]
    outputs_lost: tuple[str, ...]


@dataclass(frozen=True)
class Adoption:
    card: str
    commander_key: str
    state: str
    previous: tuple[int, int]
    recent: tuple[int, int]
    delta_pp: float | None
    qualifying: bool
    headline: bool
    reason: str
    supporting_lists: int
    supporting_events: int


@dataclass(frozen=True)
class PackageMatch:
    commander_key: str
    variant_key: str
    variant_label: str
    package: str
    cards: tuple[str, ...]
    lists: int
    events: int


@dataclass(frozen=True)
class Emission:
    key: str
    kind: str
    commander_key: str
    canonical_id: str | None
    detail: str
    url: str | None = None


@dataclass(frozen=True)
class SpellbookDelta:
    timestamp: str
    version: str
    changed: tuple[str, ...]
    merged: tuple[tuple[str, str], ...]
    removed: tuple[str, ...]
    unchanged: bool
    emissions: tuple[Emission, ...]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def spellbook_url(variant_id: str) -> str:
    return SPELLBOOK_COMBO.format(variant_id)


def identity_colors(identity: str | Iterable[str] | None) -> frozenset[str]:
    if identity is None:
        return frozenset()
    if isinstance(identity, str):
        letters = [char for char in identity.upper() if char in COLOR_ORDER]
        return frozenset(letters)
    return frozenset(color.upper() for color in identity if str(color).upper() in COLOR_ORDER)


def colors_compatible(card_colors: Iterable[str], commander_colors: Iterable[str]) -> bool:
    needed = identity_colors(tuple(card_colors))
    allowed = identity_colors(tuple(commander_colors))
    return needed <= allowed


def parse_mana(cost: str | None) -> dict[str, int]:
    counts = {"generic": 0, "W": 0, "U": 0, "B": 0, "R": 0, "G": 0, "C": 0}
    if not cost:
        return counts
    for token in MANA_TOKEN.findall(cost):
        symbol = token.upper()
        if symbol.isdigit():
            counts["generic"] += int(symbol)
        elif symbol in counts:
            counts[symbol] += 1
        elif "/" in symbol:
            # Hybrid: count as one pip of the first listed color that we track.
            options = [part for part in symbol.split("/") if part in counts]
            if options:
                counts[options[0]] += 1
            else:
                counts["generic"] += 1
        else:
            counts["generic"] += 1
    return counts


def mana_value_of(cost: str | None, fallback: int = 0) -> int:
    parsed = parse_mana(cost)
    total = parsed["generic"] + sum(parsed[color] for color in (*COLOR_ORDER, "C"))
    return total or fallback


def costs_fulfilled(mana_needed: str, available: Mapping[str, int] | None, commander_colors: Iterable[str]) -> tuple[bool, str | None]:
    needed = parse_mana(mana_needed)
    colored = {color: needed[color] for color in COLOR_ORDER if needed[color]}
    allowed = identity_colors(tuple(commander_colors))
    for color, amount in colored.items():
        if amount and color not in allowed:
            return False, f"unfulfilled cost: {color} is outside the commander identity"
    if not mana_needed or not mana_needed.strip():
        return True, None
    if available is None:
        return False, "unfulfilled cost: available mana was not verified"
    pool = {key.upper(): int(value) for key, value in available.items()}
    for color, amount in colored.items():
        if pool.get(color, 0) < amount:
            return False, f"unfulfilled cost: need {amount} {color}"
    total_needed = needed["generic"] + sum(colored.values()) + needed["C"]
    total_have = sum(pool.get(color, 0) for color in (*COLOR_ORDER, "C")) + pool.get("GENERIC", 0)
    if pool.get("C", 0) < needed["C"]:
        return False, "unfulfilled cost: need colorless mana"
    if total_have < total_needed:
        return False, "unfulfilled cost: not enough mana"
    return True, None


def tag_card(card: Mapping, *, known_keywords: Iterable[str] | None = None) -> CardTags:
    name = front_face(str(card.get("name") or ""))
    oracle = str(card.get("oracle_text") or "")
    type_line = str(card.get("type_line") or card.get("typeLine") or "")
    keywords = tuple(str(item) for item in (card.get("keywords") or ()) if item)
    known = set(KNOWN_KEYWORDS)
    if known_keywords is not None:
        known.update(str(item) for item in known_keywords)
    unknown = tuple(keyword for keyword in keywords if keyword not in known)
    text = oracle.casefold()
    types = tuple(part for part in re.split(r"[—\-]", type_line)[0].split() if part and part != "Legendary")
    permanent_types = tuple(item for item in types if item in {"Creature", "Artifact", "Enchantment", "Land", "Planeswalker", "Battle"})
    actions = []
    if re.search(r"\badd\b.+\bmana\b|add \{", text) or "{t}: add" in text:
        actions.append("mana")
    if re.search(r"\buntap\b", text):
        actions.append("untap")
    if re.search(r"create .+ token", text):
        actions.append("token")
    if re.search(r"\btransform\b|\bpolymorph\b", text):
        actions.append("transform")
    if re.search(r"search your library", text):
        actions.append("tutor")
    triggers = []
    if "whenever" in text:
        triggers.append("whenever")
    if re.search(r"\bwhen\b", text):
        triggers.append("when")
    if "at the beginning" in text:
        triggers.append("beginning")
    zones = []
    for zone in ("battlefield", "graveyard", "exile", "library", "hand", "command"):
        if zone in text:
            zones.append(zone)
    restriction = None
    if "spend this mana only" in text or "only to cast" in text:
        restriction = "restricted"
    elif "can't be spent" in text or "cannot be spent" in text:
        restriction = "restricted"
    once = bool(re.search(r"only once each turn|once each turn|once per turn", text))
    mana_cost = str(card.get("mana_cost") or card.get("manaCost") or "")
    mana_value = int(card.get("cmc") or card.get("mana_value") or mana_value_of(mana_cost))
    is_land = "Land" in permanent_types or "Land" in type_line.split("—")[0]
    nonland_mana = (not is_land) and "mana" in actions
    cheap_token = "token" in actions and mana_value <= 2
    cheap_effect = mana_value <= 2 and not is_land and ("Creature" in permanent_types or "token" in actions or "mana" in actions)
    preview = card.get("preview_url") or card.get("scryfall_uri") or card.get("uri")
    legalities = card.get("legalities") or {}
    legal = str(legalities.get("commander") or card.get("legal_commander") or "legal")
    colors = tuple(card.get("color_identity") or card.get("colorIdentity") or ())
    return CardTags(
        name=name,
        oracle_id=str(card.get("oracle_id") or card.get("oracleId") or ""),
        actions=tuple(dict.fromkeys(actions)),
        triggers=tuple(dict.fromkeys(triggers)),
        zones=tuple(dict.fromkeys(zones)),
        permanent_types=permanent_types,
        mana_restriction=restriction,
        once_per_turn=once,
        keywords=keywords,
        unknown_keywords=unknown,
        color_identity=tuple(str(color).upper() for color in colors),
        mana_value=mana_value,
        nonland_mana=nonland_mana,
        untap="untap" in actions,
        cheap_token=cheap_token,
        cheap_effect=cheap_effect,
        preview_url=str(preview) if preview else None,
        oracle_text=oracle,
        type_line=type_line,
        legal_commander=legal,
    )


def _engine_for(key: str, commander_cards: Iterable[str] = ()) -> dict[str, object]:
    if key in ENGINE_PROFILES:
        return ENGINE_PROFILES[key]
    cards = {front_face(card) for card in commander_cards}
    wants: list[str] = []
    relevant: list[str] = list(commander_tuple(key))
    if cards & TRANSFORM_CARDS or any(card in TRANSFORM_CARDS for card in commander_cards):
        wants.extend(["cheap_token", "cheap_effect", "transform"])
        relevant.extend(sorted(cards & TRANSFORM_CARDS))
    return {"colors": frozenset(), "wants": tuple(wants), "relevant": tuple(relevant)}


def _threat_against(tags: CardTags, engine: Mapping[str, object]) -> bool:
    text = tags.oracle_text.casefold()
    wants = set(engine.get("wants") or ())
    if "nonland_mana" in wants and re.search(r"artifacts? (don't|do not|can't) untap|activated abilities of artifacts", text):
        return True
    if "untap" in wants and "can't untap" in text:
        return True
    if re.search(r"opponents? can't|each opponent", text) and ("mana" in tags.actions or "untap" in tags.actions):
        return True
    return False


def match_mechanics(
    card: Mapping | CardTags,
    commanders: Sequence[Mapping],
    *,
    variants: Mapping[str, Sequence[Variant | Mapping]] | None = None,
    known_keywords: Iterable[str] | None = None,
    template_hits: Mapping[str, Sequence[str]] | None = None,
) -> tuple[MechanicLink, ...]:
    tags = card if isinstance(card, CardTags) else tag_card(card, known_keywords=known_keywords)
    links: list[MechanicLink] = []
    for commander in commanders:
        key = commander_key(commander.get("commander_key") or commander.get("commanders") or commander.get("name"))
        colors = commander.get("color_identity") or commander.get("colors") or ()
        engine = dict(_engine_for(key, commander.get("cards") or commander.get("relevant") or ()))
        if commander.get("wants"):
            engine["wants"] = tuple(commander["wants"])
        if commander.get("relevant"):
            engine["relevant"] = tuple(commander["relevant"])
        if colors:
            engine["colors"] = identity_colors(colors)
        variant_rows = list((variants or {}).get(key) or ())
        variant_key = _best_variant(variant_rows, tags.name)
        compatible = colors_compatible(tags.color_identity, engine.get("colors") or colors or ())
        threat = _threat_against(tags, engine)
        if tags.unknown_keywords:
            links.append(
                MechanicLink(
                    commander_key=key,
                    variant_key=variant_key,
                    card=tags.name,
                    oracle_id=tags.oracle_id,
                    kind="unknown_keyword",
                    certainty="hypothesis",
                    certain_win=False,
                    reason=f"Unknown keyword {', '.join(tags.unknown_keywords)}; retain the preview and revisit later.",
                    role="unresolved",
                    rank=4,
                    preview_url=tags.preview_url,
                    spellbook_id=None,
                    spellbook_url=None,
                    revisit=True,
                    tags=tags.unknown_keywords,
                )
            )
        if not compatible:
            if threat:
                links.append(
                    MechanicLink(
                        commander_key=key,
                        variant_key=variant_key,
                        card=tags.name,
                        oracle_id=tags.oracle_id,
                        kind="tentative",
                        certainty="hypothesis",
                        certain_win=False,
                        reason="Opposing threat: color identity is outside this commander, and the text attacks the engine.",
                        role="opposing_threat",
                        rank=3,
                        preview_url=tags.preview_url,
                        spellbook_id=None,
                        spellbook_url=None,
                        revisit=False,
                        tags=tags.actions,
                    )
                )
            continue
        template_rank = _template_rank(tags, template_hits)
        wants = set(engine.get("wants") or ())
        relevant = tuple(engine.get("relevant") or commander_tuple(key))
        matched_tags = []
        if tags.nonland_mana and "nonland_mana" in wants:
            matched_tags.append("nonland_mana")
        if tags.untap and "untap" in wants:
            matched_tags.append("untap")
        if tags.cheap_token and "cheap_token" in wants:
            matched_tags.append("cheap_token")
        if tags.cheap_effect and "cheap_effect" in wants:
            matched_tags.append("cheap_effect")
        if "transform" in tags.actions and "transform" in wants:
            matched_tags.append("transform")
        keyword_overlap = tuple(keyword for keyword in tags.keywords if keyword in wants or keyword.casefold() in {item.casefold() for item in wants})
        if not matched_tags and not keyword_overlap and template_rank is None:
            continue
        if not relevant and not commander_tuple(key):
            continue
        rank = 1 if template_rank else (2 if keyword_overlap and not matched_tags else 3)
        reason = "Text match is a hypothesis, not an infinite loop."
        if template_rank:
            reason = f"Exact template match ({template_rank}); still a hypothesis until a reviewed line exists."
        elif matched_tags:
            reason = f"Tagged {', '.join(matched_tags)} against {key}; a text match is a hypothesis, not an infinite loop."
        links.append(
            MechanicLink(
                commander_key=key,
                variant_key=variant_key,
                card=tags.name,
                oracle_id=tags.oracle_id,
                kind="tentative",
                certainty="hypothesis",
                certain_win=False,
                reason=reason,
                role="own_engine",
                rank=rank,
                preview_url=tags.preview_url,
                spellbook_id=None,
                spellbook_url=None,
                revisit=False,
                tags=tuple(matched_tags or keyword_overlap),
            )
        )
    links.sort(key=lambda item: (item.rank, item.commander_key, item.card))
    return tuple(links)


def _template_rank(tags: CardTags, template_hits: Mapping[str, Sequence[str]] | None) -> str | None:
    if not template_hits:
        return None
    for template, cards in template_hits.items():
        names = {front_face(card) for card in cards}
        if tags.name in names:
            return template
    return None


def _best_variant(variants: Sequence[Variant | Mapping], card: str) -> str | None:
    if not variants:
        return None
    face = front_face(card)
    scored = []
    for item in variants:
        if isinstance(item, Variant):
            key, defining = item.key, item.defining_cards
        else:
            key, defining = str(item.get("key") or item.get("variant_key") or ""), tuple(item.get("defining_cards") or ())
        score = 1 if face in defining else 0
        scored.append((score, key))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return scored[0][1] or None


def canonical_variant_id(variant_id: str, aliases: Mapping[str, str]) -> str:
    seen = set()
    current = str(variant_id)
    while current in aliases and current not in seen:
        seen.add(current)
        current = str(aliases[current])
    return current


def parse_aliases(raw: object) -> dict[str, str]:
    aliases: dict[str, str] = {}
    if isinstance(raw, Mapping):
        for source, target in raw.items():
            if source and target:
                aliases[str(source)] = str(target if not isinstance(target, Mapping) else target.get("id") or target.get("variant") or "")
        return {key: value for key, value in aliases.items() if value}
    if not isinstance(raw, list):
        return aliases
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        source = item.get("id") or item.get("alias") or item.get("from") or item.get("oldId")
        target = item.get("variant") or item.get("variantId") or item.get("to") or item.get("canonical")
        if isinstance(target, Mapping):
            target = target.get("id")
        if source and target:
            aliases[str(source)] = str(target)
    return aliases


def _piece(item: Mapping) -> SpellbookPiece | None:
    card = item.get("card") if isinstance(item.get("card"), Mapping) else item
    name = front_face(str(card.get("name") or item.get("name") or ""))
    if not name:
        return None
    quantity = int(item.get("quantity") or 1)
    must = bool(item.get("mustBeCommander") or item.get("must_be_commander"))
    oracle_id = str(card.get("oracleId") or card.get("oracle_id") or "")
    return SpellbookPiece(name, quantity, must, oracle_id)


def _template(item: Mapping) -> SpellbookTemplate | None:
    template = item.get("template") if isinstance(item.get("template"), Mapping) else item
    name = str(template.get("name") or item.get("name") or "")
    if not name:
        return None
    return SpellbookTemplate(name, int(item.get("quantity") or 1), str(template.get("scryfallQuery") or template.get("query") or ""))


def _feature_name(item: object) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, Mapping):
        feature = item.get("feature")
        if isinstance(feature, Mapping):
            return str(feature.get("name") or "")
        return str(item.get("name") or "")
    return ""


def parse_line(raw: Mapping, aliases: Mapping[str, str]) -> SpellbookLine:
    variant_id = str(raw.get("id") or "")
    pieces = tuple(piece for piece in (_piece(item) for item in raw.get("uses") or ()) if piece)
    templates = tuple(item for item in (_template(entry) for entry in raw.get("requires") or ()) if item)
    produces = tuple(name for name in (_feature_name(item) for item in raw.get("produces") or ()) if name)
    easy = str(raw.get("easyPrerequisites") or raw.get("easy_prerequisites") or "").strip()
    notable = str(raw.get("notablePrerequisites") or raw.get("notable_prerequisites") or "").strip()
    legalities = raw.get("legalities") or {}
    legal = True
    if isinstance(legalities, Mapping) and "commander" in legalities:
        legal = bool(legalities.get("commander"))
    return SpellbookLine(
        id=variant_id,
        canonical_id=canonical_variant_id(variant_id, aliases),
        pieces=pieces,
        templates=templates,
        produces=produces,
        prerequisites="\n".join(part for part in (easy, notable) if part),
        mana_needed=str(raw.get("manaNeeded") or raw.get("mana_needed") or ""),
        identity=str(raw.get("identity") or ""),
        status=str(raw.get("status") or "OK"),
        legal_commander=legal,
        description=str(raw.get("description") or ""),
    )


def parse_export(payload: Mapping | bytes | str) -> SpellbookExport:
    if isinstance(payload, bytes):
        raw = gzip.decompress(payload) if payload[:2] == b"\x1f\x8b" else payload
        payload = json.loads(raw.decode("utf-8"))
    elif isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, Mapping):
        raise TruncatedExport("Spellbook export is not an object")
    timestamp = payload.get("timestamp")
    version = payload.get("version")
    variants = payload.get("variants")
    if not timestamp or not version:
        raise TruncatedExport("Spellbook export is missing timestamp or version")
    if not isinstance(variants, list):
        raise TruncatedExport("Spellbook export is missing the variants array")
    aliases = parse_aliases(payload.get("aliases") or payload.get("variantAliases") or ())
    lines = []
    for item in variants:
        if not isinstance(item, Mapping) or not item.get("id"):
            raise TruncatedExport("Spellbook export contains a variant without an id")
        lines.append(parse_line(item, aliases))
    digest = hashlib.sha256(json.dumps({"timestamp": timestamp, "version": version, "ids": [line.canonical_id for line in lines]}, sort_keys=True).encode()).hexdigest()
    return SpellbookExport(str(timestamp), str(version), tuple(lines), aliases, digest)


def card_index(export: SpellbookExport) -> dict[str, tuple[str, ...]]:
    index: dict[str, list[str]] = {}
    for line in export.lines:
        for piece in line.pieces:
            index.setdefault(piece.name, [])
            if line.canonical_id not in index[piece.name]:
                index[piece.name].append(line.canonical_id)
    return {card: tuple(ids) for card, ids in index.items()}


def produces_win(produces: Iterable[str]) -> bool:
    text = " ".join(produces).casefold()
    return any(marker in text for marker in WIN_MARKERS) or any(marker in text for marker in INFINITE_MARKERS)


def _quantity(board: Board, name: str) -> int:
    face = front_face(name)
    if face in board.quantities:
        return int(board.quantities[face])
    return 1 if face in board.cards or face in board.commanders else 0


def match_line(line: SpellbookLine, board: Board) -> LineMatch:
    reasons: list[str] = []
    missing: list[str] = []
    legalities = {front_face(name): status for name, status in board.legalities.items()}
    if not line.legal_commander:
        reasons.append("line is not Commander legal")
    for piece in line.pieces:
        status = legalities.get(piece.name, "legal")
        if status == "banned":
            reasons.append(f"{piece.name} is banned in Commander")
        have = _quantity(board, piece.name)
        if piece.must_be_commander and piece.name not in board.commander_zone and piece.name not in board.commanders:
            missing.append(piece.name)
            reasons.append(f"{piece.name} must be in the commander zone")
        elif have < piece.quantity:
            missing.append(piece.name)
            reasons.append(f"need {piece.quantity} {piece.name}")
    for template in line.templates:
        matches = [front_face(card) for card in board.templates.get(template.name, ()) if front_face(card) in board.cards or front_face(card) in board.commanders]
        if len(matches) < template.quantity:
            missing.append(template.name)
            reasons.append(f"unfulfilled template: {template.name}")
    line_colors = identity_colors(line.identity)
    if not line_colors <= board.color_identity and line_colors:
        reasons.append("wrong color: line identity is outside the commander")
    cost_ok, cost_reason = costs_fulfilled(line.mana_needed, board.mana_available, board.color_identity)
    if not cost_ok and cost_reason:
        reasons.append(cost_reason)
    prereq_needed = bool(line.prerequisites.strip())
    prereq_ok = (not prereq_needed) or board.prerequisites_fulfilled is True
    if prereq_needed and not prereq_ok:
        reasons.append("missing prerequisites")
    banned = any("banned" in reason or "not Commander legal" in reason for reason in reasons)
    wrong_color = any(reason.startswith("wrong color") for reason in reasons)
    template_gap = any(reason.startswith("unfulfilled template") for reason in reasons)
    cost_gap = any(reason.startswith("unfulfilled cost") for reason in reasons)
    prereq_gap = "missing prerequisites" in reasons
    named_missing = [name for name in missing if name not in {template.name for template in line.templates}]
    certain = (
        not missing
        and not banned
        and not wrong_color
        and not template_gap
        and cost_ok
        and prereq_ok
        and produces_win(line.produces)
        and line.status in {"OK", "EXAMPLE", ""}
    )
    if banned:
        status = "invalidated"
        certain = False
    elif wrong_color:
        status = "invalidated"
        certain = False
    elif template_gap or cost_gap or prereq_gap:
        status = "unresolved"
        certain = False
    elif not missing:
        status = "included"
    elif len(named_missing) + (1 if template_gap else 0) == 1 or len(missing) == 1:
        status = "one_piece_away"
        certain = False
    else:
        status = "unresolved"
        certain = False
    if status != "included":
        certain = False
    return LineMatch(
        line_id=line.id,
        canonical_id=line.canonical_id,
        url=line.url,
        status=status,
        certain_win=certain,
        missing=tuple(dict.fromkeys(missing)),
        reasons=tuple(dict.fromkeys(reasons)),
        produces=line.produces,
        board=board.label,
    )


def match_board(export: SpellbookExport, board: Board, *, index: Mapping[str, Sequence[str]] | None = None) -> LineReport:
    lookup = index or card_index(export)
    wanted: set[str] = set()
    names = set(board.cards) | set(board.commanders) | set(board.commander_zone)
    for name in names:
        wanted.update(lookup.get(front_face(name), ()))
    by_id = {line.canonical_id: line for line in export.lines}
    buckets = {"included": [], "one_piece_away": [], "invalidated": [], "unresolved": []}
    seen = set()
    for variant_id in sorted(wanted):
        line = by_id.get(variant_id)
        if line is None or line.canonical_id in seen:
            continue
        seen.add(line.canonical_id)
        matched = match_line(line, board)
        if matched.status in buckets:
            buckets[matched.status].append(matched)
        else:
            buckets["unresolved"].append(matched)
    return LineReport(
        included=tuple(buckets["included"]),
        one_piece_away=tuple(buckets["one_piece_away"]),
        invalidated=tuple(buckets["invalidated"]),
        unresolved=tuple(buckets["unresolved"]),
    )


def compare_line_reports(before: LineReport, after: LineReport) -> LineDelta:
    before_ids = {item.canonical_id for item in before.included}
    after_ids = {item.canonical_id for item in after.included}
    before_out = {output for item in before.included for output in item.produces}
    after_out = {output for item in after.included for output in item.produces}
    return LineDelta(
        gained=tuple(sorted(after_ids - before_ids)),
        lost=tuple(sorted(before_ids - after_ids)),
        outputs_gained=tuple(sorted(after_out - before_out)),
        outputs_lost=tuple(sorted(before_out - after_out)),
    )


def adoption_from_registrations(
    previous: Sequence[Registration],
    recent: Sequence[Registration],
    card: str,
    commander: str,
    *,
    coverage: bool = True,
) -> Adoption:
    key = commander_key(commander)
    face = front_face(card)
    if not coverage:
        return Adoption(face, key, "unknown", (0, 0), (0, 0), None, False, False, "missing coverage cannot establish adoption", 0, 0)
    moved = card_movement(list(previous), list(recent), face)
    recent_hits, recent_n = inclusion(recent, face)
    previous_hits, previous_n = inclusion(previous, face)
    if recent_n == 0 and previous_n == 0:
        state = "unknown"
        reason = "no complete lists in either window"
    elif recent_hits == 0:
        state = "unseen with coverage"
        reason = "complete lists were covered and the card was absent"
    elif moved.headline and (moved.delta_pp or 0) > 0:
        state = "rising"
        reason = "qualifying registrations raised inclusion"
    elif moved.headline and (moved.delta_pp or 0) < 0:
        state = "declining"
        reason = "qualifying registrations lowered inclusion"
    else:
        state = "sighted"
        reason = "the card appeared, without a qualifying headline movement"
    qualifying = moved.suppressed is None and recent_n >= 30 and previous_n >= 30
    return Adoption(
        card=face,
        commander_key=key,
        state=state,
        previous=(previous_hits, previous_n),
        recent=(recent_hits, recent_n),
        delta_pp=moved.delta_pp,
        qualifying=qualifying and moved.headline,
        headline=moved.headline,
        reason=moved.suppressed or reason,
        supporting_lists=moved.supporting_lists,
        supporting_events=moved.supporting_events,
    )


def match_packages_to_variants(rows: Sequence[Registration], commander: str) -> tuple[PackageMatch, ...]:
    key = commander_key(commander)
    complete = [row for row in rows if row.complete]
    variants = cluster_variants(complete)
    signatures = detect_signatures(complete)
    matched = []
    for signature in signatures:
        holding = [row for row in complete if all(card in row.cards for card in signature.required)]
        clustered = cluster_variants(holding) if holding else ()
        target = clustered[0] if clustered else (variants[0] if variants else None)
        if target is None:
            continue
        matched.append(
            PackageMatch(
                commander_key=key,
                variant_key=target.key,
                variant_label=target.label,
                package=signature.name,
                cards=signature.required,
                lists=signature.lists,
                events=signature.events,
            )
        )
    return tuple(matched)


def board_from_registration(
    row: Registration,
    *,
    color_identity: Iterable[str],
    templates: Mapping[str, tuple[str, ...]] | None = None,
    mana_available: Mapping[str, int] | None = None,
    prerequisites_fulfilled: bool | None = None,
    legalities: Mapping[str, str] | None = None,
    variant_key: str | None = None,
) -> Board:
    quantities = {name: count for name, count in row.quantities}
    cards = frozenset(row.cards) | frozenset(row.commanders)
    return Board(
        commander_key=row.commander_key,
        commanders=row.commanders,
        cards=cards,
        quantities=quantities,
        color_identity=identity_colors(tuple(color_identity)),
        commander_zone=frozenset(row.commanders),
        templates=templates or {},
        mana_available=mana_available,
        prerequisites_fulfilled=prerequisites_fulfilled,
        legalities=legalities or {},
        variant_key=variant_key,
        label=f"{row.tid}:{row.player_id}",
    )


def invalidate_combo_cache(cache_dir: Path) -> tuple[str, ...]:
    removed = []
    root = Path(cache_dir)
    if not root.is_dir():
        return ()
    for path in root.glob("find-my-combos-*.json"):
        path.unlink()
        removed.append(str(path))
    return tuple(removed)


def affected_boards(export: SpellbookExport, boards: Sequence[Board], changed_ids: Iterable[str]) -> tuple[Board, ...]:
    index = card_index(export)
    cards = {card for card, ids in index.items() if set(ids) & set(changed_ids)}
    found = []
    for board in boards:
        names = set(board.cards) | set(board.commanders)
        if names & cards:
            found.append(board)
    return tuple(found)


class DiscoveryWatch:
    """Local discovery over card tags, Spellbook exports, packages and registrations."""

    def __init__(
        self,
        root: Path,
        *,
        clock: Clock = utcnow,
        fetch: Fetcher | None = None,
        combo_cache: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self.clock = clock
        self.fetch = fetch
        self.combo_cache = Path(combo_cache) if combo_cache is not None else self.root / "combos"
        self.state_path = self.root / "pulse" / "discovery-state.json"
        self.export_path = self.root / "pulse" / "spellbook-export.json"
        self._state = self._load()
        self.links: dict[tuple[str, str], MechanicLink] = {}
        self.adoptions: dict[tuple[str, str], Adoption] = {}
        self._restore_links()

    def _now(self) -> datetime:
        now = self.clock()
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    def _load(self) -> dict:
        if not self.state_path.is_file():
            return {
                "etag": None,
                "timestamp": None,
                "version": None,
                "digest": None,
                "aliases": {},
                "emitted": [],
                "links": [],
                "unknown": [],
                "first_seen": self._iso(),
            }
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self._state)
        payload["links"] = [self._link_dict(link) for link in self.links.values()]
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self.state_path)

    def _iso(self) -> str:
        return self._now().astimezone(timezone.utc).isoformat()

    def _restore_links(self) -> None:
        for item in self._state.get("links") or ():
            payload = dict(item)
            payload["tags"] = tuple(payload.get("tags") or ())
            link = MechanicLink(**payload)
            self.links[(link.commander_key, link.card)] = link

    def _link_dict(self, link: MechanicLink) -> dict:
        return {
            "commander_key": link.commander_key,
            "variant_key": link.variant_key,
            "card": link.card,
            "oracle_id": link.oracle_id,
            "kind": link.kind,
            "certainty": link.certainty,
            "certain_win": link.certain_win,
            "reason": link.reason,
            "role": link.role,
            "rank": link.rank,
            "preview_url": link.preview_url,
            "spellbook_id": link.spellbook_id,
            "spellbook_url": link.spellbook_url,
            "revisit": link.revisit,
            "tags": list(link.tags),
        }

    def current_export(self) -> SpellbookExport | None:
        if not self.export_path.is_file():
            return None
        return parse_export(self.export_path.read_bytes())

    def observe_mechanic(
        self,
        card: Mapping,
        commanders: Sequence[Mapping],
        *,
        variants: Mapping[str, Sequence[Variant | Mapping]] | None = None,
        known_keywords: Iterable[str] | None = None,
        template_hits: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[MechanicLink, ...]:
        found = match_mechanics(card, commanders, variants=variants, known_keywords=known_keywords, template_hits=template_hits)
        emissions = []
        for link in found:
            prior = self.links.get((link.commander_key, link.card))
            if prior and prior.kind == "reviewed":
                continue
            self.links[(link.commander_key, link.card)] = link
            if link.kind == "unknown_keyword":
                unknown = list(self._state.get("unknown") or [])
                unknown.append({"card": link.card, "preview_url": link.preview_url, "keywords": list(link.tags)})
                self._state["unknown"] = unknown
            emissions.append(self._emit(f"mechanic:{link.commander_key}:{link.card}:{link.kind}", "mechanic", link.commander_key, None, link.reason, link.preview_url))
        self._save()
        return found

    def refresh_spellbook(self, url: str = SPELLBOOK_EXPORT) -> SpellbookDelta:
        if self.fetch is None:
            raise DiscoveryError("Spellbook refresh needs an injected fetch")
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/gzip, application/octet-stream",
        }
        etag = self._state.get("etag")
        if etag:
            headers["If-None-Match"] = str(etag)
        raw = self.fetch(url, headers, None)
        result = raw if isinstance(raw, FetchResult) else FetchResult(200, raw, {})
        if result.status == 304:
            return SpellbookDelta(
                timestamp=str(self._state.get("timestamp") or ""),
                version=str(self._state.get("version") or ""),
                changed=(),
                merged=(),
                removed=(),
                unchanged=True,
                emissions=(),
            )
        if result.status != 200:
            raise DiscoveryError(f"Spellbook export answered {result.status}")
        export = parse_export(result.body)
        header_etag = None
        for key, value in result.headers.items():
            if key.lower() == "etag":
                header_etag = value
        return self.apply_export(export, etag=header_etag)

    def apply_export(
        self,
        export: SpellbookExport | Mapping | bytes,
        *,
        boards: Sequence[Board] = (),
        versions: Sequence[Board] = (),
        etag: str | None = None,
    ) -> SpellbookDelta:
        parsed = export if isinstance(export, SpellbookExport) else parse_export(export)
        previous = self.current_export()
        previous_ids = {line.canonical_id for line in previous.lines} if previous else set()
        previous_aliases = dict(self._state.get("aliases") or {})
        current_ids = {line.canonical_id for line in parsed.lines}
        changed = []
        if previous is None:
            changed = sorted(current_ids)
        else:
            old_by_id = {line.canonical_id: line for line in previous.lines}
            for line in parsed.lines:
                prior = old_by_id.get(line.canonical_id)
                if prior is None or prior != line:
                    changed.append(line.canonical_id)
        removed = tuple(sorted(previous_ids - current_ids))
        merged = self._alias_merges(previous_aliases, parsed.aliases, previous_ids, current_ids)
        emissions: list[Emission] = []
        for source, target in merged:
            emission = self._emit(f"alias-merge:{target}", "alias_merge", "", target, f"{source} merged into {target}", spellbook_url(target))
            if emission:
                emissions.append(emission)
        for variant_id in changed:
            line = next(item for item in parsed.lines if item.canonical_id == variant_id)
            upgraded = self._upgrade_links(line)
            emissions.extend(upgraded)
            emission = self._emit(
                f"spellbook:{line.canonical_id}:{parsed.timestamp}",
                "spellbook",
                "",
                line.canonical_id,
                "reviewed Spellbook line",
                line.url,
            )
            if emission:
                emissions.append(emission)
        for variant_id in removed:
            emission = self._emit(f"spellbook-removed:{variant_id}", "removed", "", variant_id, "Spellbook line removed", None)
            if emission:
                emissions.append(emission)
        targets = list(boards) + list(versions)
        if targets:
            affected = affected_boards(parsed, targets, [*changed, *removed, *[target for _, target in merged]])
            for board in affected:
                match_board(parsed, board)
        self.export_path.parent.mkdir(parents=True, exist_ok=True)
        serializable = {
            "timestamp": parsed.timestamp,
            "version": parsed.version,
            "aliases": dict(parsed.aliases),
            "variants": [self._line_raw(line) for line in parsed.lines],
        }
        self.export_path.write_text(json.dumps(serializable, indent=2, sort_keys=True), encoding="utf-8")
        self._state["timestamp"] = parsed.timestamp
        self._state["version"] = parsed.version
        self._state["digest"] = parsed.digest
        self._state["aliases"] = dict(parsed.aliases)
        if etag:
            self._state["etag"] = etag
        if previous is None or previous.digest != parsed.digest or previous.timestamp != parsed.timestamp:
            invalidate_combo_cache(self.combo_cache)
        self._save()
        return SpellbookDelta(
            timestamp=parsed.timestamp,
            version=parsed.version,
            changed=tuple(changed),
            merged=merged,
            removed=removed,
            unchanged=previous is not None and previous.digest == parsed.digest and not changed and not removed and not merged,
            emissions=tuple(item for item in emissions if item is not None),
        )

    def _line_raw(self, line: SpellbookLine) -> dict:
        return {
            "id": line.canonical_id,
            "uses": [
                {"card": {"name": piece.name, "oracleId": piece.oracle_id}, "quantity": piece.quantity, "mustBeCommander": piece.must_be_commander}
                for piece in line.pieces
            ],
            "requires": [{"template": {"name": template.name, "scryfallQuery": template.query}, "quantity": template.quantity} for template in line.templates],
            "produces": [{"feature": {"name": name}} for name in line.produces],
            "easyPrerequisites": line.prerequisites,
            "notablePrerequisites": "",
            "manaNeeded": line.mana_needed,
            "identity": line.identity,
            "status": line.status,
            "legalities": {"commander": line.legal_commander},
            "description": line.description,
        }

    def _alias_merges(
        self,
        previous_aliases: Mapping[str, str],
        aliases: Mapping[str, str],
        previous_ids: set[str],
        current_ids: set[str],
    ) -> tuple[tuple[str, str], ...]:
        merged = []
        seen_targets = set()
        for source, target in aliases.items():
            canonical = canonical_variant_id(target, aliases)
            if source == canonical:
                continue
            if source in previous_ids or previous_aliases.get(source) != canonical or source not in current_ids:
                if canonical in seen_targets:
                    continue
                # Emit once per canonical target, even if several aliases collapse.
                if source in previous_ids or source in previous_aliases or canonical in current_ids:
                    merged.append((source, canonical))
                    seen_targets.add(canonical)
        return tuple(merged)

    def _upgrade_links(self, line: SpellbookLine) -> list[Emission]:
        emissions = []
        cards = {piece.name for piece in line.pieces}
        for (key, card), link in list(self.links.items()):
            if card not in cards:
                continue
            upgraded = MechanicLink(
                commander_key=link.commander_key,
                variant_key=link.variant_key,
                card=link.card,
                oracle_id=link.oracle_id,
                kind="reviewed",
                certainty="reviewed_line",
                certain_win=False,
                reason="Spellbook revision upgraded the tentative mechanic link to a reviewed line.",
                role=link.role,
                rank=0,
                preview_url=link.preview_url,
                spellbook_id=line.canonical_id,
                spellbook_url=line.url,
                revisit=False,
                tags=link.tags,
            )
            self.links[(key, card)] = upgraded
            emission = self._emit(
                f"upgrade:{key}:{card}:{line.canonical_id}",
                "upgrade",
                key,
                line.canonical_id,
                upgraded.reason,
                line.url,
            )
            if emission:
                emissions.append(emission)
        unknown = []
        for item in self._state.get("unknown") or ():
            if item.get("card") in cards:
                continue
            unknown.append(item)
        self._state["unknown"] = unknown
        return emissions

    def observe_registrations(
        self,
        previous: Sequence[Registration],
        recent: Sequence[Registration],
        card: str,
        commander: str,
        *,
        coverage: bool = True,
    ) -> Adoption:
        adoption = adoption_from_registrations(previous, recent, card, commander, coverage=coverage)
        self.adoptions[(adoption.commander_key, adoption.card)] = adoption
        if adoption.qualifying:
            self._emit(
                f"adoption:{adoption.commander_key}:{adoption.card}:{adoption.state}:{adoption.recent[0]}",
                "adoption",
                adoption.commander_key,
                None,
                adoption.reason,
                None,
            )
        self._save()
        return adoption

    def match_lists(self, boards: Sequence[Board]) -> tuple[LineReport, ...]:
        export = self.current_export()
        if export is None:
            return ()
        return tuple(match_board(export, board) for board in boards)

    def compare_change(self, before: Board, after: Board) -> LineDelta:
        export = self.current_export()
        if export is None:
            return LineDelta((), (), (), ())
        return compare_line_reports(match_board(export, before), match_board(export, after))

    def revisit_unknown(self, evidence: str) -> tuple[MechanicLink, ...]:
        remaining = []
        revisited = []
        seen = set()
        export = self.current_export()
        published = {piece.name for line in (export.lines if export else ()) for piece in line.pieces}
        pending = list(self._state.get("unknown") or ())
        if evidence == "spellbook":
            pending.extend({"card": name} for name in published)
        for item in pending:
            card = item.get("card")
            ready = evidence in {"rules", "deck"} or (evidence == "spellbook" and card in published)
            if ready:
                for (key, name), link in list(self.links.items()):
                    marker = (key, name)
                    if name == card and marker not in seen:
                        revisited.append(link)
                        seen.add(marker)
                continue
            remaining.append(item)
        self._state["unknown"] = remaining
        self._save()
        return tuple(revisited)

    def link_for(self, commander: str, card: str) -> MechanicLink | None:
        return self.links.get((commander_key(commander), front_face(card)))

    def adoption_for(self, commander: str, card: str) -> Adoption | None:
        return self.adoptions.get((commander_key(commander), front_face(card)))

    def emitted(self) -> tuple[str, ...]:
        return tuple(self._state.get("emitted") or ())

    def _emit(self, key: str, kind: str, commander: str, canonical_id: str | None, detail: str, url: str | None) -> Emission | None:
        emitted = list(self._state.get("emitted") or [])
        if key in emitted:
            return None
        emitted.append(key)
        self._state["emitted"] = emitted
        return Emission(key, kind, commander, canonical_id, detail, url)
