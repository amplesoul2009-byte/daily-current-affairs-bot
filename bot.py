import os
import re
import json
import html
import logging
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape as xml_escape

import requests
import feedparser

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak,
    KeepTogether,
)

# =========================================================
# CONFIGURATION
# =========================================================

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")
GROQ_KEY = os.getenv("GROQ_API_KEY", "")

OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL", "openai/gpt-4o-mini"
)

GROQ_MODEL = os.getenv(
    "GROQ_MODEL", "llama-3.3-70b-versatile"
)

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)
TODAY = NOW.strftime("%d %B %Y")
DATE_FILE = NOW.strftime("%d-%m-%Y")

BOT_NAME = "Daily Current Affairs By Ph"
FOOTER = "Created by Ph"

MAX_FEED_ITEMS = 150
MAX_TELEGRAM_LENGTH = 3500
MAX_NEWS_AGE_DAYS = 4

SECTIONS = [
    "Banking & RBI",
    "Economy & Finance",
    "National Affairs & Government Schemes",
    "International Affairs",
    "Reports, Indexes & Rankings",
    "Appointments & Awards",
    "Defence, Science & Technology",
    "Environment & Important Days",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "DailyCurrentAffairsByPh/1.0"
})

# =========================================================
# RSS NEWS SOURCES
# =========================================================

RSS_FEEDS = [
    (
        "PIB",
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1"
    ),
    (
        "RBI",
        "https://www.rbi.org.in/pressreleases_rss.xml"
    ),
    (
        "The Hindu - National",
        "https://www.thehindu.com/news/national/feeder/default.rss"
    ),
    (
        "The Hindu - Business",
        "https://www.thehindu.com/business/feeder/default.rss"
    ),
    (
        "The Hindu - International",
        "https://www.thehindu.com/news/international/feeder/default.rss"
    ),
    (
        "The Hindu - Science",
        "https://www.thehindu.com/sci-tech/feeder/default.rss"
    ),
    (
        "Indian Express - India",
        "https://indianexpress.com/section/india/feed/"
    ),
    (
        "Indian Express - World",
        "https://indianexpress.com/section/world/feed/"
    ),
    (
        "Indian Express - Business",
        "https://indianexpress.com/section/business/feed/"
    ),
    (
        "Business Standard",
        "https://www.business-standard.com/rss/latest.rss"
    ),
    (
        "Economic Times - Economy",
        "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms"
    ),
    (
        "Economic Times - Banking",
        "https://economictimes.indiatimes.com/industry/banking/finance/banking/rssfeeds/13358259.cms"
    ),
    (
        "Livemint - Economy",
        "https://www.livemint.com/rss/economy"
    ),
]

# =========================================================
# COLLECT NEWS
# =========================================================

def clean_text(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def parse_published(entry):
    parsed = entry.get("published_parsed")

    if not parsed:
        parsed = entry.get("updated_parsed")

    if not parsed:
        return None

    try:
        from datetime import timezone
        from time import mktime

        dt = datetime.fromtimestamp(
            mktime(parsed), tz=timezone.utc
        )
        return dt.astimezone(IST)
    except (ValueError, OverflowError, OSError):
        return None


def collect_news():
    collected = []
    seen_urls = set()
    seen_titles = set()

    cutoff = NOW - timedelta(days=MAX_NEWS_AGE_DAYS)

    for source, feed_url in RSS_FEEDS:
        try:
            logging.info("Reading feed: %s", source)

            response = SESSION.get(
                feed_url,
                timeout=20
            )
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            for entry in feed.entries:
                title = clean_text(entry.get("title", ""))
                url = entry.get("link", "").strip()

                summary = clean_text(
                    entry.get("summary", "")
                )

                if not title or not url:
                    continue

                if not url.startswith(("https://", "http://")):
                    continue

                published = parse_published(entry)

                # Keep recent articles when their dates are available.
                if published and published < cutoff:
                    continue

                normalized_title = title.lower()

                if url in seen_urls:
                    continue

                if normalized_title in seen_titles:
                    continue

                seen_urls.add(url)
                seen_titles.add(normalized_title)

                collected.append({
                    "title": title,
                    "summary": summary[:1500],
                    "source": source,
                    "url": url,
                    "published": (
                        published.strftime("%d %b %Y")
                        if published else "Date unavailable"
                    ),
                })

        except Exception as exc:
            logging.warning(
                "Feed unavailable (%s): %s",
                source,
                str(exc)[:200]
            )

    logging.info("Collected %d articles", len(collected))

    return collected[:MAX_FEED_ITEMS]


# =========================================================
# AI PROVIDERS
# =========================================================

def call_openrouter(prompt):
    if not OPENROUTER_KEY:
        return None

    response = SESSION.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {OPENROUTER_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": (
                "https://github.com/"
                "amplesoul2009-byte/daily-current-affairs-bot"
            ),
            "X-Title": BOT_NAME,
        },
        json={
            "model": OPENROUTER_MODEL,
            "temperature": 0.1,
            "max_tokens": 12000,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return only valid JSON. "
                        "Never invent facts, figures, dates, "
                        "appointments, or source URLs."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "response_format": {
                "type": "json_object"
            },
        },
        timeout=120,
    )

    if not response.ok:
        raise RuntimeError(
            f"OpenRouter HTTP {response.status_code}: "
            f"{response.text[:300]}"
        )

    return response.json()["choices"][0]["message"]["content"]


