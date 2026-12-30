"""
YouTube live alert: posts once to Discord when one of a channel's chosen streams goes live.

    python stream_alerts.py            check now, post new live streams
    python stream_alerts.py --dry-run  check now, print only (nothing posted or saved)

Settings (environment variables):
  YT_CHANNEL                 channel handles or URLs, comma separated
                             (default @forextrading-2023,@fxtrading2023)
  DISCORD_WEBHOOK_YT_LIVE    the Discord channel's webhook (GitHub secret)
  DISCORD_SILENT=0           turn off silent posts (on by default, like the other bots)

How it checks, free and with no API key: it reads the channel's Live tab on youtube.com, picks
the streams it marks live, and sorts each by its title into a kind (see KINDS). When the tab
doesn't say, it asks the video's own page. Each stream posts once; the IDs already posted are
kept in STATE_FILE.
"""

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from html import unescape

import requests

CHANNELS = [c.strip() for c in os.environ.get("YT_CHANNEL", "@forextrading-2023,@fxtrading2023").split(",")
            if c.strip()]
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_YT_LIVE", "")
SILENT = os.environ.get("DISCORD_SILENT", "1") != "0"
# The YouTube preview card under each link: on unless the repository variable SHOW_PREVIEW is 0.
PREVIEW = os.environ.get("SHOW_PREVIEW", "1") != "0"
# The name the posts show in Discord; the picture comes from the webhook itself.
BOT_NAME = os.environ.get("BOT_NAME", "Bookmap Stream Alert")
STATE_DIR = os.environ.get("YT_STATE_DIR", ".yt-state")
STATE_FILE = os.path.join(STATE_DIR, "posted.json")
KEEP_DAYS = 14
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36",
           "Accept-Language": "en-US,en;q=0.9"}
COOKIES = {"CONSENT": "YES+1", "SOCS": "CAI"}  # skips the cookie page some regions get

# First match wins. Each kind: (label for the post, test on the lower-case title).
# Built from the channel's real titles (Dec 23):
#   "NQ Footprint Live Trading #OrderFlow Nasdaq Futures M1/5 For Scalpers"     -> footprint
#   "ES Footprint Live Trading #OrderFlow S&P 500 Futures M1/5 For Scalpers"    -> es_footprint (added Dec 29)
#   "Gold Footprint Live Trading  XAUUSD Futures (GC) M1/5 For Scalpers"        -> gold_footprint
#   "NQ & ES BOOKMAP LIVE | Nasdaq Futures | S&P 500 Futures | NQ/ES Futures"   -> nq_es
#   "NQ Bookmap Live | NQ Futures | NASDAQ Futures | Liquidity | Heatmap"       -> nq
#   "ES Heatmap Live | ES Futures | S&P 500 Futures| Liquidity | Heatmap"       -> es
#   "BOOKMAP LIVE | GOLD FUTURES | GC  - XAUUSD | Liquidity | Heatmap"          -> gold
# Not alerted (gamma or order-flow feeds): "ES/SPX Live Trading Feed | ... Gamma (GEX)",
#   "NQ/NDX Live Trading Feed | ... Gamma (GEX)", "XAUUSD LIVE TRADING: Order Flow ...",
#   "Real-Time Gamma Exposure Analysis — Trade ES/NQ/Gold All in One".


def _has(t, word):
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", t) is not None


def _gold(t):
    return _has(t, "gold") or _has(t, "xauusd") or _has(t, "gc")


def _map(t):  # the Bookmap / heatmap streams
    return "bookmap" in t or "heatmap" in t


KINDS = [
    ("gold_footprint", "Gold Footprint", lambda t: "footprint" in t and _gold(t)),
    ("es_footprint", "ES Footprint", lambda t: "footprint" in t and _has(t, "es") and not _has(t, "nq")),
    ("footprint", "NQ Footprint", lambda t: "footprint" in t),
    ("nq_es", "NQ + ES", lambda t: _map(t) and _has(t, "nq") and _has(t, "es")),
    ("gold", "Gold", lambda t: _map(t) and _gold(t)),
    ("nq", "NQ", lambda t: _map(t) and _has(t, "nq")),
    ("es", "ES", lambda t: _map(t) and _has(t, "es")),
]


