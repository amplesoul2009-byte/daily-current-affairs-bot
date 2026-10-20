import os
import re
import json
import html
import time
import random
import logging
import tempfile
import hashlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import requests
import feedparser


# =========================================================
# LAYER 1 — CONFIGURATION
# =========================================================

BOT_TOKEN = os.getenv("MAIN_BOT_TOKEN", os.getenv("TELEGRAM_MAIN_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))).strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "")

OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()

OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL",
    "openai/gpt-4o-mini"
)

# Groq retired llama-3.3-70b-versatile for standard developer-tier use.
# If FadeHost still has the old GROQ_MODEL environment variable, migrate it
# automatically so the old setting cannot keep breaking generation.
GROQ_MODEL = os.getenv(
    "GROQ_MODEL",
    "openai/gpt-oss-120b"
).strip()

if GROQ_MODEL == "llama-3.3-70b-versatile":
    GROQ_MODEL = "openai/gpt-oss-120b"

# Optional image-generation API.
IMAGE_API_URL = os.getenv("IMAGE_API_URL", "")
IMAGE_API_KEY = os.getenv("IMAGE_API_KEY", "")
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)

TODAY = NOW.strftime("%d %B %Y")
CURRENT_DATE = TODAY
DATE_FILE = NOW.strftime("%d-%m-%Y")

BOT_NAME = "Daily Current Affairs By Ph"

MAX_FEED_ITEMS = 150
MAX_AGE_DAYS = 4
MAX_TELEGRAM_LENGTH = 3500
MAX_IMAGES_PER_BULLETIN = 5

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
# RSS FEEDS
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
        "The Hindu National",
        "https://www.thehindu.com/news/national/feeder/default.rss"
    ),
    (
        "The Hindu Business",
        "https://www.thehindu.com/business/feeder/default.rss"
    ),
    (
        "The Hindu International",
        "https://www.thehindu.com/news/international/feeder/default.rss"
    ),
    (
        "The Hindu Science",
        "https://www.thehindu.com/sci-tech/feeder/default.rss"
    ),
    (
        "The Hindu Environment",
        "https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss"
    ),
    (
        "Indian Express India",
        "https://indianexpress.com/section/india/feed/"
    ),
    (
        "Indian Express World",
        "https://indianexpress.com/section/world/feed/"
    ),
    (
        "Indian Express Business",
        "https://indianexpress.com/section/business/feed/"
    ),
    (
        "Business Standard",
        "https://www.business-standard.com/rss/latest.rss"
    ),
    (
        "Economic Times Economy",
        "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms"
    ),
    (
        "Economic Times Banking",
        "https://economictimes.indiatimes.com/industry/banking/finance/banking/rssfeeds/13358259.cms"
    ),
    (
        "Livemint Economy",
        "https://www.livemint.com/rss/economy"
    ),
]


# =========================================================
# TEXT HELPERS
# =========================================================

def clean_text(value):
    value = re.sub(
        r"<[^>]*>",
        " ",
        str(value or "")
    )

    value = html.unescape(value)

    return re.sub(
        r"\s+",
        " ",
        value
    ).strip()


def safe_url(value):
    if not value:
        return False

    parsed = urlparse(value)

    return (
        parsed.scheme in ("https", "http")
        and bool(parsed.netloc)
    )


def parse_published(entry):
    parsed = (
        entry.get("published_parsed")
        or entry.get("updated_parsed")
    )

    if not parsed:
        return None

    try:
        from calendar import timegm

        result = datetime.fromtimestamp(
            timegm(parsed),
            timezone.utc,
        )

        return result.astimezone(IST)

    except (ValueError, OverflowError, OSError):
        return None


def extract_image_url(entry):
    candidates = []

    for media in entry.get("media_content", []):
        if isinstance(media, dict):
            candidates.append(
                media.get("url", "")
            )

    for media in entry.get("media_thumbnail", []):
        if isinstance(media, dict):
            candidates.append(
                media.get("url", "")
            )

    for link in entry.get("links", []):
        if (
            isinstance(link, dict)
            and "image" in link.get("type", "").lower()
        ):
            candidates.append(
                link.get("href", "")
            )

    for candidate in candidates:
        if safe_url(candidate):
            return candidate

    return ""


# =========================================================
# COLLECT NEWS FROM RSS FEEDS
# =========================================================

