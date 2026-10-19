import os
import re
import json
import html
import logging
import tempfile

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import requests
import feedparser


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

MAX_NEWS = 30
MAX_SELECTED_NEWS = 8
TELEGRAM_LIMIT = 3800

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
    "PIB India":
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1",

    "RBI":
        "https://www.rbi.org.in/pressreleases_rss.aspx",

    "The Hindu - National":
        "https://www.thehindu.com/news/national/"
        "feeder/default.rss",

    "The Hindu - Business":
        "https://www.thehindu.com/business/"
        "feeder/default.rss",
}


# =========================================================
# 3. TELEGRAM MESSAGE SENDER
# =========================================================

def send_telegram(message):
    """Send an HTML-formatted Telegram message."""

    url = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendMessage"
    )

    response = SESSION.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=30,
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            "Telegram message delivery failed."
        )


def send_telegram_messages(messages):
    """Send multiple messages when the bulletin is long."""

    for message in messages:
        send_telegram(message)


def send_document(file_path, caption):
    """Upload the daily bulletin document to Telegram."""

    url = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendDocument"
    )

    with open(file_path, "rb") as document:

        response = SESSION.post(
            url,
            data={
                "chat_id": CHAT_ID,
                "caption": caption,
            },
            files={
                "document": (
                    os.path.basename(file_path),
                    document,
                    "application/rtf",
                )
            },
            timeout=60,
        )

    response.raise_for_status()

    if not response.json().get("ok"):
        raise RuntimeError(
            "Telegram document delivery failed."
        )


# =========================================================
# 4. TEXT CLEANING
# =========================================================

def clean_text(text):
    """Remove HTML tags and normalize whitespace."""

    text = html.unescape(text or "")

    text = re.sub(
        r"<[^>]*>",
        " ",
        text
    )

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


def safe_html(text):
    """Escape text before placing it inside Telegram HTML."""

    return html.escape(
        str(text or ""),
        quote=True
    )


def get_publication_date(entry):
    """Get a publication date when the RSS entry provides one."""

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

    except (ValueError, TypeError, OverflowError):
        return None


# =========================================================
# 5. COLLECT RECENT NEWS
# =========================================================

def collect_news():

    cutoff = (
        datetime.now(timezone.utc)
        - timedelta(hours=48)
    )

    collected = []
    seen_links = set()
    seen_titles = set()

    for source, feed_url in RSS_FEEDS.items():

        try:
            response = SESSION.get(
                feed_url,
                timeout=25,
            )

            response.raise_for_status()

            feed = feedparser.parse(
                response.content
            )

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

                link = entry.get(
                    "link", ""
                ).strip()

                description = clean_text(
                    entry.get("summary", "")
                )

                if not title or not link:
                    continue

                # Only allow HTTP/HTTPS source links.
                if not link.startswith(
                    ("https://", "http://")
                ):
                    continue

                if link in seen_links:
                    continue

                normalized_title = title.casefold()

                if normalized_title in seen_titles:
                    continue

                published_at = get_publication_date(
                    entry
                )

                # Exclude old items when their publication
                # date is known.
                #
                # Undated entries may be retained, but their
                # recency cannot be independently confirmed.
                if (
                    published_at
                    and published_at < cutoff
                ):
                    continue

                seen_links.add(link)
                seen_titles.add(normalized_title)

                collected.append({
                    "source": source,
                    "title": title,
                    "description": description[:1500],
                    "link": link,
                    "published_at": (
                        published_at.isoformat()
                        if published_at
                        else None
                    ),
                })

        except Exception as error:

            logging.warning(
                "News source failed (%s): %s",
                source,
                type(error).__name__,
            )

    collected.sort(
        key=lambda item: (
            item["published_at"] is not None,
            item["published_at"] or "",
        ),
        reverse=True,
    )

    logging.info(
        "Collected %d news items.",
        len(collected)
    )

    return collected[:MAX_NEWS]


# =========================================================
# 6. AI BULLETIN GENERATOR
# =========================================================

