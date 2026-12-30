"""
News alerts: posts new FinancialJuice headlines and new Trump Truth Social posts to Discord.

    python news_alerts.py            check now, post what's new
    python news_alerts.py --dry-run  check now, print the newest few (nothing posted or saved)

Each source posts to its own Discord channel through its own webhook (GitHub secrets):
  DISCORD_WEBHOOK_NEWS    FinancialJuice headlines
  DISCORD_WEBHOOK_TRUMP   Trump's Truth Social posts
A source with no webhook is checked and printed only.

Other settings (environment variables):
  DISCORD_SILENT=0        turn off silent posts (on by default, like the other bots)
  TRUMP_REPOSTS=1         also post his reposts (off by default; most repeat his own posts)

Where the news comes from, free and with no API key:
  FinancialJuice's own public RSS feed (newest 100 headlines; headline and link only).
  Trump's Truth (trumpstruth.org), a public archive whose RSS feed checks Truth Social every few minutes.

Each item posts once; the IDs already posted are kept in STATE_FILE. The very first check of a
source only saves what's there now and posts nothing, so the channel doesn't fill with old news.
"""

import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from zoneinfo import ZoneInfo

import requests

SILENT = os.environ.get("DISCORD_SILENT", "1") != "0"
TRUMP_REPOSTS = os.environ.get("TRUMP_REPOSTS", "0") == "1"
STATE_DIR = os.environ.get("NEWS_STATE_DIR", ".news-state")
STATE_FILE = os.path.join(STATE_DIR, "seen.json")
KEEP_DAYS = 7
# Never post anything older than this, even if it looks new (for example after the saved list is lost).
MAX_AGE = timedelta(hours=3)
NY = ZoneInfo("America/New_York")
DISCORD_LIMIT = 2000
TRUMP_CHARS = 300
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; news-alerts RSS reader)",
           "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8"}

SOURCES = {
    "fj": {
        "url": "https://www.financialjuice.com/feed.ashx?xy=rss",
        "webhook_env": "DISCORD_WEBHOOK_NEWS",
        "name": os.environ.get("NEWS_BOT_NAME", "FinancialJuice News"),
    },
    "trump": {
        "url": "https://www.trumpstruth.org/feed?limit=50",
        "webhook_env": "DISCORD_WEBHOOK_TRUMP",
        "name": os.environ.get("TRUMP_BOT_NAME", "Trump Truth Posts"),
    },
}

# Words that often move markets. A post with one of them gets a ⚠ in front.
MARKET_WORDS = [
    "fed", "fomc", "powell", "rate cut", "rate hike", "rates", "interest rate", "cpi", "ppi", "inflation",
    "jobs", "payrolls", "nfp", "unemployment", "gdp", "pce", "tariff", "tariffs", "trade deal", "sanctions",
    "china", "oil", "opec", "treasury", "yields", "recession", "default", "shutdown", "stock market",
    "stocks", "s&p", "nasdaq", "dow", "missile", "strike", "attack", "war", "ceasefire", "emergency",
]
_WORD_RE = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(w) for w in MARKET_WORDS) + r")(?![a-z0-9])")


def is_market_mover(text):
    return _WORD_RE.search(text.lower()) is not None


# ---------------------------------------------------------------- reading the feeds
NS = {"truth": "https://truthsocial.com/ns", "archive": "https://www.trumpstruth.org/rss-extensions"}


def _t(el, path):
    x = el.find(path, NS)
    return (x.text or "").strip() if x is not None else ""


