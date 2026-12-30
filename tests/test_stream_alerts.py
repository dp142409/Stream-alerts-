"""Offline tests for the YouTube live alert: fake YouTube pages and a fake Discord webhook."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import stream_alerts as yt_live  # noqa: E402

yt_live.time.sleep = lambda s: None  # no real waits between test posts

TITLES = {
    "fp": ("NQ Footprint Live Trading #OrderFlow Nasdaq Futures M1/5 For Scalpers", "footprint"),
    "gfp": ("Gold Footprint Live Trading  XAUUSD Futures (GC) M1/5 For Scalpers", "gold_footprint"),
    "efp": ("ES Footprint Live Trading #OrderFlow S&P 500 Futures M1/5 For Scalpers", "es_footprint"),
    "nqes": ("NQ & ES BOOKMAP LIVE | Nasdaq Futures | S&P 500 Futures | NQ/ES Futures | Live Trading | Heatmap",
             "nq_es"),
    "nq": ("NQ Bookmap Live | NQ Futures | NASDAQ Futures | Liquidity | Heatmap | Live Trading", "nq"),
    "es": ("ES Heatmap Live | ES Futures | S&P 500 Futures| Liquidity | Heatmap | Live Trading", "es"),
    "gold": ("BOOKMAP LIVE | GOLD FUTURES | GC  - XAUUSD | Liquidity | Heatmap #livetrade #livegold", "gold"),
    "gex": ("ES/SPX Live Trading Feed | New York Session | Gamma (GEX) + Order Flow + Magic Zones", None),
    "gexnq": ("NQ/NDX Live Trading Feed | New York Session | Gamma (GEX) + Order Flow + Magic Zones", None),
    "xau": ("XAUUSD LIVE TRADING: Order Flow | Liquidity, DOM, Volume Profile & Key Strike Zones", None),
    "all": ("Real-Time Gamma Exposure Analysis — Trade ES/NQ/Gold All in One", None),
}


def test_titles_sort_into_kinds():
    for title, want in TITLES.values():
        got = yt_live.kind_of(title)
        assert (got and got[0]) == want, title


def renderer(vid, title, live):
    v = {"videoId": vid, "title": {"runs": [{"text": title}]}}
    if live == "live":
        v["thumbnailOverlays"] = [{"thumbnailOverlayTimeStatusRenderer": {"style": "LIVE"}}]
    elif live == "past":
        v["lengthText"] = {"simpleText": "8:23:16"}
    elif live == "upcoming":
        v["upcomingEventData"] = {"startTime": "1798050000"}
    return {"richItemRenderer": {"content": {"videoRenderer": v}}}


def streams_page(items):
    data = {"contents": {"tabs": [{"tabRenderer": {"content": {"richGridRenderer": {"contents": items}}}}]}}
    return f"<html><script>var ytInitialData = {json.dumps(data)};</script></html>"


def watch_page(title, live):
    return (f'<script>{{"videoDetails":{{"videoId":"x","title":{json.dumps(title)}}},'
            f'"isLiveNow":{"true" if live else "false"}}}</script>')


class Resp:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, page, watch):
        self.page, self.watch, self.posts, self.gets = page, watch, [], []

    def get(self, url, **kw):
        self.gets.append(url)
        if url.endswith("/streams"):
            return Resp(self.page)
        vid = url.split("v=")[1]
        title, live = self.watch[vid]
        return Resp(watch_page(title, live))

    def post(self, url, json=None, timeout=None):
        self.posts.append(json)
        return Resp()


def session():
    items = [renderer("gold", TITLES["gold"][0], "live"), renderer("gex", TITLES["gex"][0], "live"),
             renderer("fp", TITLES["fp"][0], "live"), renderer("nq", TITLES["nq"][0], "upcoming"),
             renderer("es", TITLES["es"][0], "past")]
    watch = {"gold": (TITLES["gold"][0], True), "gex": (TITLES["gex"][0], True),
             "fp": (TITLES["fp"][0], True), "nq": (TITLES["nq"][0], False), "es": (TITLES["es"][0], False)}
    return FakeSession(streams_page(items), watch)


def test_streams_on_page_reads_live_flags():
    s = session()
    got = yt_live.streams_on_page(yt_live.initial_data(s.page))
    assert [(v, live) for v, _, live in got] == [("gold", True), ("gex", True), ("fp", True),
                                                  ("nq", False), ("es", False)]


def test_posts_each_live_stream_once_and_silent(tmp_path, monkeypatch):
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    monkeypatch.setattr(yt_live, "SILENT", True)
    s = session()
    assert yt_live.run(session=s) == 2  # gold and footprint; the gamma feed isn't an alerted kind
    # one message per stream, in the fixed order: NQ Footprint comes before Gold
    assert len(s.posts) == 2
    assert s.posts[0]["content"].startswith("🔴 **NQ Footprint** · LIVE\nNQ Footprint Live Trading")
    assert s.posts[1]["content"].startswith("🔴 **Gold** · LIVE") and "watch?v=gold" in s.posts[1]["content"]
    # silent, with YouTube's preview card shown
    assert all(p["flags"] == 4096 and p["allowed_mentions"] == {"parse": []} for p in s.posts)
    assert all(p["username"] == "Bookmap Stream Alert" for p in s.posts)
    # each new stream was checked on its own page once before posting; nothing else was opened
    assert sorted(u.split("v=")[1] for u in s.gets if "watch?v=" in u) == ["fp", "gold"]
    s2 = session()
    assert yt_live.run(session=s2) == 0 and not s2.posts
    assert not any("watch?v=" in u for u in s2.gets)  # already posted: not opened again


def test_no_webhook_prints_and_saves_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "")
    s = session()
    yt_live.run(session=s)
    assert not s.posts and json.loads((tmp_path / "posted.json").read_text()) == {}
    assert "🔴 **Gold** · LIVE" in capsys.readouterr().out


def test_channel_url():
    assert yt_live.channel_url("https://youtube.com/@forextrading-2023?si=abc") == "https://youtube.com/@forextrading-2023"
    assert yt_live.channel_url("@forextrading-2023") == "https://www.youtube.com/@forextrading-2023"
    assert yt_live.channel_url("forextrading-2023") == "https://www.youtube.com/@forextrading-2023"


def test_unclear_stream_is_checked_on_its_page(tmp_path, monkeypatch):
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    s = FakeSession(streams_page([renderer("nqes", TITLES["nqes"][0], None), renderer("gfp", TITLES["gfp"][0], None)]),
                    {"nqes": (TITLES["nqes"][0], True), "gfp": (TITLES["gfp"][0], False)})
    assert yt_live.run(session=s) == 1
    assert s.posts[0]["content"].startswith("🔴 **NQ + ES** · LIVE")


def test_watching_count_means_live():
    v = {"videoId": "a", "title": {"runs": [{"text": TITLES["gold"][0]}]},
         "viewCountText": {"runs": [{"text": "272"}, {"text": " watching"}]}}
    data = {"x": [{"videoRenderer": v}]}
    assert yt_live.streams_on_page(data) == [("a", TITLES["gold"][0], True)]


def test_new_live_video_for_same_stream_posts_again(tmp_path, monkeypatch):
    """When a stream ends and the channel starts a new LIVE video of the same kind, it posts."""
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    first = FakeSession(streams_page([renderer("gold1", TITLES["gold"][0], "live")]), {})
    assert yt_live.run(session=first) == 1
    again = FakeSession(streams_page([renderer("gold1", TITLES["gold"][0], "live")]), {})
    assert yt_live.run(session=again) == 0
    restarted = FakeSession(streams_page([renderer("gold2", TITLES["gold"][0], "live"),
                                          renderer("gold1", TITLES["gold"][0], "past")]), {})
    assert yt_live.run(session=restarted) == 1
    assert "watch?v=gold2" in restarted.posts[0]["content"]


def test_post_layout_is_fixed_and_clean():
    items = [(v, TITLES[k][0], yt_live.kind_of(TITLES[k][0])) for k, v in
             (("gfp", "g2"), ("gold", "g1"), ("es", "e1"), ("nq", "n1"), ("fp", "f1"), ("nqes", "b1"),
              ("efp", "x1"))]
    msgs = yt_live.messages(items)
    text = "\n\n".join(msgs)
    labels = [re.findall(r"\*\*(.+?)\*\* · LIVE", m)[0] for m in msgs]
    assert labels == ["NQ", "ES", "NQ + ES", "NQ Footprint", "ES Footprint", "Gold", "Gold Footprint"]
    assert "#" not in text  # hashtags dropped from titles
    assert "BOOKMAP LIVE | GOLD FUTURES | GC - XAUUSD | Liquidity | Heatmap\n" in text


def test_long_batches_split_under_discord_limit():
    items = [(f"v{i}", "NQ Bookmap Live " + "x" * 3000, ("nq", "NQ")) for i in range(3)]
    parts = yt_live.messages(items)
    assert len(parts) == 3 and all(len(p) <= 2000 for p in parts)


def test_youtube_slow_down_on_a_video_page_skips_it(tmp_path, monkeypatch):
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")

    class Busy(FakeSession):
        def get(self, url, **kw):
            if "watch?v=" in url:
                return Resp("", 429)
            return super().get(url, **kw)
    s = Busy(streams_page([renderer("nqes", TITLES["nqes"][0], None),
                           renderer("gold", TITLES["gold"][0], "live")]), {})
    assert yt_live.run(session=s) == 1  # the clearly live stream still posts
    assert "watch?v=gold" in s.posts[0]["content"] and "nqes" not in s.posts[0]["content"]


def test_live_tab_badge_alone_is_not_enough(tmp_path, monkeypatch):
    """The Live tab says LIVE but the video page says it isn't live now: nothing posts."""
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    s = FakeSession(streams_page([renderer("gold", TITLES["gold"][0], "live"),
                                  renderer("nq", TITLES["nq"][0], "upcoming"),
                                  renderer("es", TITLES["es"][0], "past")]),
                    {"gold": (TITLES["gold"][0], False)})
    assert yt_live.run(session=s) == 0 and not s.posts


