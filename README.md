# Stream Alerts

This repo has two bots: the YouTube live alert (below) and [News Alerts](#news-alerts).

Posts once to a Discord channel when one of the chosen live streams on a YouTube channel starts.
Free, no API key: it reads the channel's Live tab on youtube.com. Posts are silent (no ping) and show no video preview, only the title and link.

Example post (everything that went live in one check comes as one post, in a fixed order:
NQ, ES, NQ + ES, NQ Footprint, ES Footprint, Gold, Gold Footprint):

> 🔴 **NQ** · LIVE
> NQ Bookmap Live | NQ Futures | NASDAQ Futures | Liquidity | Heatmap | Live Trading
> https://www.youtube.com/watch?v=6u0XNxjPSKY
>
> 🔴 **Gold Footprint** · LIVE
> Gold Footprint Live Trading XAUUSD Futures (GC) M1/5 For Scalpers
> https://www.youtube.com/watch?v=HFV2kk5EACo

## Setup

1. In Discord, make a channel, then Edit Channel > Integrations > Webhooks > New Webhook.
   Name it (for example "Stream Alerts") and copy its URL.
2. In this repo: Settings > Secrets and variables > Actions > New repository secret
   `DISCORD_WEBHOOK_YT_LIVE` with that URL. Never put it in a file here: this repo is public.
3. Actions > Stream Alerts > Run workflow, mode **dry-run**, to see what it would post.

## Settings

- **Channels:** `@forextrading-2023` and `@fxtrading2023` (FX Trading, which runs the ES Footprint stream) by default. To change them, add a repository variable `YT_CHANNEL` with the handles, comma separated.
- **Which streams:** sorted by title in `KINDS` in `stream_alerts.py`, first match wins:
  Gold Footprint, ES Footprint, NQ Footprint, NQ + ES (Bookmap), Gold (Bookmap), NQ (Bookmap), ES (heatmap).
  Titles are shown without hashtags.
  The gamma feeds, the gold order-flow stream and the all-in-one gamma stream are skipped.
- **When:** weekdays every 5 minutes, 6:00 AM to 5:55 PM New York time
  (`.github/workflows/stream-alerts.yml`).
- **Live check:** a new stream posts only when its own video page says it is on air now (YouTube often shows the bot a "sign in" page; the video details on it still say live or not).
- **Each stream posts once:** by its video ID, kept in the Actions cache while it stays live and 14 days after. When a stream ends
  and the channel starts a new LIVE video, that new video posts.
- **Name in Discord:** posts show as "Bookmap Stream Alert". To change it, add a repository variable
  `BOT_NAME`. The picture is the webhook's own (Edit Channel > Integrations > Webhooks).
- **Silent posts:** on by default. Add a repository variable `DISCORD_SILENT` set to `0` to turn pings on.

---

# News Alerts

Posts new market headlines from FinancialJuice and new Trump Truth Social posts to Discord,
each in its own channel. Free, no API key. Posts are silent and show no link preview.

Example posts:

> ⚠ 📰 **5:41 PM** Kyiv currently under ballistic missile strike: FT reporter on X  [open](https://www.financialjuice.com/)

> ⚠ 🇺🇸 **Trump posted** · 8:53 PM
> New tariffs on ...
> [Read it on Truth Social](https://truthsocial.com/@realDonaldTrump)

- **⚠** means the post has a word that often moves markets (Fed, CPI, jobs, tariffs, rates, oil, China, war...).
  The list is `MARKET_WORDS` in `news_alerts.py`.
- Headlines and posts are shown word for word. Trump posts longer than 300 letters are cut, with a link to the full post.
- Times are New York time.

## Where the news comes from

- **FinancialJuice:** its own free RSS feed (newest 100 headlines, headline and link only).
  FinancialJuice's terms allow personal use only; sharing the headlines where other people read them needs their written OK.
- **Trump:** [Trump's Truth](https://www.trumpstruth.org/faq), a public archive with a free RSS feed that checks
  Truth Social every few minutes. Only his own posts go out; reposts are skipped
  (add a repository variable `TRUMP_REPOSTS` set to `1` to include them).

## Setup

1. In Discord, make two channels (for example #news and #trump-posts). In each one:
   Edit Channel > Integrations > Webhooks > New Webhook, and copy its URL.
2. In this repo: Settings > Secrets and variables > Actions > New repository secret:
   `DISCORD_WEBHOOK_NEWS` (FinancialJuice channel) and `DISCORD_WEBHOOK_TRUMP` (Trump channel).
   Never put a webhook in a file here: this repo is public.
3. Actions > News Alerts > Run workflow, mode **dry-run**, to see the newest items without posting.
4. The first real check only remembers what's already in the feeds and posts nothing.
   After that, each new headline or post goes out once.
5. For speed, add a cron-job.org timer every 2 minutes that starts this workflow
   (POST `https://api.github.com/repos/dp142409/stream-alerts-/actions/workflows/news-alerts.yml/dispatches`
   with body `{"ref":"main","inputs":{"mode":"check"}}` and your GitHub key), like your other timers.
   GitHub's own 5-minute schedule stays on as a backup.

## Settings

- **Names in Discord:** "FinancialJuice News" and "Trump Truth Posts". Change with repository variables `NEWS_BOT_NAME`, `TRUMP_BOT_NAME`
  (add them to the workflow's env as well).
- **Silent posts:** on by default. Repository variable `DISCORD_SILENT` set to `0` turns pings on.
- **Never too old:** nothing older than 3 hours posts, even if the saved list is lost.
