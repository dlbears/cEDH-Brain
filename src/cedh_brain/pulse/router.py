"""Deterministic question routing. Scope is decided by the server, never by the caller."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from cedh_brain.pulse.keys import ALIASES, commander_key

ROUTES = ("sql", "text", "compare", "multihop")
FORBIDDEN_KEYS = frozenset({"sql", "query_sql", "raw_sql", "tools", "tool", "model_tools"})
SQL_MARKERS = (
    "how often",
    "how many",
    "inclusion",
    "count of",
    "ran ",
    "last month",
    "denominator",
    "complete lists",
)
TEXT_MARKERS = (
    "where did",
    "people test",
    "cutting",
    "said",
    "discussion",
    "cited",
    "trial",
    "who tested",
    "evidence that",
)
COMPARE_MARKERS = (
    "my deck",
    "saved version",
    "missing",
    "unusual",
    "package fit",
    "personal report",
    "compare",
    "saved list",
    "nearest variant",
)
MULTIHOP_MARKERS = (
    "which variants",
    "lose a line",
    "if this piece",
    "improve finishes",
    "multi-hop",
    "synthesis",
    "why does",
    "package to piece",
    "is cut",
    "wins are lost",
    "lines break",
)
RAW_SQL = re.compile(r"\b(select|insert|update|delete|drop|alter|attach|copy|pragma)\b", re.IGNORECASE)
CARD_HINT = re.compile(
    r"\b(Basalt Monolith|Thran Dynamo|Rok-Tahk, Budding Scientist|City of Brass|"
    r"Opposition Agent|Colossal Skyturtle|Scheming Symmetry|Sol Ring|Mana Vault|"
    r"Woodland Bellower|Wandering Archaic|Griselbrand|Basalt|Dynamo|Rok-Tahk)\b",
    re.IGNORECASE,
)
CARD_ALIASES = {
    "basalt": "Basalt Monolith",
    "dynamo": "Thran Dynamo",
    "rok-tahk": "Rok-Tahk, Budding Scientist",
}


@dataclass(frozen=True)
class RoutedQuestion:
    question: str
    route: str
    commander_key: str | None
    card: str | None
    override: bool
    caveats: tuple[str, ...]


def reject_unsafe(body: Mapping[str, Any]) -> None:
    for key in FORBIDDEN_KEYS:
        if key in body:
            raise ValueError("raw SQL and model-directed tools are not accepted")
    question = body.get("question")
    if isinstance(question, str) and RAW_SQL.search(question):
        raise ValueError("raw SQL and model-directed tools are not accepted")


def classify(question: str, mode: str | None = None) -> str:
    if mode:
        wanted = str(mode).strip().lower()
        if wanted not in ROUTES:
            raise ValueError("mode must be sql, text, compare or multihop")
        return wanted
    text = " ".join(question.casefold().split())
    if any(marker in text for marker in MULTIHOP_MARKERS):
        return "multihop"
    if any(marker in text for marker in COMPARE_MARKERS):
        return "compare"
    if any(marker in text for marker in TEXT_MARKERS):
        return "text"
    if any(marker in text for marker in SQL_MARKERS):
        return "sql"
    if "?" in question or text.startswith(("did ", "which ", "where ", "how ")):
        return "text"
    return "sql"


def parse_commander(question: str, watch: str | None = None) -> str | None:
    if watch:
        return commander_key(watch)
    lowered = question.casefold()
    for alias, names in sorted(ALIASES.items(), key=lambda item: -len(item[0])):
        if alias in lowered:
            return commander_key(names)
    for name in (
        "Kinnan, Bonder Prodigy",
        "Sisay, Weatherlight Captain",
        "Tymna the Weaver",
        "Kraum, Ludevic's Opus",
        "Rograkh, Son of Rohgahh",
        "Thrasios, Triton Hero",
        "Silas Renn, Seeker Adept",
    ):
        if name.casefold() in lowered:
            if "tymna" in lowered and "kraum" in lowered:
                return commander_key(("Kraum, Ludevic's Opus", "Tymna the Weaver"))
            if "rograkh" in lowered and "silas" in lowered:
                return commander_key(("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"))
            if "rograkh" in lowered and "thrasios" in lowered:
                return commander_key(("Rograkh, Son of Rohgahh", "Thrasios, Triton Hero"))
            return commander_key(name)
    return None


def parse_card(question: str) -> str | None:
    match = CARD_HINT.search(question)
    if not match:
        return None
    surface = match.group(1)
    return CARD_ALIASES.get(surface.casefold(), surface if "," in surface or " " in surface else surface)


def route_question(body: Mapping[str, Any]) -> RoutedQuestion:
    reject_unsafe(body)
    question = body.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be text")
    mode = body.get("mode")
    if mode is not None and not isinstance(mode, str):
        raise ValueError("mode must be text")
    route = classify(question, mode)
    watch = body.get("watch")
    if watch is not None and not isinstance(watch, str):
        raise ValueError("watch must be a commander name")
    commander = parse_commander(question, watch if isinstance(watch, str) and watch.strip() else None)
    card = parse_card(question)
    caveats = []
    if mode:
        caveats.append("route override")
    return RoutedQuestion(question.strip(), route, commander, card, bool(mode), tuple(caveats))
