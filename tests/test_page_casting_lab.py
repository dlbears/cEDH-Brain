"""Casting lab on the deck screen: seeded estimates, and n/a for restricted sources."""

OPEN_LIST = (
    "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n"
    "1 Sol Ring\n50 Forest\n48 Island\n"
)
RESTRICTED_LIST = (
    "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n"
    "1 Mana Vault\n50 Forest\n48 Island\n"
)


def test_casting_lab_shows_a_seeded_estimate_and_n_a_for_restricted_sources(page):
    page.fill("#source", OPEN_LIST)
    page.click("text=Show statistics")
    page.wait_for_selector("#lab-run")
    page.click("#lab-run")
    page.wait_for_selector("#casting-lab >> text=Keepable after London mulligans")
    text = page.inner_text("#casting-lab")
    assert "estimate" in text.casefold()
    assert "seed 1" in text
    assert "2000 trials" in text
    assert "Turn 1 on the play" in page.inner_text("#sec-mana")
    page.goto(f"{page.base}/#/")
    page.fill("#source", RESTRICTED_LIST)
    page.click("text=Show statistics")
    page.wait_for_selector("#lab-run")
    page.click("#lab-run")
    page.wait_for_selector("#casting-lab .na")
    assert "restricted" in page.inner_text("#casting-lab")
    assert page.errors == []