def kind_of(title):
    """(key, label) for a stream title, or None when it isn't one of the alerted kinds."""
    t = " ".join(title.lower().split())
    for key, label, test in KINDS:
        if test(t):
            return key, label
    return None


# ---------------------------------------------------------------- reading YouTube
def channel_url(ch):
    ch = ch.split("?")[0].rstrip("/")
    if ch.startswith("http"):
        return ch
    if ch.startswith("UC") and len(ch) == 24:
        return f"https://www.youtube.com/channel/{ch}"
    return f"https://www.youtube.com/{ch if ch.startswith('@') else '@' + ch}"


def initial_data(html):
    m = re.search(r"(?:var ytInitialData|window\[\"ytInitialData\"\])\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    return json.loads(m.group(1)) if m else {}


def _text(x):
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        if "simpleText" in x:
            return x["simpleText"]
        if "runs" in x:
            return "".join(r.get("text", "") for r in x["runs"])
        if "content" in x:
            return x["content"]
    return ""


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def streams_on_page(data):
    """[(video_id, title, live_flag)] from the Live tab, in page order. live_flag is True when the
    page marks the stream live now, False when it's a past or upcoming one, None if it can't tell."""
    out, seen = [], set()
    for node in _walk(data):
        if "videoRenderer" in node:
            v = node["videoRenderer"]
            vid, title = v.get("videoId"), _text(v.get("title"))
            blob = json.dumps({k: v.get(k) for k in ("thumbnailOverlays", "badges", "upcomingEventData")})
            views = _text(v.get("viewCountText")) + " " + _text(v.get("shortViewCountText"))
            if "upcomingEventData" in v and v["upcomingEventData"]:
                live = False
            elif '"LIVE"' in blob or "LIVE_NOW" in blob or "watching" in views:
                live = True
            elif v.get("lengthText") or v.get("publishedTimeText"):
                live = False
            else:
                live = None
        elif "lockupViewModel" in node:
            v = node["lockupViewModel"]
            vid = v.get("contentId")
            meta = v.get("metadata", {}).get("lockupMetadataViewModel", {})
            title = _text(meta.get("title"))
            blob = json.dumps(v)
            live = True if ('"BADGE_LIVE' in blob or '"THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE' in blob) else None
        else:
            continue
        if vid and title and vid not in seen:
            seen.add(vid)
            out.append((vid, unescape(title), live))
    return out


def video_is_live(vid, session=requests):
    """Ask the video's own page. Returns (is_live, title)."""
    r = session.get(f"https://www.youtube.com/watch?v={vid}", headers=HEADERS, cookies=COOKIES, timeout=20)
    r.raise_for_status()
    html = r.text
    # YouTube often shows automated readers a "sign in to confirm you're not a bot" page with no
    # player data (no isLiveNow). That page still has the video's view counter, which says
    # "watching now" and "isLive":true while the stream is on air, and nothing like it once it's over.
    i = html.find(f'"videoDetails":{{"videoId":"{vid}"')
    details = html[i:i + 4000] if i >= 0 else ""
    j = html.find('"videoViewCountRenderer":{')
    counter = html[j:j + 600] if j >= 0 else ""
    live = ('"isLiveNow":true' in html or '"isLive":true' in details
            or ('"isLive":true' in counter and "watching now" in counter))
    live = live and '"isUpcoming":true' not in details
    m = re.search(r'"videoDetails":\{"videoId":"[^"]+","title":"((?:[^"\\]|\\.)*)"', html)
    title = json.loads(f'"{m.group(1)}"') if m else ""
    return live, title


def find_live(session=requests, limit=40, known=()):
    """[(video_id, title, (kind_key, kind_label))] for the alerted kinds that are live now, across
    every channel in CHANNELS. A stream not posted yet (not in `known`) is always checked on its own
    video page first, so nothing upcoming or already over gets posted. Streams already posted
    aren't opened again."""
    found, seen_ids, read = [], set(), 0
    for ch in CHANNELS:
        try:
            r = session.get(channel_url(ch) + "/streams", headers=HEADERS, cookies=COOKIES, timeout=20)
            r.raise_for_status()
            items = streams_on_page(initial_data(r.text))[:limit]
        except Exception as e:
            print(f"  couldn't read {ch}'s Live tab ({type(e).__name__}); the next check tries again")
            continue
        if items:
            read += 1
        for it in items:
            if it[0] not in seen_ids:
                seen_ids.add(it[0])
                found.append(it)
    if not read:
        raise RuntimeError("couldn't read any channel's Live tab")
    out = []
    for vid, title, live in found:
        k = kind_of(title)
        print(f"  seen: {vid} live={live} kind={k and k[0]} | {title[:70]}")
        if not k or live is False:
            continue
        if vid in known:
            if live:  # still live: keep remembering it so it never posts twice
                out.append((vid, title, k))
            continue
        # a new stream: ask the video's own page whether it is live right now
        try:
            page_live, page_title = video_is_live(vid, session)
        except Exception as e:
            # YouTube sometimes asks automated readers to slow down (429). A stream the Live tab
            # marks LIVE still counts; anything unclear waits for the next check.
            print(f"    couldn't open the video page ({type(e).__name__}); "
                  + ("the Live tab says LIVE, so it counts" if live else "trying next check"))
            if not live:
                continue
        else:
            print(f"    video page says live now: {page_live}")
            if not page_live:
                continue
            title = page_title or title
        out.append((vid, title, kind_of(title) or k))
    return out


# ---------------------------------------------------------------- posting
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state, now):
    cut = (now - timedelta(days=KEEP_DAYS)).isoformat()
    state = {k: v for k, v in state.items() if v >= cut}
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1)