def call_groq(prompt):
    if not GROQ_KEY:
        return None

    response = SESSION.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {GROQ_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GROQ_MODEL,
            "temperature": 0.1,
            "max_tokens": 12000,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return only valid JSON. "
                        "Never invent facts or source URLs."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "response_format": {
                "type": "json_object"
            },
        },
        timeout=120,
    )

    if not response.ok:
        raise RuntimeError(
            f"Groq HTTP {response.status_code}: "
            f"{response.text[:300]}"
        )

    return response.json()["choices"][0]["message"]["content"]


def generate_ai_json(prompt):
    errors = []

    for provider in (call_openrouter, call_groq):
        try:
            result = provider(prompt)

            if result:
                parsed = json.loads(result)

                if isinstance(parsed, dict):
                    return parsed

                errors.append(
                    f"{provider.__name__}: JSON root is not an object"
                )

        except Exception as exc:
            errors.append(
                f"{provider.__name__}: {str(exc)[:250]}"
            )
            logging.exception(
                "%s failed", provider.__name__
            )

    raise RuntimeError(
        "Both AI providers failed. " + " | ".join(errors)
    )


# =========================================================
# GENERATE NEWS AND QUIZ
# =========================================================

def generate_bulletin(articles):
    if not articles:
        raise RuntimeError(
            "No RSS articles were collected. "
            "Cannot generate a source-grounded bulletin."
        )

    # The model receives numbered source material.
    source_material = []

    for index, article in enumerate(articles):
        source_material.append({
            "source_index": index,
            "title": article["title"],
            "summary": article["summary"],
            "publisher": article["source"],
            "published": article["published"],
        })

    prompt = f"""
Create a high-quality Indian banking-exam current-affairs
bulletin for SBI PO and IBPS PO mains.

DATE: {TODAY}

Use exactly these eight section names:
{json.dumps(SECTIONS, ensure_ascii=False)}

NEWS RULES:
1. Select at least 5 important stories per section when
   suitable source material exists.
2. Aim for 40 or more stories in total when supported.
3. Never fabricate stories to fill a quota.
4. Use only the supplied articles.
5. Do not infer unsupported facts or figures.
6. Each story must have a short headline, what happened,
   and 2 to 4 concise exam points.
7. source_index must point to the supplied article.
8. Avoid duplicates and trivial news.
9. Prefer important RBI, banking, economy, government,
   international, reports, appointments, defence, science,
   environment, and important-day news.
10. If a section lacks credible stories, return fewer.

QUIZ RULES:
1. Create 8 to 10 useful multiple-choice questions based
   only on selected stories.
2. Each question must have exactly 4 answer options.
3. Exactly one option must be correct.
4. Include a short factual explanation.
5. Do not invent dates, figures, names, or facts.
6. Include the source_index supporting each question.

Return a single JSON object with this exact structure:

{{
  "sections": [
    {{
      "name": "Banking & RBI",
      "items": [
        {{
          "headline": "Headline",
          "what_happened": "Short factual summary",
          "exam_points": ["Point one", "Point two"],
          "source_index": 0
        }}
      ]
    }}
  ],
  "quiz": [
    {{
      "question": "Question text?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_option_id": 0,
      "explanation": "Short factual explanation",
      "source_index": 0
    }}
  ]
}}

Include all eight sections, even if some have no items.

SOURCE ARTICLES:
{json.dumps(source_material, ensure_ascii=False)}
"""

    result = generate_ai_json(prompt)

    # Attach source URLs from our own RSS collection.
    for section in result.get("sections", []):
        for item in section.get("items", []):
            try:
                index = int(item["source_index"])

                if 0 <= index < len(articles):
                    item["url"] = articles[index]["url"]
                    item["source"] = articles[index]["source"]
                else:
                    item["url"] = ""
                    item["source"] = ""
            except (KeyError, TypeError, ValueError):
                item["url"] = ""
                item["source"] = ""

    for question in result.get("quiz", []):
        try:
            index = int(question["source_index"])

            if 0 <= index < len(articles):
                question["url"] = articles[index]["url"]
            else:
                question["url"] = ""
        except (KeyError, TypeError, ValueError):
            question["url"] = ""

    return result
    # =========================================================
