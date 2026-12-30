import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from radar import parse_amount, score, screen


def issue(**kw):
    base = {"html_url": "https://github.com/a/b/issues/1", "state": "open",
            "title": "Fix bug", "body": "", "labels": [], "assignees": [],
            "comments": 0}
    base.update(kw)
    return base


def test_amount():
    assert parse_amount("Bounty $1,000") == 1000
    assert parse_amount("reward 250 USDC") == 250
    assert parse_amount("$2k prize") == 2000
    assert parse_amount("no money here") is None
    assert parse_amount("$3") is None  # below floor


def test_screen_keeps_funded():
    keep, _, amt = screen(issue(title="[Bounty $500] Fix parser",
                                labels=[{"name": "bounty"}]), set())
    assert keep and amt == 500


def test_screen_rejects():
    assert not screen(issue(title="Fix bug"), set())[0]  # no money
    assert not screen(issue(title="$100 fix", assignees=[{"login": "x"}]), set())[0]
    assert not screen(issue(title="Proposal: I propose a $100 bounty"), set())[0]
    seen = {"https://github.com/a/b/issues/1"}
    assert not screen(issue(title="$100 bounty algora"), seen)[0]  # duplicate
    assert not screen(issue(title="$100 bounty", pull_request={}), set())[0]


def test_score_orders():
    big_fresh, _ = score(5000, 0, 0)
    small_crowded, _ = score(50, 30, 60)
    assert big_fresh > small_crowded


def test_screen_rejects_live_false_positives_20261230():
    # #1 on the live demo 30/12: a competitor aggregate report whose body
    # mentions $30,800; it is not itself a claimable bounty.
    keep, reason, _ = screen(issue(
        title="Bounty Radar daily report \u2014 2026-12-29",
        body="Top opportunities: ~$30,800 prize pool"), set())
    assert not keep and "aggregate" in reason
    # Title proposals passed because SELF_PROPOSAL only matched "proposal:".
    for title in ("[Bounty Proposal] Keyboard-only navigation",
                  "Bounty proposal \u2014 Ukrainian cart strings",
                  "[BOUNTY][Example] Hindi docs crawler \u2014 US$100 proposal"):
        keep, reason, _ = screen(issue(title=title, body="prize $100"), set())
        assert not keep, title
    # A proposal backed by a real funding platform still passes.
    keep, _, amt = screen(issue(
        title="[Bounty Proposal] Fix parser $500",
        body="Funded via Algora escrow"), set())
    assert keep and amt == 500


def test_render_counts_reconcile_and_reason_honest():
    from radar import render
    keep, reason, amt = screen(issue(title="[bounty] thing $200"), set())
    assert keep and amt == 200 and "no platform signal" in reason
    page = render({"generated_at": "t", "via": "test", "raw_count": 102,
                   "kept_total": 2, "rejected_total": 100,
                   "kept": [], "rejected": [{"title": "x", "url": "https://e",
                                              "reason": "duplicate"}],
                   "errors": []})
    assert "<b>102</b>" in page and "<b>2</b>" in page and "<b>100</b>" in page
    assert "showing first 1" in page