# Posts list categories in this order, every time.
ORDER = ["nq", "es", "nq_es", "footprint", "es_footprint", "gold", "gold_footprint"]
DISCORD_LIMIT = 2000


def clean_title(title):
    """The stream title without hashtags or doubled spaces."""
    t = re.sub(r"\s*#\w+", "", title)
    return " ".join(t.split()).strip(" |-")


def block(vid, title, label):
    return f"🔴 **{label}** · LIVE\n{clean_title(title)}\nhttps://www.youtube.com/watch?v={vid}"


def messages(items):
    """One message per stream, always in the same category ORDER, so each one gets its own
    YouTube preview card. items: [(vid, title, (key, label))]."""
    rank = {k: i for i, k in enumerate(ORDER)}
    return [block(vid, title, label)[:DISCORD_LIMIT]
            for vid, title, (key, label) in sorted(items, key=lambda x: (rank.get(x[2][0], 99), x[0]))]


def post(text, session=requests):
    payload = {"content": text, "username": BOT_NAME, "allowed_mentions": {"parse": []}}
    # 4 = no link preview (title and link only); 4096 = silent message, no push or sound
    payload["flags"] = (0 if PREVIEW else 4) | (4096 if SILENT else 0)
    r = session.post(WEBHOOK, json=payload, timeout=20)
    r.raise_for_status()


def run(dry_run=False, session=requests, now=None, repost=False):
    """Post new live streams. With repost=True, post every stream that is live now again, once."""
    now = now or datetime.now(timezone.utc)
    state = load_state()
    live = find_live(session, known=set(state))
    print(f"Live now in the alerted kinds: {len(live)}")
    fresh = []
    for vid, title, (key, label) in live:
        print(f"  {label}: {title} ({vid}){'  already posted' if vid in state else ''}")
        if repost or vid not in state:
            fresh.append((vid, title, (key, label)))
    texts = messages(fresh)
    if dry_run or not WEBHOOK:
        # nothing is saved, so the streams still post once the webhook exists
        for text in texts:
            print("---\n" + text + "\n---")
        if not dry_run and texts:
            print("No DISCORD_WEBHOOK_YT_LIVE set; printed only.")
        new = 0
    else:
        for n, text in enumerate(texts):
            if n:
                time.sleep(1)  # one message per stream; stay under Discord's rate limit
            post(text, session)
        for vid, _, _ in fresh:
            state[vid] = now.isoformat()
        # streams still live keep their place, so a stream that runs for weeks never posts twice
        for vid, _, _ in live:
            state[vid] = now.isoformat()
        new = len(fresh)
    if not dry_run:
        save_state(state, now)
    print(f"New alerts: {new}")
    return new


if __name__ == "__main__":
    run(dry_run="--dry-run" in sys.argv, repost="--repost" in sys.argv)
