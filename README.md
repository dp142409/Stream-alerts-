# Stream Alerts

Posts once to a Discord channel when one of the chosen live streams on a YouTube channel starts.
Free, no API key: it reads the channel's Live tab on youtube.com. Posts are silent (no ping): one message per stream with its title, link and YouTube preview.

Example post (one message per stream, always in the order NQ, ES, NQ + ES, NQ Footprint,
ES Footprint, Gold, Gold Footprint, with YouTube's preview card under the link):

> 🔴 **NQ** · LIVE
> NQ Bookmap Live | NQ Futures | NASDAQ Futures | Liquidity | Heatmap | Live Trading
> https://www.youtube.com/watch?v=6u0XNxjPSKY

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
- **One message per stream,** always in the order NQ, ES, NQ + ES, NQ Footprint, ES Footprint, Gold, Gold Footprint, each with its YouTube preview card (repository variable `SHOW_PREVIEW` set to `0` hides the card). Run workflow mode "repost" posts every live stream again, once.
- **Silent posts:** on by default. Add a repository variable `DISCORD_SILENT` set to `0` to turn pings on.
