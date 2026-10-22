import os
import re
import json
import html
import time
import random
import logging
import tempfile
import hashlib
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import requests
import feedparser


# =========================================================
# LAYER 1 — CONFIGURATION
# =========================================================

BOT_TOKEN = os.getenv("MAIN_BOT_TOKEN", os.getenv("TELEGRAM_MAIN_BOT_TOKEN", "")).strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()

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

MAX_FEED_ITEMS = 300
MAX_AGE_DAYS = 7
MAX_SOURCE_ARTICLES_FOR_AI = 50
AI_BATCH_SIZE = 3
AI_BATCH_DELAY_SECONDS = 4.2
GEMINI_LITE_FALLBACK_MODEL = "gemini-3.1-flash-lite"
TARGET_STORY_COUNT = 40
TARGET_QUIZ_COUNT = 35
MAX_TELEGRAM_LENGTH = 3500
RTF_IMAGE_MAX_WIDTH_PX = 360
RTF_IMAGE_MAX_HEIGHT_PX = 220
RTF_IMAGE_MAX_BYTES = 180_000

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
# GEMINI AI
# =========================================================

def _gemini_request(prompt, model):
    """Send one Gemini request without logging credentials or full request URLs."""
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    return SESSION.post(
        url,
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY},
        json={
            "systemInstruction": {"parts": [{"text": (
                "Return one complete valid JSON object only. Use only supplied source "
                "material. Never invent facts, dates, numbers, people, events or sources. "
                "Keep output concise and valid JSON."
            )}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 6000,
                "responseMimeType": "application/json",
            },
        },
        timeout=120,
    )


def call_gemini(prompt):
    """Call configured Gemini model; on quota/rate-limit errors try the free Lite model."""
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing or empty")

    models = [GEMINI_MODEL]
    if GEMINI_MODEL != GEMINI_LITE_FALLBACK_MODEL:
        models.append(GEMINI_LITE_FALLBACK_MODEL)

    last_error = None
    for model in models:
        try:
            response = _gemini_request(prompt, model)
        except requests.RequestException as exc:
            last_error = f"Gemini network error ({type(exc).__name__})"
            continue

        if not response.ok:
            # Avoid dumping a large provider response into logs.
            try:
                body = response.json()
                message = body.get("error", {}).get("message", "Provider rejected request")
            except Exception:
                message = "Provider rejected request"
            last_error = f"Gemini model {model} HTTP {response.status_code}: {str(message)[:180]}"
            if response.status_code in (429, 404, 400) and model != models[-1]:
                logging.warning("Gemini model %s unavailable/quota-limited; trying Lite fallback.", model)
                continue
            continue

        try:
            payload = response.json()
        except ValueError:
            last_error = f"Gemini model {model} returned invalid JSON envelope"
            continue
        candidates = payload.get("candidates", [])
        if not candidates:
            last_error = f"Gemini model {model} returned no candidates"
            continue
        parts = candidates[0].get("content", {}).get("parts", [])
        result = "".join(part.get("text", "") for part in parts)
        if result.strip():
            if model != GEMINI_MODEL:
                logging.info("Gemini request succeeded using fallback model %s.", model)
            return result
        last_error = f"Gemini model {model} returned empty text"

    raise RuntimeError(last_error or "Gemini request failed")


# =========================================================
# GENERATE AI JSON
# =========================================================

def call_openai_compatible(prompt, api_key, model, endpoint, provider_name):
    """Call an OpenAI-compatible JSON chat-completions endpoint."""
    response = SESSION.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "temperature": 0.1,
            "max_tokens": 3500,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": (
                    "Return exactly one complete, valid JSON object. The response must "
                    "begin with { and end with }. Keep strings concise and escape quotes "
                    "correctly. Do not use Markdown fences or text outside the JSON. "
                    "Use only supplied source material; never invent facts, dates, figures, "
                    "people, events, images or sources."
                )},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=150,
    )
    if not response.ok:
        raise RuntimeError(f"{provider_name} HTTP {response.status_code}: {response.text[:400]}")
    payload = response.json()
    choices = payload.get("choices", [])
    if not choices:
        raise RuntimeError(f"{provider_name} returned no choices")
    content = choices[0].get("message", {}).get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(f"{provider_name} returned empty content")
    return content