def test_long_running_stream_never_posts_twice(tmp_path, monkeypatch):
    """A stream that stays live past the 14 days the bot remembers posts doesn't post again."""
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    t0 = datetime(2026, 12, 23, 15, tzinfo=timezone.utc)
    page = streams_page([renderer("gold", TITLES["gold"][0], "live")])
    assert yt_live.run(session=FakeSession(page, {"gold": (TITLES["gold"][0], True)}), now=t0) == 1
    for day in range(1, 30):
        assert yt_live.run(session=FakeSession(page, {}), now=t0 + timedelta(days=day)) == 0


def test_signed_out_video_page_still_reads_live(tmp_path, monkeypatch):
    """YouTube shows automated readers a 'sign in' page with no isLiveNow. The video's own details
    still say isLive while it's on air, so a new live stream posts and a finished one doesn't."""
    def page(vid, live):
        # what YouTube really sent GitHub (Dec 29): no player data, only the page's view counter
        count = ('{"viewCount":{"runs":[{"text":"127"},{"text":" watching now"}]},"isLive":true}' if live
                 else '{"viewCount":{"simpleText":"1,204 views"}}')
        return ('<script>{"playabilityStatus":{"status":"LOGIN_REQUIRED"},'
                f'"title":{{"runs":[{{"text":{json.dumps(TITLES["efp"][0])}}}]}},'
                f'"viewCount":{{"videoViewCountRenderer":{count}}}}}</script>')

    class SignedOut(FakeSession):
        def get(self, url, **kw):
            if "watch?v=" in url:
                self.gets.append(url)
                vid = url.split("v=")[1]
                return Resp(page(vid, vid == "efp"))
            return super().get(url, **kw)
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    s = SignedOut(streams_page([renderer("efp", TITLES["efp"][0], "live"),
                                renderer("old", TITLES["nq"][0], None)]), {})
    assert yt_live.run(session=s) == 1
    assert s.posts[0]["content"].startswith("🔴 **ES Footprint** · LIVE\nES Footprint Live Trading")


