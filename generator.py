import os
import re
import json
import html
import time
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlparse
from io import BytesIO

import requests
import feedparser
from PIL import Image


# =========================================================
# CONFIGURATION
# =========================================================

BOT_TOKEN = (
    os.getenv("MAIN_BOT_TOKEN")
    or os.getenv("TELEGRAM_MAIN_BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or ""
).strip()

CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL", "gemini-3.8-flash"
).strip()

GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv(
    "GROQ_MODEL", "openai/gpt-oss-20b"
).strip()

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)

TODAY = NOW.strftime("%d %B %Y")
CURRENT_DATE = TODAY
DATE_FILE = NOW.strftime("%d-%m-%Y")

BOT_NAME = "Daily Current Affairs By Ph"

MAX_FEED_ITEMS = 150
MAX_AGE_DAYS = 4
MAX_TELEGRAM_LENGTH = 3500

RTF_IMAGE_MAX_WIDTH_PX = 360
RTF_IMAGE_MAX_HEIGHT_PX = 220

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
    "User-Agent": "DailyCurrentAffairsByPh/2.0"
})


# =========================================================
# RSS SOURCES
# =========================================================

RSS_FEEDS = [
    (
        "PIB",
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1",
    ),
    (
        "RBI",
        "https://www.rbi.org.in/pressreleases_rss.xml",
    ),
    (
        "The Hindu National",
        "https://www.thehindu.com/news/national/feeder/default.rss",
    ),
    (
        "The Hindu Business",
        "https://www.thehindu.com/business/feeder/default.rss",
    ),
    (
        "The Hindu International",
        "https://www.thehindu.com/news/international/feeder/default.rss",
    ),
    (
        "The Hindu Science",
        "https://www.thehindu.com/sci-tech/feeder/default.rss",
    ),
    (
        "The Hindu Environment",
        "https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss",
    ),
    (
        "Indian Express India",
        "https://indianexpress.com/section/india/feed/",
    ),
    (
        "Indian Express World",
        "https://indianexpress.com/section/world/feed/",
    ),
    (
        "Indian Express Business",
        "https://indianexpress.com/section/business/feed/",
    ),
    (
        "Business Standard",
        "https://www.business-standard.com/rss/latest.rss",
    ),
    (
        "Economic Times Economy",
        "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms",
    ),
    (
        "Economic Times Banking",
        "https://economictimes.indiatimes.com/industry/banking/finance/banking/rssfeeds/13358259.cms",
    ),
    (
        "Livemint Economy",
        "https://www.livemint.com/rss/economy",
    ),
]


# =========================================================
# GENERAL HELPERS
# =========================================================

def clean_text(value):
    value = re.sub(r"<[^>]*>", " ", str(value or ""))
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def safe_url(value):
    if not isinstance(value, str):
        return False

    try:
        parsed = urlparse(value.strip())
        return (
            parsed.scheme in ("https", "http")
            and bool(parsed.netloc)
            and not any(c.isspace() for c in value)
        )
    except Exception:
        return False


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

    for key in ("media_content", "media_thumbnail"):
        for item in entry.get(key, []):
            if isinstance(item, dict):
                candidates.append(item.get("url", ""))

    for item in entry.get("links", []):
        if (
            isinstance(item, dict)
            and "image" in item.get("type", "").lower()
        ):
            candidates.append(item.get("href", ""))

    for candidate in candidates:
        if safe_url(candidate):
            return candidate

    return ""


def clean_list(value, limit=8):
    if not isinstance(value, list):
        return []

    result = []

    for item in value:
        item = clean_text(item)
        if item:
            result.append(item)

        if len(result) >= limit:
            break

    return result


# =========================================================
# COLLECT NEWS
# =========================================================

def collect_news():
    articles = []
    seen_urls = set()
    seen_titles = set()

    cutoff = datetime.now(IST) - timedelta(days=MAX_AGE_DAYS)

    for source, feed_url in RSS_FEEDS:
        try:
            logging.info("Reading RSS: %s", source)

            response = SESSION.get(feed_url, timeout=20)
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            if getattr(feed, "bozo", False):
                logging.warning(
                    "Feed parsing warning for %s",
                    source,
                )

            for entry in feed.entries:
                title = clean_text(entry.get("title", ""))
                url = str(entry.get("link", "")).strip()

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

                article = {
                    "title": title,
                    "summary": summary[:1800],
                    "source": source,
                    "url": url,
                    "published": (
                        published.strftime("%d %b %Y")
                        if published
                        else "Date unavailable"
                    ),
                    "image_url": extract_image_url(entry),
                }

                articles.append(article)
                seen_urls.add(url)
                seen_titles.add(normalized_title)

        except Exception as exc:
            logging.warning(
                "RSS failed for %s: %s",
                source,
                str(exc)[:200],
            )

    articles.sort(
        key=lambda item: item.get("published", ""),
        reverse=True,
    )

    logging.info("Collected %d unique articles", len(articles))

    return articles[:MAX_FEED_ITEMS]


