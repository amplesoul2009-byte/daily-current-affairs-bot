import os
import re
import json
import html
import logging
import tempfile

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

MAX_NEWS = 30
MAX_SELECTED_NEWS = 8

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
# 3. TELEGRAM UTILITIES
# =========================================================

def send_telegram(message):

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

    data = response.json()

    if not data.get("ok"):
        raise RuntimeError(
            "Telegram rejected the message."
        )


def send_document(file_path, caption):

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


def get_publication_date(entry):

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
# 5. COLLECT NEWS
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

                if link in seen_links:
                    continue

                normalized_title = title.casefold()

                if normalized_title in seen_titles:
                    continue

                published_at = get_publication_date(
                    entry
                )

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
                "Source unavailable (%s): %s",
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
        "Collected %s headlines.",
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

    prompt = f"""
You are a careful current-affairs editor for Indian
banking examinations: SBI PO and IBPS PO.

Create a DAILY HIGH-YIELD CURRENT AFFAIRS BULLETIN.

SOURCE MATERIAL:
{json.dumps(news, ensure_ascii=False)}

STRICT FACT RULES:

1. Use only information explicitly supported by the
   supplied headlines and descriptions.

2. Do not invent names, dates, amounts, rankings,
   appointments, policy rates, schemes or facts.

3. Do not pretend to have read the full article.

4. Do not infer details from a headline alone.

5. Exclude stories that have little competitive-exam value,
   such as routine local incidents, ordinary disruptions,
   generic political accusations and crime reports,
   unless there is a clearly supported major national
   or policy significance.

6. Prioritize:
   - Banking and Economy
   - RBI and financial institutions
   - Government schemes and policies
   - Reports, rankings and indices
   - National and International affairs
   - Important appointments and awards
   - Defence, Science and Technology
   - Important Environment news

7. Prefer official RBI and PIB announcements where
   the supplied data supports the relevant information.

8. Do not invent a connection to banking or static GK.

9. If information is too limited to produce a useful
   factual exam point, exclude that story.

10. Return fewer stories rather than filling the bulletin
    with weak or unsupported material.

11. Never fabricate RBI policy rates. Do not provide
    policy rates unless the supplied source explicitly
    contains the rate and its context.

12. Never create a false exam takeaway.

OUTPUT:
Return valid JSON only. No Markdown code fences.
Use this structure:

{{
  "date": "DD Month YYYY",
  "items": [
    {{
      "source_number": 1,
      "category": "Banking & Economy",
      "headline": "Concise factual headline",
      "what_happened": "Short explanation supported by input",
      "exam_point": "One useful supported exam fact"
    }}
  ]
}}

CATEGORY MUST BE ONE OF:

- Banking & Economy
- National & International
- Government Schemes & Reports
- Defence, Science & Technology
- Environment
- Appointments & Awards

RULES FOR ITEMS:

- Include the original source_number from the input.
- Include no more than {MAX_SELECTED_NEWS} items.
- Keep explanations concise and useful.
- Avoid repeating the same information.
- The exam_point must be explicitly supported by the input.
- If there are no suitable stories, return an empty items list.
- Do not create a static GK fact from general memory.
- Do not include fabricated statistics or extra details.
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
                        "You are a strict factual editor. "
                        "Return valid JSON only. "
                        "Never invent information."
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

    if not isinstance(content, str):
        raise RuntimeError(
            "Invalid response from summary service."
        )

    content = content.strip()

    # Handle accidental Markdown code fences.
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

    result = json.loads(content)

    if not isinstance(result, dict):
        raise RuntimeError(
            "Invalid bulletin format."
        )

    if not isinstance(result.get("items"), list):
        raise RuntimeError(
            "Bulletin is missing its items list."
        )

    return result


def generate_bulletin(news):

    for provider, key in [
        ("openrouter", OPENROUTER_KEY),
        ("groq", GROQ_KEY),
    ]:

        if not key:
            continue

        try:

            bulletin = request_bulletin(
                provider,
                news
            )

            logging.info(
                "Bulletin generation successful."
            )

            return bulletin

        except Exception as error:

            logging.warning(
                "Bulletin generation failed (%s): %s",
                provider,
                type(error).__name__,
            )

    return None


# =========================================================
# 7. VALIDATE AI OUTPUT AGAINST INPUT
# =========================================================

def validate_bulletin(bulletin, news):

    if not bulletin:
        return []

    valid_source_numbers = set(
        range(1, len(news) + 1)
    )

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

        if source_number not in valid_source_numbers:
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

        if not headline or not explanation or not exam_point:
            continue

        original = news[source_number - 1]

        validated.append({
            "source_number": source_number,
            "category": category,
            "headline": headline[:400],
            "what_happened": explanation[:1200],
            "exam_point": exam_point[:600],
            "source": original["source"],
            "link": original["link"],
        })

        seen_sources.add(source_number)

        if len(validated) >= MAX_SELECTED_NEWS:
            break

    return validated


# =========================================================
# 8. TELEGRAM HTML FORMAT
# =========================================================

CATEGORY_STYLE = {
    "Banking & Economy": "🟢",
    "National & International": "🔵",
    "Government Schemes & Reports": "🟡",
    "Defence, Science & Technology": "🟣",
    "Environment": "🌿",
    "Appointments & Awards": "🟠",
}


def safe_html(text):

    return html.escape(
        str(text or ""),
        quote=True,
    )


def build_telegram_message(items, today):

    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷",
        f"📅 <b>{safe_html(today)}</b>",
        "🏦 <b>BANKING & GA EXAM BULLETIN</b>",
        "🎯 SBI PO • IBPS PO",
        "",
        "🏆 <b>HIGH-YIELD EXAM POINTS ONLY</b>",
        "━━━━━━━━━━━━━━━━━━",
        "",
    ]

    if not items:

        lines.extend([
            "⚠️ No sufficiently useful stories passed "
            "the current selection criteria.",
            "",
            "Please check official sources manually.",
            "",
            "🪷 <b>Created by Ph</b>",
        ])

        return "\n".join(lines)

    grouped = {}

    for item in items:

        grouped.setdefault(
            item["category"],
            []
        ).append(item)

    counter = 0

    for category, category_items in grouped.items():

        emoji = CATEGORY_STYLE.get(
            category,
            "🔹"
        )

        lines.append(
            f"{emoji} <b>{safe_html(category.upper())}</b>"
        )

        lines.append("")

        for item in category_items:

            counter += 1

            headline = safe_html(
                item["headline"]
            )

            explanation = safe_html(
                item["what_happened"]
            )

            exam_point = safe_html(
                item["exam_point"]
            )

            link = safe_html(
                item["link"]
            )

            lines.extend([
                f"<b>{counter}. {headline}</b>",
                "",
                f"📌 {explanation}",
                "",
                f"🎯 <b>Exam Point:</b> {exam_point}",
                "",
                f'🔗 <a href="{link}">Original source</a>',
                "",
                "───────────────────",
                "",
            ])

    lines.extend([
        "🧠 <b>REVISION STRATEGY</b>",
        "Revise the important facts above. "
        "Verify figures and dates from the original "
        "official announcement before memorising them.",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "🪷 <b>Created by Ph</b>",
    ])

    message = "\n".join(lines)

    # Telegram sendMessage has a 4096-character limit.
    # Keep the post below that limit.
    if len(message) > 3900:

        message = message[:3850]

        # Avoid cutting through an HTML entity.
        message += (
            "\n\n━━━━━━━━━━━━━━━━━━\n"
            "🪷 <b>Created by Ph</b>"
        )

    return message


# =========================================================
# 9. RTF DOCUMENT GENERATOR
# =========================================================

def rtf_escape(text):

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
        elif code < 128:
            result.append(character)
        else:
            # RTF Unicode escape; signed 16-bit representation.
            if code <= 0xFFFF:
                signed = (
                    code if code < 32768
                    else code - 655
