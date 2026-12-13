"""Where local data and secrets live."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SECRETS_FILE = Path.home() / ".config" / "cedh-brain" / "secrets.env"
TOPDECK_KEY = "TOPDECK_API_KEY"
TOPDECK_KEY_SOURCE = "topdeck.gg/developers"
SAMPLE_SNAPSHOT = "tests/fixtures/field/kinnan-sample.jsonl.gz"

# The first line is what every script has always printed; the rest says what is missing and how to get it.
NO_SNAPSHOT = (
    "no snapshot at {path}; run scripts/topdeck_fetch.py first\n"
    "  What is missing: the saved TopDeck.gg tournament data that every field statistic is computed from.\n"
    "  It is downloaded to this computer and is not part of the repository.\n"
    f"  How to get it: save a TopDeck.gg API key (free, from {TOPDECK_KEY_SOURCE}) as {TOPDECK_KEY}=<key> in\n"
    f"  {SECRETS_FILE} or in the {TOPDECK_KEY} environment variable, then run\n"
    "  `uv run scripts/topdeck_fetch.py` (about 40 minutes for one year of tournaments).\n"
    f"  Without a key: README.md, \"Trying the tool without a key\", shows how to use the sample snapshot\n"
    f"  ({SAMPLE_SNAPSHOT}, one commander only)."
)


class MissingSecret(RuntimeError):
    """A secret is in neither the environment nor the secrets file; the message says how to set it."""


def data_dir() -> Path:
    return Path(os.environ.get("CEDH_BRAIN_DATA", PROJECT_ROOT / "data"))


def decks_dir() -> Path:
    return data_dir() / "decks"


def suggestions_dir() -> Path:
    return data_dir() / "suggestions"


def snapshot_path(root: Path | None = None) -> Path:
    return (data_dir() if root is None else root) / "topdeck" / "snapshot.jsonl.gz"


def _how_to_set(name: str) -> str:
    source = f" (free, from {TOPDECK_KEY_SOURCE})" if name == TOPDECK_KEY else ""
    return (
        f"Get the key{source}, then either add the line {name}=<key> to {SECRETS_FILE}, "
        f"or set the {name} environment variable. The key is never printed and never committed."
    )


def load_secret(name: str, environ: Mapping[str, str] | None = None) -> str:
    """The secret from the environment, else from the secrets file; an empty value counts as not set."""
    value = (os.environ if environ is None else environ).get(name, "").strip()
    if value:
        return value
    try:
        lines = SECRETS_FILE.read_text().splitlines()
    except FileNotFoundError as error:
        raise MissingSecret(
            f"{name} is not set: it is not in the environment and there is no secrets file at {SECRETS_FILE}.\n"
            f"{_how_to_set(name)}"
        ) from error
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == name and value.strip():
            return value.strip()
    raise MissingSecret(f"{name} is not set in the environment or in {SECRETS_FILE}.\n{_how_to_set(name)}")