def _when(s):
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def html_to_text(html):
    """Plain text from a post's HTML: line breaks kept, tags and hidden link parts dropped."""
    s = re.sub(r'<span class="invisible">.*?</span>', "", html, flags=re.S)
    s = re.sub(r"<br\s*/?>|</p>\s*<p>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = unescape(s)
    return "\n".join(" ".join(line.split()) for line in s.splitlines()).strip()


def parse_fj(xml_text):
    """[{id, when, text, link}] newest first, from FinancialJuice's RSS."""
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        title = unescape(_t(it, "title"))
        title = re.sub(r"^FinancialJuice:\s*", "", title).strip()
        link = _t(it, "link").split("?")[0]
        gid = _t(it, "guid") or link
        if title and gid:
            out.append({"id": f"fj:{gid}", "when": _when(_t(it, "pubDate")), "text": title, "link": link})
    return out


def parse_trump(xml_text):
    """[{id, when, text, link, kind, media}] newest first, from the Trump's Truth RSS."""
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        kind = _t(it, "archive:postType") or "original"
        original = _t(it, "truth:originalUrl") or _t(it, "link")
        gid = _t(it, "truth:originalId") or _t(it, "guid")
        body = html_to_text(_t(it, "description"))
        body = re.sub(r"\n?View (image|video)\s*$", "", body).strip()
        media = None
        m = it.find("{http://search.yahoo.com/mrss/}content")
        if m is not None:
            media = m.get("medium")
        if gid:
            out.append({"id": f"trump:{gid}", "when": _when(_t(it, "pubDate")), "text": body,
                        "link": original, "kind": kind, "media": media})
    return out


def fetch(url, session=requests):
    r = session.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


# ---------------------------------------------------------------- writing the posts
def clock(when):
    if not when:
        return ""
    return when.astimezone(NY).strftime("%-I:%M %p")


def fj_block(item):
    flag = "⚠ " if is_market_mover(item["text"]) else ""
    return f"{flag}📰 **{clock(item['when'])}** {item['text']}  [open]({item['link']})"


def trump_block(item):
    text = item["text"]
    if not text:
        text = {"image": "He posted a picture.", "video": "He posted a video."}.get(item.get("media"), "He posted.")
    if len(text) > TRUMP_CHARS:
        text = text[:TRUMP_CHARS].rsplit(" ", 1)[0] + "…"
    flag = "⚠ " if is_market_mover(item["text"]) else ""
    head = "Trump shared a post" if item.get("kind") == "repost" else "Trump posted"
    return f"{flag}🇺🇸 **{head}** · {clock(item['when'])}\n{text}\n[Read it on Truth Social](<{item['link']}>)"


def messages(blocks, sep):
    """Join blocks into as few posts as Discord's 2,000-character cap allows."""
    out, cur = [], ""
    for b in blocks:
        b = b[:DISCORD_LIMIT]
        if cur and len(cur) + len(sep) + len(b) > DISCORD_LIMIT:
            out.append(cur)
            cur = b
        else:
            cur = f"{cur}{sep}{b}" if cur else b
    return out + ([cur] if cur else [])


def build(source, items):
    """Discord posts for new items, oldest first."""
    items = sorted(items, key=lambda i: i["when"] or datetime.min.replace(tzinfo=timezone.utc))
    if source == "fj":
        return messages([fj_block(i) for i in items], "\n")
    return messages([trump_block(i) for i in items], "\n\n")


def post(webhook, name, text, session=requests):
    payload = {"content": text, "username": name, "allowed_mentions": {"parse": []},
               # 4 = no link preview; 4096 = silent message, no push or sound
               "flags": 4 | (4096 if SILENT else 0)}
    r = session.post(webhook, json=payload, timeout=20)
    r.raise_for_status()


# ---------------------------------------------------------------- state
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state, now):
    cut = (now - timedelta(days=KEEP_DAYS)).isoformat()
    state = {src: {k: v for k, v in seen.items() if v >= cut} for src, seen in state.items()}
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1)


# ---------------------------------------------------------------- one check
PARSERS = {"fj": parse_fj, "trump": parse_trump}


def check_source(source, state, now, dry_run=False, session=requests):
    cfg = SOURCES[source]
    webhook = os.environ.get(cfg["webhook_env"], "")
    items = PARSERS[source](fetch(cfg["url"], session))
    if source == "trump" and not TRUMP_REPOSTS:
        items = [i for i in items if i.get("kind") != "repost"]
    newest = items[0]["when"] if items else None
    print(f"{cfg['name']}: {len(items)} items read, newest {newest}")

    if dry_run:
        for text in build(source, items[:3]):
            print("---\n" + text + "\n---")
        return 0
    if not webhook:
        print(f"  No {cfg['webhook_env']} set; checked only.")
        return 0

    seen = state.get(source)
    if seen is None:
        # first check: remember what's there now, post nothing
        state[source] = {i["id"]: now.isoformat() for i in items}
        print(f"  First check: saved {len(items)} current items, posted none.")
        return 0
    fresh = [i for i in items if i["id"] not in seen and (i["when"] is None or now - i["when"] <= MAX_AGE)]
    for text in build(source, fresh):
        post(webhook, cfg["name"], text, session)
    for i in items:  # everything read now counts as seen, posted or too old
        seen.setdefault(i["id"], now.isoformat())
    print(f"  New posts: {len(fresh)}")
    return len(fresh)


def run(dry_run=False, session=requests, now=None):
    now = now or datetime.now(timezone.utc)
    state = load_state()
    total, failed = 0, []
    for source in SOURCES:
        try:
            total += check_source(source, state, now, dry_run, session)
        except Exception as e:  # one source failing shouldn't stop the other
            print(f"{SOURCES[source]['name']}: couldn't check ({type(e).__name__}: {e})")
            failed.append(source)
    if not dry_run:
        save_state(state, now)
    print(f"New posts this check: {total}")
    if len(failed) == len(SOURCES):
        sys.exit(1)
    return total


if __name__ == "__main__":
    run(dry_run="--dry-run" in sys.argv)
