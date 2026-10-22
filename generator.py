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

BOT_TOKEN = os.getenv("MAIN_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()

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

    ("Mint News", "https://www.livemint.com/rss/newsRSS"),
    ("Mint Money", "https://www.livemint.com/rss/moneyRSS"),
    ("Mint Insurance", "https://www.livemint.com/rss/insuranceRSS"),
    ("Mint Markets", "https://www.livemint.com/rss/marketsRSS"),
    ("Mint Companies", "https://www.livemint.com/rss/companiesRSS"),
    ("NDTV Top Stories", "https://feeds.feedburner.com/ndtvnews-top-stories"),
    ("NDTV World", "https://feeds.feedburner.com/ndtvnews-world-news"),
    ("India Today Latest", "https://www.indiatoday.in/rss/home"),
    ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("BBC Asia", "https://feeds.bbci.co.uk/news/world/asia/india/rss.xml"),
    ("CNBC-TV18 Markets", "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    ("PIB Releases", "https://pib.gov.in/RssMain.aspx?ModId=3&Lang=1"),
    ("PIB Features", "https://pib.gov.in/RssMain.aspx?ModId=8&Lang=1"),
    ("SEBI Press Releases", "https://www.sebi.gov.in/sebirss.xml"),
    ("NABARD News", "https://www.nabard.org/rss.aspx"),
    ("Indian Express Explained", "https://indianexpress.com/section/explained/feed/"),
    ("Indian Express Education", "https://indianexpress.com/section/education/feed/"),
    ("Indian Express Sports", "https://indianexpress.com/section/sports/feed/"),
    ("The Hindu Sports", "https://www.thehindu.com/sport/feeder/default.rss"),
    ("The Hindu Education", "https://www.thehindu.com/education/feeder/default.rss"),
    ("Business Standard Economy", "https://www.business-standard.com/rss/economy-policy-102.rss"),
    ("Business Standard Finance", "https://www.business-standard.com/rss/finance-103.rss"),
    ("Economic Times Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("Economic Times Industry", "https://economictimes.indiatimes.com/industry/rssfeeds/13352306.cms"),
    ("Economic Times International", "https://economictimes.indiatimes.com/news/international/rssfeeds/1892087.cms"),
    ("Livemint Companies", "https://www.livemint.com/rss/companies"),
    ("Livemint Politics", "https://www.livemint.com/rss/politics"),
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

def call_gemini(prompt):
    """Call Gemini using the REST API; the key comes from environment secrets."""
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing or empty")

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent"
    )
    response = SESSION.post(
        url,
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY},
        json={
            "systemInstruction": {
                "parts": [{
                    "text": (
                        "Return one complete, syntactically valid JSON object only. "
                        "Do not truncate the response. Keep every string short and escape "
                        "quotes and newlines correctly. Use only supplied source material. "
                        "Never invent facts, figures, dates, people, events, or sources."
                    )
                }]
            },
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 8192,
                "responseMimeType": "application/json"
            }
        },
        timeout=120,
    )

    if not response.ok:
        body = response.text[:500]
        raise RuntimeError(f"Gemini HTTP {response.status_code}: {body}")

    payload = response.json()
    candidates = payload.get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini returned no candidates")
    parts = candidates[0].get("content", {}).get("parts", [])
    result = "".join(part.get("text", "") for part in parts)
    if not result.strip():
        finish = candidates[0].get("finishReason", "unknown")
        raise RuntimeError(f"Gemini returned empty text (finish reason: {finish})")
    return result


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
    """Use Gemini first and Groq as fallback, as configured by the project owner."""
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

