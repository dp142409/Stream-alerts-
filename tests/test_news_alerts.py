"""Offline tests for the news alerts: fake RSS feeds and a fake Discord webhook."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import news_alerts as na  # noqa: E402

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)


def rfc(dt):
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


def fj_feed(items):
    body = "".join(
        f"<item><title>FinancialJuice: {t}</title>"
        f"<link>https://www.financialjuice.com/News/{gid}/x.aspx?xy=rss</link><description />"
        f"<pubDate>{rfc(when)}</pubDate><guid isPermaLink=\"false\">{gid}</guid></item>"
        for gid, t, when in items)
    return f'<rss version="2.0"><channel><title>FJ</title>{body}</channel></rss>'


def trump_feed(items):
    body = ""
    for gid, html, when, kind, media in items:
        m = f'<media:content url="https://x/{gid}.jpg" medium="{media}" />' if media else ""
        body += (f"<item><title>t</title><link>https://www.trumpstruth.org/statuses/{gid}</link>"
                 f"<description><![CDATA[{html}]]></description><guid>https://www.trumpstruth.org/statuses/{gid}</guid>"
                 f"<pubDate>{rfc(when)}</pubDate>"
                 f"<truth:originalUrl>https://truthsocial.com/@realDonaldTrump/{gid}</truth:originalUrl>"
                 f"<truth:originalId>{gid}</truth:originalId><archive:postType>{kind}</archive:postType>{m}</item>")
    return ('<rss version="2.0" xmlns:truth="https://truthsocial.com/ns" xmlns:media="http://search.yahoo.com/mrss/" '
            f'xmlns:archive="https://www.trumpstruth.org/rss-extensions"><channel>{body}</channel></rss>')


class Resp:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, fj, trump, fail=()):
        self.pages = {"fj": fj, "trump": trump}
        self.fail = fail
        self.posts = []

    def get(self, url, **kw):
        src = "fj" if "financialjuice" in url else "trump"
        if src in self.fail:
            return Resp("", 503)
        return Resp(self.pages[src])

    def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        return Resp()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(na, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(na, "STATE_FILE", str(tmp_path / "seen.json"))
    monkeypatch.setenv("DISCORD_WEBHOOK_NEWS", "https://discord.test/news")
    monkeypatch.setenv("DISCORD_WEBHOOK_TRUMP", "https://discord.test/trump")


def test_parse_fj_strips_prefix_and_link_tail():
    items = na.parse_fj(fj_feed([("9908097", "Kyiv currently under ballistic missile strike", NOW)]))
    assert items[0]["text"] == "Kyiv currently under ballistic missile strike"
    assert items[0]["link"] == "https://www.financialjuice.com/News/9908097/x.aspx"
    assert items[0]["id"] == "fj:9908097"


def test_parse_trump_text_media_and_kind():
    html = ('<p>New Yorkers cannot settle: <a href="https://nypost.com/x"><span class="invisible">https://</span>'
            '<span class="ellipsis">nypost.com/x</span></a></p>')
    items = na.parse_trump(trump_feed([
        ("1", html, NOW, "original", None),
        ("2", '<p></p><p><a href="https://x/2.jpg">View image</a></p>', NOW, "original", "image"),
        ("3", "<p>RT hi</p>", NOW, "repost", None),
    ]))
    assert items[0]["text"] == "New Yorkers cannot settle: nypost.com/x"
    assert items[0]["link"] == "https://truthsocial.com/@realDonaldTrump/1"
    assert items[1]["text"] == "" and items[1]["media"] == "image"
    assert items[2]["kind"] == "repost"
    assert "He posted a picture." in na.trump_block(items[1])


def test_market_words():
    assert na.is_market_mover("Fed's Powell says rates on hold")
    assert na.is_market_mover("New tariffs on China")
    assert not na.is_market_mover("Merry Christmas to all")
    assert not na.is_market_mover("Federal holiday")  # 'fed' only as a whole word


def test_first_check_saves_and_posts_nothing_then_posts_only_new():
    old = NOW - timedelta(minutes=30)
    s = FakeSession(fj_feed([("1", "Old headline", old)]),
                    trump_feed([("10", "<p>old post</p>", old, "original", None)]))
    assert na.run(session=s, now=NOW) == 0
    assert s.posts == []

    later = NOW + timedelta(minutes=2)
    s.pages["fj"] = fj_feed([("2", "US CPI rises 0.3%", later), ("1", "Old headline", old)])
    s.pages["trump"] = trump_feed([("11", "<p>Big tariff news</p>", later, "original", None),
                                   ("12", "<p>RT x</p>", later, "repost", None),
                                   ("10", "<p>old post</p>", old, "original", None)])
    assert na.run(session=s, now=later) == 2
    urls = [u for u, _ in s.posts]
    assert urls == ["https://discord.test/news", "https://discord.test/trump"]
    news, trump = s.posts[0][1], s.posts[1][1]
    assert "US CPI rises 0.3%" in news["content"] and news["content"].startswith("⚠ 📰")
    assert "Old headline" not in news["content"]
    assert news["username"] == "FinancialJuice News"
    assert news["flags"] == 4 | 4096
    assert "Big tariff news" in trump["content"] and "RT x" not in trump["content"]
    assert trump["username"] == "Trump Truth Posts"

    # same feed again: nothing new
    s.posts.clear()
    assert na.run(session=s, now=later + timedelta(minutes=2)) == 0
    assert s.posts == []


def test_items_too_old_never_post():
    na.save_state({"fj": {}, "trump": {}}, NOW)
    stale = NOW - timedelta(hours=5)
    s = FakeSession(fj_feed([("5", "Stale", stale)]), trump_feed([]))
    assert na.run(session=s, now=NOW) == 0
    assert s.posts == []


def test_dry_run_posts_and_saves_nothing(tmp_path):
    s = FakeSession(fj_feed([("1", "Headline", NOW)]), trump_feed([("10", "<p>hi</p>", NOW, "original", None)]))
    na.run(dry_run=True, session=s, now=NOW)
    assert s.posts == []
    assert not os.path.exists(na.STATE_FILE)


def test_no_webhook_checks_only(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_TRUMP")
    na.save_state({"fj": {}, "trump": {}}, NOW)
    s = FakeSession(fj_feed([("1", "Headline", NOW)]), trump_feed([("10", "<p>hi</p>", NOW, "original", None)]))
    assert na.run(session=s, now=NOW) == 1
    assert [u for u, _ in s.posts] == ["https://discord.test/news"]


def test_one_source_down_other_still_posts():
    na.save_state({"fj": {}, "trump": {}}, NOW)
    s = FakeSession(fj_feed([("1", "Headline", NOW)]), "", fail=("trump",))
    assert na.run(session=s, now=NOW) == 1


def test_both_sources_down_fails_the_run():
    s = FakeSession("", "", fail=("fj", "trump"))
    with pytest.raises(SystemExit):
        na.run(session=s, now=NOW)


def test_long_batches_split_under_discord_cap():
    items = [{"id": f"fj:{n}", "when": NOW, "text": "x" * 300, "link": "https://www.financialjuice.com/News/1/x.aspx"}
             for n in range(20)]
    posts = na.build("fj", items)
    assert len(posts) > 1 and all(len(p) <= 2000 for p in posts)


def test_long_trump_post_is_cut():
    item = {"id": "trump:1", "when": NOW, "text": "word " * 200, "link": "https://truthsocial.com/x",
            "kind": "original", "media": None}
    block = na.trump_block(item)
    assert "…" in block and len(block) < 500