def _parse_json_response(result, provider_name):
    cleaned = result.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{provider_name} returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{provider_name} response was not a JSON object")
    return data


def generate_ai_json(prompt):
    """Use Gemini first and Groq as fallback; OpenRouter is intentionally disabled."""
    providers = []
    if GEMINI_KEY:
        providers.append(("Gemini", lambda: call_gemini(prompt)))
    if GROQ_KEY:
        # Groq's token-per-minute limit can reject very large prompts. The
        # caller keeps the article input compact; no content is fabricated.
        providers.append(("Groq", lambda: call_openai_compatible(
            prompt, GROQ_KEY, GROQ_MODEL,
            "https://api.groq.com/openai/v1/chat/completions", "Groq")))
    if not providers:
        raise RuntimeError("Set GEMINI_API_KEY and/or GROQ_API_KEY.")

    errors = []
    for name, call in providers:
        try:
            return _parse_json_response(call(), name)
        except Exception as exc:
            logging.warning("%s generation failed: %s", name, str(exc)[:300])
            errors.append(f"{name}: {str(exc)[:180]}")
    raise RuntimeError("Gemini/Groq generation failed. " + " | ".join(errors))


# =========================================================
# GENERATE NEWS BULLETIN AND QUIZ
# =========================================================

def _generate_bulletin_batch(articles):
    """Generate a compact, source-grounded result for one small article batch."""
    source_material = []
    for index, article in enumerate(articles):
        source_material.append({
            "source_index": index,
            "title": article.get("title", "")[:220],
            "summary": article.get("summary", "")[:420],
            "publisher": article.get("source", ""),
            "published": article.get("published", "Date unavailable"),
        })

    prompt = f"""
Create a source-grounded banking-exam current-affairs update for SBI PO/IBPS PO mains.
Date: {TODAY}
Use exactly these section names: {json.dumps(SECTIONS, ensure_ascii=False)}

RULES:
- Return one valid JSON object only, no Markdown.
- Use only the source articles below. Never infer unsupported facts or make up links.
- Consider each supplied article; include a story only if it is important and relevant to banking exams/current affairs.
- Return at most one story per supplied source article. No duplicate or filler stories.
- Each story: factual headline; concise summary (1-2 sentences); detailed_explanation (45-75 words); 2-3 exam_points; important_facts, implications, static_gk, key_takeaways and mcq_facts only when supported; source_index.
- Keep all fields concise. source_index must exactly match an article below.
- Return up to 3 distinct quiz questions based on different facts in the supplied articles. Do not force questions if facts are insufficient.
- Each quiz question must have exactly four distinct options and exactly one correct option. correct_option_id is zero-based (0-3). Include explanation, supporting_fact and source_index.
- Spread stories across the relevant sections. Include all eight sections, even if empty.

JSON shape:
{{
 "sections":[{{"name":"Banking & RBI","items":[{{"headline":"...","what_happened":"...","detailed_explanation":"...","important_facts":[],"implications":[],"exam_points":["...","..."],"static_gk":[],"key_takeaways":[],"mcq_facts":[],"source_index":0}}]}}],
 "quiz":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","supporting_fact":"...","source_index":0}}]
}}
Include all eight sections using the exact names. Unsupported sections/lists may be empty.
SOURCE ARTICLES (source_index maps to this list):
{json.dumps(source_material, ensure_ascii=False)}
"""
    result = generate_ai_json(prompt)

    # Attach original publisher links using the batch-local source index.
    for section in result.get("sections", []):
        if not isinstance(section, dict):
            continue
        items = section.get("items", section.get("stories", []))
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("source_index", -1))
                article = articles[idx]
                item["url"] = article["url"]
                item["source"] = article["source"]
                item["published"] = article.get("published", "Date unavailable")
                item["image_url"] = article.get("image_url", "")
                item["source_title"] = article["title"]
            except (ValueError, TypeError, IndexError, KeyError):
                item["url"] = ""
                item["source"] = ""
                item["published"] = "Date unavailable"
                item["image_url"] = ""
                item["source_title"] = ""

    for question in result.get("quiz", []):
        if not isinstance(question, dict):
            continue
        try:
            idx = int(question.get("source_index", -1))
            article = articles[idx]
            question["url"] = article["url"]
            question["source_title"] = article["title"]
            question["supporting_source_text"] = article["title"] + " " + article.get("summary", "")
        except (ValueError, TypeError, IndexError, KeyError):
            question["url"] = ""
            question["source_title"] = ""
            question["supporting_source_text"] = ""
    return result


