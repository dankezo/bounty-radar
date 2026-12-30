#!/usr/bin/env python3
"""Bounty Radar - a personal agent living on a Fly.io Sprite.

Scans GitHub for open bounty issues through the Sprites GitHub connector
(the credential stays outside the Sprite; the agent only calls the gateway),
runs a transparent Step-0 screen (no clear money, self-proposals without
confirmed funding, already assigned, duplicates, PRs), scores what survives
by liquid money vs competition vs age, and serves a digest page.

Stdlib only. Modes:
  python3 radar.py scan    # one scan, writes digest.json
  python3 radar.py serve   # HTTP server on $PORT (default 8080)
"""
import html
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIGEST = HERE / "digest.json"
QUERIES = [
    "label:bounty state:open",
    "bounty in:title state:open",
    "algora OR polar.sh bounty state:open",
]
AMOUNT_RE = re.compile(
    r"(?:\$\s?([\d,]+(?:\.\d+)?)\s?([kK])?\b)|(?:([\d,]+(?:\.\d+)?)\s?(?:USD|USDC|dollars)\b)",
    re.I,
)
SELF_PROPOSAL = ("proposal:", "i propose", "bounty request", "requesting a bounty",
                 "suggest a bounty", "please add a bounty")
FUNDING_OK = ("algora", "polar", "funded", "reward:", "bounty:", "prize", "escrow",
              "opire", "gitcoin", "issuehunt", "bountysource")
PLATFORM_OK = ("algora", "polar.sh", "escrow", "opire", "gitcoin", "issuehunt",
               "bountysource")
AGGREGATE = ("daily report", "weekly report", "bounty radar", "top opportunities",
             "open bounty digest", "bounty digest", "radar report")


def gateway_base():
    """GitHub API base: Sprites connector gateway if present, else public API."""
    env = os.environ.get("GITHUB_GATEWAY")
    if env:
        return env.rstrip("/"), "env"
    try:
        out = subprocess.run(["sprite-env", "connectors", "list"],
                             capture_output=True, text=True, timeout=30)
        data = json.loads(out.stdout)
        for conn in data.get("connections", []):
            if conn.get("provider") == "github" and conn.get("gateway_base_url"):
                return conn["gateway_base_url"].rstrip("/"), "sprites-connector"
    except Exception:
        pass
    return "https://api.github.com", "public-api"


