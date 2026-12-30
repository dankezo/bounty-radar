# Bounty Radar 🛰️

A personal agent that lives on a [Fly.io Sprite](https://fly.io/hackmas/) and
answers one question every scan: **which open GitHub bounties are actually
claimable right now?**

Raw bounty feeds are mostly noise - mirror boards reposting other people's
issues, self-proposals with no confirmed funding, already-assigned work, and
issues with no clear money. Bounty Radar screens that out and ranks the rest.

## How it works

1. **Scan** - queries GitHub search for open bounty issues through the
   Sprites GitHub connector. The credential stays outside the Sprite; the
   agent only calls the connector gateway (`sprite-env connectors list`
   discovers it at runtime, nothing is hard-coded).
2. **Step-0 screen** - rejects, each with a stated reason: mirror/alert
   boards, aggregate/report issues (a daily-report digest is not itself a
   funded bounty), example/demo bounties, pull requests, closed or
   already-assigned issues, no clear money amount, title proposals without
   a funding-platform signal (Algora / Polar / escrow / Opire / Gitcoin /
   IssueHunt / BountySource), other self-proposals without a funding
   signal, duplicates. Counts reconcile on the page:
   scanned = passed + rejected.
3. **Score** - transparent, shown on the page:
   `40·log10(amount USD) − 1.5·comments (cap 30) − 0.4·age days (cap 60)`.
   Liquid money up, competition and staleness down.
4. **Digest page** - ranked table with amount bars and score breakdown,
   rejected list with reasons, one-click rescan. The last good digest is a
   static file, so the page stays up even if a rescan fails.
5. **Automation** - a Sprite cron automation rescans every 6 hours.

Stdlib-only Python, one file (`radar.py`), no dependencies.

## Run

```bash
python3 radar.py scan    # one scan -> digest.json
python3 radar.py serve   # digest page on $PORT (default 8080)
python3 -m pytest tests  # screening/scoring behavior tests
```

Outside a Sprite it falls back to the public GitHub API (unauthenticated).

Built for Fly.io Hack-mas 2026. Demo: https://bounty-radar-calp5.sprites.app