def generate_bulletin(articles):
    """Generate news in small batches to avoid oversized Groq/Gemini requests."""
    if not articles:
        raise RuntimeError("No source articles available; refusing to invent news.")

    source_articles = articles[:MAX_SOURCE_ARTICLES_FOR_AI]
    merged_sections = {name: {"name": name, "items": []} for name in SECTIONS}
    merged_quiz = []
    batch_errors = []
    successful_batches = 0

    batches = [source_articles[i:i + AI_BATCH_SIZE]
               for i in range(0, len(source_articles), AI_BATCH_SIZE)]
    logging.info("Generating from %d source articles in %d small batches (size=%d).",
                 len(source_articles), len(batches), AI_BATCH_SIZE)

    for batch_no, batch in enumerate(batches, start=1):
        try:
            result = _generate_bulletin_batch(batch)
            successful_batches += 1
            for section in result.get("sections", []):
                if not isinstance(section, dict):
                    continue
                name = clean_text(section.get("name", ""))
                if name not in merged_sections:
                    continue
                items = section.get("items", section.get("stories", []))
                if isinstance(items, list):
                    merged_sections[name]["items"].extend(
                        item for item in items if isinstance(item, dict)
                    )
            if isinstance(result.get("quiz"), list):
                merged_quiz.extend(q for q in result["quiz"] if isinstance(q, dict))
            logging.info("AI batch %d/%d completed.", batch_no, len(batches))
        except Exception as exc:
            message = str(exc)[:220]
            batch_errors.append(f"batch {batch_no}: {message}")
            logging.warning("AI batch %d/%d failed: %s", batch_no, len(batches), message)
        if batch_no < len(batches):
            time.sleep(AI_BATCH_DELAY_SECONDS)

    story_total = sum(len(section["items"]) for section in merged_sections.values())
    if successful_batches == 0 or story_total == 0:
        details = " | ".join(batch_errors[:3]) or "No source-backed stories were returned."
        raise RuntimeError("All AI batches failed. " + details)

    logging.info("AI generation finished: %d raw stories, %d raw quiz questions; %d/%d batches succeeded.",
                 story_total, len(merged_quiz), successful_batches, len(batches))
    if batch_errors:
        logging.warning("Some batches failed; the draft contains only successfully generated source-backed items.")

    return {"sections": list(merged_sections.values()), "quiz": merged_quiz[:TARGET_QUIZ_COUNT]}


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

    # Always emit all eight configured sections, even if the model omitted an
    # empty section. This keeps Telegram and RTF output structurally consistent.
    section_lookup = {}
    for candidate in raw_sections:
        if not isinstance(candidate, dict):
            continue
        candidate_name = clean_text(candidate.get("name", ""))
        if candidate_name in SECTIONS and candidate_name not in section_lookup:
            section_lookup[candidate_name] = candidate

    for section_name in SECTIONS:
        section = section_lookup.get(section_name, {})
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

            def clean_list(field, limit=8):
                value = story.get(field, [])
                if not isinstance(value, list):
                    return []
                return [clean_text(x) for x in value if clean_text(x)][:limit]

            detailed = clean_text(story.get("detailed_explanation", ""))
            if not detailed:
                # Safe compatibility fallback for older model responses.
                detailed = summary

            valid_stories.append({
                "headline": headline,
                "summary": summary,
                "detailed_explanation": detailed,
                "important_facts": clean_list("important_facts"),
                "implications": clean_list("implications"),
                "exam_points": exam_points,
                "static_gk": clean_list("static_gk"),
                "key_takeaways": clean_list("key_takeaways"),
                "mcq_facts": clean_list("mcq_facts"),
                "published": clean_text(story.get("published", "Date unavailable")),
                "url": url,
                "source": clean_text(story.get("source", "")),
                "source_title": clean_text(story.get("source_title", headline)),
                "image_url": story.get("image_url", ""),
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

    if len(valid_questions) < TARGET_QUIZ_COUNT:
        logging.warning(
            "Only %d source-linked quiz questions passed validation; target is up to %d. "
            "No unsupported questions will be added.",
            len(valid_questions), TARGET_QUIZ_COUNT
        )
    return valid_questions[:TARGET_QUIZ_COUNT]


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

        # Keep every story image small for mobile-friendly RTF files.
        image.thumbnail((RTF_IMAGE_MAX_WIDTH_PX, RTF_IMAGE_MAX_HEIGHT_PX))

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=68,
            optimize=True,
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

        # Keep every story image small for mobile-friendly RTF files.
        image.thumbnail((RTF_IMAGE_MAX_WIDTH_PX, RTF_IMAGE_MAX_HEIGHT_PX))

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=68,
            optimize=True,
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


def image_to_rtf(image_bytes, width=2.1):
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

        # Render each image at a small, readable width (about 2.1 inches).
        # RTF uses twips: 1 inch = 1440 twips. Preserve aspect ratio.
        width_twips = int(2.1 * 1440)
        height_twips = int(width_twips * image.height / max(1, image.width))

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
        r"{\footer\pard\qc\fs18 Daily Current Affairs By Ph  |  Page \chpgn\par}"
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
            output.append(rtf_paragraph(
                f"{story.get('published', CURRENT_DATE)} | {story['headline']}",
                bold=True, size=25, color=2,
            ))

            # Prefer a verified image from the original feed/source. Never use a random image.
            image_bytes = download_image(story.get("image_url", "")) if story.get("image_url") else None
            if image_bytes:
                output.append(image_to_rtf(image_bytes, width=2.1))
            else:
                output.append(rtf_paragraph(
                    "Image: No relevant source image was available; no unrelated image inserted.",
                    size=17, color=3,
                ))

            output.append(rtf_paragraph("TELEGRAM SUMMARY", bold=True, size=21, color=1))
            output.append(rtf_paragraph(story["summary"], size=20, color=3))

            output.append(rtf_paragraph("DETAILED EXPLANATION", bold=True, size=22, color=1))
            output.append(rtf_paragraph(story.get("detailed_explanation", story["summary"]), size=21, color=3))

            for label, field in [
                ("IMPORTANT FACTS", "important_facts"),
                ("BANKING / FINANCIAL / SECTOR IMPLICATIONS", "implications"),
                ("EXAM-RELEVANT POINTS", "exam_points"),
                ("STATIC GK CONNECTION", "static_gk"),
                ("BANKING EXAM TAKEAWAYS", "key_takeaways"),
                ("POSSIBLE MCQ FACTS", "mcq_facts"),
            ]:
                values = story.get(field, [])
                if values:
                    output.append(rtf_paragraph(label, bold=True, size=21, color=5))
                    for point in values:
                        output.append(rtf_paragraph("• " + point, size=20, color=4))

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
    """Create and save a non-empty RTF document for the approved bulletin."""
    rtf_content = create_rtf_document(bulletin)

    if not isinstance(rtf_content, str) or not rtf_content.startswith(r"{\rtf1"):
        raise RuntimeError("RTF generation failed: invalid or empty document.")

    filename = f"Daily_Current_Affairs_{DATE_FILE}.rtf"
    filepath = os.path.join(tempfile.gettempdir(), filename)

    with open(filepath, "w", encoding="ascii", errors="strict") as file:
        file.write(rtf_content)

    file_size = os.path.getsize(filepath)
    if file_size < 100:
        raise RuntimeError("RTF generation failed: output file is unexpectedly small.")

    logging.info("RTF document saved: %s (%d bytes)", filepath, file_size)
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
        raise RuntimeError("Publishing bot token is missing. Set MAIN_BOT_TOKEN.")
    try:
        response = SESSION.post(
            f"{TELEGRAM_API}/{method}", data=payload, files=files, timeout=60
        )
    except requests.RequestException as exc:
        raise RuntimeError(
            f"Telegram {method} request failed due to a network error ({type(exc).__name__})."
        ) from None
    try:
        result = response.json()
    except ValueError:
        raise RuntimeError(
            f"Telegram {method} returned HTTP {response.status_code} with an unreadable response."
        ) from None
    if not response.ok or not result.get("ok"):
        code = result.get("error_code", response.status_code)
        description = str(result.get("description", "Unknown Telegram API error"))[:300]
        logging.error("Telegram API failure: method=%s code=%s description=%s", method, code, description)
        raise RuntimeError(f"Telegram {method} failed: HTTP {code} — {description}")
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
    """Concise Telegram edition; detailed explanations stay in the RTF."""
    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>",
        f"📅 <b>{html.escape(CURRENT_DATE)}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "🎯 <i>SBI PO • IBPS PO • RRB PO</i>",
        "",
    ]
    story_number = 0
    for section in bulletin["sections"]:
        stories = section["stories"]
        if not stories:
            continue
        lines.extend([f"📚 <b>{html.escape(section['name'])}</b>", ""])
        for story in stories:
            story_number += 1
            headline = html.escape(story["headline"])
            summary = html.escape(story["summary"])
            source = html.escape(story.get("source") or "Original Source")
            url = story["url"]
            lines.append(f"📰 <b>{story_number}. {headline}</b>")
            lines.append(summary)
            points = story.get("exam_points", [])
            if points:
                lines.append("🎯 <b>Exam Points</b>")
                for point in points[:4]:
                    lines.append("• " + html.escape(point))
            lines.append(f'🔗 <a href="{html.escape(url, quote=True)}">{source} — Read More</a>')
            lines.append("")
    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "✍️ <b>Created by PH</b>",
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
# PUBLISH APPROVED QUIZ POLLS + SCORE TRACKING REGISTRATION
# =========================================================

SCORE_DB = os.getenv("QUIZ_SCORE_DB", "data/quiz_scores.sqlite3")


def approved_quiz_groups():
    """Return configured, owner-approved group IDs, with CHAT_ID as fallback."""
    raw = os.getenv("APPROVED_GROUP_IDS", "").strip()
    ids = [part.strip() for part in raw.split(",") if part.strip()]
    if not ids and CHAT_ID:
        ids = [str(CHAT_ID).strip()]
    # Stable de-duplication; do not broadcast to an empty target list.
    return list(dict.fromkeys(ids))


def init_score_db():
    os.makedirs(os.path.dirname(SCORE_DB) or ".", exist_ok=True)
    with sqlite3.connect(SCORE_DB) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_polls (
            poll_id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL, chat_id TEXT NOT NULL,
            message_id INTEGER, question_no INTEGER NOT NULL, question_text TEXT NOT NULL,
            correct_option_id INTEGER NOT NULL, is_closed INTEGER NOT NULL DEFAULT 0
        )""")
        # Migrate databases created by an earlier version.
        columns = {row[1] for row in db.execute("PRAGMA table_info(quiz_polls)").fetchall()}
        if "message_id" not in columns:
            db.execute("ALTER TABLE quiz_polls ADD COLUMN message_id INTEGER")
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_answers (
            poll_id TEXT NOT NULL, user_id INTEGER NOT NULL, username TEXT NOT NULL,
            display_name TEXT NOT NULL, option_id INTEGER NOT NULL, answered_at TEXT NOT NULL,
            PRIMARY KEY (poll_id, user_id)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_runs (
            quiz_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, expected_questions INTEGER NOT NULL,
            group_ids TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published'
        )""")


