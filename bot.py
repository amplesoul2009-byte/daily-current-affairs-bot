import os
import re
from datetime import datetime, timezone, timedelta
from html import unescape

import feedparser
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")
GROQ_KEY = os.getenv("GROQ_API_KEY", "")

OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL",
    "openai/gpt-4o-mini"
)

GROQ_MODEL = os.getenv(
    "GROQ_MODEL",
    "llama-3.3-70b-versatile"
)

RSS_FEEDS = {
    "PIB India": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1",
    "RBI": "https://www.rbi.org.in/pressreleases_rss.aspx",
    "The Hindu - National":
        "https://www.thehindu.com/news/national/feeder/default.rss",
    "The Hindu - Business":
        "https://www.thehindu.com/business/feeder/default.rss",
}


def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    # Split long messages to respect Telegram's message limit.
    chunks = []
    current = ""

    for line in message.splitlines(keepends=True):
        if len(current) + len(line) > 3800:
            if current.strip():
                chunks.append(current)
            current = ""

        current += line

    if current.strip():
        chunks.append(current)

    for chunk in chunks:
        response = requests.post(
            url,
            json={
                "chat_id": CHAT_ID,
                "text": chunk,
                "disable_web_page_preview": True,
            },
            timeout=30,
        )
        response.raise_for_status()

        if not response.json().get("ok"):
            raise RuntimeError("Telegram message delivery failed.")


def clean_text(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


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
                title = clean_text(entry.get("title", ""))
                link = entry.get("link", "").strip()
                summary = clean_text(entry.get("summary", ""))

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
                    "summary": summary[:700],
                    "link": link,
                })

        except Exception as error:
            print(f"Feed error ({source}): {error}")

    return news[:8]


def call_ai(provider, news):
    if provider == "openrouter":
        key = OPENROUTER_KEY
        url = "https://openrouter.ai/api/v1/chat/completions"
        model = OPENROUTER_MODEL
    else:
        key = GROQ_KEY
        url = "https://api.groq.com/openai/v1/chat/completions"
        model = GROQ_MODEL

    if not key:
        raise RuntimeError(f"{provider} API key is not configured.")

    articles = []

    for i, item in enumerate(news, start=1):
        articles.append({
            "number": i,
            "source": item["source"],
            "headline": item["title"],
            "feed_description": item["summary"],
        })

    prompt = f"""
You are a careful current-affairs tutor for Indian banking exams,
especially SBI PO and IBPS PO.

Use ONLY the supplied headlines and feed descriptions.
Do not invent facts, dates, figures, names, causes, or outcomes.
Do not claim to have read the full article.
If the information is insufficient, clearly say:
"Limited information in the available feed."

For each item, preserve its number and write:
• Headline
• What happened: a concise explanation based only on the input
• Exam takeaway: a relevant fact only if supported by the input

Do not invent a connection to RBI, banking, the economy, or any
government scheme if the input does not support it.
Use clear, concise English. Do not create MCQs yet.

NEWS INPUT:
{articles}
"""

    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a factual exam-preparation assistant. "
                        "Never fabricate information."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 1600,
        },
        timeout=90,
    )

    response.raise_for_status()
    data = response.json()

    content = data["choices"][0]["message"]["content"].strip()

    if not content:
        raise RuntimeError("AI returned an empty response.")

    return content


def generate_summaries(news):
    errors = []

    # Try OpenRouter first, then Groq.
    for provider in ("openrouter", "groq"):
        try:
            result = call_ai(provider, news)
            print(f"AI summaries generated using {provider}.")
            return result, provider

        except Exception as error:
            # Do not print API keys or request headers.
            print(f"{provider} failed: {type(error).__name__}")
            errors.append(provider)

    return None, None


def main():
    today = datetime.now(timezone.utc).strftime("%d %B %Y")

    news = get_recent_news()

    if not news:
        send_telegram(
            "🪷 DAILY CURRENT AFFAIRS BY PH 🪷\n"
            f"📅 {today}\n\n"
            "No recent headlines were collected from the configured "
            "RSS feeds. Please check the sources manually."
        )
        return

    summaries, provider = generate_summaries(news)

    if summaries:
        message = (
            "🪷 DAILY CURRENT AFFAIRS BY PH 🪷\n"
            f"📅 {today}\n"
            "🎯 SBI PO | IBPS PO\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"{summaries}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "🔗 ORIGINAL SOURCE LINKS\n\n"
        )

        for i, item in enumerate(news, start=1):
            message += (
                f"{i}. {item['source']}\n"
                f"{item['link']}\n\n"
            )

        message += f"🤖 AI provider: {provider.upper()}"

    else:
        message = (
            "🪷 DAILY CURRENT AFFAIRS BY PH 🪷\n"
            f"📅 {today}\n\n"
            "⚠️ AI summaries are temporarily unavailable.\n"
            "Here are the collected headlines instead:\n\n"
        )

        for i, item in enumerate(news, start=1):
            message += (
                f"{i}. {item['title']}\n"
                f"📌 {item['source']}\n"
                f"🔗 {item['link']}\n\n"
            )

    send_telegram(message)
    print(f"Sent {len(news)} news items.")


if __name__ == "__main__":
    main()
