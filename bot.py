import os
import re
import html
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import feedparser
import requests


# =========================================================
# 1. CONFIGURATION
# =========================================================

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

IST = ZoneInfo("Asia/Kolkata")

MAX_NEWS = 8
MAX_MESSAGE_LENGTH = 3800

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s"
)

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "DailyCurrentAffairsByPh/1.0"
})


# =========================================================
# 2. NEWS SOURCES
# =========================================================

RSS_FEEDS = {
    "PIB India": (
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1"
    ),
    "RBI": (
        "https://www.rbi.org.in/pressreleases_rss.aspx"
    ),
    "The Hindu - National": (
        "https://www.thehindu.com/news/national/"
        "feeder/default.rss"
    ),
    "The Hindu - Business": (
        "https://www.thehindu.com/business/"
        "feeder/default.rss"
    ),
}


# =========================================================
# 3. TELEGRAM MESSAGE SENDER
# =========================================================

def split_message(text, limit=MAX_MESSAGE_LENGTH):
    """Split messages without breaking individual HTML tags."""

    chunks = []
    current = ""

    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current.strip():
                chunks.append(current)

            current = ""

        current += line

    if current.strip():
        chunks.append(current)

    return chunks


def send_telegram(message):
    """Send HTML-formatted messages to Telegram."""

    url = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendMessage"
    )

    chunks = split_message(message)

    for chunk in chunks:
        response = SESSION.post(
            url,
            json={
                "chat_id": CHAT_ID,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=30,
        )

        response.raise_for_status()

        data = response.json()

        if not data.get("ok"):
            raise RuntimeError(
                "Telegram rejected the message."
            )


# =========================================================
# 4. CLEAN NEWS TEXT
# =========================================================

def clean_text(text):
    """Remove HTML and normalize whitespace."""

    text = html.unescape(text or "")
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def get_entry_date(entry):
    """Return a timezone-aware publication date when available."""

    published = (
        entry.get("published_parsed")
        or entry.get("updated_parsed")
    )

    if not published:
        return None

    try:
        return datetime(
            published.tm_year,
            published.tm_mon,
            published.tm_mday,
            published.tm_hour,
            published.tm_min,
            published.tm_sec,
            tzinfo=timezone.utc,
        )
    except (ValueError, TypeError):
        return None


# =========================================================
# 5. COLLECT RECENT NEWS
# =========================================================

def get_recent_news():
    cutoff = datetime.now(timezone.utc) - timedelta(
        hours=48
    )

    news = []
    seen_links = set()
    seen_titles = set()

    for source, feed_url in RSS_FEEDS.items():

        try:
            response = SESSION.get(
                feed_url,
                timeout=25,
            )
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            if not feed.entries:
                logging.warning(
                    "No entries received from %s",
                    source
                )
                continue

            for entry in feed.entries:

                title = clean_text(
                    entry.get("title", "")
                )

                link = entry.get("link", "").strip()

                summary = clean_text(
                    entry.get("summary", "")
                )

                if not title or not link:
                    continue

                if link in seen_links:
                    continue

                normalized_title = title.casefold()

                if normalized_title in seen_titles:
                    continue

                published_at = get_entry_date(entry)

                # Exclude old articles when their date is known.
                # If no publication date exists, retain the entry
                # but do not claim that it is definitely new.
                if published_at and published_at < cutoff:
                    continue

                seen_links.add(link)
                seen_titles.add(normalized_title)

                news.append({
                    "source": source,
                    "title": title,
                    "summary": summary[:1200],
                    "link": link,
                    "published_at": published_at,
                })

        except Exception as error:
            # Never print tokens or API credentials.
            logging.warning(
                "Feed unavailable (%s): %s",
                source,
                type(error).__name__
            )

    # Prefer entries with publication dates, newest first.
    news.sort(
        key=lambda item: (
            item["published_at"] is not None,
            item["published_at"]
            or datetime.min.replace(tzinfo=timezone.utc),
        ),
        reverse=True,
    )

    return news[:MAX_NEWS]


# =========================================================
# 6. AI SUMMARY GENERATOR
# =========================================================

def call_ai(provider, news):

    if provider == "openrouter":
        key = OPENROUTER_KEY
        url = (
            "https://openrouter.ai/api/v1/"
            "chat/completions"
        )
        model = OPENROUTER_MODEL

    else:
        key = GROQ_KEY
        url = (
            "https://api.groq.com/openai/v1/"
            "chat/completions"
        )
        model = GROQ_MODEL

    if not key:
        raise RuntimeError(
            f"{provider} API key is missing."
        )

    articles = []

    for index, item in enumerate(news, start=1):
        articles.append({
            "number": index,
            "source": item["source"],
            "headline": item["title"],
            "description": item["summary"],
        })

    prompt = f"""
You are an experienced current-affairs educator
for Indian banking examinations, especially SBI PO
and IBPS PO.

TASK:
Prepare clear, useful, exam-oriented current affairs
from the supplied RSS headlines and descriptions.

IMPORTANT ACCURACY RULES:
1. Use only facts explicitly supported by the supplied input.
2. Never invent dates, figures, names, rankings, locations,
   appointments, amounts, causes or outcomes.
3. Do not pretend that you read the full news article.
4. A headline alone does not prove additional details.
5. If the supplied information is insufficient, write:
   "Limited information in the available feed."
6. Do not invent banking or RBI connections.
7. Do not repeat the same fact unnecessarily.
8. Never create a false exam takeaway.

FORMAT EACH ITEM EXACTLY LIKE THIS:

📰 HEADLINE
Write a clear, professional headline. Preserve the
meaning of the original headline.

📌 WHAT HAPPENED?
Explain the available information in simple English.
Use 2-3 sentences when enough information is available.
Do not add unsupported background information.

🎯 EXAM TAKEAWAY
State the most relevant exam fact supported by the input.
If there is no clear exam fact, say that the feed does
not provide enough information for a reliable takeaway.

💡 REMEMBER
Give one important fact only if explicitly supported
by the supplied information. Otherwise omit this section.

STYLE:
- Use simple, natural English.
- Avoid vague filler and repetitive explanations.
- Keep each news item concise.
- Do not use Markdown tables.
- Do not generate MCQs yet.
- Preserve the original item numbers.
- Do not output HTML tags.
- Do not include API/provider names or promotional text.

NEWS INPUT:
{articles}
"""

    response = SESSION.post(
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
                        "You are a careful factual current-affairs "
                        "educator. Never fabricate information. "
                        "Treat supplied news as source material, "
                        "not as permission to invent missing facts."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.1,
            "max_tokens": 2200,
        },
        timeout=90,
    )

    response.raise_for_status()

    data = response.json()

    content = (
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
    )

    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(
            "The summary service returned empty content."
        )

    return content.strip()