def register_poll(message, quiz_id, chat_id, question_no, question_text, correct_option_id, message_id=None):
    """Register a Telegram sendPoll result (a Message with a nested Poll object)."""
    if not isinstance(message, dict):
        raise RuntimeError("Telegram returned an invalid poll message.")

    # sendPoll returns Message.poll.id, not Message.id.
    poll_object = message.get("poll", {})
    poll_id = str(poll_object.get("id", "")) if isinstance(poll_object, dict) else ""
    if not poll_id:
        raise RuntimeError("Telegram returned no usable poll ID; score tracking cannot continue.")

    if not message_id:
        message_id = message.get("message_id")
    if not message_id:
        raise RuntimeError("Telegram returned no message ID for the poll.")

    init_score_db()
    with sqlite3.connect(SCORE_DB) as db:
        db.execute(
            """INSERT OR REPLACE INTO quiz_polls
            (poll_id, quiz_id, chat_id, message_id, question_no, question_text, correct_option_id, is_closed)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (poll_id, quiz_id, str(chat_id), int(message_id), question_no,
             question_text, int(correct_option_id)),
        )


# ============================================================
# PREPARE QUIZ ONCE BEFORE ADMIN PREVIEW
# ============================================================

def prepare_quiz(bulletin):
    """Validate and shuffle quiz options once, before admin preview.

    Store this returned list in the pending draft. The same option order and
    correct-option indexes must be previewed and then published after approval.
    """
    if not isinstance(bulletin, dict):
        return []
    prepared = []
    for original in bulletin.get("quiz", []):
        if not isinstance(original, dict):
            continue
        question = dict(original)
        options = question.get("options")
        correct = question.get("correct_option_id")
        url = safe_url(question.get("url", ""))
        if (not isinstance(options, list) or len(options) != 4
                or any(not clean_text(option) for option in options)
                or len({clean_text(option).casefold() for option in options}) != 4
                or not isinstance(correct, int) or correct not in range(4)
                or not clean_text(question.get("question"))
                or not url):
            continue
        indexed = list(enumerate([clean_text(option) for option in options]))
        random.SystemRandom().shuffle(indexed)
        question["options"] = [option for _, option in indexed]
        question["correct_option_id"] = next(
            new_index for new_index, (old_index, _) in enumerate(indexed)
            if old_index == correct
        )
        question["url"] = url
        prepared.append(question)
    return prepared[:TARGET_QUIZ_COUNT]


def publish_quiz_polls(quiz):
    """Publish non-anonymous quiz polls to each approved group and register their IDs for scoring."""
    if not quiz:
        logging.warning("No quiz questions to publish.")
        return 0
    groups = approved_quiz_groups()
    if not groups:
        raise RuntimeError("No approved quiz groups configured. Set APPROVED_GROUP_IDS.")

    init_score_db()
    quiz_id = datetime.now(IST).strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8]
    with sqlite3.connect(SCORE_DB) as db:
        db.execute("INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status) VALUES (?, ?, ?, ?, 'published')",
                   (quiz_id, datetime.now(IST).isoformat(), len(quiz), json.dumps(groups)))

    published = 0
    for chat_id in groups:
        send_message(chat_id, f"🪷 <b>DAILY CURRENT AFFAIRS QUIZ</b>\n📅 {html.escape(str(CURRENT_DATE))}\n📝 {len(quiz)} questions\n🏆 Results will be published after the quiz closes.\nCreated by PH")
        for index, question in enumerate(quiz, start=1):
            # Options are prepared and reviewed before approval. Do not reshuffle
            # here, otherwise the approved preview would not match the published poll.
            options = list(question["options"])
            correct_id = int(question["correct_option_id"])
            if len(options) != 4 or correct_id not in range(4):
                logging.warning("Skipping malformed approved quiz question %d", index)
                continue
            explanation = str(question.get("explanation", ""))
            url = question.get("url", "")
            if url:
                explanation += f"\nSource: {url}"
            payload = {
                "chat_id": str(chat_id),
                "question": f"Q{index}. {str(question['question'])[:280]}",
                "options": json.dumps(options, ensure_ascii=False),
                "type": "quiz",
                "correct_option_id": correct_id,
                "is_anonymous": "false",
                "allows_multiple_answers": "false",
                "explanation": explanation[:180],
                # Telegram quiz polls support a 5–600 second open period.
                "open_period": 15,
            }
            result = telegram_api("sendPoll", payload=payload)
            register_poll(result, quiz_id, chat_id, index, question["question"], correct_id, result.get("message_id"))
            published += 1
            logging.info("Published quiz %s question %d/%d to group %s", quiz_id, index, len(quiz), chat_id)
            time.sleep(1.2)
    logging.info("Quiz run %s published: %d polls across %d groups", quiz_id, published, len(groups))
    return published


# =========================================================


# ============================================================
# LOCAL ARCHIVE / HISTORICAL RETRIEVAL HELPERS
# ============================================================

ARCHIVE_DIR = Path(os.getenv("CURRENT_AFFAIRS_ARCHIVE_DIR", "data/archives"))


def archive_path(date_key=None):
    """Return the JSON archive path for YYYY-MM-DD or today's date."""
    key = date_key or datetime.now(IST).strftime("%Y-%m-%d")
    key = str(key).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", key):
        # Accept the existing DD-MM-YYYY naming convention too.
        try:
            key = datetime.strptime(key, "%d-%m-%Y").strftime("%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Date must be YYYY-MM-DD or DD-MM-YYYY.") from exc
    return ARCHIVE_DIR / f"{key}.json"


def save_archive(bulletin, date_key=None):
    """Persist a validated bulletin for historical retrieval on persistent hosts."""
    if not isinstance(bulletin, dict):
        raise ValueError("Cannot archive a non-object bulletin.")
    path = archive_path(date_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "archive_date": datetime.now(IST).strftime("%Y-%m-%d"),
        "created_at": datetime.now(IST).isoformat(),
        "bot_name": BOT_NAME,
        "bulletin": bulletin,
    }
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)
    logging.info("Bulletin archive saved: %s", path)
    return str(path)