def collect_news():
    articles = []

    seen_urls = set()
    seen_titles = set()

    cutoff = NOW - timedelta(
        days=MAX_AGE_DAYS
    )

    for source, feed_url in RSS_FEEDS:
        try:
            logging.info(
                "Reading RSS: %s",
                source
            )

            response = SESSION.get(
                feed_url,
                timeout=20,
            )

            response.raise_for_status()

            feed = feedparser.parse(
                response.content
            )

            for entry in feed.entries:
                title = clean_text(
                    entry.get("title", "")
                )

                url = entry.get(
                    "link",
                    ""
                ).strip()

                if not title or not safe_url(url):
                    continue

                published = parse_published(entry)

                if published and published < cutoff:
                    continue

                normalized_title = title.casefold()

                if url in seen_urls:
                    continue

                if normalized_title in seen_titles:
                    continue

                summary = clean_text(
                    entry.get("summary", "")
                )

                image_url = extract_image_url(entry)

                articles.append({
                    "title": title,
                    "summary": summary[:1800],
                    "source": source,
                    "url": url,
                    "published": (
                        published.strftime("%d %b %Y")
                        if published
                        else "Date unavailable"
                    ),
                    "image_url": image_url,
                })

                seen_urls.add(url)
                seen_titles.add(normalized_title)

        except Exception as exc:
            logging.warning(
                "RSS failed for %s: %s",
                source,
                str(exc)[:250],
            )

    logging.info(
        "Collected %d unique articles",
        len(articles)
    )

    return articles[:MAX_FEED_ITEMS]


# =========================================================
# OPENROUTER AI
# =========================================================

