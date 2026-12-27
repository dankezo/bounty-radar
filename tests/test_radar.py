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