def generate_bulletin(articles):
    if not articles:
        raise RuntimeError(
            "No source articles available; "
            "refusing to invent news."
        )

    source_material = []

    # Limit prompt size so providers can return complete, parseable JSON.
    for index, article in enumerate(articles[:100]):
        source_material.append({
            "source_index": index,
            "title": article["title"][:220],
            "summary": article["summary"][:320],
            "url": article["url"],
            "publisher": article["source"],
            "published": article["published"],
        })

    prompt = f"""
Create an exam-focused current-affairs bulletin for SBI PO and IBPS PO mains.
Date: {TODAY}
Use exactly these eight section names: {json.dumps(SECTIONS, ensure_ascii=False)}

STRICT OUTPUT RULES:
- Output one complete valid JSON object only; no Markdown or text outside JSON.
- DAILY TARGET: 30–40 unique, high-importance, exam-relevant stories. This is the required target, not 10–15.
- Use the supplied source articles thoroughly. Aim for 30–40 total across all eight sections whenever the supplied evidence supports that many.
- Never invent filler or facts. If the source material genuinely cannot support 30 stories, return every qualifying story and report the shortfall honestly; do not pretend the target was met.
- Prioritize Banking & RBI, Economy & Finance, National Affairs/Government Schemes, International Affairs, Reports/Indexes/Rankings, insurance/regulators, Appointments & Awards, Defence/Science/Technology, and Environment/Important Days.
- Each Telegram summary should be 1–2 clear sentences. RTF study notes must be genuinely detailed and useful for revision.
- Each story must include a headline, concise summary, detailed_explanation of 100–160 words explaining what happened, background/context, significance and implications; 3–5 important_facts where supported; 2–4 exam_points; 1–3 key_takeaways; useful static_gk only when accurate; mcq_facts; and source_index.
- Detailed notes must be story-specific. Do not pad with vague or repeated generic claims.
- Use only supplied source articles. Never invent facts, dates, figures, people, events, or sources.
- Spread stories across relevant sections. A section may be empty only when no suitable source-backed stories exist.
- source_index must match the exact article index below. Do not make up links; links are attached by code.
- Create 25–35 source-grounded quiz questions when enough distinct verifiable facts exist; aim for at least 25. Never invent facts to hit a quota.
- If fewer than 25 distinct questions are supported, create every valid question possible. Do not repeat the same fact by merely rewording it.
- Every quiz question must have exactly four distinct options, one correct option, zero-based correct_option_id, a concise explanation, supporting_fact, and source_index.
- Vary question styles: factual recall, statement-based, incorrect statement, fill-in-the-blank, match-the-pair, chronology, institution-role, report/index rank, banking/economy policy facts, and true/false claims represented among four options where suitable.
- Distribute questions across source articles and sections. Keep each question objectively answerable and exam-relevant.

Return this JSON shape:
{{
  "sections": [
    {{"name":"Banking & RBI","items":[{{"headline":"...","what_happened":"...","detailed_explanation":"...","important_facts":[],"implications":[],"exam_points":["...","..."],"static_gk":[],"key_takeaways":[],"mcq_facts":[],"source_index":0}}]}}
  ],
  "quiz": [
    {{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","supporting_fact":"...","source_index":0}},
    {{"question":"...","options":["...","...","...","..."],"correct_option_id":1,"explanation":"...","supporting_fact":"...","source_index":1}}
  ]
}}
Include all eight sections, using the exact names listed above. Keep unsupported lists empty.

SOURCE ARTICLES (source_index maps to this list):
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
                item["published"] = article.get("published", "Date unavailable")
                item["image_url"] = article.get("image_url", "")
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

    # Validate every quiz item, then enforce the hard publication limit.
    # This ensures no more than 35 validated questions reach the saved draft.
    validated_quiz = validate_quiz(
        bulletin.get("quiz", [])
    )
    validated_quiz = validated_quiz[:35]

    return {
        "sections": valid_sections,
        "quiz": validated_quiz,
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
        r"\footer\pard\qc\fs18 Daily Current Affairs By Ph  |  Page \chpgn\par"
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

            output.append(rtf_paragraph("DETAILED STUDY NOTES — WHAT HAPPENED AND WHY IT MATTERS", bold=True, size=22, color=1))
            detailed_notes = story.get("detailed_explanation", "")
            if not detailed_notes or len(detailed_notes.split()) < 45:
                detailed_notes = (
                    detailed_notes or story["summary"]
                ) + "\n\nRevision note: Use the linked original source to confirm the full background, dates, institutions and policy details before the examination."
            output.append(rtf_paragraph(detailed_notes, size=21, color=3))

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
    """Call Telegram safely without exposing the token in errors or logs."""
    if not BOT_TOKEN:
        raise RuntimeError(
            "Publishing bot token is missing. Set MAIN_BOT_TOKEN in the host environment."
        )

    try:
        response = SESSION.post(
            f"{TELEGRAM_API}/{method}",
            data=payload,
            files=files,
            timeout=60,
        )
    except requests.RequestException as exc:
        # Telegram bot tokens are embedded in API URLs; never print the URL.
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
        description = str(result.get("description", "Unknown Telegram API error"))[:300]
        error_code = result.get("error_code", response.status_code)
        logging.error(
            "Telegram API failure: method=%s, code=%s, description=%s",
            method,
            error_code,
            description,
        )
        raise RuntimeError(
            f"Telegram {method} failed: HTTP {error_code} — {description}"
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
    """Build the requested numbered, exam-friendly Telegram story format."""
    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>",
        f"📅 <b>{html.escape(CURRENT_DATE)}</b>",
        "🎯 <i>SBI PO • IBPS PO • RRB PO</i>",
        "━━━━━━━━━━━━━━━━━━",
        "",
    ]
    story_number = 0
    for section in bulletin["sections"]:
        for story in section.get("stories", []):
            story_number += 1
            headline = html.escape(story.get("headline", "Important Current Affairs"))
            summary = html.escape(story.get("summary", ""))
            source = html.escape(story.get("source") or "Original Source")
            url = story.get("url", "")
            lines.append(f"<b>{story_number}. {headline}</b>")
            lines.append("")
            lines.append(summary)
            lines.append("")
            lines.append("🎯 <b>Exam Points</b>")
            points = story.get("exam_points", [])
            if points:
                for point in points[:4]:
                    lines.append("• " + html.escape(point))
            else:
                lines.append("• Review the key facts and implications stated in the source.")
            if url:
                lines.append("")
                lines.append(f'🔗 <a href="{html.escape(url, quote=True)}">{source} — Read More</a>')
            lines.append("")
            lines.append("━━━━━━━━━━━━━━━━━━")
            lines.append("")
    lines.extend([
        "✍️ <b>Created by Ph</b>",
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


def register_poll(poll, quiz_id, chat_id, question_no, question_text, correct_option_id, message_id):
    poll_id = str(poll.get("id", ""))
    if not poll_id:
        raise RuntimeError("Telegram did not return a poll ID; cannot track scores safely.")
    init_score_db()
    with sqlite3.connect(SCORE_DB) as db:
        db.execute("""INSERT OR REPLACE INTO quiz_polls
            (poll_id, quiz_id, chat_id, message_id, question_no, question_text, correct_option_id, is_closed)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (poll_id, quiz_id, str(chat_id), int(message_id), question_no, question_text, int(correct_option_id)))