def call_openrouter(prompt):
    if not OPENROUTER_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY is missing or empty in the generator process."
        )

    response = SESSION.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": (
                f"Bearer {OPENROUTER_KEY}"
            ),
            "Content-Type": "application/json",
            "HTTP-Referer": (
                "https://github.com/"
                "amplesoul2009-byte/"
                "daily-current-affairs-bot"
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
                        "Return valid JSON only. "
                        "Never invent facts, figures, dates, "
                        "people, events, or sources."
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


# =========================================================
# GROQ AI
# =========================================================

def call_groq(prompt):
    if not GROQ_KEY:
        raise RuntimeError(
            "GROQ_API_KEY is missing or empty in the generator process."
        )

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
                        "Return valid JSON only. "
                        "Use only supplied facts. "
                        "Never fabricate details."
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


# =========================================================
# GENERATE AI JSON
# =========================================================

def generate_ai_json(prompt):
    errors = []

    for provider in (
        call_openrouter,
        call_groq,
    ):
        try:
            result = provider(prompt)

            if result is None:
                key_name = (
                    "OPENROUTER_API_KEY"
                    if provider is call_openrouter
                    else "GROQ_API_KEY"
                )
                errors.append(
                    f"{provider.__name__}: {key_name} is missing or empty"
                )
                continue

            if result:
                data = json.loads(result)

                if isinstance(data, dict):
                    return data

                errors.append(
                    f"{provider.__name__}: "
                    "invalid JSON object"
                )
            else:
                errors.append(
                    f"{provider.__name__}: empty response"
                )

        except Exception as exc:
            errors.append(
                f"{provider.__name__}: "
                f"{str(exc)[:200]}"
            )

            logging.exception(
                "AI provider %s failed",
                provider.__name__,
            )

    raise RuntimeError(
        "No AI provider returned valid JSON: "
        + " | ".join(errors)
    )


# =========================================================
# GENERATE NEWS BULLETIN AND QUIZ
# =========================================================

def generate_bulletin(articles):
    if not articles:
        raise RuntimeError(
            "No source articles available; "
            "refusing to invent news."
        )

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
Prepare a current-affairs bulletin for Indian banking exams:
SBI PO and IBPS PO mains.

Date: {TODAY}

Use these exact sections:
{json.dumps(SECTIONS, ensure_ascii=False)}

NEWS REQUIREMENTS:
- Target at least 5 important items per section if supported.
- Aim for 40 items or more only when the sources justify it.
- Never fill a quota with invented or trivial stories.
- Use only the supplied articles.
- Distinguish reported claims from confirmed facts.
- Summaries should be concise and factual.
- Give 2 to 4 useful exam points per story.
- Every story must reference a valid source_index.
- Avoid duplicates.
- Keep a section empty if no suitable story exists.

QUIZ REQUIREMENTS:
- Create 8 to 10 exam-quality MCQs if supported.
- Exactly 4 distinct options per question.
- Exactly one correct option.
- correct_option_id is zero-based (0, 1, 2, or 3).
- Include a short explanation supported by source material.
- Every question must include source_index.
- Avoid ambiguous, opinion-based, or unsupported questions.
- Include a supporting fact copied or closely paraphrased
  from the supplied source material.

Return JSON:
{{
  "sections": [
    {{
      "name": "Banking & RBI",
      "items": [
        {{
          "headline": "Headline",
          "what_happened": "Factual summary",
          "exam_points": ["Point 1", "Point 2"],
          "source_index": 0
        }}
      ]
    }}
  ],
  "quiz": [
    {{
      "question": "Question?",
      "options": ["A", "B", "C", "D"],
      "correct_option_id": 0,
      "explanation": "Explanation",
      "supporting_fact": "Fact supported by the source",
      "source_index": 0
    }}
  ]
}}

Return all eight sections.

SOURCE ARTICLES:
{json.dumps(source_material, ensure_ascii=False)}
"""

    result = generate_ai_json(prompt)

    # Connect each AI-generated story to its original source.
    for section in result.get("sections", []):
        if not isinstance(section, dict):
            continue

        for item in section.get("items", []):
            if not isinstance(item, dict):
                continue

            try:
                index = int(item["source_index"])
                article = articles[index]

                item["url"] = article["url"]
                item["source"] = article["source"]
                item["image_url"] = article.get(
                    "image_url",
                    ""
                )
                item["source_title"] = article["title"]

            except (
                KeyError,
                TypeError,
                ValueError,
                IndexError,
            ):
                item["url"] = ""
                item["source"] = ""
                item["image_url"] = ""
                item["source_title"] = ""

    # Connect every quiz question to its source.
    for question in result.get("quiz", []):
        if not isinstance(question, dict):
            continue

        try:
            index = int(question["source_index"])
            article = articles[index]

            question["url"] = article["url"]
            question["source_title"] = article["title"]

            question["supporting_source_text"] = (
                article["title"]
                + " "
                + article["summary"]
            )

        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError,
        ):
            question["url"] = ""
            question["source_title"] = ""
            question["supporting_source_text"] = ""

    return result


# =========================================================
# END OF LAYER 1
# =========================================================

# =========================================================
# LAYER 2 — NEWS VALIDATION, IMAGES & RTF DOCUMENT
# =========================================================

from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
from pathlib import Path


# =========================================================
# VALIDATE NEWS
# =========================================================

def validate_bulletin(bulletin):
    if not isinstance(bulletin, dict):
        raise ValueError("Invalid bulletin format.")

    raw_sections = bulletin.get("sections", [])

    if not isinstance(raw_sections, list):
        raise ValueError("Invalid sections format.")

    valid_sections = []
    seen_stories = set()

    for section in raw_sections:
        if not isinstance(section, dict):
            continue

        section_name = clean_text(
            section.get("name", "")
        )

        if section_name not in SECTIONS:
            continue

        raw_stories = section.get(
            "stories",
            section.get("items", [])
        )

        if not isinstance(raw_stories, list):
            continue

        valid_stories = []

        for story in raw_stories:
            if not isinstance(story, dict):
                continue

            headline = clean_text(
                story.get("headline", "")
            )

            summary = clean_text(
                story.get(
                    "summary",
                    story.get("what_happened", "")
                )
            )

            url = story.get("url", "")

            if not headline or not summary:
                continue

            if not safe_url(url):
                continue

            # Keep only stories with an original source URL.
            identity = headline.casefold()

            if identity in seen_stories:
                continue

            seen_stories.add(identity)

            raw_points = story.get(
                "exam_points",
                []
            )

            if not isinstance(raw_points, list):
                raw_points = []

            exam_points = [
                clean_text(point)
                for point in raw_points
                if clean_text(point)
            ][:4]

            valid_stories.append({
                "headline": headline,
                "summary": summary,
                "exam_points": exam_points,
                "url": url,
                "source": clean_text(
                    story.get("source", "")
                ),
                "source_title": clean_text(
                    story.get("source_title", headline)
                ),
                "image_url": story.get(
                    "image_url",
                    ""
                ),
            })

        valid_sections.append({
            "name": section_name,
            "stories": valid_stories,
        })

    if not any(
        section["stories"]
        for section in valid_sections
    ):
        raise ValueError(
            "No valid source-linked stories survived validation."
        )

    return {
        "sections": valid_sections,
        "quiz": validate_quiz(
            bulletin.get("quiz", [])
        ),
    }


# =========================================================
# VALIDATE QUIZ QUESTIONS
# =========================================================

def validate_quiz(raw_quiz):
    if not isinstance(raw_quiz, list):
        return []

    valid_questions = []
    seen_questions = set()

    for question in raw_quiz:
        if not isinstance(question, dict):
            continue

        question_text = clean_text(
            question.get("question", "")
        )

        options = question.get(
            "options",
            []
        )

        url = question.get("url", "")

        try:
            correct_id = int(
                question.get("correct_option_id", -1)
            )
        except (TypeError, ValueError):
            continue

        if not isinstance(options, list):
            continue

        options = [
            clean_text(option)
            for option in options
        ]

        if len(options) != 4:
            continue

        if any(not option for option in options):
            continue

        if len(set(options)) != 4:
            continue

        if correct_id not in range(4):
            continue

        if not question_text or not safe_url(url):
            continue

        identity = question_text.casefold()

        if identity in seen_questions:
            continue

        seen_questions.add(identity)

        explanation = clean_text(
            question.get("explanation", "")
        )

        supporting_fact = clean_text(
            question.get("supporting_fact", "")
        )

        valid_questions.append({
            "question": question_text,
            "options": options,
            "correct_option_id": correct_id,
            "explanation": explanation,
            "supporting_fact": supporting_fact,
            "url": url,
            "source_title": clean_text(
                question.get("source_title", "")
            ),
            "supporting_source_text": clean_text(
                question.get(
                    "supporting_source_text",
                    ""
                )
            ),
        })

    return valid_questions


# =========================================================
# DOWNLOAD SOURCE IMAGES
# =========================================================

def download_image(image_url):
    if not safe_url(image_url):
        return None

    try:
        response = SESSION.get(
            image_url,
            timeout=15,
            stream=True,
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type",
            ""
        ).lower()

        if not content_type.startswith("image/"):
            return None

        content = bytearray()

        for chunk in response.iter_content(
            chunk_size=8192
        ):
            content.extend(chunk)

            if len(content) > 5 * 1024 * 1024:
                return None

        image = Image.open(
            BytesIO(content)
        )

        image.verify()

        image = Image.open(
            BytesIO(content)
        ).convert("RGB")

        image.thumbnail((1000, 600))

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=85,
        )

        return output.getvalue()

    except Exception as exc:
        logging.warning(
            "Image download failed: %s",
            str(exc)[:200],
        )

        return None


# =========================================================
# OPTIONAL AI IMAGE GENERATION
# =========================================================

def generate_ai_illustration(prompt):
    """
    Optional OpenAI-compatible image endpoint.

    Configure IMAGE_API_URL, IMAGE_API_KEY and IMAGE_MODEL.
    If not configured, the bot simply skips AI illustrations.
    """

    if not all([
        IMAGE_API_URL,
        IMAGE_API_KEY,
        IMAGE_MODEL,
    ]):
        return None

    try:
        response = SESSION.post(
            IMAGE_API_URL,
            headers={
                "Authorization": (
                    f"Bearer {IMAGE_API_KEY}"
                ),
                "Content-Type": "application/json",
            },
            json={
                "model": IMAGE_MODEL,
                "prompt": (
                    "Create a clean editorial illustration "
                    "for an Indian banking current-affairs "
                    "study document. No text, no logos. "
                    + prompt
                ),
                "n": 1,
                "size": "1024x1024",
                "response_format": "b64_json",
            },
            timeout=90,
        )

        response.raise_for_status()

        result = response.json()

        import base64

        encoded = result["data"][0]["b64_json"]

        raw_image = base64.b64decode(
            encoded,
            validate=True,
        )

        image = Image.open(
            BytesIO(raw_image)
        ).convert("RGB")

        image.thumbnail((1000, 600))

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=85,
        )

        return output.getvalue()

    except Exception as exc:
        logging.warning(
            "AI image generation failed: %s",
            str(exc)[:200],
        )

        return None


# =========================================================
# RTF FORMATTING HELPERS
# =========================================================

def rtf_escape(text):
    text = str(text or "")

    text = text.replace("\\", "\\\\")
    text = text.replace("{", "\\{")
    text = text.replace("}", "\\}")

    result = []

    for character in text:
        code = ord(character)

        if character == "\n":
            result.append("\\line ")

        elif character == "\r":
            continue

        elif code < 128:
            result.append(character)

        elif code <= 0xFFFF:
            signed_code = (
                code if code < 32768
                else code - 65536
            )

            result.append(
                f"\\u{signed_code}?"
            )

        else:
            # Replace supplementary Unicode characters
            # with a safe placeholder in RTF output.
            result.append("?")

    return "".join(result)


def rtf_paragraph(text, bold=False, size=22, color=1):
    bold_command = "\\b " if bold else ""

    return (
        f"\\pard\\cf{color}\\fs{size} "
        f"{bold_command}"
        f"{rtf_escape(text)}"
        f"\\b0\\par\n"
    )


def image_to_rtf(image_bytes, width=420):
    """Embed a JPEG image correctly in an RTF document."""

    if not image_bytes:
        return ""

    try:
        image = Image.open(
            BytesIO(image_bytes)
        ).convert("RGB")

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=80,
        )

        jpeg_bytes = output.getvalue()
        hex_data = jpeg_bytes.hex()

        # Convert pixel dimensions to RTF twips.
        width_twips = image.width * 15
        height_twips = image.height * 15

        return (
            "{\\pard\\qc "
            "{\\pict\\jpegblip"
            f"\\picw{image.width}"
            f"\\pich{image.height}"
            f"\\picwgoal{width_twips}"
            f"\\pichgoal{height_twips}\n"
            + "\n".join(
                hex_data[i:i + 128]
                for i in range(0, len(hex_data), 128)
            )
            + "}"
            "\\par}\n"
        )

    except Exception as exc:
        logging.warning(
            "RTF image embedding failed: %s",
            str(exc)[:150],
        )

        return ""


# =========================================================
# CREATE COLOURFUL RTF DOCUMENT
# =========================================================

def create_rtf_document(bulletin):
    """
    Creates a colourful RTF document with:
    - Eight current-affairs sections
    - Headline and summary
    - Exam points
    - Clickable source links
    - Source images where available
    """

    output = []

    output.append(
        r"{\rtf1\ansi\deff0"
        r"{\fonttbl{\f0 Arial;}}"
        r"{\colortbl;"
        r"\red31\green78\blue121;"
        r"\red0\green128\blue96;"
        r"\red90\green90\blue90;"
        r"\red190\green70\blue40;"
        r"\red112\green48\blue160;"
        r"}"
        r"\viewkind4\uc1\pard\f0\fs22"
        "\n"
    )

    output.append(
        rtf_paragraph(
            "DAILY CURRENT AFFAIRS",
            bold=True,
            size=36,
            color=1,
        )
    )

    output.append(
        rtf_paragraph(
            f"Banking Exams | {CURRENT_DATE}",
            bold=True,
            size=24,
            color=2,
        )
    )

    output.append(
        rtf_paragraph(
            "SBI PO • IBPS PO • Banking Awareness",
            size=20,
            color=3,
        )
    )

    output.append(
        rtf_paragraph(
            "Created by Ph",
            bold=True,
            size=22,
            color=5,
        )
    )

    output.append("\\par\\par\n")

    image_count = 0

    for section in bulletin["sections"]:
        stories = section["stories"]

        if not stories:
            continue

        output.append(
            rtf_paragraph(
                section["name"],
                bold=True,
                size=30,
                color=1,
            )
        )

        output.append("\\par\n")

        for story in stories:
            output.append(
                rtf_paragraph(
                    story["headline"],
                    bold=True,
                    size=25,
                    color=2,
                )
            )

            output.append(
                rtf_paragraph(
                    story["summary"],
                    size=21,
                    color=3,
                )
            )

            for point in story["exam_points"]:
                output.append(
                    rtf_paragraph(
                        "• " + point,
                        size=20,
                        color=4,
                    )
                )

            # Embed a limited number of source images.
            if (
                image_count < MAX_IMAGES_PER_BULLETIN
                and story.get("image_url")
            ):
                image_bytes = download_image(
                    story["image_url"]
                )

                if image_bytes:
                    output.append(
                        image_to_rtf(
                            image_bytes
                        )
                    )

                    image_count += 1

            url = story["url"]

            # Clickable hyperlink in RTF.
            output.append(
                "{\\field{\\*\\fldinst HYPERLINK \""
                + rtf_escape(url)
                + "\"}{\\fldrslt "
                + rtf_escape("Read original source")
                + "}}\\par\n"
            )

            output.append("\\par\n")

        output.append("\\par\n")

    # Quiz answer key section.
    quiz = bulletin.get("quiz", [])

    if quiz:
        output.append(
            rtf_paragraph(
                "PRACTICE QUIZ — ANSWER KEY",
                bold=True,
                size=30,
                color=5,
            )
        )

        for index, question in enumerate(
            quiz,
            start=1,
        ):
            output.append(
                rtf_paragraph(
                    f"{index}. {question['question']}",
                    bold=True,
                    size=22,
                    color=1,
                )
            )

            for option_index, option in enumerate(
                question["options"]
            ):
                output.append(
                    rtf_paragraph(
                        f"{chr(65 + option_index)}. {option}",
                        size=20,
                        color=3,
                    )
                )

            correct_id = question[
                "correct_option_id"
            ]

            output.append(
                rtf_paragraph(
                    "Answer: "
                    + question["options"][correct_id],
                    bold=True,
                    size=21,
                    color=2,
                )
            )

            if question.get("explanation"):
                output.append(
                    rtf_paragraph(
                        "Explanation: "
                        + question["explanation"],
                        size=20,
                        color=3,
                    )
                )

            if question.get("url"):
                output.append(
                    "{\\field{\\*\\fldinst HYPERLINK \""
                    + rtf_escape(question["url"])
                    + "\"}{\\fldrslt "
                    + rtf_escape("Quiz source")
                    + "}}\\par\n"
                )

            output.append("\\par\n")

    output.append(
        rtf_paragraph(
            "End of bulletin | Daily Current Affairs By Ph",
            bold=True,
            size=20,
            color=1,
        )
    )

    output.append("}")

    return "".join(output)


# =========================================================
# SAVE RTF FILE
# =========================================================

def save_rtf(bulletin):
    rtf_content = create_rtf_document(
        bulletin
    )

    filename = (
        f"Daily_Current_Affairs_{DATE_FILE}.rtf"
    )

    filepath = os.path.join(
        tempfile.gettempdir(),
        filename,
    )

    with open(
        filepath,
        "w",
        encoding="ascii",
        errors="strict",
    ) as file:
        file.write(rtf_content)

    logging.info(
        "RTF document saved: %s",
        filepath,
    )

    return filepath


# =========================================================
# END OF LAYER 2
# =========================================================

# =========================================================
# LAYER 3 — TELEGRAM DELIVERY & QUIZ APPROVAL
# =========================================================

import json
import time
import requests


# =========================================================
# TELEGRAM API
# =========================================================

TELEGRAM_API = (
    f"https://api.telegram.org/bot{BOT_TOKEN}"
)


def telegram_api(method, payload=None, files=None):
    if not BOT_TOKEN:
        raise RuntimeError(
            "MAIN_BOT_TOKEN (or TELEGRAM_BOT_TOKEN) is missing."
        )

    response = SESSION.post(
        f"{TELEGRAM_API}/{method}",
        data=payload,
        files=files,
        timeout=60,
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )

    return result["result"]


# =========================================================
# SEND TELEGRAM MESSAGE
# =========================================================

def send_message(
    chat_id,
    text,
    reply_markup=None,
    parse_mode="HTML",
):
    payload = {
        "chat_id": str(chat_id),
        "text": text,
    }

    if parse_mode:
        payload["parse_mode"] = parse_mode

    if reply_markup:
        payload["reply_markup"] = json.dumps(
            reply_markup
        )

    return telegram_api(
        "sendMessage",
        payload=payload,
    )


# =========================================================
# FORMAT CURRENT-AFFAIRS BULLETIN
# =========================================================

def build_telegram_bulletin(bulletin):
    lines = [
        f"🪷 <b>DAILY CURRENT AFFAIRS</b>",
        f"📅 <b>{html.escape(CURRENT_DATE)}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "<i>SBI PO • IBPS PO • Banking Exams</i>",
        "",
    ]

    for section in bulletin["sections"]:
        stories = section["stories"]

        if not stories:
            continue

        lines.append(
            f"📚 <b>{html.escape(section['name'])}</b>"
        )
        lines.append("")

        for story in stories:
            headline = html.escape(
                story["headline"]
            )

            summary = html.escape(
                story["summary"]
            )

            lines.append(
                f"🔹 <b>{headline}</b>"
            )

            lines.append(summary)

            for point in story["exam_points"]:
                lines.append(
                    "• " + html.escape(point)
                )

            url = story["url"]

            lines.append(
                f'🔗 <a href="{html.escape(url, quote=True)}">'
                "Original Source</a>"
            )

            lines.append("")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "🪷 <b>Created by Ph</b>",
    ])

    return "\n".join(lines)


# =========================================================
# SEND LONG TEXT IN SAFE CHUNKS
# =========================================================

def split_text(text, limit=3500):
    """
    Split at line boundaries so Telegram messages
    stay below the message-length limit.
    """

    chunks = []
    current = []

    for line in text.splitlines():
        candidate = "\n".join(current + [line])

        if len(candidate) > limit and current:
            chunks.append(
                "\n".join(current)
            )

            current = [line]

        else:
            current.append(line)

    if current:
        chunks.append(
            "\n".join(current)
        )

    return chunks


def send_bulletin_messages(bulletin):
    text = build_telegram_bulletin(
        bulletin
    )

    for chunk in split_text(
        text,
        MAX_TELEGRAM_LENGTH,
    ):
        send_message(
            CHAT_ID,
            chunk,
        )

        time.sleep(1)


# =========================================================
# SEND RTF DOCUMENT
# =========================================================

def send_rtf_document(filepath):
    if not os.path.isfile(filepath):
        raise FileNotFoundError(
            f"RTF file not found: {filepath}"
        )

    with open(filepath, "rb") as document:
        telegram_api(
            "sendDocument",
            payload={
                "chat_id": str(CHAT_ID),
                "caption": (
                    f"🪷 Daily Current Affairs — {CURRENT_DATE}\n"
                    "📘 SBI PO | IBPS PO\n"
                    "Created by Ph"
                ),
            },
            files={
                "document": (
                    os.path.basename(filepath),
                    document,
                    "application/rtf",
                )
            },
        )


# =========================================================
# CREATE ADMIN QUIZ DRAFT
# =========================================================

def build_quiz_draft(quiz):
    if not quiz:
        return (
            "⚠️ No source-linked quiz questions "
            "passed validation."
        )

    lines = [
        f"🪷 <b>QUIZ APPROVAL</b>",
        f"📅 {html.escape(CURRENT_DATE)}",
        "",
        "Review the questions before publishing.",
        "",
    ]

    for index, question in enumerate(
        quiz,
        start=1,
    ):
        lines.append(
            f"<b>Q{index}. "
            f"{html.escape(question['question'])}</b>"
        )

        for option_index, option in enumerate(
            question["options"]
        ):
            label = chr(65 + option_index)

            lines.append(
                f"{label}. {html.escape(option)}"
            )

        correct = question["options"][
            question["correct_option_id"]
        ]

        lines.append(
            "✅ <b>Answer:</b> "
            + html.escape(correct)
        )

        if question.get("explanation"):
            lines.append(
                "💡 "
                + html.escape(
                    question["explanation"]
                )
            )

        if question.get("url"):
            url = html.escape(
                question["url"],
                quote=True,
            )

            lines.append(
                f'🔗 <a href="{url}">Check source</a>'
            )

        lines.append("")

    return "\n".join(lines)


# =========================================================
# REQUEST ADMIN APPROVAL
# =========================================================

def request_quiz_approval(quiz):
    if not ADMIN_ID:
        logging.warning(
            "TELEGRAM_ADMIN_ID is missing. "
            "Quiz polls will not be published."
        )

        return None

    if not quiz:
        logging.warning(
            "No valid quiz available for approval."
        )

        return None

    draft = build_quiz_draft(quiz)

    # Keep the preview short enough for Telegram.
    # The complete quiz remains in memory for publishing.
    preview = draft[:3500]

    keyboard = {
        "inline_keyboard": [
            [
                {
                    "text": "✅ Approve Quiz",
                    "callback_data": "quiz_approve",
                },
                {
                    "text": "❌ Reject Quiz",
                    "callback_data": "quiz_reject",
                },
            ]
        ]
    }

    message = send_message(
        ADMIN_ID,
        preview,
        reply_markup=keyboard,
    )

    return message.get("message_id")


# =========================================================
# WAIT FOR ADMIN DECISION
# =========================================================

def wait_for_quiz_decision(timeout_seconds=1800):
    """
    Wait up to 30 minutes for an admin callback.

IMPORTANT:
    This method uses Telegram getUpdates.
    It requires that the bot does not have an active
    webhook and that no other process is polling updates.
    """

    if not ADMIN_ID:
        return False

    deadline = time.time() + timeout_seconds

    offset = None

    while time.time() < deadline:
        payload = {
            "timeout": 20,
            "allowed_updates": json.dumps(
                ["callback_query"]
            ),
        }

        if offset is not None:
            payload["offset"] = offset

        try:
            updates = telegram_api(
                "getUpdates",
                payload=payload,
            )

        except Exception:
            logging.exception(
                "Could not retrieve Telegram updates."
            )

            time.sleep(5)
            continue

        for update in updates:
            offset = update["update_id"] + 1

            callback = update.get(
                "callback_query"
            )

            if not callback:
                continue

            sender_id = str(
                callback.get(
                    "from",
                    {},
                ).get("id", "")
            )

            decision = callback.get(
                "data",
                "",
            )

            if sender_id != str(ADMIN_ID):
                telegram_api(
                    "answerCallbackQuery",
                    payload={
                        "callback_query_id": callback["id"],
                        "text": "You are not authorized.",
                        "show_alert": "true",
                    },
                )

                continue

            if decision == "quiz_approve":
                telegram_api(
                    "answerCallbackQuery",
                    payload={
                        "callback_query_id": callback["id"],
                        "text": "Quiz approved.",
                    },
                )

                return True

            if decision == "quiz_reject":
                telegram_api(
                    "answerCallbackQuery",
                    payload={
                        "callback_query_id": callback["id"],
                        "text": "Quiz rejected.",
                    },
                )

                return False

    logging.warning(
        "Quiz approval timed out."
    )

    return False


# =========================================================
# PUBLISH APPROVED QUIZ POLLS
# =========================================================

def publish_quiz_polls(quiz):
    if not quiz:
        logging.warning(
            "No quiz questions to publish."
        )

        return

    for index, question in enumerate(
        quiz,
        start=1,
    ):
        question_text = question["question"]

        options = question["options"]

        correct_id = question[
            "correct_option_id"
        ]

        explanation = question.get(
            "explanation",
            "",
        )

        url = question.get(
            "url",
            "",
        )

        if url:
            explanation += (
                f"\nSource: {url}"
            )

        # Telegram poll explanation limit is 200 characters.
        explanation = explanation[:200]

        payload = {
            "chat_id": str(CHAT_ID),
            "question": question_text[:300],
            "options": json.dumps(
                options,
                ensure_ascii=False,
            ),
            "type": "quiz",
            "correct_option_id": correct_id,
            "is_anonymous": "true",
            "allows_multiple_answers": "false",
            "explanation": explanation,
        }

        telegram_api(
            "sendPoll",
            payload=payload,
        )

        logging.info(
            "Published quiz poll %d",
            index,
        )

        time.sleep(2)


# =========================================================
# MAIN WORKFLOW
# =========================================================

def main():
    logging.info(
        "Starting Daily Current Affairs Bot."
    )

    if not BOT_TOKEN:
        raise RuntimeError(
            "Missing MAIN_BOT_TOKEN (or TELEGRAM_BOT_TOKEN for standalone mode)."
        )

    if not CHAT_ID:
        raise RuntimeError(
            "Missing TELEGRAM_CHAT_ID secret."
        )

    # Step 1: Collect source articles.
    articles = collect_news()

    if not articles:
        raise RuntimeError(
            "No RSS articles collected. "
            "Stopping to avoid fabricated news."
        )

    # Step 2: Generate AI bulletin.
    raw_bulletin = generate_bulletin(
        articles
    )

    # Step 3: Validate news and quiz.
    bulletin = validate_bulletin(
        raw_bulletin
    )

    story_count = sum(
        len(section["stories"])
        for section in bulletin["sections"]
    )

    logging.info(
        "Validated %d stories and %d quiz questions.",
        story_count,
        len(bulletin["quiz"]),
    )

    if story_count == 0:
        raise RuntimeError(
            "No valid news stories remain."
        )

    # Step 4: Build and send Telegram bulletin.
    send_bulletin_messages(
        bulletin
    )

    # Step 5: Create and send RTF.
    rtf_path = save_rtf(
        bulletin
    )

    send_rtf_document(
        rtf_path
    )

    # Step 6: Request quiz approval.
    if bulletin["quiz"] and ADMIN_ID:
        request_quiz_approval(
            bulletin["quiz"]
        )

        approved = wait_for_quiz_decision(
            timeout_seconds=1800
        )

        # Step 7: Publish only after approval.
        if approved:
            publish_quiz_polls(
                bulletin["quiz"]
            )

            send_message(
                ADMIN_ID,
                "✅ Approved quiz polls have been published.",
            )

        else:
            send_message(
                ADMIN_ID,
                "ℹ️ Quiz rejected or approval timed out. "
                "No quiz polls were published.",
            )

    else:
        logging.warning(
            "Quiz polls skipped because the quiz is empty "
            "or TELEGRAM_ADMIN_ID is missing."
        )

    logging.info(
        "Daily Current Affairs workflow finished."
    )


# =========================================================
# ENTRY POINT
# =========================================================

if __name__ == "__main__":
    main()