# VALIDATE AI OUTPUT
# =========================================================

def validate_bulletin(data):
    if not isinstance(data, dict):
        raise ValueError("AI output must be a JSON object.")

    raw_sections = data.get("sections", [])
    raw_quiz = data.get("quiz", [])

    if not isinstance(raw_sections, list):
        raw_sections = []

    if not isinstance(raw_quiz, list):
        raw_quiz = []

    valid_sections = []
    seen_urls = set()
    seen_headlines = set()

    for section_name in SECTIONS:
        matching = next(
            (
                section for section in raw_sections
                if isinstance(section, dict)
                and section.get("name") == section_name
            ),
            {},
        )

        valid_items = []

        for item in matching.get("items", []):
            if not isinstance(item, dict):
                continue

            headline = clean_text(item.get("headline", ""))
            summary = clean_text(
                item.get("what_happened", "")
            )
            url = item.get("url", "")

            if not headline or not summary:
                continue

            if not url.startswith(("https://", "http://")):
                continue

            normalized = headline.lower()

            if normalized in seen_headlines or url in seen_urls:
                continue

            points = item.get("exam_points", [])

            if not isinstance(points, list):
                points = []

            points = [
                clean_text(str(point))
                for point in points
                if clean_text(str(point))
            ][:4]

            item["headline"] = headline
            item["what_happened"] = summary
            item["exam_points"] = points
            item["url"] = url
            item["source"] = clean_text(
                item.get("source", "")
            )

            valid_items.append(item)
            seen_headlines.add(normalized)
            seen_urls.add(url)

        valid_sections.append({
            "name": section_name,
            "items": valid_items,
        })

    valid_quiz = []
    seen_questions = set()

    for question in raw_quiz:
        if not isinstance(question, dict):
            continue

        text = clean_text(question.get("question", ""))
        options = question.get("options", [])
        explanation = clean_text(
            question.get("explanation", "")
        )

        if not text or not isinstance(options, list):
            continue

        options = [
            clean_text(str(option))
            for option in options
        ]

        if len(options) != 4 or any(not option for option in options):
            continue

        if len({option.lower() for option in options}) != 4:
            continue

        try:
            correct = int(question["correct_option_id"])
        except (KeyError, TypeError, ValueError):
            continue

        if correct not in range(4):
            continue

        url = question.get("url", "")

        if not url.startswith(("https://", "http://")):
            continue

        if text.lower() in seen_questions:
            continue

        question["question"] = text
        question["options"] = options
        question["correct_option_id"] = correct
        question["explanation"] = explanation[:180]
        question["url"] = url

        valid_quiz.append(question)
        seen_questions.add(text.lower())

    data["sections"] = valid_sections
    data["quiz"] = valid_quiz

    return data


# =========================================================
# TELEGRAM API
# =========================================================