def prepare_quiz(bulletin):
    """Prepare quiz questions once for preview and later approved publishing.

    The shuffled option order and corrected answer index are stored in the draft.
    Publishing must use this exact prepared list and must not shuffle again.
    """
    prepared = []
    raw_quiz = bulletin.get("quiz", []) if isinstance(bulletin, dict) else []
    for original in raw_quiz:
        if not isinstance(original, dict):
            continue
        question = dict(original)
        options = question.get("options")
        try:
            correct_id = int(question.get("correct_option_id", -1))
        except (TypeError, ValueError):
            continue
        if not isinstance(options, list) or len(options) != 4:
            continue
        options = [clean_text(option) for option in options]
        if any(not option for option in options) or len(set(options)) != 4:
            continue
        if correct_id not in range(4) or not clean_text(question.get("question")):
            continue
        if not safe_url(question.get("url", "")):
            continue
        indexed = list(enumerate(options))
        random.SystemRandom().shuffle(indexed)
        question["options"] = [option for _, option in indexed]
        question["correct_option_id"] = next(
            new_index for new_index, (old_index, _) in enumerate(indexed)
            if old_index == correct_id
        )
        prepared.append(question)
    return prepared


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
            # Preserve the exact option order reviewed and approved by the owner.
            # prepare_quiz() already shuffled options and corrected the answer index.
            options = list(question["options"])
            correct_id = int(question["correct_option_id"])
            explanation = str(question.get("explanation", ""))
            url = question.get("url", "")
            if url:
                explanation += f"\nSource: {url}"
            payload = {
                "chat_id": str(chat_id),
                "question": f"Q{index}. {str(question['question'])[:280]}",
                "options": json.dumps(options, ensure_ascii=False),
                "type": "quiz",
                "correct_option_id": str(correct_id),
                "is_anonymous": "false",
                "allows_multiple_answers": "false",
                "explanation": explanation[:200],
                "open_period": "15",
            }
            result = telegram_api("sendPoll", payload=payload)
            register_poll(result, quiz_id, chat_id, index, question["question"], correct_id, result.get("message_id"))
            published += 1
            logging.info("Published quiz %s question %d/%d to group %s", quiz_id, index, len(quiz), chat_id)
            time.sleep(1.2)
    logging.info("Quiz run %s published: %d polls across %d groups", quiz_id, published, len(groups))
    return published


# =========================================================
# MAIN WORKFLOW
# =========================================================

def main():
    raise SystemExit(
        "Standalone publishing is disabled. Use admin_bot.py: /generate, /preview, then /approve."
    )


if __name__ == "__main__":
    main()