def generate_summaries(news):

    # Try the first provider, then the backup.
    providers = [
        ("openrouter", OPENROUTER_KEY),
        ("groq", GROQ_KEY),
    ]

    for provider, key in providers:

        if not key:
            continue

        try:
            result = call_ai(provider, news)

            logging.info(
                "Summary generation completed."
            )

            # The provider name is deliberately not sent to Telegram.
            return result

        except Exception as error:
            logging.warning(
                "Summary service failed (%s): %s",
                provider,
                type(error).__name__
            )

    return None


# =========================================================
# 7. TELEGRAM RICH TEXT FORMATTER
# =========================================================

def format_rich_text(text):
    """
    Escape generated content safely, then bold recognized
    section headings. This prevents invalid AI HTML.
    """

    output = []

    headings = (
        "📰 HEADLINE",
        "📌 WHAT HAPPENED?",
        "🎯 EXAM TAKEAWAY",
        "💡 REMEMBER",
    )

    for line in text.splitlines():

        safe_line = html.escape(
            line,
            quote=False
        )

        stripped = line.strip()

        if any(
            stripped.startswith(heading)
            for heading in headings
        ):
            output.append(
                f"<b>{safe_line}</b>"
            )

        elif stripped.startswith("📰 "):
            output.append(
                f"<b>{safe_line}</b>"
            )

        else:
            output.append(safe_line)

    return "\n".join(output)


# =========================================================
# 8. ORIGINAL SOURCE LINKS
# =========================================================

def format_source_links(news):

    lines = [
        "",
        "━━━━━━━━━━━━━━━━━━",
        "🔗 <b>ORIGINAL NEWS SOURCES</b>",
        "",
    ]

    for index, item in enumerate(news, start=1):

        title = html.escape(
            item["title"][:180],
            quote=False
        )

        source = html.escape(
            item["source"],
            quote=False
        )

        link = html.escape(
            item["link"],
            quote=True
        )

        lines.append(
            f'{index}. <b>{source}</b>\n'
            f'<a href="{link}">{title}</a>\n'
        )

    return "\n".join(lines)


# =========================================================
# 9. MAIN DAILY POST
# =========================================================

def main():

    today = datetime.now(IST).strftime(
        "%d %B %Y"
    )

    logging.info(
        "Starting Daily Current Affairs By Ph."
    )

    news = get_recent_news()

    header = (
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
        f"📅 <b>{today}</b>\n"
        "🎯 SBI PO  •  IBPS PO\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
    )

    if not news:

        message = (
            header
            + "⚠️ <b>No recent headlines collected.</b>\n\n"
            + "The configured news feeds did not provide "
              "usable headlines. Please check the original "
              "sources manually.\n\n"
            + "━━━━━━━━━━━━━━━━━━\n"
            + "🪷 <b>Created by Ph</b>"
        )

        send_telegram(message)

        logging.info(
            "Sent the no-news notification."
        )

        return

    summaries = generate_summaries(news)

    if summaries:

        formatted_summaries = format_rich_text(
            summaries
        )

        message = (
            header
            + formatted_summaries
            + "\n\n"
            + format_source_links(news)
            + "\n\n━━━━━━━━━━━━━━━━━━\n"
            + "🪷 <b>Created by Ph</b>"
        )

    else:

        # Safe fallback: send original headlines if both
        # summary services are unavailable.
        lines = [
            header,
            "⚠️ <b>Detailed explanations are temporarily "
            "unavailable.</b>",
            "",
            "📰 <b>AVAILABLE HEADLINES</b>",
            "",
        ]

        for index, item in enumerate(news, start=1):

            title = html.escape(
                item["title"],
                quote=False
            )

            source = html.escape(
                item["source"],
                quote=False
            )

            link = html.escape(
                item["link"],
                quote=True
            )

            lines.append(
                f"<b>{index}. {title}</b>\n"
                f"📌 {source}\n"
                f'<a href="{link}">Read original news</a>\n'
            )

        lines.extend([
            "━━━━━━━━━━━━━━━━━━",
            "🪷 <b>Created by Ph</b>",
        ])

        message = "\n".join(lines)

    send_telegram(message)

    logging.info(
        "Daily post sent. News items: %d",
        len(news)
    )


if __name__ == "__main__":
    main()