# =========================================================
# GEMINI PROVIDER
# =========================================================

def call_gemini(prompt):
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent"
    )

    response = SESSION.post(
        url,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_KEY,
        },
        json={
            "systemInstruction": {
                "parts": [{
                    "text": (
                        "You prepare accurate Indian banking-exam "
                        "current affairs. Return one valid JSON object. "
                        "Use only supplied articles. Never invent "
                        "news, statistics, dates, people or sources."
                    )
                }]
            },
            "contents": [{
                "role": "user",
                "parts": [{"text": prompt}],
            }],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 8192,
                "responseMimeType": "application/json",
            },
        },
        timeout=120,
    )

    if not response.ok:
        raise RuntimeError(
            f"Gemini HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    payload = response.json()
    candidates = payload.get("candidates", [])

    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")

    candidate = candidates[0]

    parts = candidate.get("content", {}).get("parts", [])
    result = "".join(
        part.get("text", "")
        for part in parts
        if isinstance(part, dict)
    )

    if not result.strip():
        reason = candidate.get("finishReason", "unknown")
        raise RuntimeError(
            f"Gemini returned empty text. Finish reason: {reason}"
        )

    return result


# =========================================================
# GROQ PROVIDER
# =========================================================

def call_openai_compatible(
    prompt,
    api_key,
    model,
    endpoint,
    provider_name,
):
    if not api_key:
        raise RuntimeError(f"{provider_name} API key is missing.")

    response = SESSION.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return exactly one valid JSON object. "
                        "Do not use Markdown fences. Do not invent "
                        "facts. Use only the supplied source articles."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
        },
        timeout=150,
    )

    if not response.ok:
        raise RuntimeError(
            f"{provider_name} HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    payload = response.json()
    choices = payload.get("choices", [])

    if not choices:
        raise RuntimeError(
            f"{provider_name} returned no choices."
        )

    content = choices[0].get("message", {}).get("content", "")

    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(
            f"{provider_name} returned empty content."
        )

    return content


# =========================================================
# JSON PARSING AND PROVIDER FALLBACK
# =========================================================

def _parse_json_response(result, provider_name):
    cleaned = str(result or "").strip()

    cleaned = re.sub(
        r"^```(?:json)?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Recovery only when a single JSON object is present.
        start = cleaned.find("{")
        end = cleaned.rfind("}")

        if start < 0 or end <= start:
            raise RuntimeError(
                f"{provider_name} did not return a JSON object."
            )

        try:
            data = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"{provider_name} returned invalid JSON: {exc}"
            ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(
            f"{provider_name} response is not a JSON object."
        )

    return data


def generate_ai_json(prompt):
    """
    Gemini first, then Groq.
    OpenRouter is intentionally not used.
    """

    providers = []

    if GEMINI_KEY:
        providers.append(
            ("Gemini", lambda: call_gemini(prompt))
        )

    if GROQ_KEY:
        providers.append((
            "Groq",
            lambda: call_openai_compatible(
                prompt=prompt,
                api_key=GROQ_KEY,
                model=GROQ_MODEL,
                endpoint=(
                    "https://api.groq.com/openai/v1/chat/completions"
                ),
                provider_name="Groq",
            ),
        ))

    if not providers:
        raise RuntimeError(
            "Configure GEMINI_API_KEY or GROQ_API_KEY."
        )

    errors = []

    for name, call in providers:
        try:
            result = call()
            return _parse_json_response(result, name)

        except Exception as exc:
            message = str(exc)
            logging.warning(
                "%s generation failed: %s",
                name,
                message[:350],
            )
            errors.append(f"{name}: {message[:200]}")

    raise RuntimeError(
        "All configured AI providers failed. "
        + " | ".join(errors)
    )


# =========================================================
# GENERATE NEWS BULLETIN
# =========================================================

def generate_bulletin(articles):
    if not articles:
        raise RuntimeError(
            "No source articles collected. "
            "Refusing to create unsupported news."
        )

    # Keep the request manageable. A large prompt and a 30-story
    # response may exceed model output limits.
    selected_articles = articles[:25]

    source_material = []

    for index, article in enumerate(selected_articles):
        source_material.append({
            "source_index": index,
            "title": article.get("title", "")[:220],
            "summary": article.get("summary", "")[:500],
            "publisher": article.get("source", ""),
            "published": article.get("published", ""),
        })

    prompt = f"""
Create an exam-focused daily current-affairs bulletin.

Date: {TODAY}

Target exams: SBI PO, IBPS PO and RRB PO.
Use exactly these sections:
{json.dumps(SECTIONS, ensure_ascii=False)}

RULES:
1. Use only the supplied source articles.
2. Do not invent facts, figures, dates, people or announcements.
3. Include important banking, economy, government, international,
   reports, appointments, defence, science and environment news.
4. Include as many genuinely relevant stories as the supplied
   material supports, without repetitive filler.
5. Every story must use the correct source_index.
6. Write a concise Telegram summary and a separate detailed
   explanation for study notes.
7. Add exam_points, important_facts, implications, static_gk,
   key_takeaways and mcq_facts as lists. Use [] when unsupported.
8. Return all eight sections, even if some have no stories.
9. Make up to 8 source-supported MCQs if enough facts exist.
10. Each MCQ must have four distinct options and exactly one answer.
11. correct_option_id must be an integer from 0 to 3.
12. Every MCQ must include a valid source_index and explanation.
13. Do not include stories that cannot be linked to supplied sources.

Return one JSON object in this structure:
{{
  "sections": [
    {{
      "name": "Banking & RBI",
      "items": [
        {{
          "headline": "Headline",
          "what_happened": "One or two sentence summary",
          "detailed_explanation": "Detailed, source-supported explanation",
          "important_facts": [],
          "implications": [],
          "exam_points": [],
          "static_gk": [],
          "key_takeaways": [],
          "mcq_facts": [],
          "source_index": 0
        }}
      ]
    }}
  ],
  "quiz": [
    {{
      "question": "Question?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_option_id": 0,
      "explanation": "Source-supported explanation",
      "supporting_fact": "Supporting fact",
      "source_index": 0
    }}
  ]
}}

SOURCE ARTICLES:
{json.dumps(source_material, ensure_ascii=False)}
"""

    result = generate_ai_json(prompt)

    # Attach original source metadata. Never trust the model to
    # invent URLs or publisher names.
    raw_sections = result.get("sections", [])

    if not isinstance(raw_sections, list):
        raise RuntimeError("AI returned an invalid sections field.")

    for section in raw_sections:
        if not isinstance(section, dict):
            continue

        items = section.get("items", [])

        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue

            try:
                index = int(item["source_index"])
                article = selected_articles[index]

                item["url"] = article["url"]
                item["source"] = article["source"]
                item["published"] = article["published"]
                item["image_url"] = article.get("image_url", "")
                item["source_title"] = article["title"]

            except (KeyError, TypeError, ValueError, IndexError):
                item["url"] = ""
                item["source"] = ""
                item["published"] = "Date unavailable"
                item["image_url"] = ""
                item["source_title"] = ""

    raw_quiz = result.get("quiz", [])

    if isinstance(raw_quiz, list):
        for question in raw_quiz:
            if not isinstance(question, dict):
                continue

            try:
                index = int(question["source_index"])
                article = selected_articles[index]

                question["url"] = article["url"]
                question["source_title"] = article["title"]
                question["supporting_source_text"] = (
                    article["title"] + " " + article["summary"]
                )

            except (KeyError, TypeError, ValueError, IndexError):
                question["url"] = ""
                question["source_title"] = ""
                question["supporting_source_text"] = ""

    return result


# =========================================================
# VALIDATE STORIES AND QUIZ
# =========================================================

def validate_bulletin(bulletin):
    if not isinstance(bulletin, dict):
        raise ValueError("Invalid bulletin object.")

    raw_sections = bulletin.get("sections", [])

    if not isinstance(raw_sections, list):
        raise ValueError("Invalid sections field.")

    validated_sections = []
    seen_headlines = set()

    for section in raw_sections:
        if not isinstance(section, dict):
            continue

        section_name = clean_text(section.get("name", ""))

        if section_name not in SECTIONS:
            continue

        raw_stories = section.get(
            "stories",
            section.get("items", []),
        )

        if not isinstance(raw_stories, list):
            continue

        stories = []

        for story in raw_stories:
            if not isinstance(story, dict):
                continue

            headline = clean_text(story.get("headline", ""))
            summary = clean_text(
                story.get("summary")
                or story.get("what_happened", "")
            )
            url = str(story.get("url", "")).strip()

            if not headline or not summary or not safe_url(url):
                continue

            identity = headline.casefold()

            if identity in seen_headlines:
                continue

            seen_headlines.add(identity)

            stories.append({
                "headline": headline,
                "summary": summary,
                "detailed_explanation": clean_text(
                    story.get("detailed_explanation", "")
                ) or summary,
                "important_facts": clean_list(
                    story.get("important_facts", [])
                ),
                "implications": clean_list(
                    story.get("implications", [])
                ),
                "exam_points": clean_list(
                    story.get("exam_points", []), 4
                ),
                "static_gk": clean_list(
                    story.get("static_gk", [])
                ),
                "key_takeaways": clean_list(
                    story.get("key_takeaways", [])
                ),
                "mcq_facts": clean_list(
                    story.get("mcq_facts", [])
                ),
                "published": clean_text(
                    story.get("published", "Date unavailable")
                ),
                "url": url,
                "source": clean_text(story.get("source", "")),
                "source_title": clean_text(
                    story.get("source_title", headline)
                ),
                "image_url": (
                    story.get("image_url", "")
                    if safe_url(story.get("image_url", ""))
                    else ""
                ),
            })

        validated_sections.append({
            "name": section_name,
            "stories": stories,
        })

    if not any(s["stories"] for s in validated_sections):
        raise ValueError(
            "No source-linked stories survived validation."
        )

    return {
        "sections": validated_sections,
        "quiz": validate_quiz(bulletin.get("quiz", [])),
    }


def validate_quiz(raw_quiz):
    if not isinstance(raw_quiz, list):
        return []

    valid = []
    seen = set()

    for question in raw_quiz:
        if not isinstance(question, dict):
            continue

        text = clean_text(question.get("question", ""))
        options = question.get("options", [])
        url = str(question.get("url", "")).strip()

        try:
            correct_id = int(question.get("correct_option_id", -1))
        except (TypeError, ValueError):
            continue

        if not isinstance(options, list) or len(options) != 4:
            continue

        options = [clean_text(option) for option in options]

        if any(not option for option in options):
            continue

        if len(set(options)) != 4:
            continue

        if correct_id not in range(4):
            continue

        if not text or not safe_url(url):
            continue

        if text.casefold() in seen:
            continue

        seen.add(text.casefold())

        valid.append({
            "question": text,
            "options": options,
            "correct_option_id": correct_id,
            "explanation": clean_text(
                question.get("explanation", "")
            ),
            "supporting_fact": clean_text(
                question.get("supporting_fact", "")
            ),
            "url": url,
            "source_title": clean_text(
                question.get("source_title", "")
            ),
            "supporting_source_text": clean_text(
                question.get("supporting_source_text", "")
            ),
        })

    return valid


# =========================================================
# IMAGE DOWNLOAD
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
            "Content-Type", ""
        ).lower()

        if not content_type.startswith("image/"):
            return None

        data = bytearray()

        for chunk in response.iter_content(8192):
            data.extend(chunk)

            if len(data) > 5 * 1024 * 1024:
                return None

        image = Image.open(BytesIO(data)).convert("RGB")
        image.thumbnail((
            RTF_IMAGE_MAX_WIDTH_PX,
            RTF_IMAGE_MAX_HEIGHT_PX,
        ))

        output = BytesIO()
        image.save(output, format="JPEG", quality=70, optimize=True)

        return output.getvalue()

    except Exception as exc:
        logging.warning(
            "Image download failed: %s",
            str(exc)[:150],
        )
        return None


# =========================================================
# RTF HELPERS
# =========================================================

def rtf_escape(text):
    text = str(text or "")
    text = text.replace("\\", "\\\\")
    text = text.replace("{", "\\{")
    text = text.replace("}", "\\}")

    output = []

    for character in text:
        code = ord(character)

        if character == "\n":
            output.append("\\line ")
        elif character == "\r":
            continue
        elif code < 128:
            output.append(character)
        elif code <= 0xFFFF:
            signed = code if code < 32768 else code - 65536
            output.append(f"\\u{signed}?")
        else:
            output.append("?")

    return "".join(output)


def rtf_paragraph(text, bold=False, size=22, color=1):
    bold_command = "\\b " if bold else ""

    return (
        f"\\pard\\cf{color}\\fs{size} "
        f"{bold_command}{rtf_escape(text)}"
        "\\b0\\par\n"
    )


def image_to_rtf(image_bytes, width=2.1):
    if not image_bytes:
        return ""

    try:
        image = Image.open(
            BytesIO(image_bytes)
        ).convert("RGB")

        output = BytesIO()
        image.save(output, format="JPEG", quality=75)

        jpeg = output.getvalue()
        hex_data = jpeg.hex()

        width_twips = int(width * 1440)
        height_twips = int(
            width_twips * image.height / max(image.width, 1)
        )

        return (
            "{\\pard\\qc{\\pict\\jpegblip"
            f"\\picw{image.width}"
            f"\\pich{image.height}"
            f"\\picwgoal{width_twips}"
            f"\\pichgoal{height_twips}\n"
            + "\n".join(
                hex_data[i:i + 128]
                for i in range(0, len(hex_data), 128)
            )
            + "}}\\par\n"
        )

    except Exception as exc:
        logging.warning(
            "RTF image embedding failed: %s",
            str(exc)[:150],
        )
        return ""


def rtf_hyperlink(url, label="Read original source"):
    if not safe_url(url):
        return rtf_paragraph(label, color=3)

    escaped_url = rtf_escape(url)
    escaped_label = rtf_escape(label)

    return (
        "{\\field{\\*\\fldinst HYPERLINK \""
        + escaped_url
        + "\"}{\\fldrslt "
        + escaped_label
        + "}}\\par\n"
    )


# =========================================================
# CREATE RTF STUDY NOTES
# =========================================================

def create_rtf_document(bulletin):
    output = [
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
    ]

    output.append(rtf_paragraph(
        "DAILY CURRENT AFFAIRS",
        bold=True,
        size=36,
        color=1,
    ))
    output.append(rtf_paragraph(
        f"Banking Exams | {CURRENT_DATE}",
        bold=True,
        size=24,
        color=2,
    ))
    output.append(rtf_paragraph(
        "SBI PO | IBPS PO | RRB PO",
        size=20,
        color=3,
    ))
    output.append(rtf_paragraph(
        "Created by Ph",
        bold=True,
        size=22,
        color=5,
    ))
    output.append("\\par\n")

    for section in bulletin.get("sections", []):
        stories = section.get("stories", [])

        if not stories:
            continue

        output.append(rtf_paragraph(
            section["name"],
            bold=True,
            size=30,
            color=1,
        ))

        for story in stories:
            output.append(rtf_paragraph(
                f"{story.get('published', CURRENT_DATE)} | "
                f"{story['headline']}",
                bold=True,
                size=25,
                color=2,
            ))

            image_bytes = None
            image_url = story.get("image_url", "")

            if image_url:
                image_bytes = download_image(image_url)

            if image_bytes:
                output.append(image_to_rtf(image_bytes))

            output.append(rtf_paragraph(
                "TELEGRAM SUMMARY",
                bold=True,
                size=21,
                color=1,
            ))
            output.append(rtf_paragraph(
                story["summary"],
                size=20,
                color=3,
            ))

            output.append(rtf_paragraph(
                "DETAILED EXPLANATION",
                bold=True,
                size=22,
                color=1,
            ))
            output.append(rtf_paragraph(
                story.get(
                    "detailed_explanation",
                    story["summary"],
                ),
                size=21,
                color=3,
            ))

            fields = [
                ("IMPORTANT FACTS", "important_facts"),
                ("SECTOR IMPLICATIONS", "implications"),
                ("EXAM POINTS", "exam_points"),
                ("STATIC GK", "static_gk"),
                ("KEY TAKEAWAYS", "key_takeaways"),
                ("POSSIBLE MCQ FACTS", "mcq_facts"),
            ]

            for label, field in fields:
                values = story.get(field, [])

                if not values:
                    continue

                output.append(rtf_paragraph(
                    label,
                    bold=True,
                    size=21,
                    color=5,
                ))

                for point in values:
                    output.append(rtf_paragraph(
                        "- " + point,
                        size=20,
                        color=4,
                    ))

            output.append(rtf_hyperlink(story["url"]))
            output.append("\\par\n")

    quiz = bulletin.get("quiz", [])

    if quiz:
        output.append(rtf_paragraph(
            "PRACTICE QUIZ — ANSWER KEY",
            bold=True,
            size=30,
            color=5,
        ))

        for index, question in enumerate(quiz, start=1):
            output.append(rtf_paragraph(
                f"{index}. {question['question']}",
                bold=True,
                size=22,
                color=1,
            ))

            for option_index, option in enumerate(
                question["options"]
            ):
                output.append(rtf_paragraph(
                    f"{chr(65 + option_index)}. {option}",
                    size=20,
                    color=3,
                ))

            answer = question["options"][
                question["correct_option_id"]
            ]

            output.append(rtf_paragraph(
                "Answer: " + answer,
                bold=True,
                size=21,
                color=2,
            ))

            if question.get("explanation"):
                output.append(rtf_paragraph(
                    "Explanation: " + question["explanation"],
                    size=20,
                    color=3,
                ))

            output.append(rtf_hyperlink(
                question["url"],
                "Quiz source",
            ))
            output.append("\\par\n")

    output.append(rtf_paragraph(
        "End of bulletin | Daily Current Affairs By Ph",
        bold=True,
        size=20,
        color=1,
    ))

    output.append("}")

    return "".join(output)


def save_rtf(bulletin):
    filename = f"Daily_Current_Affairs_{DATE_FILE}.rtf"
    filepath = os.path.join(tempfile.gettempdir(), filename)

    with open(filepath, "w", encoding="ascii") as file:
        file.write(create_rtf_document(bulletin))

    logging.info("RTF document saved: %s", filepath)

    return filepath


# =========================================================
# TELEGRAM API
# =========================================================

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def telegram_api(method, payload=None, files=None):
    if not BOT_TOKEN:
        raise RuntimeError(
            "MAIN_BOT_TOKEN or TELEGRAM_BOT_TOKEN is missing."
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
        raise RuntimeError(f"Telegram API error: {result}")

    return result["result"]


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
        payload["reply_markup"] = json.dumps(reply_markup)

    return telegram_api("sendMessage", payload=payload)


# =========================================================
# TELEGRAM BULLETIN
# =========================================================

def build_telegram_bulletin(bulletin):
    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>",
        f"📅 <b>{html.escape(CURRENT_DATE)}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "🎯 <i>SBI PO • IBPS PO • RRB PO</i>",
        "",
    ]

    story_number = 0

    for section in bulletin.get("sections", []):
        stories = section.get("stories", [])

        if not stories:
            continue

        lines.append(
            f"📚 <b>{html.escape(section['name'])}</b>"
        )
        lines.append("")

        for story in stories:
            story_number += 1

            headline = html.escape(story["headline"])
            summary = html.escape(story["summary"])
            source = html.escape(
                story.get("source") or "Original Source"
            )
            url = html.escape(story["url"], quote=True)

            lines.append(
                f"📰 <b>{story_number}. {headline}</b>"
            )
            lines.append(summary)

            points = story.get("exam_points", [])

            if points:
                lines.append("🎯 <b>Exam Points</b>")

                for point in points[:4]:
                    lines.append("• " + html.escape(point))

            lines.append(
                f'🔗 <a href="{url}">{source} — Read More</a>'
            )
            lines.append("")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "✍️ <b>Created by PH</b>",
    ])

    return "\n".join(lines)


