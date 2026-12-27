"""Watch Commander legality, official announcements and the Comprehensive Rules.

Network access is injected. A failed or truncated download never replaces the last
good local copy. Known effective dates apply from the local clock, without waiting
for the next poll.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping

from cedh_brain.fetch import USER_AGENT
from cedh_brain.rules.comprehensive import EFFECTIVE, RULE_LINE, RuleLine, RulesCopy

CR_START_URL = "https://api.academyruins.com/link/cr"
WIZARDS_RULES_PAGE = "https://magic.wizards.com/en/rules"
WIZARDS_BR_LIST = "https://magic.wizards.com/en/banned-restricted-list"
BSKY_AUTHOR_FEED = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
MAGIC_BSKY_ACTOR = "magic.wizards.com"

START_HOSTS = frozenset({"api.academyruins.com", "academyruins.com", "magic.wizards.com", "www.magic.wizards.com"})
DOCUMENT_HOSTS = frozenset({"magic.wizards.com", "www.magic.wizards.com", "media.wizards.com"})
ALLOWED_REDIRECT_HOSTS = START_HOSTS | DOCUMENT_HOSTS

GLOSSARY = re.compile(r"^Glossary\s*$", re.MULTILINE)
CREDITS = re.compile(r"^Credits\s*$", re.MULTILINE)
WIZARDS_LINK = re.compile(r"https://(?:www\.)?magic\.wizards\.com/[^\s)>\"]+", re.IGNORECASE)
EFFECTIVE_DATE = re.compile(
    r"(?:effective|starting|beginning)\s+(?:on\s+)?([A-Z][a-z]+ \d{1,2}, \d{4})",
    re.IGNORECASE,
)
BAN_WORDS = re.compile(r"\b(banned|bans|ban)\b", re.IGNORECASE)
UNBAN_WORDS = re.compile(r"\b(unbanned|unban|no longer banned)\b", re.IGNORECASE)
COMMANDER_WORDS = re.compile(r"\bcommander\b", re.IGNORECASE)
GAME_CHANGER_WORDS = re.compile(r"\bgame changer", re.IGNORECASE)
COMPANION_WORDS = re.compile(r"\bcompanion\b", re.IGNORECASE)
MONTHS = {
    name: index
    for index, name in enumerate(
        "January February March April May June July August September October November December".split(),
        start=1,
    )
}

Clock = Callable[[], datetime]
Headers = Mapping[str, str]


class RulesWatchError(Exception):
    """A rules or legality update could not be accepted."""


class TruncatedRules(RulesWatchError):
    """The Comprehensive Rules download is incomplete or the wrong document."""


class RedirectRejected(RulesWatchError):
    """A rules redirect left HTTPS or the official Wizards document hosts."""


@dataclass(frozen=True)
class Download:
    body: bytes
    final_url: str
    content_type: str
    content_length: int | None = None
    status: int = 200


Downloader = Callable[[str, dict[str, str]], Download]
Fetcher = Callable[[str, dict[str, str], bytes | None], bytes]


@dataclass(frozen=True)
class RulesStatus:
    effective: str | None
    rule_count: int
    retrieved_at: str | None
    stale: bool
    reason: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class Renumber:
    old_number: str
    new_number: str
    text: str


@dataclass(frozen=True)
class SemanticEdit:
    number: str
    old_text: str
    new_text: str


@dataclass(frozen=True)
class RulesDiff:
    added: tuple[RuleLine, ...]
    removed: tuple[RuleLine, ...]
    renumbered: tuple[Renumber, ...]
    semantic: tuple[SemanticEdit, ...]
    digest: tuple[str, ...]

    @property
    def only_renumbered(self) -> bool:
        return bool(self.renumbered) and not (self.added or self.removed or self.semantic)


@dataclass(frozen=True)
class InteractionLine:
    line_id: str
    prerequisites: tuple[str, ...]
    cards: tuple[str, ...] = ()


@dataclass(frozen=True)
class LineAlert:
    line_id: str
    kind: str
    old_clause: str
    new_clause: str
    reason: str


@dataclass(frozen=True)
class Announcement:
    source_url: str
    text: str
    published_at: datetime | None
    cards: tuple[str, ...] = ()
    kind: str = "lead"
    official_url: str | None = None
    effective_at: datetime | None = None


@dataclass(frozen=True)
class LegalityNotice:
    card: str
    action: str
    warning: bool
    invalidated: bool
    official_source: str | None
    published_at: str | None
    effective_at: str | None
    first_observed: str
    dates_agree: bool | None
    provisional: bool
    uncertainty_start: str | None = None
    uncertainty_end: str | None = None
    designation: str = "commander"
    detail: str = ""


@dataclass(frozen=True)
class Coverage:
    status: str
    reason: str
    events_after: int = 0


@dataclass
class _Pending:
    card: str
    action: str
    official_source: str | None
    published_at: datetime | None
    effective_at: datetime | None
    first_observed: datetime
    designation: str
    provisional: bool
    uncertainty_start: datetime | None = None
    uncertainty_end: datetime | None = None
    scryfall_status: str | None = None
    applied: bool = False


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_month_date(text: str) -> datetime | None:
    match = re.fullmatch(r"([A-Za-z]+) (\d{1,2}), (\d{4})", text.strip())
    if not match:
        return None
    month = MONTHS.get(match.group(1).title())
    if month is None:
        return None
    return datetime(int(match.group(3)), month, int(match.group(2)), tzinfo=timezone.utc)


def normalize_rule_text(text: str) -> str:
    return " ".join(text.split())


def parse_rules_text(text: str) -> RulesCopy:
    lines = []
    for raw in text.splitlines():
        match = RULE_LINE.match(raw)
        if match:
            lines.append(RuleLine(number=match.group(1), text=match.group(2).strip()))
    match = EFFECTIVE.search(text)
    return RulesCopy(effective=match.group(1) if match else None, rules=tuple(lines))


def validate_redirect_url(url: str, *, document: bool = False) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise RedirectRejected(f"rules redirect must stay on HTTPS: {url}")
    host = (parsed.hostname or "").lower()
    allowed = DOCUMENT_HOSTS if document else ALLOWED_REDIRECT_HOSTS
    if host not in allowed:
        raise RedirectRejected(f"rules redirect host is not allowed: {host or url}")
    return parsed


def validate_rules_document(
    body: bytes,
    *,
    content_type: str,
    content_length: int | None = None,
    min_rules: int = 3,
    previous_count: int | None = None,
) -> str:
    """Return decoded rules text, or raise TruncatedRules without accepting the body."""
    media = (content_type or "").split(";")[0].strip().lower()
    if media not in {"text/plain", "text/plain;charset=utf-8", ""} and not media.startswith("text/"):
        raise TruncatedRules(f"Comprehensive Rules download is not text ({content_type or 'missing type'})")
    if content_length is not None and len(body) < content_length:
        raise TruncatedRules("Comprehensive Rules download is shorter than Content-Length")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise TruncatedRules("Comprehensive Rules download is not UTF-8 text") from error
    if "<html" in text[:200].lower() or "<!doctype html" in text[:200].lower():
        raise TruncatedRules("Comprehensive Rules download is HTML, not the TXT document")
    parsed = parse_rules_text(text)
    if not parsed.effective:
        raise TruncatedRules("Comprehensive Rules download has no effective-date heading")
    if len(parsed.rules) < min_rules:
        raise TruncatedRules("Comprehensive Rules download has too few numbered rules")
    if not GLOSSARY.search(text):
        raise TruncatedRules("Comprehensive Rules download is truncated before the glossary")
    if previous_count is not None and len(parsed.rules) < previous_count and not CREDITS.search(text):
        raise TruncatedRules("Comprehensive Rules download lost rules and has no credits section")
    if not text.endswith("\n") and previous_count is not None and len(parsed.rules) < previous_count:
        raise TruncatedRules("Comprehensive Rules download ends mid-document")
    return text


def diff_rules(previous: RulesCopy, current: RulesCopy) -> RulesDiff:
    old = {line.number: line for line in previous.rules}
    new = {line.number: line for line in current.rules}
    old_by_text: dict[str, list[RuleLine]] = {}
    for line in previous.rules:
        old_by_text.setdefault(normalize_rule_text(line.text), []).append(line)
    new_by_text: dict[str, list[RuleLine]] = {}
    for line in current.rules:
        new_by_text.setdefault(normalize_rule_text(line.text), []).append(line)

    renumbered: list[Renumber] = []
    consumed_old: set[str] = set()
    consumed_new: set[str] = set()
    for number, line in new.items():
        prior = old.get(number)
        if prior and normalize_rule_text(prior.text) == normalize_rule_text(line.text):
            consumed_old.add(number)
            consumed_new.add(number)
    for text, new_lines in new_by_text.items():
        old_lines = [line for line in old_by_text.get(text, ()) if line.number not in consumed_old]
        unmatched_new = [line for line in new_lines if line.number not in consumed_new]
        for old_line, new_line in zip(old_lines, unmatched_new):
            if old_line.number == new_line.number:
                continue
            if old_line.number in new or new_line.number in old:
                if old.get(new_line.number) and normalize_rule_text(old[new_line.number].text) == text:
                    continue
            renumbered.append(Renumber(old_line.number, new_line.number, new_line.text))
            consumed_old.add(old_line.number)
            consumed_new.add(new_line.number)

    semantic = []
    for number, line in new.items():
        prior = old.get(number)
        if prior and number not in consumed_new and normalize_rule_text(prior.text) != normalize_rule_text(line.text):
            semantic.append(SemanticEdit(number, prior.text, line.text))
            consumed_old.add(number)
            consumed_new.add(number)

    added = tuple(line for line in current.rules if line.number not in consumed_new and line.number not in old)
    removed = tuple(line for line in previous.rules if line.number not in consumed_old and line.number not in new)
    digest = []
    if previous.effective != current.effective:
        digest.append(f"effective date {previous.effective} → {current.effective}")
    if added or removed or semantic:
        digest.append("rules text changed")
    elif renumbered:
        digest.append("rules renumbered with the same text")
    return RulesDiff(added, removed, tuple(renumbered), tuple(semantic), tuple(digest))


def _terms_for_diff(diff: RulesDiff) -> dict[str, tuple[str, str]]:
    terms: dict[str, tuple[str, str]] = {}
    for edit in diff.semantic:
        terms[edit.number] = (edit.old_text, edit.new_text)
        for token in set(re.findall(r"[A-Za-z][A-Za-z'-]{3,}", edit.old_text + " " + edit.new_text)):
            terms.setdefault(token.casefold(), (edit.old_text, edit.new_text))
    for line in diff.added:
        terms[line.number] = ("", line.text)
    for line in diff.removed:
        terms[line.number] = (line.text, "")
    return terms


def line_alerts_for(diff: RulesDiff, lines: Iterable[InteractionLine]) -> tuple[LineAlert, ...]:
    """Flag lines whose prerequisites match a semantic rules edit. A renumber alone is silent."""
    if diff.only_renumbered or not (diff.semantic or diff.added or diff.removed):
        return ()
    mapping = {item.old_number: item.new_number for item in diff.renumbered}
    terms = _terms_for_diff(diff)
    alerts = []
    for line in lines:
        matched = None
        for prerequisite in line.prerequisites:
            key = mapping.get(prerequisite, prerequisite)
            matched = terms.get(prerequisite) or terms.get(key) or terms.get(prerequisite.casefold())
            if matched:
                break
            for card in line.cards:
                if card.casefold() in (prerequisite.casefold(),) and card.casefold() in terms:
                    matched = terms[card.casefold()]
                    break
        if matched is None:
            for card in line.cards:
                if card.casefold() in terms:
                    matched = terms[card.casefold()]
                    break
        if matched is None:
            continue
        alerts.append(
            LineAlert(
                line_id=line.line_id,
                kind="possibly_affected",
                old_clause=matched[0],
                new_clause=matched[1],
                reason="A rules clause this line cites changed; this is not a judge ruling.",
            )
        )
    unclassified = diff.semantic and not alerts
    if unclassified:
        return (
            LineAlert(
                line_id="rules-digest",
                kind="digest",
                old_clause="",
                new_clause="",
                reason="Broad or unclassified rules changes belong in the rules digest.",
            ),
        )
    return tuple(alerts)


def parse_announcement_text(text: str, source_url: str, published_at: datetime | None) -> Announcement:
    official = None
    links = WIZARDS_LINK.findall(text)
    if links:
        official = links[0].rstrip(".,)")
    elif "magic.wizards.com" in source_url:
        official = source_url
    effective = None
    date_match = EFFECTIVE_DATE.search(text)
    if date_match:
        effective = parse_month_date(date_match.group(1))
    kind = "lead"
    if GAME_CHANGER_WORDS.search(text):
        kind = "game_changer"
    elif COMPANION_WORDS.search(text) and BAN_WORDS.search(text):
        kind = "companion"
    elif UNBAN_WORDS.search(text) and COMMANDER_WORDS.search(text):
        kind = "unban"
    elif BAN_WORDS.search(text) and COMMANDER_WORDS.search(text):
        kind = "ban"
    elif re.search(r"\bcomprehensive rules\b", text, re.IGNORECASE):
        kind = "rules"
    cards = tuple(dict.fromkeys(re.findall(r"\b([A-Z][A-Za-z0-9'’,-]+(?: [A-Z][A-Za-z0-9'’,-]+)*)\b", text)))
    return Announcement(source_url, text, published_at, cards, kind, official, effective)


def _bsky_posts(payload: dict) -> list[dict]:
    posts = []
    for item in payload.get("feed") or ():
        post = item.get("post") or item
        record = post.get("record") or {}
        text = record.get("text") or post.get("text") or ""
        created = record.get("createdAt") or post.get("indexedAt")
        published = _parse_iso(created.replace("Z", "+00:00") if isinstance(created, str) else None)
        urls = []
        for facet in record.get("facets") or ():
            for feature in facet.get("features") or ():
                uri = feature.get("uri")
                if uri:
                    urls.append(uri)
        links = WIZARDS_LINK.findall(text) + [url for url in urls if "magic.wizards.com" in url]
        posts.append({"text": text, "published_at": published, "links": links, "uri": post.get("uri") or ""})
    return posts


class _RecordingRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        super().__init__()
        self.hops: list[str] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_redirect_url(newurl)
        self.hops.append(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_rules_document(url: str = CR_START_URL, opener=None) -> Download:
    """Follow only allowlisted HTTPS redirects and return the Wizards-hosted TXT."""
    validate_redirect_url(url)
    headers = {"User-Agent": USER_AGENT, "Accept": "text/plain, text/*;q=0.9"}
    request = urllib.request.Request(url, headers=headers)
    redirector = _RecordingRedirect()
    handle = opener or urllib.request.build_opener(redirector)
    try:
        with handle.open(request, timeout=30) as response:
            final_url = response.geturl()
            validate_redirect_url(final_url, document=True)
            body = response.read()
            content_type = response.headers.get("Content-Type", "")
            length = response.headers.get("Content-Length")
            return Download(
                body=body,
                final_url=final_url,
                content_type=content_type,
                content_length=int(length) if length and length.isdigit() else None,
                status=getattr(response, "status", 200),
            )
    except RedirectRejected:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RulesWatchError(f"Comprehensive Rules redirect failed: {error}") from error


@dataclass
class RulesWatch:
    root: Path
    clock: Clock = utcnow
    download: Downloader | None = None
    fetch: Fetcher | None = None
    min_rules: int = 3
    notices: list[LegalityNotice] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.rules_dir = self.root / "rules"
        self.state_path = self.root / "pulse" / "rules-state.json"
        self.active_path = self.rules_dir / "comprehensive-rules.txt"
        self.previous_path = self.rules_dir / "comprehensive-rules.prev.txt"
        self.staging_path = self.rules_dir / "comprehensive-rules.staging.txt"
        self._state = self._load_state()

    def _load_state(self) -> dict:
        if not self.state_path.is_file():
            return {
                "rules": {},
                "legality": {},
                "checks": [],
                "announcements": [],
            }
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(self.state_path)

    def _now(self) -> datetime:
        now = self.clock()
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)

    def current_rules_text(self) -> str | None:
        if self.active_path.is_file():
            return self.active_path.read_text(encoding="utf-8")
        return None

    def current_rules(self) -> RulesCopy | None:
        text = self.current_rules_text()
        return None if text is None else parse_rules_text(text)

    def previous_rules(self) -> RulesCopy | None:
        if not self.previous_path.is_file():
            return None
        return parse_rules_text(self.previous_path.read_text(encoding="utf-8"))

    def status(self) -> RulesStatus:
        meta = self._state.get("rules") or {}
        parsed = self.current_rules()
        return RulesStatus(
            effective=None if parsed is None else parsed.effective,
            rule_count=0 if parsed is None else len(parsed.rules),
            retrieved_at=meta.get("retrieved_at"),
            stale=bool(meta.get("stale")),
            reason=meta.get("reason"),
            path=str(self.active_path) if self.active_path.is_file() else None,
        )

    def seed_rules(self, text: str) -> RulesStatus:
        """Install a known-good local copy without a network check."""
        body = text.encode("utf-8")
        validate_rules_document(body, content_type="text/plain", min_rules=self.min_rules)
        self.rules_dir.mkdir(parents=True, exist_ok=True)
        self.active_path.write_text(text, encoding="utf-8")
        self._state["rules"] = {
            "retrieved_at": _iso(self._now()),
            "stale": False,
            "reason": None,
            "effective": parse_rules_text(text).effective,
            "rule_count": len(parse_rules_text(text).rules),
        }
        self._save_state()
        return self.status()

    def refresh_rules(self, url: str = CR_START_URL) -> RulesStatus:
        downloader = self.download or download_rules_document
        try:
            downloaded = downloader(url, {"User-Agent": USER_AGENT, "Accept": "text/plain, text/*;q=0.9"})
            validate_redirect_url(downloaded.final_url, document=True)
            return self.accept_rules_download(downloaded)
        except TruncatedRules:
            if self.staging_path.exists():
                self.staging_path.unlink()
            raise
        except (RulesWatchError, OSError, urllib.error.URLError) as error:
            meta = self._state.setdefault("rules", {})
            meta["stale"] = True
            meta["reason"] = str(error)
            self._save_state()
            if self.staging_path.exists():
                self.staging_path.unlink()
            return self.status()

    def accept_rules_download(self, downloaded: Download) -> RulesStatus:
        previous = self.current_rules()
        previous_count = None if previous is None else len(previous.rules)
        self.rules_dir.mkdir(parents=True, exist_ok=True)
        self.staging_path.write_bytes(downloaded.body)
        try:
            text = validate_rules_document(
                downloaded.body,
                content_type=downloaded.content_type,
                content_length=downloaded.content_length,
                min_rules=self.min_rules,
                previous_count=previous_count,
            )
        except TruncatedRules:
            self.staging_path.unlink(missing_ok=True)
            raise
        if self.active_path.is_file():
            self.previous_path.write_text(self.active_path.read_text(encoding="utf-8"), encoding="utf-8")
        self.staging_path.write_text(text, encoding="utf-8")
        self.staging_path.replace(self.active_path)
        parsed = parse_rules_text(text)
        self._state["rules"] = {
            "retrieved_at": _iso(self._now()),
            "stale": False,
            "reason": None,
            "effective": parsed.effective,
            "rule_count": len(parsed.rules),
            "final_url": downloaded.final_url,
        }
        self._record_check()
        self._save_state()
        return self.status()

    def latest_diff(self) -> RulesDiff | None:
        current = self.current_rules()
        previous = self.previous_rules()
        if current is None or previous is None:
            return None
        return diff_rules(previous, current)

    def alerts_for_lines(self, lines: Iterable[InteractionLine]) -> tuple[LineAlert, ...]:
        diff = self.latest_diff()
        if diff is None:
            return ()
        return line_alerts_for(diff, lines)

    def _record_check(self) -> None:
        checks = list(self._state.get("checks") or [])
        checks.append(_iso(self._now()))
        self._state["checks"] = checks[-2:]

    def last_two_checks(self) -> tuple[datetime | None, datetime | None]:
        checks = [_parse_iso(item) for item in self._state.get("checks") or ()]
        if not checks:
            return None, None
        if len(checks) == 1:
            return None, checks[0]
        return checks[0], checks[1]

    def observe_announcement(self, announcement: Announcement, cards: Iterable[str] | None = None) -> tuple[LegalityNotice, ...]:
        names = tuple(cards) if cards is not None else announcement.cards
        notices = []
        for name in names:
            notices.append(self._observe(name, announcement.kind, announcement))
        stored = list(self._state.get("announcements") or [])
        stored.append(
            {
                "source_url": announcement.source_url,
                "official_url": announcement.official_url,
                "text": announcement.text,
                "kind": announcement.kind,
                "published_at": _iso(announcement.published_at),
                "effective_at": _iso(announcement.effective_at),
                "cards": list(names),
            }
        )
        self._state["announcements"] = stored
        self._save_state()
        self.apply_due_dates()
        return tuple(notices)

    def observe_scryfall(
        self,
        card: str,
        commander_status: str,
        *,
        game_changer: bool = False,
        companion_restricted: bool = False,
        other_format_status: str | None = None,
    ) -> LegalityNotice:
        record = self._record(card)
        now = self._now()
        record["scryfall_status"] = commander_status
        record["scryfall_observed_at"] = _iso(now)
        if game_changer:
            record["game_changer"] = True
        if companion_restricted:
            record["companion_restricted"] = True
        if other_format_status:
            record["other_format_status"] = other_format_status
        action = record.get("action") or ("ban" if commander_status == "banned" else "status")
        if record.get("first_observed") is None:
            record["first_observed"] = _iso(now)
        if commander_status == "banned" and not record.get("applied") and not record.get("effective_at"):
            record["action"] = "ban"
            record["provisional"] = True
            start, end = self.last_two_checks()
            record["uncertainty_start"] = _iso(start or now)
            record["uncertainty_end"] = _iso(end or now)
            record["applied"] = True
            action = "ban"
        if commander_status != "banned" and record.get("action") == "ban" and record.get("applied"):
            # Disappearance from a banned list is not enough; the caller must pass the individual status.
            record["action"] = "unban"
            record["applied"] = True
            record["unbanned_at"] = _iso(now)
            action = "unban"
        self._state.setdefault("legality", {})[card] = record
        self._save_state()
        notice = self._notice_from_record(card, record, action)
        self.notices.append(notice)
        return notice

    def confirm_still_banned(self, card: str, commander_status: str) -> bool:
        """A missing search hit is not an unban until the individual card says so."""
        return commander_status == "banned"

    def apply_due_dates(self) -> tuple[LegalityNotice, ...]:
        now = self._now()
        applied = []
        for card, record in list((self._state.get("legality") or {}).items()):
            effective = _parse_iso(record.get("effective_at"))
            if record.get("applied") or effective is None:
                continue
            if now >= effective:
                record["applied"] = True
                if record.get("action") == "unban":
                    record["unbanned_at"] = _iso(effective)
                self._state["legality"][card] = record
                notice = self._notice_from_record(card, record, record.get("action") or "ban")
                applied.append(notice)
                self.notices.append(notice)
        if applied:
            self._save_state()
        return tuple(applied)

    def legality(self, card: str) -> LegalityNotice | None:
        self.apply_due_dates()
        record = (self._state.get("legality") or {}).get(card)
        if not record:
            return None
        return self._notice_from_record(card, record, record.get("action") or "status")

    def warnings_for_list(self, cards: Iterable[str]) -> tuple[LegalityNotice, ...]:
        self.apply_due_dates()
        warnings = []
        for card in cards:
            notice = self.legality(card)
            if notice and notice.warning:
                warnings.append(notice)
        return tuple(warnings)

    def list_invalidated(self, cards: Iterable[str]) -> bool:
        self.apply_due_dates()
        for card in cards:
            notice = self.legality(card)
            if notice and notice.invalidated:
                return True
        return False

    def coverage_after_change(self, card: str, events: Iterable[datetime]) -> Coverage:
        self.apply_due_dates()
        record = (self._state.get("legality") or {}).get(card) or {}
        action = record.get("action")
        effective = _parse_iso(record.get("effective_at") or record.get("unbanned_at") or record.get("first_observed"))
        if action == "unban" and record.get("applied"):
            later = [event for event in events if effective is None or event >= effective]
            if not later:
                return Coverage("unavailable", "no eligible post-change coverage", 0)
            return Coverage("covered", "events exist after the unban", len(later))
        if action == "ban" and record.get("applied"):
            return Coverage("banned", "card is banned in Commander", 0)
        if record.get("provisional"):
            return Coverage("provisional", "effective date unknown; comparisons across the uncertainty interval are suppressed", 0)
        return Coverage("unknown", "no legality change recorded", 0)

    def comparisons_allowed(self, start: datetime, end: datetime) -> bool:
        self.apply_due_dates()
        for record in (self._state.get("legality") or {}).values():
            if not record.get("provisional"):
                continue
            window_start = _parse_iso(record.get("uncertainty_start"))
            window_end = _parse_iso(record.get("uncertainty_end"))
            if window_start and window_end and start < window_end and end > window_start:
                return False
        return True

    def refresh_announcements(self, actor: str = MAGIC_BSKY_ACTOR) -> tuple[Announcement, ...]:
        if self.fetch is None:
            raise RulesWatchError("announcement refresh needs an injected fetch")
        url = BSKY_AUTHOR_FEED + "?" + urllib.parse.urlencode({"actor": actor, "limit": 50})
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        payload = json.loads(self.fetch(url, headers, None))
        found = []
        for post in _bsky_posts(payload):
            source = post["links"][0] if post["links"] else (post["uri"] or url)
            announcement = parse_announcement_text(post["text"], source, post["published_at"])
            if post["links"]:
                announcement = Announcement(
                    source_url=post["uri"] or source,
                    text=announcement.text,
                    published_at=announcement.published_at,
                    cards=announcement.cards,
                    kind=announcement.kind,
                    official_url=post["links"][0],
                    effective_at=announcement.effective_at,
                )
            found.append(announcement)
        self._record_check()
        self._save_state()
        return tuple(found)

    def official_links(self) -> tuple[str, ...]:
        links = [WIZARDS_BR_LIST, WIZARDS_RULES_PAGE]
        for item in self._state.get("announcements") or ():
            if item.get("official_url"):
                links.append(item["official_url"])
        return tuple(dict.fromkeys(links))

    def _record(self, card: str) -> dict:
        return dict((self._state.get("legality") or {}).get(card) or {})

    def _observe(self, card: str, kind: str, announcement: Announcement) -> LegalityNotice:
        now = self._now()
        record = self._record(card)
        record.setdefault("first_observed", _iso(now))
        record["action"] = "unban" if kind == "unban" else "ban" if kind == "ban" else kind
        record["designation"] = "game_changer" if kind == "game_changer" else "companion" if kind == "companion" else "commander"
        record["official_source"] = announcement.official_url or announcement.source_url
        record["published_at"] = _iso(announcement.published_at)
        record["effective_at"] = _iso(announcement.effective_at)
        record["provisional"] = announcement.effective_at is None and kind in {"ban", "unban"}
        if record["provisional"]:
            start, end = self.last_two_checks()
            record["uncertainty_start"] = _iso(start or now)
            record["uncertainty_end"] = _iso(now)
        future = announcement.effective_at is not None and now < announcement.effective_at
        record["applied"] = bool(kind in {"ban", "unban"} and announcement.effective_at is not None and not future)
        if kind == "game_changer":
            record["applied"] = False
            record["game_changer"] = True
        self._state.setdefault("legality", {})[card] = record
        notice = self._notice_from_record(card, record, record["action"])
        self.notices.append(notice)
        return notice

    def _notice_from_record(self, card: str, record: dict, action: str) -> LegalityNotice:
        now = self._now()
        effective = _parse_iso(record.get("effective_at"))
        applied = bool(record.get("applied"))
        future = effective is not None and now < effective
        warning = action in {"ban", "unban"} or bool(record.get("provisional"))
        invalidated = applied and action == "ban" and record.get("designation", "commander") == "commander"
        published = _parse_iso(record.get("published_at"))
        dates_agree = None
        if published and effective:
            dates_agree = published.date() <= effective.date()
        detail = ""
        if future and action == "ban":
            detail = "Future Commander ban: warning only until the effective date."
        elif record.get("provisional"):
            detail = "Provisional legality notice: effective date unavailable."
        elif action == "unban" and applied:
            detail = "Unbanned in Commander."
        elif invalidated:
            detail = "Banned in Commander."
        if record.get("game_changer") and action != "ban":
            warning = True
            invalidated = False
            detail = "Game Changer designation is separate from a Commander ban."
        return LegalityNotice(
            card=card,
            action=action,
            warning=warning,
            invalidated=invalidated,
            official_source=record.get("official_source"),
            published_at=record.get("published_at"),
            effective_at=record.get("effective_at"),
            first_observed=record.get("first_observed") or _iso(now) or "",
            dates_agree=dates_agree,
            provisional=bool(record.get("provisional")),
            uncertainty_start=record.get("uncertainty_start"),
            uncertainty_end=record.get("uncertainty_end"),
            designation=record.get("designation") or "commander",
            detail=detail,
        )
