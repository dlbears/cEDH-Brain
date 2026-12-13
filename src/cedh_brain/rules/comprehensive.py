"""A saved copy of the Magic Comprehensive Rules: its effective date and the numbered rules it holds."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

EFFECTIVE = re.compile(r"^These rules are effective as of (.+?)\.\s*$", re.MULTILINE)
RULE_LINE = re.compile(r"^(\d{3}\.\d+[a-z]*)\.?\s+(\S.*)$")
RULE_NUMBER = re.compile(r"^\d{3}\.\d+[a-z]*$")
NUMBER_SHAPE = "a rule number such as 704.5k or 704.5"
HOW_TO_SAVE = "download the TXT version from magic.wizards.com/en/rules and save it there (the tool never fetches it)"


class RulesCopyMissing(Exception):
    """No saved copy of the rules at the path; the message names the path."""


class InvalidRuleNumber(Exception):
    """The text is not a rule number; the message shows what was given."""


@dataclass(frozen=True)
class RuleLine:
    number: str
    text: str


@dataclass(frozen=True)
class RulesCopy:
    effective: str | None
    rules: tuple[RuleLine, ...]

    def lookup(self, number: str) -> tuple[RuleLine, ...]:
        """The rule with this number, or for a parent number (704.5) its subrules in order; () when none."""
        wanted = number.strip().rstrip(".")
        if not RULE_NUMBER.fullmatch(wanted):
            raise InvalidRuleNumber(f"{number!r} is not {NUMBER_SHAPE}")
        return tuple(
            line
            for line in self.rules
            if line.number == wanted or (line.number.startswith(wanted) and line.number[len(wanted):].isalpha())
        )


def _effective(text: str) -> str | None:
    match = EFFECTIVE.search(text)
    return match.group(1) if match else None


def _rules(text: str) -> tuple[RuleLine, ...]:
    lines = []
    for raw in text.splitlines():
        match = RULE_LINE.match(raw)
        if match:
            lines.append(RuleLine(number=match.group(1), text=match.group(2).strip()))
    return tuple(lines)


def load_rules(path: Path) -> RulesCopy:
    """Read a saved copy of the rules; a missing file raises RulesCopyMissing naming the path."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise RulesCopyMissing(f"no saved copy of the Comprehensive Rules at {path}; {HOW_TO_SAVE}") from error
    return RulesCopy(effective=_effective(text), rules=_rules(text))