def telegram_api(method, payload=None, files=None):
    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_TOKEN}/{method}"
    )

    response = requests.post(
        url,
        data=payload,
        files=files,
        timeout=60,
    )

    response.raise_for_status()
    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram {method} failed: "
            f"{result.get('description', 'Unknown error')}"
        )

    return result["result"]


def split_message(text, limit=MAX_TELEGRAM_LENGTH):
    chunks = []
    current = ""

    for line in text.split("\n"):
        candidate = current + ("\n" if current else "") + line

        if len(candidate) > limit and current:
            chunks.append(current)
            current = line
        else:
            current = candidate

    if current:
        chunks.append(current)

    return chunks


# =========================================================
# TELEGRAM CURRENT-AFFAIRS BULLETIN
# =========================================================

def build_telegram_messages(data):
    messages = [
        f"<b>🪷 DAILY CURRENT AFFAIRS BY PH</b>\n"
        f"<b>📅 {html.escape(TODAY)}</b>\n"
        f"<i>SBI PO • IBPS PO • Banking Exams</i>\n"
    ]

    total = 0

    for section in data["sections"]:
        items = section["items"]

        messages.append(
            f"\n<b>━━━━━━━━━━━━━━━━━━</b>\n"
            f"<b>📌 {html.escape(section['name'])}</b>\n"
        )

        if not items:
            messages.append(
                "<i>No suitable verified story collected.</i>\n"
            )
            continue

        for item in items:
            total += 1

            block = (
                f"\n<b>{total}. "
                f"{html.escape(item['headline'])}</b>\n"
                f"{html.escape(item['what_happened'])}\n"
            )

            if item["exam_points"]:
                block += "<b>🎯 EXAM POINTS</b>\n"

                for point in item["exam_points"]:
                    block += (
                        f"• {html.escape(point)}\n"
                    )

            block += (
                f'🔗 <a href="{html.escape(item["url"], quote=True)}">'
                f"Original source</a>\n"
            )

            messages.append(block)

    messages.append(
        f"\n<b>📰 Total stories: {total}</b>\n"
        f"<i>{FOOTER}</i>"
    )

    full_text = "".join(messages)

    return split_message(full_text)


def send_bulletin(data):
    for message in build_telegram_messages(data):
        telegram_api(
            "sendMessage",
            {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            },
        )


# =========================================================
# TELEGRAM QUIZ POLLS
# =========================================================

def send_quiz_polls(data):
    quiz = data.get("quiz", [])

    if not quiz:
        telegram_api(
            "sendMessage",
            {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": (
                    "🪷 <b>Daily Current Affairs Quiz</b>\n\n"
                    "No valid quiz questions could be generated "
                    "from today's collected news.\n\n"
                    f"<i>{FOOTER}</i>"
                ),
                "parse_mode": "HTML",
            },
        )
        return

    telegram_api(
        "sendMessage",
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": (
                f"🧠 <b>DAILY CURRENT AFFAIRS QUIZ</b>\n"
                f"📅 {html.escape(TODAY)}\n\n"
                f"Answer the following questions for "
                f"SBI PO / IBPS PO preparation.\n"
                f"Questions: {len(quiz)}\n\n"
                f"<i>{FOOTER}</i>"
            ),
            "parse_mode": "HTML",
        },
    )

    for number, question in enumerate(quiz, start=1):
        options = question["options"]

        explanation = question.get("explanation", "")
        source_url = question.get("url", "")

        if source_url:
            explanation += f"\n\nSource: {source_url}"

        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "question": (
                f"Q{number}. {question['question']}"
            )[:300],
            "options": json.dumps(
                [
                    {"text": option[:100]}
                    for option in options
                ],
                ensure_ascii=False,
            ),
            "type": "quiz",
            "correct_option_id": question[
                "correct_option_id"
            ],
            "is_anonymous": "true",
            "explanation": explanation[:200],
        }

        telegram_api("sendPoll", payload)


# =========================================================
# PDF DOCUMENT
# =========================================================

def pdf_safe(value):
    value = str(value or "")
    value = re.sub(
        r"[\U00010000-\U0010ffff]",
        "",
        value,
    )
    return html.escape(value).replace("\n", "<br/>")