def request_bulletin(provider, news):

    if provider == "openrouter":

        key = OPENROUTER_KEY

        endpoint = (
            "https://openrouter.ai/api/v1/"
            "chat/completions"
        )

        model = OPENROUTER_MODEL

    else:

        key = GROQ_KEY

        endpoint = (
            "https://api.groq.com/openai/v1/"
            "chat/completions"
        )

        model = GROQ_MODEL

    if not key:
        raise RuntimeError(
            "API key is not configured."
        )

    # Assign source numbers explicitly.
    articles = []

    for index, item in enumerate(news, start=1):

        articles.append({
            "source_number": index,
            "source": item["source"],
            "headline": item["title"],
            "description": item["description"],
            "published_at": item["published_at"],
        })

    prompt = f"""
You are an experienced current-affairs editor
for Indian banking examinations, particularly
SBI PO and IBPS PO.

Create a concise DAILY HIGH-YIELD EXAM BULLETIN.

SOURCE MATERIAL:
{json.dumps(articles, ensure_ascii=False)}

========================
STRICT ACCURACY RULES
========================

1. Use only facts explicitly supported by the supplied
   headlines and descriptions.

2. Never invent names, dates, figures, amounts, rankings,
   appointments, policy rates, schemes or outcomes.

3. Do not pretend to have read the complete article.

4. A headline alone does not establish additional facts.

5. Exclude routine local incidents, ordinary transport
   disruptions, generic political accusations and minor
   crime reports unless a clear, major exam-relevant
   significance is supported by the source material.

6. Prioritize the following categories:

   A. Banking & Economy
   B. National & International
   C. Government Schemes & Reports
   D. Defence, Science & Technology
   E. Environment
   F. Appointments & Awards

7. Give priority to banking, RBI, financial institutions,
   monetary policy, government policy, important reports,
   indices, major agreements and significant appointments.

8. Do not invent a banking connection for unrelated news.

9. Do not invent static-GK connections from general memory.

10. Do not provide RBI policy rates unless the supplied
    material explicitly states the rate and its context.

11. If the source material does not contain enough detail
    to create a reliable exam fact, exclude that story.

12. Return fewer stories instead of filling the bulletin
    with low-value news.

13. The original source number must be preserved.

14. Do not repeat the same story.

15. Do not use external knowledge to fill missing facts.

========================
OUTPUT FORMAT
========================

Return valid JSON only.

Do not use Markdown code fences.

Use this exact structure:

{{
  "items": [
    {{
      "source_number": 1,
      "category": "Banking & Economy",
      "headline": "Concise factual headline",
      "what_happened": "Short factual explanation",
      "exam_point": "One useful supported exam fact"
    }}
  ]
}}

Allowed category names:

- Banking & Economy
- National & International
- Government Schemes & Reports
- Defence, Science & Technology
- Environment
- Appointments & Awards

For every item:

- source_number must match an input source number.
- headline must preserve the original meaning.
- what_happened should be concise and useful.
- exam_point must be supported by the supplied input.
- Include no more than {MAX_SELECTED_NEWS} items.
- Return an empty items list if no story qualifies.

Never fabricate a statistic, fact, appointment, date,
policy rate or exam point.
"""

    response = SESSION.post(
        endpoint,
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
                        "You are a strict factual editor "
                        "for Indian competitive exams. "
                        "Return valid JSON only. "
                        "Never invent missing information."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.1,
            "max_tokens": 3000,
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
            "The bulletin service returned empty content."
        )

    content = content.strip()

    # Remove accidental Markdown code fences.
    content = re.sub(
        r"^```(?:json)?\s*",
        "",
        content,
        flags=re.IGNORECASE,
    )

    content = re.sub(
        r"\s*```$",
        "",
        content,
    )

    bulletin = json.loads(content)

    if not isinstance(bulletin, dict):
        raise RuntimeError(
            "Invalid bulletin response."
        )

    if not isinstance(
        bulletin.get("items"),
        list
    ):
        raise RuntimeError(
            "The bulletin has no valid items list."
        )

    return bulletin


def generate_bulletin(news):

    providers = [
        ("openrouter", OPENROUTER_KEY),
        ("groq", GROQ_KEY),
    ]

    for provider, key in providers:

        if not key:
            continue

        try:

            result = request_bulletin(
                provider,
                news
            )

            logging.info(
                "Bulletin generation completed."
            )

            # Provider names are never included in Telegram posts.
            return result

        except Exception as error:

            logging.warning(
                "Bulletin service failed (%s): %s",
                provider,
                type(error).__name__,
            )

    return None


# =========================================================
# 7. VALIDATE BULLETIN STRUCTURE
# =========================================================

def validate_bulletin(bulletin, news):
    """
    Validate categories and source references.

    Note: structural validation does not independently
    prove that every AI-generated statement is true.
    """

    if not bulletin:
        return []

    allowed_categories = {
        "Banking & Economy",
        "National & International",
        "Government Schemes & Reports",
        "Defence, Science & Technology",
        "Environment",
        "Appointments & Awards",
    }

    validated = []
    seen_sources = set()

    for item in bulletin.get("items", []):

        if not isinstance(item, dict):
            continue

        try:
            source_number = int(
                item.get("source_number")
            )

        except (ValueError, TypeError):
            continue

        if not 1 <= source_number <= len(news):
            continue

        if source_number in seen_sources:
            continue

        category = item.get("category", "")

        if category not in allowed_categories:
            continue

        headline = clean_text(
            item.get("headline", "")
        )

        explanation = clean_text(
            item.get("what_happened", "")
        )

        exam_point = clean_text(
            item.get("exam_point", "")
        )

        if not headline:
            continue

        if not explanation or not exam_point:
            continue

        original = news[source_number - 1]

        validated.append({
            "source_number": source_number,
            "category": category,
            "headline": headline[:400],
            "what_happened": explanation[:1000],
            "exam_point": exam_point[:500],
            "source": original["source"],
            "link": original["link"],
        })

        seen_sources.add(source_number)

        if len(validated) >= MAX_SELECTED_NEWS:
            break

    return validated


