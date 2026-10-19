import os
from datetime import datetime, timezone, timedelta

import feedparser
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

RSS_FEEDS = {
    "PIB India": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1",
    "RBI": "https://www.rbi.org.in/pressreleases_rss.aspx",
    "The Hindu - National": "https://www.thehindu.com/news/national/feeder/default.rss",
    "The Hindu - Business": "https://www.thehindu.com/business/feeder/default.rss",
}

def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    response = requests.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": message,
            "disable_web_page_preview": True,
        },
        timeout=30,
    )

    response.raise_for_status()

    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("Telegram could not send the message.")

def get_recent_news():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    news = []
    seen_links = set()

    for source, feed_url in RSS_FEEDS.items():
        try:
            feed = feedparser.parse(feed_url)

            if getattr(feed, "bozo", False) and not feed.entries:
                print(f"Could not read feed: {source}")
                continue

            for entry in feed.entries:
                title = entry.get("title", "").strip()
                link = entry.get("link", "").strip()

                if not title or not link or link in seen_links:
                    continue

                published = entry.get("published_parsed")

                if published:
                    published_at = datetime(
                        published.tm_year,
                        published.tm_mon,
                        published.tm_mday,
                        published.tm_hour,
                        published.tm_min,
                        published.tm_sec,
                        tzinfo=timezone.utc,
                    )

                    if published_at < cutoff:
                        continue

                seen_links.add(link)
                news.append({
                    "source": source,
                    "title": title,
                    "link": link,
                })

        except Exception as error:
            print(f"Feed error ({source}): {error}")

    return news[:15]

def main():
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    news = get_recent_news()

    if not news:
        send_telegram(
            f"📰 DAILY CURRENT AFFAIRS BY PH\n"
            f"📅 {today}\n\n"
            "No recent news items could be collected from the configured "
            "RSS feeds. Please check the sources manually."
        )
        return

    message = f"🪷 DAILY CURRENT AFFAIRS BY PH 🪷\n"
    message += f"📅 {today}\n"
    message += "━━━━━━━━━━━━━━━━━━\n\n"

    for index, item in enumerate(news, start=1):
        section = (
            f"{index}. {item['title']}\n"
            f"📌 Source: {item['source']}\n"
            f"🔗 {item['link']}\n\n"
        )

        if len(message) + len(section) > 3800:
            send_telegram(message)
            message = "📰 CONTINUED\n\n"

        message += section

    send_telegram(message)
    print(f"Sent {len(news)} news items.")

if __name__ == "__main__":
    main()