def create_pdf(data, filepath):
    document = SimpleDocTemplate(
        filepath,
        pagesize=A4,
        rightMargin=17 * mm,
        leftMargin=17 * mm,
        topMargin=17 * mm,
        bottomMargin=18 * mm,
        title=f"Daily Current Affairs By Ph - {TODAY}",
        author="Ph",
    )

    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        name="BulletinTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=25,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#17365D"),
        spaceAfter=8,
    ))

    styles.add(ParagraphStyle(
        name="SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.white,
        backColor=colors.HexColor("#17365D"),
        borderPadding=7,
        spaceBefore=12,
        spaceAfter=8,
    ))

    styles.add(ParagraphStyle(
        name="StoryTitle",
        parent=styles["Heading3"],
        fontSize=10,
        leading=13,
        textColor=colors.HexColor("#17365D"),
        spaceBefore=8,
        spaceAfter=4,
    ))

    styles.add(ParagraphStyle(
        name="StoryBody",
        parent=styles["BodyText"],
        fontSize=9,
        leading=13,
        spaceAfter=4,
    ))

    story = [
        Paragraph("DAILY CURRENT AFFAIRS BY PH", styles["BulletinTitle"]),
        Paragraph(
            f"<b>{pdf_safe(TODAY)}</b><br/>"
            "SBI PO | IBPS PO | Banking Exams",
            styles["BodyText"],
        ),
        Spacer(1, 12),
    ]

    total = 0

    for section in data["sections"]:
        story.append(
            Paragraph(
                pdf_safe(section["name"]),
                styles["SectionHeading"],
            )
        )

        if not section["items"]:
            story.append(
                Paragraph(
                    "No suitable verified story collected.",
                    styles["StoryBody"],
                )
            )
            continue

        for item in section["items"]:
            total += 1

            elements = [
                Paragraph(
                    f"{total}. {pdf_safe(item['headline'])}",
                    styles["StoryTitle"],
                ),
                Paragraph(
                    pdf_safe(item["what_happened"]),
                    styles["StoryBody"],
                ),
                Paragraph(
                    "<b>EXAM POINTS</b>",
                    styles["StoryBody"],
                ),
            ]

            for point in item["exam_points"]:
                elements.append(
                    Paragraph(
                        f"- {pdf_safe(point)}",
                        styles["StoryBody"],
                    )
                )

            url = html.escape(item["url"], quote=True)

            elements.append(
                Paragraph(
                    f'<link href="{url}" color="#0563C1">'
                    "Open original source</link>",
                    styles["StoryBody"],
                )
            )

            elements.append(Spacer(1, 5))
            story.append(KeepTogether(elements))

    story.append(Spacer(1, 12))
    story.append(
        Paragraph(
            f"<b>Total stories: {total}</b><br/>"
            "Created by Ph",
            styles["StoryBody"],
        )
    )

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawCentredString(
            A4[0] / 2,
            9 * mm,
            f"Created by Ph | Page {doc.page}",
        )
        canvas.restoreState()

    document.build(
        story,
        onFirstPage=footer,
        onLaterPages=footer,
    )


# =========================================================
# RTF DOCUMENT
# =========================================================

def rtf_escape(value):
    output = []

    for char in str(value or ""):
        code = ord(char)

        if char == "\\":
            output.append("\\\\")
        elif char == "{":
            output.append("\\{")
        elif char == "}":
            output.append("\\}")
        elif char == "\n":
            output.append("\\line ")
        elif 32 <= code <= 126:
            output.append(char)
        elif code <= 0xFFFF:
            signed = code if code < 32768 else code - 65536
            output.append(f"\\u{signed}?")
        else:
            value32 = code - 0x10000
            high = 0xD800 + (value32 >> 10)
            low = 0xDC00 + (value32 & 0x3FF)

            for unit in (high, low):
                signed = unit if unit < 32768 else unit - 65536
                output.append(f"\\u{signed}?")

    return "".join(output)