def test_reads_every_channel(tmp_path, monkeypatch):
    """Streams from each channel in the list are found, and a stream shown on both posts once."""
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    monkeypatch.setattr(yt_live, "CHANNELS", ["@forextrading-2023", "@fxtrading2023"])
    pages = {"forextrading-2023": streams_page([renderer("gold", TITLES["gold"][0], "live")]),
             "fxtrading2023": streams_page([renderer("efp", TITLES["efp"][0], "live"),
                                            renderer("gold", TITLES["gold"][0], "live")])}

    class Two(FakeSession):
        def get(self, url, **kw):
            if url.endswith("/streams"):
                self.gets.append(url)
                return Resp(pages[url.split("@")[1].split("/")[0]])
            return super().get(url, **kw)
    s = Two("", {"gold": (TITLES["gold"][0], True), "efp": (TITLES["efp"][0], True)})
    assert yt_live.run(session=s) == 2
    text = "\n".join(p["content"] for p in s.posts)
    assert text.count("watch?v=gold") == 1 and "**ES Footprint**" in text


def test_repost_posts_every_live_stream_once_more(tmp_path, monkeypatch):
    monkeypatch.setattr(yt_live, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(yt_live, "STATE_FILE", str(tmp_path / "posted.json"))
    monkeypatch.setattr(yt_live, "WEBHOOK", "https://discord.example/webhook")
    assert yt_live.run(session=session()) == 2
    s = session()
    assert yt_live.run(session=s, repost=True) == 2 and len(s.posts) == 2
    s3 = session()
    assert yt_live.run(session=s3) == 0 and not s3.posts  # the next normal check stays quiet