def load_archive(date_key=None):
    """Load one archived bulletin; return None if that date has no archive."""
    path = archive_path(date_key)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read archive {path.name}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("bulletin"), dict):
        raise RuntimeError(f"Archive {path.name} has an invalid format.")
    return payload["bulletin"]


def list_archives(limit=90):
    """List locally available archive dates newest first."""
    if not ARCHIVE_DIR.exists():
        return []
    dates = []
    for path in ARCHIVE_DIR.glob("????-??-??.json"):
        try:
            datetime.strptime(path.stem, "%Y-%m-%d")
            dates.append(path.stem)
        except ValueError:
            continue
    return sorted(set(dates), reverse=True)[:max(1, int(limit))]


def load_period_archives(start_date, end_date):
    """Load available archives between inclusive YYYY-MM-DD dates."""
    start = datetime.strptime(str(start_date), "%Y-%m-%d").date()
    end = datetime.strptime(str(end_date), "%Y-%m-%d").date()
    if end < start:
        raise ValueError("end_date must be on or after start_date")
    result = []
    for date_key in list_archives(limit=10000):
        day = datetime.strptime(date_key, "%Y-%m-%d").date()
        if start <= day <= end:
            bulletin = load_archive(date_key)
            if bulletin is not None:
                result.append({"date": date_key, "bulletin": bulletin})
    return sorted(result, key=lambda item: item["date"])