def create_rtf(data, filepath):
    parts = [
        r"{\rtf1\ansi\deff0",
        r"{\fonttbl{\f0 Arial;}}",
        r"{\colortbl;\red23\green54\blue93;"
        r"\red0\green90\blue160;}",
        r"\f0\fs22 ",
        r"\qc\b\cf1\fs36 DAILY CURRENT AFFAIRS BY PH\b0\par ",
        r"\fs24 " + rtf_escape(TODAY) + r"\par ",
        r"SBI PO | IBPS PO | Banking Exams\par\par ",
        r"\ql ",
    ]

    total = 0

    for section in data["sections"]:
        parts.append(
            r"\par\cf1\b\fs28 "
            + rtf_escape(section["name"])
            + r"\b0\cf0\fs22\par "
        )

        if not section["items"]:
            parts.append(
                r"No suitable verified story collected.\par "
            )
            continue

        for item in section["items"]:
            total += 1

            parts.append(
                r"\par\b "
                + rtf_escape(
                    f"{total}. {item['headline']}"
                )
                + r"\b0\par "
            )

            parts.append(
                rtf_escape(item["what_happened"])
                + r"\par "
            )

            parts.append(r"\b EXAM POINTS\b0\par ")

            for point in item["exam_points"]:
                parts.append(
                    r"- " + rtf_escape(point) + r"\par "
                )

            url = item["url"].replace("}", "%7D").replace("{", "%7B")

            parts.append(
                r'{\field{\*\fldinst HYPERLINK "'
                + url
                + r'"}{\fldrslt\cf2\ul Open original source\ulnone\cf0}}'
                + r"\par "
            )
            

    parts.append(
        r"\par\b Total stories: "
        + str(total)
        + r"\b0\par\par Created by Ph\par}"
    )

    with open(filepath, "w", encoding="ascii") as file:
        file.write("".join(parts))
    # =========================================================
# SEND PDF AND RTF TO TELEGRAM
# =========================================================

def send_document(filepath, caption):
    filename = os.path.basename(filepath)

    with open(filepath, "rb") as document:
        telegram_api(
            "sendDocument",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption[:900],
            },
            files={
                "document": (
                    filename,
                    document,
                )
            },
        )


# =========================================================
# MAIN WORKFLOW
# =========================================================

def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError(
            "Missing TELEGRAM_BOT_TOKEN GitHub secret."
        )

    if not TELEGRAM_CHAT_ID:
        raise RuntimeError(
            "Missing TELEGRAM_CHAT_ID GitHub secret."
        )

    if not OPENROUTER_KEY and not GROQ_KEY:
        raise RuntimeError(
            "Configure OPENROUTER_API_KEY or GROQ_API_KEY."
        )

    logging.info(
        "Starting %s for %s",
        BOT_NAME,
        TODAY,
    )

    # Step 1: Collect source articles.
    articles = collect_news()

    if not articles:
        raise RuntimeError(
            "No RSS news was collected. "
            "Check feed availability and internet access."
        )

    # Step 2: Generate news bulletin and quiz.
    generated = generate_bulletin(articles)

    # Step 3: Validate the AI output.
    bulletin = validate_bulletin(generated)

    story_count = sum(
        len(section["items"])
        for section in bulletin["sections"]
    )

    logging.info(
        "Validated %d stories and %d quiz questions.",
        story_count,
        len(bulletin["quiz"]),
    )

    # Step 4: Send the main bulletin.
    send_bulletin(bulletin)

    # Step 5: Send PDF and RTF.
    with tempfile.TemporaryDirectory() as temp_dir:
        pdf_path = os.path.join(
            temp_dir,
            f"Daily_Banking_Bulletin_{DATE_FILE}.pdf",
        )

        rtf_path = os.path.join(
            temp_dir,
            f"Daily_Banking_Bulletin_{DATE_FILE}.rtf",
        )

        create_pdf(bulletin, pdf_path)
        create_rtf(bulletin, rtf_path)

        send_document(
            pdf_path,
            f"Daily Current Affairs PDF | {TODAY} | Created by Ph",
        )

        send_document(
            rtf_path,
            f"Editable Current Affairs RTF | {TODAY} | Created by Ph",
        )

    # Step 6: Publish quiz questions as Telegram quiz polls.
    send_quiz_polls(bulletin)

    logging.info(
        "Completed successfully. Stories=%d, Quiz=%d",
        story_count,
        len(bulletin["quiz"]),
    )


if __name__ == "__main__":
    main()