# =========================================================
# 8. TELEGRAM BULLETIN FORMATTER
# =========================================================

CATEGORY_STYLE = {
    "Banking & Economy": "🟢",
    "National & International": "🔵",
    "Government Schemes & Reports": "🟡",
    "Defence, Science & Technology": "🟣",
    "Environment": "🌿",
    "Appointments & Awards": "🟠",
}


def build_telegram_messages(items, today):
    """
    Build HTML messages and split only at section boundaries,
    so Telegram HTML tags are not cut in the middle.
    """

    header = (
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
        f"📅 <b>{safe_html(today)}</b>\n"
        "🏦 <b>BANKING &amp; GA EXAM BULLETIN</b>\n"
        "🎯 SBI PO • IBPS PO\n\n"
        "🏆 <b>HIGH-YIELD EXAM POINTS ONLY</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
    )

    footer = (
        "\n━━━━━━━━━━━━━━━━━━\n"
        "🪷 <b>Created by Ph</b>"
    )

    if not items:

        message = (
            header
            + "⚠️ No sufficiently useful stories passed "
              "the current selection criteria.\n\n"
              "Please check the original official sources "
              "for additional information."
            + footer
        )

        return [message]

    grouped = {}

    for item in items:

        grouped.setdefault(
            item["category"],
            []
        ).append(item)

    blocks = []
    counter = 0

    for category, category_items in grouped.items():

        emoji = CATEGORY_STYLE.get(
            category,
            "🔹"
        )

        blocks.append(
            f"{emoji} <b>{safe_html(category.upper())}</b>\n\n"
        )

        for item in category_items:

            counter += 1

            block = (
                f"<b>{counter}. "
                f"{safe_html(item['headline'])}</b>\n\n"
                f"📌 <b>What happened?</b>\n"
                f"{safe_html(item['what_happened'])}\n\n"
                f"🎯 <b>Exam point:</b>\n"
                f"{safe_html(item['exam_point'])}\n\n"
                f'🔗 <a href="{safe_html(item["link"])}">'
                f"Original source</a>\n"
                "───────────────────\n\n"
            )

            blocks.append(block)

    messages = []
    current = header

    for block in blocks:

        # Reserve space for the footer.
        if (
            len(current) + len(block) + len(footer)
            > TELEGRAM_LIMIT
        ):

            if current != header:
                messages.append(current.rstrip())
                current = (
                    "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>\n"
                    f"📅 <b>{safe_html(today)}</b>\n"
                    "🏦 <b>BANKING &amp; GA EXAM BULLETIN</b>\n\n"
                )

            # A single block should normally fit because
            # the AI output fields are length-limited.
            if (
                len(current) + len(block) + len(footer)
                > TELEGRAM_LIMIT
            ):
                block = (
                    block[:1800]
                    + "\n\n"
                )

        current += block

    current += footer

    messages.append(current)

    return messages


# =========================================================
# 9. RTF DOCUMENT GENERATOR
# =========================================================

def rtf_escape(text):
    """Escape Unicode text for an RTF document."""

    text = str(text or "")

    result = []

    for character in text:

        code = ord(character)

        if character == "\\":
            result.append(r"\\")

        elif character == "{":
            result.append(r"\{")

        elif character == "}":
            result.append(r"\}")

        elif character == "\n":
            result.append(r"\line ")

        elif character == "\r":
            continue

        elif character == "\t":
            result.append(r"\tab ")

        elif code < 128:
            result.append(character)

        elif code <= 0xFFFF:

            signed = (
                code if code < 32768
                else code - 65536
            )

            result.append(
                r"\u" + str(signed) + "?"
            )

        else:
            # Encode supplementary Unicode characters
            # using a UTF-16 surrogate pair.

            value = code - 0x10000

            high = 0xD800 + (value >> 10)
            low = 0xDC00 + (value & 0x3FF)

            for unit in (high, low):

                signed = (
                    unit if unit < 32768
                    else unit - 65536
                )

                result.append(
                    r"\u" + str(signed) + "?"
                )

    return "".join(result)


