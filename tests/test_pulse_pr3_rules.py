"""PR 3 rules and legality watch: mocked clocks, synthetic documents, no network."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from cedh_brain.pulse.rules import (
    Announcement,
    Download,
    InteractionLine,
    RedirectRejected,
    RulesWatch,
    TruncatedRules,
    diff_rules,
    parse_rules_text,
    validate_redirect_url,
)

FIXTURES = Path(__file__).parent / "fixtures" / "pulse" / "pr3"
COMPLETE = (FIXTURES / "comprehensive-complete.txt").read_text(encoding="utf-8")
RENUMBERED = (FIXTURES / "comprehensive-renumbered.txt").read_text(encoding="utf-8")
SEMANTIC = (FIXTURES / "comprehensive-semantic.txt").read_text(encoding="utf-8")
TRUNCATED = (FIXTURES / "comprehensive-truncated.txt").read_text(encoding="utf-8")
WIZARDS_TXT = "https://media.wizards.com/2026/downloads/MagicCompRules.txt"


class FakeClock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now = self.now + timedelta(**delta)


def watch(tmp_path, clock=None, download=None) -> RulesWatch:
    clock = clock or FakeClock(datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc))
    return RulesWatch(tmp_path, clock=clock, download=download, min_rules=3)


def download_of(text: str, *, content_type="text/plain; charset=utf-8", final_url=WIZARDS_TXT, length=None) -> Download:
    body = text.encode("utf-8")
    return Download(body=body, final_url=final_url, content_type=content_type, content_length=len(body) if length is None else length)


def test_a_complete_rules_download_replaces_the_staged_copy(tmp_path):
    rules = watch(tmp_path, download=lambda url, headers: download_of(COMPLETE))
    status = rules.refresh_rules()
    assert status.stale is False
    assert status.effective == "November 6, 2026"
    assert status.rule_count == 5
    assert rules.current_rules_text() == COMPLETE


def test_truncated_txt_is_rejected_and_the_active_revision_stays(tmp_path):
    rules = watch(tmp_path)
    rules.seed_rules(COMPLETE)
    before = rules.current_rules_text()
    rules.download = lambda url, headers: download_of(TRUNCATED)
    with pytest.raises(TruncatedRules, match="truncated|glossary|too few"):
        rules.refresh_rules()
    assert rules.current_rules_text() == before
    assert rules.status().effective == "November 6, 2026"
    assert not (tmp_path / "rules" / "comprehensive-rules.staging.txt").exists()


def test_short_content_length_is_rejected_as_truncated(tmp_path):
    rules = watch(tmp_path)
    rules.seed_rules(COMPLETE)
    rules.download = lambda url, headers: download_of(COMPLETE, length=len(COMPLETE.encode()) + 40)
    with pytest.raises(TruncatedRules, match="Content-Length"):
        rules.refresh_rules()
    assert rules.current_rules_text() == COMPLETE


def test_html_and_missing_effective_heading_are_rejected(tmp_path):
    rules = watch(tmp_path)
    rules.seed_rules(COMPLETE)
    rules.download = lambda url, headers: download_of("<html>nope</html>", content_type="text/html")
    with pytest.raises(TruncatedRules):
        rules.refresh_rules()
    bare = "100.1. These Magic rules apply to any Magic game.\nGlossary\nCredits\n"
    rules.download = lambda url, headers: download_of(bare)
    with pytest.raises(TruncatedRules, match="effective-date"):
        rules.refresh_rules()
    assert rules.current_rules_text() == COMPLETE


def test_a_failed_redirect_keeps_the_dated_copy_and_marks_stale(tmp_path):
    def boom(url, headers):
        raise RedirectRejected("Comprehensive Rules redirect failed")

    rules = watch(tmp_path, download=boom)
    rules.seed_rules(COMPLETE)
    status = rules.refresh_rules()
    assert status.stale is True
    assert rules.current_rules_text() == COMPLETE
    assert status.effective == "November 6, 2026"


def test_only_https_wizards_document_hosts_are_accepted():
    validate_redirect_url(WIZARDS_TXT, document=True)
    with pytest.raises(RedirectRejected, match="HTTPS"):
        validate_redirect_url("http://media.wizards.com/rules.txt", document=True)
    with pytest.raises(RedirectRejected, match="not allowed"):
        validate_redirect_url("https://example.test/rules.txt", document=True)


def test_a_renumber_alone_creates_no_false_broken_line_alert(tmp_path):
    rules = watch(tmp_path)
    rules.seed_rules(COMPLETE)
    rules.accept_rules_download(download_of(RENUMBERED))
    diff = rules.latest_diff()
    assert diff is not None
    assert diff.only_renumbered
    assert [(item.old_number, item.new_number) for item in diff.renumbered] == [("704.5k", "704.5m")]
    alerts = rules.alerts_for_lines(
        [InteractionLine("world-rule", prerequisites=("704.5k", "world"), cards=("Worldspine Wurm",))]
    )
    assert alerts == ()
    assert all(alert.kind != "broken" for alert in alerts)


def test_a_semantic_rules_edit_flags_the_old_and_new_clause(tmp_path):
    rules = watch(tmp_path)
    rules.seed_rules(COMPLETE)
    rules.accept_rules_download(download_of(SEMANTIC))
    alerts = rules.alerts_for_lines([InteractionLine("world-rule", prerequisites=("704.5k",))])
    assert len(alerts) == 1
    assert alerts[0].kind == "possibly_affected"
    assert "shortest amount of time" in alerts[0].old_clause
    assert "all world permanents" in alerts[0].new_clause
    assert "not a judge ruling" in alerts[0].reason


def test_future_ban_warns_without_premature_invalidation_and_applies_on_time(tmp_path):
    clock = FakeClock(datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc))
    rules = watch(tmp_path, clock=clock)
    announcement = Announcement(
        source_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
        text="Mana Crypt is banned in Commander effective December 14, 2026.",
        published_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        cards=("Mana Crypt",),
        kind="ban",
        official_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
        effective_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
    )
    notices = rules.observe_announcement(announcement, cards=("Mana Crypt",))
    assert notices[0].warning is True
    assert notices[0].invalidated is False
    assert rules.list_invalidated(["Mana Crypt", "Sol Ring"]) is False
    assert rules.warnings_for_list(["Mana Crypt"])[0].detail.startswith("Future Commander ban")

    clock.now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    applied = rules.apply_due_dates()
    assert applied and applied[0].invalidated is True
    assert rules.list_invalidated(["Mana Crypt"]) is True
    later = rules.legality("Mana Crypt")
    assert later is not None and later.invalidated is True


def test_an_unban_with_no_later_events_shows_unavailable(tmp_path):
    clock = FakeClock(datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc))
    rules = watch(tmp_path, clock=clock)
    rules.observe_announcement(
        Announcement(
            source_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
            text="Griselbrand is unbanned in Commander effective December 14, 2026.",
            published_at=datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc),
            cards=("Griselbrand",),
            kind="unban",
            official_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
            effective_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
        ),
        cards=("Griselbrand",),
    )
    coverage = rules.coverage_after_change(
        "Griselbrand",
        [datetime(2026, 12, 12, tzinfo=timezone.utc), datetime(2026, 12, 13, tzinfo=timezone.utc)],
    )
    assert coverage.status == "unavailable"
    assert "no eligible post-change coverage" in coverage.reason
    later = rules.coverage_after_change("Griselbrand", [datetime(2026, 12, 15, tzinfo=timezone.utc)])
    assert later.status == "covered"


def test_a_missing_effective_date_is_provisional_and_does_not_backdate(tmp_path):
    clock = FakeClock(datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc))
    rules = watch(tmp_path, clock=clock)
    rules._record_check()
    clock.advance(hours=48)
    rules._record_check()
    notice = rules.observe_announcement(
        Announcement(
            source_url="https://bsky.app/profile/magic.wizards.com",
            text="A Commander ban was announced.",
            published_at=None,
            cards=("Mystery Card",),
            kind="ban",
            official_url="https://magic.wizards.com/en/banned-restricted-list",
            effective_at=None,
        ),
        cards=("Mystery Card",),
    )[0]
    assert notice.provisional is True
    assert notice.first_observed.startswith("2026-12-14")
    assert notice.published_at is None
    start, end = rules.last_two_checks()
    assert start is not None and end is not None
    assert rules.comparisons_allowed(start - timedelta(days=3), start - timedelta(days=1)) is True
    assert rules.comparisons_allowed(start, end) is False


def test_game_changer_and_companion_stay_separate_from_a_commander_ban(tmp_path):
    rules = watch(tmp_path)
    notice = rules.observe_announcement(
        Announcement(
            source_url="https://magic.wizards.com/en/banned-restricted-list",
            text="Rhystic Study is a Game Changer.",
            published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            cards=("Rhystic Study",),
            kind="game_changer",
            official_url="https://magic.wizards.com/en/banned-restricted-list",
        ),
        cards=("Rhystic Study",),
    )[0]
    assert notice.designation == "game_changer"
    assert notice.invalidated is False
    rules.observe_scryfall("Lurrus of the Dream-Den", "legal", companion_restricted=True, other_format_status="banned")
    stored = rules._state["legality"]["Lurrus of the Dream-Den"]
    assert stored["companion_restricted"] is True
    assert stored["other_format_status"] == "banned"
    assert rules.list_invalidated(["Lurrus of the Dream-Den"]) is False


def test_official_links_are_retained_and_the_wizards_list_is_linked_not_crawled(tmp_path):
    rules = watch(tmp_path)
    rules.observe_announcement(
        Announcement(
            source_url="at://magic",
            text="See the announcement.",
            published_at=None,
            kind="lead",
            official_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
        ),
        cards=(),
    )
    links = rules.official_links()
    assert "https://magic.wizards.com/en/banned-restricted-list" in links
    assert any(link.endswith("december-14-2026") for link in links)


def test_announcement_refresh_reads_public_posts_once(tmp_path):
    payload = {
        "feed": [
            {
                "post": {
                    "uri": "at://did:plc:magic/app.bsky.feed.post/1",
                    "record": {
                        "text": "Commander banned and restricted update.",
                        "createdAt": "2026-12-14T15:00:00.000Z",
                        "facets": [
                            {
                                "features": [
                                    {
                                        "uri": "https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026"
                                    }
                                ]
                            }
                        ],
                    },
                }
            }
        ]
    }
    calls = []

    def fetch(url, headers, body=None):
        calls.append((url, headers))
        import json

        return json.dumps(payload).encode()

    rules = RulesWatch(tmp_path, clock=FakeClock(datetime(2026, 12, 14, tzinfo=timezone.utc)), fetch=fetch)
    found = rules.refresh_announcements()
    assert len(found) == 1
    assert found[0].official_url.endswith("december-14-2026")
    assert "public.api.bsky.app" in calls[0][0]
    assert calls[0][1]["User-Agent"].startswith("cedh-brain/")
    assert calls[0][1]["Accept"] == "application/json"


def test_diff_treats_whitespace_as_the_same_rule_text():
    previous = parse_rules_text(COMPLETE)
    spaced = COMPLETE.replace("These Magic rules apply", "These  Magic   rules apply")
    diff = diff_rules(previous, parse_rules_text(spaced))
    assert diff.semantic == ()
    assert diff.renumbered == ()