def split_text(text, limit=3500):
    chunks = []
    current = []

    for line in text.splitlines():
        candidate = "\n".join(current + [line])

        if len(candidate) > limit and current:
            chunks.append("\n".join(current))
            current = [line]
        else:
            current.append(line)

    if current:
        chunks.append("\n".join(current))

    return chunks


def send_bulletin_messages(bulletin):
    if not CHAT_ID:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing.")

    text = build_telegram_bulletin(bulletin)

    for chunk in split_text(text, MAX_TELEGRAM_LENGTH):
        send_message(CHAT_ID, chunk)
        time.sleep(1)


def send_rtf_document(filepath):
    if not CHAT_ID:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing.")

    if not os.path.isfile(filepath):
        raise FileNotFoundError(filepath)

    with open(filepath, "rb") as document:
        telegram_api(
            "sendDocument",
            payload={
                "chat_id": str(CHAT_ID),
                "caption": (
                    f"🪷 Daily Current Affairs — {CURRENT_DATE}\n"
                    "📘 SBI PO | IBPS PO | RRB PO\n"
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
# QUIZ PREVIEW AND OWNER APPROVAL
# =========================================================

def build_quiz_draft(quiz):
    if not quiz:
        return "⚠️ No source-linked quiz questions passed validation."

    lines = [
        "<b>🪷 QUIZ APPROVAL</b>",
        f"📅 {html.escape(CURRENT_DATE)}",
        "",
        "Review the questions before publishing.",
        "",
    ]

    for index, question in enumerate(quiz, start=1):
        lines.append(
            f"<b>Q{index}. {html.escape(question['question'])}</b>"
        )

        for option_index, option in enumerate(question["options"]):
            lines.append(
                f"{chr(65 + option_index)}. {html.escape(option)}"
            )

        correct = question["options"][
            question["correct_option_id"]
        ]

        lines.append(
            "✅ <b>Answer:</b> " + html.escape(correct)
        )

        if question.get("explanation"):
            lines.append(
                "💡 " + html.escape(question["explanation"])
            )

        if question.get("url"):
            url = html.escape(question["url"], quote=True)
            lines.append(
                f'🔗 <a href="{url}">Check source</a>'
            )

        lines.append("")

    return "\n".join(lines)


def request_quiz_approval(quiz):
    if not ADMIN_ID:
        logging.warning(
            "TELEGRAM_ADMIN_ID missing; cannot request quiz approval."
        )
        return None

    if not quiz:
        logging.warning("No quiz available for approval.")
        return None

    preview = build_quiz_draft(quiz)

    # Telegram messages have a maximum length. Avoid cutting an
    # HTML tag in half by using a plain-text-safe truncation.
    if len(preview) > 3500:
        preview = preview[:3400] + "\n\nPreview shortened."

    keyboard = {
        "inline_keyboard": [[
            {
                "text": "✅ Approve Quiz",
                "callback_data": "quiz_approve",
            },
            {
                "text": "❌ Reject Quiz",
                "callback_data": "quiz_reject",
            },
        ]]
    }

    message = send_message(
        ADMIN_ID,
        preview,
        reply_markup=keyboard,
    )

    return message.get("message_id")


def wait_for_quiz_decision(timeout_seconds=1800):
    """
    Polls Telegram callbacks.

    Do not use this function if another process is polling the same
    bot token or if a webhook is configured. Prefer having admin_bot.py
    handle callbacks when it already owns Telegram polling.
    """

    if not ADMIN_ID:
        return False

    deadline = time.time() + timeout_seconds
    offset = None

    while time.time() < deadline:
        payload = {
            "timeout": 20,
            "allowed_updates": json.dumps(["callback_query"]),
        }

        if offset is not None:
            payload["offset"] = offset

        try:
            updates = telegram_api("getUpdates", payload=payload)
        except Exception:
            logging.exception("Could not retrieve Telegram updates.")
            time.sleep(5)
            continue

        for update in updates:
            offset = update["update_id"] + 1
            callback = update.get("callback_query")

            if not callback:
                continue

            sender_id = str(
                callback.get("from", {}).get("id", "")
            )
            decision = callback.get("data", "")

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

    logging.warning("Quiz approval timed out.")
    return False


def publish_quiz_polls(quiz):
    if not CHAT_ID:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing.")

    if not quiz:
        logging.warning("No quiz questions to publish.")
        return

    for index, question in enumerate(quiz, start=1):
        options = question["options"]
        correct_id = question["correct_option_id"]

        explanation = question.get("explanation", "")
        url = question.get("url", "")

        if url:
            explanation = (explanation + "\nSource: " + url).strip()

        payload = {
            "chat_id": str(CHAT_ID),
            "question": question["question"][:300],
            "options": json.dumps(options, ensure_ascii=False),
            "type": "quiz",
            "correct_option_id": correct_id,
            "is_anonymous": "true",
            "allows_multiple_answers": "false",
            "explanation": explanation[:200],
        }

        telegram_api("sendPoll", payload=payload)

        logging.info("Published quiz poll %d", index)
        time.sleep(2)


# =========================================================
# STANDALONE EXECUTION IS DISABLED
# =========================================================

def main():
    raise SystemExit(
        "Standalone publishing is disabled. "
        "Use admin_bot.py: /generate, /preview, then /approve."
    )


if __name__ == "__main__":
    main()