def attach_images(bulletin):
    """Preserve verified source image URLs; image downloads are handled by the RTF builder."""
    if not isinstance(bulletin, dict):
        return bulletin
    for section in bulletin.get("sections", []):
        for story in section.get("stories", []):
            image_url = story.get("image_url", "")
            if image_url and not safe_url(image_url):
                story["image_url"] = ""
    return bulletin


def prepare_draft():
    """Collect, generate, validate, enrich, and archive a draft without publishing.

    This function never sends content to Telegram. The admin bot must store the
    returned bulletin, prepare and store its quiz options, preview it, and publish
    only after the configured owner approves that exact pending draft. Local
    archives persist only on a persistent host; GitHub Actions runners are
    ephemeral unless archive storage is explicitly persisted elsewhere.
    """
    articles = collect_news()
    if not articles:
        raise RuntimeError("No RSS articles were collected; no draft was generated.")
    raw = generate_bulletin(articles)
    bulletin = validate_bulletin(raw)
    story_count = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []))
    if story_count < 1:
        raise RuntimeError("No valid source-linked stories survived validation.")
    try:
        attach_images(bulletin)
    except Exception as exc:
        logging.warning("Optional image processing failed: %s", str(exc)[:250])
    # Archive the generated draft locally. A GitHub Actions runner is ephemeral;
    # permanent cross-run history requires a persistent host or external storage.
    try:
        save_archive(bulletin)
    except Exception as exc:
        logging.warning("Archive save failed; draft remains usable: %s", str(exc)[:250])
    quiz = bulletin.get("quiz", [])
    logging.info("Draft ready: %d stories, %d quiz questions.", story_count, len(quiz))
    if story_count < TARGET_STORY_COUNT:
        logging.warning("Draft has %d stories; target is %d. No filler was fabricated.", story_count, TARGET_STORY_COUNT)
    return bulletin

# MAIN WORKFLOW
# =========================================================

def main():
    raise SystemExit(
        "Standalone publishing is disabled. Use admin_bot.py: /generate, /preview, then /approve."
    )


if __name__ == "__main__":
    main()