def gh_get(base, path):
    req = urllib.request.Request(base + path, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "bounty-radar-sprite",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def parse_amount(text):
    best = None
    for m in AMOUNT_RE.finditer(text or ""):
        raw = m.group(1) or m.group(3)
        if not raw:
            continue
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        if m.group(2):
            val *= 1000
        if 5 <= val <= 200000 and (best is None or val > best):
            best = val
    return best


def screen(issue, seen):
    """Step-0 screen. Returns (keep, reason, amount_usd)."""
    url = issue.get("html_url", "")
    if url in seen:
        return False, "duplicate", None
    if "pull_request" in issue:
        return False, "pull request, not an issue", None
    if issue.get("state") != "open":
        return False, "not open", None
    if issue.get("assignees"):
        return False, "already assigned", None
    title = issue.get("title", "")
    body = (issue.get("body") or "")[:4000]
    repo = issue.get("repository_url", "").split("/repos/")[-1].lower()
    if any(k in repo for k in ("bounty-board", "bounty-plaza", "bountyscout",
                               "bounty-board", "bounty-alert", "bounty-scout")) \
            or title.lower().startswith(("🎯 bounty alert", "bounty alert")):
        return False, "mirror/alert board, not the funded issue itself", None
    low_title = title.lower()
    if any(k in low_title for k in AGGREGATE):
        return False, "aggregate/report issue, not a funded bounty itself", None
    if "[example]" in low_title or "example bounty" in low_title:
        return False, "example/demo bounty, not claimable", None
    amount = parse_amount(title) or parse_amount(body)
    labels = [l.get("name", "").lower() for l in issue.get("labels", [])]
    if amount is None:
        return False, "no clear money amount", None
    text = (title + "\n" + body).lower()
    funded = "bounty" in labels or any(k in text for k in FUNDING_OK)
    platform = any(k in text for k in PLATFORM_OK)
    if "proposal" in low_title and not platform:
        return False, "self-proposal, funding not confirmed", amount
    if any(k in text for k in SELF_PROPOSAL) and not funded:
        return False, "self-proposal, funding not confirmed", amount
    if not funded and amount < 25:
        return False, "tiny amount, no funding platform signal", amount
    if not funded:
        return True, "amount stated, no platform signal - verify before claiming", amount
    return True, "funded signal: " + ("label:bounty" if "bounty" in labels else "platform/keyword"), amount


def score(amount, comments, age_days):
    money = 40 * math.log10(max(amount, 1))
    competition = min(comments, 30) * 1.5
    age = min(age_days, 60) * 0.4
    return round(money - competition - age, 1), {
        "money": round(money, 1), "competition": round(-competition, 1),
        "age": round(-age, 1)}


def scan():
    base, via = gateway_base()
    now = datetime.now(timezone.utc)
    seen, kept, rejected, errors = set(), [], [], []
    raw = 0
    for q in QUERIES:
        path = "/search/issues?" + urllib.parse.urlencode(
            {"q": q, "sort": "created", "order": "desc", "per_page": 40})
        try:
            items = gh_get(base, path).get("items", [])
        except Exception as exc:  # keep last good digest on failure
            errors.append(f"{q}: {exc}")
            continue
        raw += len(items)
        for issue in items:
            keep, reason, amount = screen(issue, seen)
            seen.add(issue.get("html_url", ""))
            repo = issue.get("repository_url", "").split("/repos/")[-1]
            created = issue.get("created_at", "")
            try:
                age_days = (now - datetime.fromisoformat(
                    created.replace("Z", "+00:00"))).days
            except Exception:
                age_days = 0
            row = {"title": issue.get("title", ""), "url": issue.get("html_url", ""),
                   "repo": repo, "amount_usd": amount,
                   "comments": issue.get("comments", 0),
                   "age_days": age_days, "created_at": created, "reason": reason}
            if keep:
                row["score"], row["score_parts"] = score(
                    amount, row["comments"], age_days)
                kept.append(row)
            else:
                rejected.append(row)
    kept.sort(key=lambda r: -r["score"])
    digest = {"generated_at": now.isoformat(), "via": via, "queries": QUERIES,
              "raw_count": raw, "kept_total": len(kept),
              "rejected_total": len(rejected),
              "kept": kept[:25], "rejected": rejected[:40],
              "errors": errors}
    if kept or not DIGEST.exists():
        DIGEST.write_text(json.dumps(digest, indent=1))
    return digest


def load_digest():
    if DIGEST.exists():
        try:
            return json.loads(DIGEST.read_text())
        except Exception:
            pass
    return {"generated_at": None, "via": "-", "raw_count": 0,
            "kept": [], "rejected": [], "errors": []}


def render(d):
    kept, rejected = d.get("kept", []), d.get("rejected", [])
    kept_total = d.get("kept_total", len(kept))
    rejected_total = d.get("rejected_total", len(rejected))
    max_amt = max([r["amount_usd"] or 0 for r in kept] + [1])
    rows = ""
    for i, r in enumerate(kept, 1):
        pct = max(4, round(100 * (r["amount_usd"] or 0) / max_amt))
        p = r.get("score_parts", {})
        rows += f"""<tr><td class=n>{i}</td>
<td><a href="{html.escape(r['url'])}">{html.escape(r['title'])}</a>
<div class=repo>{html.escape(r['repo'])} · {r['age_days']}d old · {r['comments']} comments</div>
<div class=bar><span style="width:{pct}%"></span></div></td>
<td class=amt>${r['amount_usd']:,.0f}</td>
<td class=score>{r['score']}<div class=parts>money {p.get('money','')} · rivals {p.get('competition','')} · age {p.get('age','')}</div></td></tr>"""
    rej = "".join(
        f"<li><a href=\"{html.escape(r['url'])}\">{html.escape(r['title'])}</a> "
        f"<span class=why>{html.escape(r['reason'])}</span></li>" for r in rejected[:20])
    total = sum(r["amount_usd"] or 0 for r in kept)
    gen = d.get("generated_at") or "never"
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Bounty Radar — Fly.io Hack-mas</title><style>
body{{font-family:ui-sans-serif,system-ui;margin:0;background:#0b1020;color:#e8ecf8}}
main{{max-width:980px;margin:0 auto;padding:32px 20px 64px}}
h1{{font-size:2.2rem;margin:0}} .sub{{color:#9aa7c7;margin:8px 0 24px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:24px}}
.stat{{background:#141b33;border:1px solid #24305a;border-radius:12px;padding:14px}}
.stat b{{font-size:1.5rem;display:block}} .stat span{{color:#9aa7c7;font-size:.85rem}}
table{{width:100%;border-collapse:collapse;background:#111830;border-radius:12px;overflow:hidden}}
td{{padding:12px;border-top:1px solid #1e2a4d;vertical-align:top}}
a{{color:#8fd0ff;text-decoration:none}} a:hover{{text-decoration:underline}}
.n{{color:#9aa7c7;width:28px}} .amt{{font-weight:700;white-space:nowrap}}
.score{{font-weight:700;white-space:nowrap}} .parts,.repo{{color:#9aa7c7;font-size:.8rem;font-weight:400}}
.bar{{height:6px;background:#1e2a4d;border-radius:3px;margin-top:8px;max-width:420px}}
.bar span{{display:block;height:100%;background:#4ade80;border-radius:3px}}
button{{background:#4ade80;border:0;padding:10px 18px;border-radius:8px;font-weight:700;cursor:pointer}}
details{{margin-top:28px;color:#c6cee6}} .why{{color:#f0a35e;font-size:.85rem}}
code{{background:#1e2a4d;padding:2px 6px;border-radius:4px;overflow-wrap:anywhere}}
@media (max-width:640px){{main{{padding:24px 14px 48px}}td{{padding:10px 8px}}
.score{{white-space:normal}}.parts{{display:block;overflow-wrap:anywhere}}
.repo{{overflow-wrap:anywhere}}}}
</style></head><body><main>
<h1>🛰️ Bounty Radar</h1>
<p class=sub>A personal agent living on a Fly.io Sprite. It scans GitHub bounty
issues through the Sprites GitHub connector (credentials never enter the Sprite),
screens out spam and unfunded self-proposals, and ranks what is actually claimable.</p>
<div class=stats>
<div class=stat><b>{d.get('raw_count',0)}</b><span>issues scanned</span></div>
<div class=stat><b>{kept_total}</b><span>passed Step-0 screen</span></div>
<div class=stat><b>${total:,.0f}</b><span>liquid money on the board</span></div>
<div class=stat><b>{rejected_total}</b><span>rejected with reasons</span></div>
</div>
<p>Score = <code>40·log10(amount USD) − 1.5·comments (cap 30) − 0.4·age days (cap 60)</code>
· last scan {html.escape(str(gen))} via {html.escape(str(d.get('via')))}</p>
<form method=post action=/run><button>↻ Run scan now</button></form><br>
<table>{rows or '<tr><td>No digest yet — run a scan.</td></tr>'}</table>
<details><summary>Rejected by Step-0 screen ({rejected_total}) — every rejection has a reason, showing first {min(len(rejected), 20)}</summary>
<ul>{rej}</ul></details>
<p class=sub>Built for Fly.io Hack-mas 2026 · agent + digest run on the Sprite ·
static digest stays up even if a rescan fails.</p>
</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/digest.json":
            body = json.dumps(load_digest()).encode()
            ctype = "application/json"
        elif self.path == "/health":
            body, ctype = b"ok", "text/plain"
        else:
            body, ctype = render(load_digest()).encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/run":
            try:
                scan()
            except Exception:
                pass  # static fallback digest remains
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "scan":
        d = scan()
        print(json.dumps({k: d[k] for k in ("generated_at", "via", "raw_count", "errors")}))
        print(f"kept={d['kept_total']} rejected={d['rejected_total']} "
              f"(shown kept={len(d['kept'])} rejected={len(d['rejected'])})")
        for r in d["kept"][:10]:
            print(r["score"], f"${r['amount_usd']:,.0f}", r["repo"], r["title"][:80])
    else:
        port = int(os.environ.get("PORT", "8080"))
        if not DIGEST.exists():
            threading.Thread(target=lambda: scan(), daemon=True).start()
        print(f"bounty-radar serving on :{port}", flush=True)
        ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