def create_rtf(items, today):
    """Create a formatted current-affairs bulletin."""

    parts = [
        r"{\rtf1\ansi\deff0",
        r"{\fonttbl{\f0 Arial;}}",
        r"{\colortbl;"
        r"\red0\green100\blue60;"
        r"\red0\green70\blue160;"
        r"\red190\green130\blue0;"
        r"\red100\green60\blue150;}",
        r"\viewkind4\uc1",
        r"\f0\fs22",

        r"\qc\b\cf1\fs32 ",
        rtf_escape("DAILY CURRENT AFFAIRS BY PH"),
        r"\b0\par",

        r"\fs22 ",
        rtf_escape(today),
        r"\par",

        r"\b ",
        rtf_escape("SBI PO | IBPS PO"),
        r"\b0\par\par",

        r"\ql\b\cf1\fs28 ",
        rtf_escape("HIGH-YIELD EXAM POINTS ONLY"),
        r"\b0\cf0\fs22\par",

        rtf_escape("=" * 45),
        r"\par\par",
    ]

    if not items:

        parts.extend([
            rtf_escape(
                "No sufficiently useful stories passed "
                "the current selection criteria."
            ),
            r"\par",
        ])

    else:

        grouped = {}

        for item in items:

            grouped.setdefault(
                item["category"],
                []
            ).append(item)

        counter = 0

        for category, category_items in grouped.items():

            if category == "Banking & Economy":
                color = 1

            elif category == "National & International":
                color = 2

            elif category == "Government Schemes & Reports":
                color = 3

            else:
                color = 4

            parts.extend([
                r"\b\cf" + str(color) + r"\fs26 ",
                rtf_escape(category.upper()),
                r"\b0\cf0\fs22\par\par",
            ])

            for item in category_items:

                counter += 1

                parts.extend([
                    r"\b ",
                    rtf_escape(
                        f"{counter}. {item['headline']}"
                    ),
                    r"\b0\par\par",

                    r"\b ",
                    rtf_escape("What happened: "),
                    r"\b0 ",

                    rtf_escape(
                        item["what_happened"]
                    ),

                    r"\par\par",

                    r"\b\cf2 ",
                    rtf_escape("Exam point: "),
                    r"\b0\cf0 ",

                    rtf_escape(
                        item["exam_point"]
                    ),

                    r"\par\par",

                    r"\b ",
                    rtf_escape("Source: "),
                    r"\b0 ",

                    rtf_escape(
                        item["source"]
                    ),

                    r"\par",

                    rtf_escape(
                        item["link"]
                    ),

                    r"\par\par",

                    rtf_escape("-" * 40),
                    r"\par\par",
                ])

    parts.extend([
        r"\qc\b\cf1\fs26 ",
        rtf_escape("Created by Ph"),
        r"\b0\cf0\fs22\par",
        r"}",
    ])

    return "".join(parts)


def save_rtf(items, today):

    filename_date = datetime.now(IST).strftime(
        "%d-%m-%Y"
    )

    filename = (
        f"Daily_Banking_Bulletin_{filename_date}.rtf"
    )

    file_path = os.path.join(
        tempfile.gettempdir(),
        filename
    )

    content = create_rtf(
        items,
        today
    )

    # RTF content uses ASCII characters and Unicode escapes.
    with open(
        file_path,
        "w",
        encoding="ascii",
    ) as document:

        document.write(content)

    return file_path


# =========================================================
# 10. MAIN PROGRAM
# =========================================================

def main():

    today = datetime.now(IST).strftime(
        "%d %B %Y"
    )

    logging.info(
        "Starting Daily Current Affairs By Ph."
    )

    news = collect_news()

    if not news:

        message = (
            "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
            f"📅 <b>{safe_html(today)}</b>\n\n"
            "⚠️ No usable recent headlines were collected.\n\n"
            "Please check the configured news sources.\n\n"
            "🪷 <b>Created by Ph</b>"
        )

        send_telegram(message)

        logging.info(
            "No usable news was collected."
        )

        return

    bulletin = generate_bulletin(news)

    if bulletin is None:

        # Do not send a fabricated bulletin if both
        # summary providers fail.
        send_telegram(
            "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
            f"📅 <b>{safe_html(today)}</b>\n\n"
            "⚠️ The bulletin service is temporarily "
            "unavailable. No generated bulletin was sent.\n\n"
            "Please try again later.\n\n"
            "🪷 <b>Created by Ph</b>"
        )

        logging.error(
            "All configured summary providers failed."
        )

        return

    items = validate_bulletin(
        bulletin,
        news
    )

    messages = build_telegram_messages(
        items,
        today
    )

    send_telegram_messages(messages)

    # Generate and send the RTF document.
    file_path = save_rtf(
        items,
        today
    )

    try:

        send_document(
            file_path,
            f"🪷 Daily Banking Exam Bulletin | {today}"
        )

    finally:

        if os.path.exists(file_path):
            os.remove(file_path)

    logging.info(
        "Daily bulletin and RTF document sent successfully."
    )


if __name__ == "__main__":
    main()
