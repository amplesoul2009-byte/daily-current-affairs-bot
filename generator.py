import os
import re
import json
import html
import time
import random
import logging
import tempfile
import hashlib
import difflib
import sqlite3
from contextlib import closing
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
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
# Comma-separated fallback models are tried only when the preceding model fails.
GEMINI_FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.1-flash-lite,gemini-2.5-flash-lite,gemini-2.5-flash",
    ).split(",")
    if model.strip()
]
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
AI_CANDIDATE_LIMIT = int(os.getenv("AI_CANDIDATE_LIMIT", "60"))
AI_BATCH_SIZE = int(os.getenv("AI_BATCH_SIZE", "4"))
AI_BATCH_PAUSE_SECONDS = float(os.getenv("AI_BATCH_PAUSE_SECONDS", "5"))
AI_RETRY_MAX_WAIT_SECONDS = int(os.getenv("AI_RETRY_MAX_WAIT_SECONDS", "45"))
MAX_AGE_DAYS = 4
MAX_TELEGRAM_LENGTH = 3500
RTF_IMAGE_MAX_WIDTH_PX = 360
RTF_IMAGE_MAX_HEIGHT_PX = 220
RTF_IMAGE_MAX_BYTES = 90_000
# Publication minimums remain configurable. Set story minimum to 1 and quiz
# minimum to 0 in the host environment to disable minimum-count blocking.
MIN_PUBLISH_STORIES = max(1, int(os.getenv("MIN_PUBLISH_STORIES", "1")))
MIN_PUBLISH_QUIZ_QUESTIONS = max(0, int(os.getenv("MIN_PUBLISH_QUIZ_QUESTIONS", "0")))
QUIZ_TARGET_QUESTIONS = max(1, int(os.getenv("QUIZ_TARGET_QUESTIONS", "70")))
MAX_PUBLISH_QUIZ_QUESTIONS = max(1, int(os.getenv("MAX_PUBLISH_QUIZ_QUESTIONS", "100")))
QUIZ_TARGET_QUESTIONS = min(QUIZ_TARGET_QUESTIONS, MAX_PUBLISH_QUIZ_QUESTIONS)

# Target mix for generated quiz questions, not just article collection.
QUIZ_CATEGORY_TARGETS = {
    "Banking, RBI & Financial Awareness": 10,
    "Digital Payments, Fintech & Banking Technology": 10,
    "Government Schemes, Ministries & Policies": 12,
    "National & International Current Affairs": 10,
    "Reports, Indices & Economic Forecasts": 10,
    "Infrastructure, Transport & Major Projects": 10,
    "Environment, Energy & Climate": 10,
    "Appointments, Awards, Sports & Culture": 10,
    "Science, Technology & Defence": 8,
    "Static GK Linked to Current Affairs": 10,
}

# Multi-exam coverage: Banking/Insurance + SSC + broader general awareness.
# These are editorial buckets, not a promise that every category has news every day.
SECTIONS = [
    "Banking & RBI",
    "Economy & Finance",
    "Insurance & IRDAI",
    "SEBI & Capital Markets",
    "NABARD & Rural Development",
    "National Affairs & Government Schemes",
    "International Affairs & Summits",
    "Reports, Indexes & Rankings",
    "Appointments & Awards",
    "Sports & Tournaments",
    "Defence & Military Exercises",
    "Science & Technology",
    "Environment & Biodiversity",
    "Important Days & Themes",
    "Books, Authors & Culture",
    "Health, Education & Social Affairs",
    "Transport & Infrastructure",
    "Corporate & Business",
]

# Editorial target weights for candidate selection. These are soft targets, not
# exam-frequency claims; unavailable categories are backfilled from other topics.
SECTION_WEIGHTS = {
    "Banking & RBI": 25,
    "Economy & Finance": 8,
    "Insurance & IRDAI": 2,
    "SEBI & Capital Markets": 3,
    "NABARD & Rural Development": 2,
    "National Affairs & Government Schemes": 15,
    "International Affairs & Summits": 5,
    "Reports, Indexes & Rankings": 8,
    "Appointments & Awards": 6,
    "Sports & Tournaments": 3,
    "Defence & Military Exercises": 2,
    "Science & Technology": 3,
    "Environment & Biodiversity": 6,
    "Important Days & Themes": 1,
    "Books, Authors & Culture": 1,
    "Health, Education & Social Affairs": 1,
    "Transport & Infrastructure": 7,
    "Corporate & Business": 2,
}

SECTION_KEYWORDS = {
    "Banking & RBI": ("rbi", "reserve bank", "repo rate", "sdf", "msf", "crr", "slr", "rtgs", "neft", "npa", "ckyc", "lcr", "banking regulation", "liquidity facility"),
    "Economy & Finance": ("gdp", "inflation", "fiscal deficit", "economic survey", "budget", "forex", "foreign exchange", "monetary policy", "imf weo", "economic growth"),
    "Insurance & IRDAI": ("irdai", "insurance regulator", "insurance premium", "life insurance", "general insurance"),
    "SEBI & Capital Markets": ("sebi", "stock exchange", "capital market", "securities market", "mutual fund"),
    "NABARD & Rural Development": ("nabard", "rural development", "self-help group", "agriculture credit"),
    "National Affairs & Government Schemes": ("scheme", "yojana", "ministry", "cabinet approves", "government launches", "pib", "beneficiaries", "mudra", "skill development"),
    "International Affairs & Summits": ("brics", "sco", "g20", "summit", "bilateral", "international agreement", "united nations", "hosted by", "foreign minister"),
    "Reports, Indexes & Rankings": ("report", "index", "ranking", "ranked", "rank", "world bank", "imf", "sdg index", "published by", "survey finds"),
    "Appointments & Awards": ("appointed", "appointment", "chairperson", "chairman", "chief executive", "ceo", "award", "honour", "nobel prize"),
    "Sports & Tournaments": ("tournament", "championship", "world cup", "medal", "won the title", "grand slam", "olympic"),
    "Defence & Military Exercises": ("defence", "military exercise", "missile", "navy", "air force", "army exercise"),
    "Science & Technology": ("isro", "space mission", "satellite", "artificial intelligence", "cybersecurity", "blockchain", "quantum", "technology initiative"),
    "Environment & Biodiversity": ("ramsar", "national park", "wildlife", "biodiversity", "renewable energy", "ethanol blending", "climate", "windfall tax", "forest"),
    "Important Days & Themes": ("observed on", "important day", "theme of", "international day", "world day"),
    "Books, Authors & Culture": ("book", "author", "literature", "museum", "unesco heritage", "cultural festival", "heritage site"),
    "Health, Education & Social Affairs": ("public health", "health ministry", "education", "university", "school education", "vaccination"),
    "Transport & Infrastructure": ("railway", "rail corridor", "airport", "port", "national highway", "metro rail", "electrification", "dam", "infrastructure project"),
    "Corporate & Business": ("company", "corporate", "merger", "acquisition", "memorandum of understanding", "mou", "production facility"),
}

def _classify_article_section(article):
    """Lightweight keyword classification used only to diversify source selection."""
    title = clean_text(article.get("title", "")).casefold()
    summary = clean_text(article.get("summary", "")).casefold()
    text = f"{title} {summary}"
    scores = {}
    for section, keywords in SECTION_KEYWORDS.items():
        score = sum((4 if keyword in title else 1) for keyword in keywords if keyword in text)
        if score:
            scores[section] = score
    return max(scores, key=scores.get) if scores else "National Affairs & Government Schemes"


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


def _content_tokens(value):
    """Normalize text for conservative near-duplicate comparisons."""
    text = clean_text(value).casefold()
    text = re.sub(r"[^a-z0-9₹%]+", " ", text)
    ignored = {
        "what", "which", "who", "when", "where", "how", "is", "was",
        "were", "the", "a", "an", "of", "for", "to", "in", "on",
        "by", "from", "according", "did", "does", "do", "with", "under",
        "and", "as", "at", "that", "this", "it", "has", "have", "had",
        "announced", "held", "conducted", "during", "total", "amount",
    }
    return {token for token in text.split() if token not in ignored and len(token) > 1}


def _near_duplicate_text(left, right, ratio_threshold=0.82, overlap_threshold=0.72):
    """Compare two titles/questions without merging merely related topics."""
    left_norm = re.sub(r"[^a-z0-9]+", " ", clean_text(left).casefold()).strip()
    right_norm = re.sub(r"[^a-z0-9]+", " ", clean_text(right).casefold()).strip()
    if not left_norm or not right_norm:
        return False
    if left_norm == right_norm:
        return True
    ratio = difflib.SequenceMatcher(None, left_norm, right_norm).ratio()
    left_tokens = _content_tokens(left)
    right_tokens = _content_tokens(right)
    union = left_tokens | right_tokens
    overlap = len(left_tokens & right_tokens) / len(union) if union else 0.0
    return ratio >= ratio_threshold or overlap >= overlap_threshold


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
            if getattr(feed, "bozo", False):
                logging.warning("RSS parse warning for %s: %s", source, str(getattr(feed, "bozo_exception", "unknown"))[:180])
            logging.info("RSS %s returned %d entries", source, len(feed.entries))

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

                summary = clean_text(entry.get("summary", "") or entry.get("description", ""))
                # Some RSS feeds include a longer content block; use it when it adds source context.
                content_blocks = entry.get("content", []) or []
                if isinstance(content_blocks, list):
                    full_content = " ".join(
                        clean_text(block.get("value", ""))
                        for block in content_blocks
                        if isinstance(block, dict) and block.get("value")
                    ).strip()
                    if len(full_content) > len(summary):
                        summary = full_content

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

def call_gemini(prompt, model=None):
    """Call a selected Gemini model using the REST API and environment key."""
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing or empty")

    selected_model = (model or GEMINI_MODEL).strip()
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{selected_model}:generateContent"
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
    """Try configured Gemini models in order, then Groq; never requires paid billing."""
    providers = []
    if GEMINI_KEY:
        # Preserve order while removing duplicate model names.
        models = []
        for model in [GEMINI_MODEL, *GEMINI_FALLBACK_MODELS]:
            if model and model not in models:
                models.append(model)
        for model in models:
            providers.append((f"Gemini ({model})", lambda model=model: call_gemini(prompt, model)))
    if GROQ_KEY:
        providers.append(("Groq", lambda: call_openai_compatible(
            prompt, GROQ_KEY, GROQ_MODEL,
            "https://api.groq.com/openai/v1/chat/completions", "Groq")))
    if not providers:
        raise RuntimeError("Set GEMINI_API_KEY and/or GROQ_API_KEY.")

    errors = []
    for name, call in providers:
        attempts = 2 if name == "Groq" else 1
        for attempt in range(attempts):
            try:
                result = _parse_json_response(call(), name)
                logging.info("AI provider succeeded: %s", name)
                return result
            except Exception as exc:
                message = str(exc)
                logging.warning("%s generation failed (attempt %d/%d): %s", name, attempt + 1, attempts, message[:260])
                errors.append(f"{name}: {message[:150]}")
                lower = message.casefold()
                # A different Gemini model may have a separate free-tier quota.
                # Move to the next configured model rather than repeatedly retrying.
                # Retry Groq only once for temporary rate limits, with a bounded wait.
                if name == "Groq" and ("429" in lower or "rate limit" in lower or "tokens per minute" in lower):
                    match = re.search(r"try again in\s+([0-9.]+)\s*s", message, re.IGNORECASE)
                    wait_seconds = min(AI_RETRY_MAX_WAIT_SECONDS, max(2, int(float(match.group(1)) + 1))) if match else 12
                    if attempt + 1 < attempts:
                        logging.info("Rate limit cooldown: waiting %d seconds before retrying Groq once", wait_seconds)
                        time.sleep(wait_seconds)
                        continue
                break

    raise RuntimeError("All configured AI providers/models failed. No paid billing was initiated. Details: " + " | ".join(errors[-5:]))


def _article_priority(article):
    """Rank source articles for banking and general-awareness exam relevance without generating facts."""
    title = clean_text(article.get("title", "")).casefold()
    summary = clean_text(article.get("summary", "")).casefold()
    source = clean_text(article.get("source", "")).casefold()
    text = f"{title} {summary}"
    score = 0
    high_value = (
        "reserve bank", "rbi", "monetary policy", "repo rate", "reverse repo", "variable rate repo",
        "sebi", "irda", "irdai", "nabard", "sidbi", "npcI", "national payments", "upi", "banking",
        "bank", "insurance", "financial inclusion", "inflation", "gdp", "gross domestic product",
        "fiscal deficit", "budget", "economic survey", "foreign exchange", "forex", "digital rupee",
        "payment system", "deposit insurance", "credit guarantee", "priority sector lending", "financial stability",
        "index", "rank", "ranking", "report", "survey", "scheme", "ministry", "cabinet approves",
        "appointment", "appointed", "memorandum of understanding", "mou", "national highway", "railway",
        "defence", "military exercise", "missile", "space", "isro", "science", "technology", "research",
        "climate", "biodiversity", "wildlife", "national park", "renewable energy", "trade agreement",
        "world bank", "imf", "asian development bank", "united nations", "brics", "sco", "g20",
        "insurance regulator", "tournament", "championship", "world cup", "medal", "award", "honour",
        "book", "author", "literature", "heritage", "culture", "important day", "theme", "health",
        "education", "school", "university", "public health", "infrastructure", "airport", "port", "metro",
        "chairperson", "chief", "president", "prime minister", "summit", "bilateral"
    )
    for term in high_value:
        if term in text:
            score += 5 if term in title else 2
    low_value = ("stock to watch", "share price", "market closing", "sensex ends", "nifty ends", "celebrity", "box office", "horoscope", "viral video", "live score")
    for term in low_value:
        if term in title:
            score -= 7
    if any(x in source for x in ("rbi", "pib", "sebi", "nabard")):
        score += 8
    elif any(x in source for x in ("business standard", "economic times", "livemint", "cnbc")):
        score += 3
    elif any(x in source for x in ("the hindu", "indian express")):
        score += 2
    # Use the feed's publication date as a weak recency signal.
    published = clean_text(article.get("published", ""))
    if published and published != "Date unavailable":
        score += 1
    return score


def _rank_candidate_articles(articles, limit=None):
    """Deduplicate and select a compact, exam-focused pool before using paid/free AI quota."""
    limit = limit or AI_CANDIDATE_LIMIT
    deduped = []
    seen = set()
    for article in articles:
        if not isinstance(article, dict) or not safe_url(article.get("url", "")):
            continue
        key = re.sub(r"\W+", " ", clean_text(article.get("title", "")).casefold()).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        item = dict(article)
        item["_priority"] = _article_priority(item)
        deduped.append(item)
    for item in deduped:
        item["_editorial_section"] = _classify_article_section(item)
    # First select across sections according to soft editorial weights, while
    # preserving source relevance ranking inside each section. Then backfill
    # unused slots by score so a quiet category never reduces the total pool.
    limit = max(1, int(limit))
    grouped = {name: [] for name in SECTIONS}
    for item in sorted(deduped, key=lambda x: x["_priority"], reverse=True):
        grouped.setdefault(item["_editorial_section"], []).append(item)
    chosen = []
    selected_ids = set()
    total_weight = sum(SECTION_WEIGHTS.values()) or 1
    # Weighted round-robin approximates editorial percentages without forcing
    # a category when the feeds contain no suitable stories.
    while len(chosen) < limit:
        progressed = False
        for section in SECTIONS:
            quota = max(1, round(limit * SECTION_WEIGHTS.get(section, 1) / total_weight))
            current_count = sum(1 for x in chosen if x["_editorial_section"] == section)
            if current_count >= quota:
                continue
            pool = grouped.get(section, [])
            candidate = next((x for x in pool if id(x) not in selected_ids), None)
            if candidate is not None:
                chosen.append(candidate)
                selected_ids.add(id(candidate))
                progressed = True
                if len(chosen) >= limit:
                    break
        if not progressed:
            break
    if len(chosen) < limit:
        for item in sorted(deduped, key=lambda x: x["_priority"], reverse=True):
            if id(item) not in selected_ids:
                chosen.append(item)
                selected_ids.add(id(item))
                if len(chosen) >= limit:
                    break
    counts = {}
    for item in chosen:
        counts[item["_editorial_section"]] = counts.get(item["_editorial_section"], 0) + 1
    logging.info("AI candidate selection: %d valid articles -> %d diversified candidates; category mix=%s", len(articles), len(chosen), counts)
    for idx, article in enumerate(chosen[:5], 1):
        logging.info("Candidate %d (score %d; %s): [%s] %s", idx, article["_priority"], article["_editorial_section"], article.get("source", ""), clean_text(article.get("title", ""))[:150])
    for article in chosen:
        article.pop("_priority", None)
        article.pop("_editorial_section", None)
    return chosen


def _generate_bulletin_batch(articles):
    """Generate a few source-backed stories per request; quiz generation is separate."""
    if not articles:
        raise RuntimeError("No source articles available; refusing to invent news.")
    source_material = []
    for index, article in enumerate(articles):
        source_material.append({
            "source_index": index,
            "title": clean_text(article.get("title", ""))[:180],
            "summary": clean_text(article.get("summary", ""))[:360],
            "url": article.get("url", ""),
            "publisher": article.get("source", ""),
            "published": article.get("published", "Date unavailable"),
        })
    prompt = f"""
You create fact-checked daily current-affairs study material for multiple Indian competitive exams: SBI PO/IBPS PO/RRB PO, insurance exams, SSC CGL/CHSL/CPO/MTS, and general-awareness topics useful to UPSC prelims.
Date: {TODAY}
Allowed section names: {json.dumps(SECTIONS, ensure_ascii=False)}

Return ONLY valid JSON. Use only the supplied articles; do not infer missing facts, make up figures, or create filler.
Select up to {len(source_material)} genuinely useful stories from this batch. Balance banking/finance with broader General Awareness whenever the supplied articles support it: government schemes and ministries; national and international affairs/summits; official reports, indexes and rankings; appointments and awards; sports tournaments and winners; defence exercises; science, space and technology; environment and biodiversity; important days/themes; books/authors/culture; health, education and social affairs; transport/infrastructure; and major corporate/business developments. Retain RBI/banking, economy, insurance, SEBI and NABARD coverage. Exclude routine stock movements, celebrity gossip, unsupported claims and duplicate medal/ceremony stories unless exceptionally exam-relevant.
For section choice, use the single best-fitting exact section name from the allowed list. Do not put every non-banking story into a generic section.
For each selected story include:
- headline (clear and specific)
- summary (1–2 factual sentences suitable for Telegram)
- detailed_explanation: detailed study notes, not a brief paraphrase. For a major RBI/banking/economy/policy story aim for 500–800 words; for a smaller but exam-relevant story aim for 250–400 words. Explain the background and core concept from basics, what happened, why it matters, implications, relevant verified figures, exam context and a short conclusion. Never pad with generic text or invent facts. If source material is too thin for that length, state only what it supports and keep the explanation shorter.
- important_facts (up to 3 supported facts)
- implications (up to 2, only if supported or directly explained)
- exam_points (2–3 precise exam facts)
- static_gk (0–2 only when certain; otherwise empty)
- key_takeaways (up to 2)
- mcq_facts (up to 2 explicit facts useful for an MCQ)
- When explicitly available in the source, prioritize exact factual details: organisation/implementing ministry; person and appointed post; state/city/country; amounts, percentages, limits and counts; dates and validity periods; report publisher, frequency, rank and reporting period; scheme ministry, beneficiaries and benefits; banking regulator, rate, limit, purpose and applicable facility; summit host/venue/participants; and static-GK links. Do not fill gaps from memory or guesswork.
- source_index (index from the supplied article list)

Group stories under the exact allowed section names. Keep empty sections out. No quiz questions in this request; a separate stage creates the quiz from validated stories.
JSON shape: {{"sections":[{{"name":"Banking & RBI","stories":[{{"headline":"...","summary":"...","detailed_explanation":"...","important_facts":[],"implications":[],"exam_points":[],"static_gk":[],"key_takeaways":[],"mcq_facts":[],"source_index":0}}]}}]}}

SOURCE ARTICLES:
{json.dumps(source_material, ensure_ascii=False, separators=(',', ':'))}
"""
    result = generate_ai_json(prompt)
    raw_sections = result.get("sections", [])
    if not isinstance(raw_sections, list):
        raise RuntimeError("AI story response has no valid sections list")
    for section in raw_sections:
        if not isinstance(section, dict):
            continue
        stories = section.get("stories", section.get("items", []))
        if not isinstance(stories, list):
            stories = []
        attached = []
        for story in stories:
            if not isinstance(story, dict):
                continue
            try:
                index = int(story.get("source_index", -1))
                article = articles[index]
            except (TypeError, ValueError, IndexError):
                logging.warning("Dropped AI story with invalid source_index: %s", clean_text(story.get("headline", ""))[:120])
                continue
            story.update({
                "url": article["url"], "source": article.get("source", ""),
                "published": article.get("published", "Date unavailable"),
                "image_url": article.get("image_url", ""),
                "source_title": article.get("title", ""),
            })
            attached.append(story)
        section["stories"] = attached
        section.pop("items", None)
    result["sections"] = raw_sections
    return result


def compact_long_poll_options(quiz):
    """Ask the configured AI provider to concisely rewrite only overlong poll options.

    Option positions and correct_option_id are never changed. If the rewrite is
    invalid or cannot be verified structurally, the original option is retained
    and normal validation will reject that question rather than truncate it.
    """
    for item in quiz if isinstance(quiz, list) else []:
        if not isinstance(item, dict):
            continue
        options = item.get("options")
        if not isinstance(options, list) or len(options) != 4:
            continue
        long_indexes = [i for i, option in enumerate(options)
                        if isinstance(option, str) and len(clean_text(option)) > 100]
        if not long_indexes:
            continue
        try:
            correct_id = int(item.get("correct_option_id", -1))
        except (TypeError, ValueError):
            correct_id = -1
        if correct_id not in range(4):
            continue

        rewrite_items = [
            {"index": i, "option": clean_text(options[i])}
            for i in long_indexes
        ]
        prompt = f"""
Rewrite only the overlong multiple-choice options below into concise options of at most 90 characters each, counting spaces. Preserve the exact factual meaning and names/numbers. Do not add facts, do not change the correct answer's meaning, and do not rewrite any option not listed. Return JSON only: {{"rewrites":[{{"index":0,"text":"..."}}]}}.
Question: {clean_text(item.get('question', ''))}
Correct option index (must remain unchanged): {correct_id}
Supporting fact: {clean_text(item.get('supporting_fact', ''))[:1200]}
Source context: {clean_text(item.get('supporting_source_text', ''))[:1800]}
Overlong options: {json.dumps(rewrite_items, ensure_ascii=False)}
"""
        try:
            result = generate_ai_json(prompt)
            rewrites = result.get("rewrites")
            if not isinstance(rewrites, list):
                raise ValueError("rewrites is not a list")
            replacements = {}
            for rewrite in rewrites:
                if not isinstance(rewrite, dict):
                    raise ValueError("invalid rewrite item")
                index = int(rewrite.get("index", -1))
                text = clean_text(rewrite.get("text", ""))
                if index not in long_indexes or not text or len(text) > 100:
                    raise ValueError("rewrite index or option length invalid")
                replacements[index] = text
            if set(replacements) != set(long_indexes):
                raise ValueError("not all overlong options were rewritten")
            candidate = [clean_text(option) for option in options]
            for index, text in replacements.items():
                candidate[index] = text
            if len(set(option.casefold() for option in candidate)) != 4:
                raise ValueError("rewrites created duplicate options")
            item["options"] = candidate
            logging.info("Compacted %d overlong option(s) for quiz question", len(long_indexes))
        except Exception as exc:
            logging.warning("Could not safely compact overlong poll option(s); question will be validated normally: %s", str(exc)[:250])
    return quiz


def _generate_quiz_from_stories(stories, target=None):
    """Generate source-backed MCQs in small batches to avoid output truncation.

    Questions are never fabricated to reach the target. Each batch uses a
    separate request, then the combined set is validated and deduplicated.
    """
    if not stories:
        logging.warning("Quiz generation skipped: no validated stories available")
        return []

    target = min(
        max(1, int(target if target is not None else QUIZ_TARGET_QUESTIONS)),
        MAX_PUBLISH_QUIZ_QUESTIONS,
    )
    # Keep prompts small enough for free-tier output limits while allowing
    # multiple distinct MCQs per story when the supplied facts support them.
    story_batch_size = 8
    batches = [
        list(range(start, min(start + story_batch_size, len(stories))))
        for start in range(0, len(stories), story_batch_size)
    ]
    if not batches:
        return []

    # Generate extra valid candidates, then select according to category quotas.
    candidate_target = min(MAX_PUBLISH_QUIZ_QUESTIONS, max(target, int(target * 1.4 + 0.5)))
    base_target, extra = divmod(candidate_target, len(batches))
    combined = []
    seen_questions = []
    seen_answer_pairs = []

    for batch_no, story_indexes in enumerate(batches):
        remaining = candidate_target - len(combined)
        if remaining <= 0:
            break
        batch_target = min(
            remaining,
            max(1, base_target + (1 if batch_no < extra else 0)),
        )
        material = []
        for index in story_indexes:
            story = stories[index]
            material.append({
                "story_index": index,
                "category": story.get("category", "General Current Affairs"),
                "headline": story.get("headline", "")[:180],
                "summary": story.get("summary", "")[:300],
                "facts": story.get("important_facts", [])[:4],
                "exam_points": story.get("exam_points", [])[:4],
                "mcq_facts": story.get("mcq_facts", [])[:3],
                "source_title": story.get("source_title", ""),
                "url": story.get("url", ""),
            })

        prompt = f"""
Create up to {batch_target} high-quality current-affairs MCQs for a combined Banking + SSC + general-awareness quiz, using ONLY the source-backed stories below.
Aim for category diversity across the supplied stories rather than making every question about banking. The overall final quiz should follow these target percentages: {json.dumps(QUIZ_CATEGORY_TARGETS, ensure_ascii=False)}. Include banking/economy where supported, and also government schemes, ministries, national/international affairs, summits, reports/rankings, appointments, awards, sports winners/tournaments, defence exercises, science/space, environment/biodiversity, important days/themes, books/authors/culture, health/education, transport/infrastructure and major corporate developments when those facts occur in the stories. Do not force a category that has no source-supported facts. Prefer factual recall of the organisation, ministry, person/post, place, exact number/date/limit, report publisher/rank/period, scheme beneficiaries, regulatory purpose/rate, host/venue, or verified static-GK connection when the source material states it.
Return only one valid JSON object: {{"quiz":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","supporting_fact":"...","story_index":0,"strategy_category":"exact category label"}}]}}
For each question, set strategy_category to exactly one of these labels: {json.dumps(list(QUIZ_CATEGORY_TARGETS), ensure_ascii=False)}. Assign the category based on the fact actually tested. Use Static GK Linked to Current Affairs only when directly supported by the source.
Rules: exactly four distinct plausible options; zero-based correct_option_id 0-3; one unambiguous correct answer. EVERY option must be at most 90 characters (including spaces), safely below Telegram's 100-character limit. Use concise answer phrases, not full explanatory sentences. The correct answer must be directly supported by the linked story facts or source text. Do not infer missing figures, dates, statutory sections, or names. Prefer exam-style questions on institution/function, scheme/ministry, report/publisher, supported rate/figure/date, appointment/award, sports winner/event, defence exercise, scientific mission, environmental site/species, important day/theme, or statement-based facts. A story may support more than one question ONLY when each asks a genuinely different, explicit fact. Never repeat the same fact using different wording. Do not invent facts to reach the target. If the sources support fewer questions, return fewer.
STORIES:
{json.dumps(material, ensure_ascii=False, separators=(',', ':'))}
"""
        try:
            result = generate_ai_json(prompt)
        except Exception as exc:
            logging.warning(
                "Quiz batch %d/%d failed: %s",
                batch_no + 1, len(batches), str(exc)[:250],
            )
            continue

        raw = result.get("quiz", [])
        if not isinstance(raw, list):
            logging.warning("Quiz batch %d returned no quiz list", batch_no + 1)
            continue

        attached = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("story_index", -1))
                story = stories[idx]
            except (TypeError, ValueError, IndexError):
                logging.warning("Dropped quiz question with invalid story_index")
                continue
            # Do not allow a batch to attach a question to a story outside the
            # source subset provided in that request.
            if idx not in story_indexes:
                logging.warning("Dropped quiz question referencing a story outside its batch")
                continue
            item["url"] = story.get("url", "")
            item["source_title"] = story.get("source_title", story.get("headline", ""))
            item["supporting_source_text"] = story.get("headline", "") + " " + story.get("summary", "")
            item.pop("story_index", None)
            attached.append(item)

        compact_long_poll_options(attached)
        validated = validate_quiz(attached)
        accepted_this_batch = 0
        for question in validated:
            if len(combined) >= candidate_target or len(combined) >= MAX_PUBLISH_QUIZ_QUESTIONS:
                break
            question_text = clean_text(question.get("question", ""))
            answer_text = question.get("options", [])[question.get("correct_option_id", 0)]
            duplicate = False
            for prior_text, prior_answer in seen_answer_pairs:
                same_answer = (
                    re.sub(r"[^a-z0-9₹%]+", " ", answer_text.casefold()).strip()
                    == re.sub(r"[^a-z0-9₹%]+", " ", prior_answer.casefold()).strip()
                )
                if same_answer and _near_duplicate_text(question_text, prior_text, 0.70, 0.60):
                    duplicate = True
                    break
            if duplicate:
                continue
            combined.append(question)
            seen_questions.append(question_text)
            seen_answer_pairs.append((question_text, answer_text))
            accepted_this_batch += 1
        logging.info(
            "Quiz batch %d/%d: AI returned %d, passed validation %d, added %d; total %d/%d",
            batch_no + 1, len(batches), len(raw), len(validated), accepted_this_batch,
            len(combined), candidate_target,
        )
        if batch_no < len(batches) - 1 and len(combined) < candidate_target:
            time.sleep(max(0, AI_BATCH_PAUSE_SECONDS))

    # Apply the requested category percentages to the final quiz.
    if not combined:
        return []
    category_names = list(QUIZ_CATEGORY_TARGETS)
    total_weight = sum(QUIZ_CATEGORY_TARGETS.values()) or 1
    raw_quotas = {name: target * QUIZ_CATEGORY_TARGETS[name] / total_weight for name in category_names}
    quotas = {name: int(value) for name, value in raw_quotas.items()}
    remainder = max(0, target - sum(quotas.values()))
    for name in sorted(category_names, key=lambda key: raw_quotas[key] - quotas[key], reverse=True)[:remainder]:
        quotas[name] += 1

    grouped = {name: [] for name in category_names}
    for question in combined:
        category = question.get("strategy_category", "")
        if category in grouped:
            grouped[category].append(question)
    selected = []
    selected_ids = set()
    for category in category_names:
        for question in grouped[category][:quotas[category]]:
            selected.append(question)
            selected_ids.add(id(question))
    if len(selected) < target:
        remaining_questions = [q for q in combined if id(q) not in selected_ids]
        selected.extend(remaining_questions[:target - len(selected)])
    logging.info("Quiz category mix selected: %s", {name: sum(1 for q in selected if q.get("strategy_category") == name) for name in category_names})
    return selected[:target]


def generate_bulletin(articles, allow_incomplete=False):
    """Generate a source-backed bulletin. Set allow_incomplete=True for private review drafts."""
    if not articles:
        raise RuntimeError("No source articles available; refusing to invent news.")
    source_articles = _rank_candidate_articles(articles, AI_CANDIDATE_LIMIT)
    if not source_articles:
        raise RuntimeError("No valid source-linked articles remained after candidate selection.")
    batch_size = max(2, min(4, AI_BATCH_SIZE))
    batch_results = []
    total_batches = (len(source_articles) + batch_size - 1) // batch_size
    for batch_no, start in enumerate(range(0, len(source_articles), batch_size), start=1):
        batch = source_articles[start:start + batch_size]
        try:
            result = _generate_bulletin_batch(batch)
            batch_results.append(result)
            count = sum(len(section.get("stories", [])) for section in result.get("sections", []) if isinstance(section, dict))
            logging.info("Generated story batch %d/%d: %d stories", batch_no, total_batches, count)
        except Exception as exc:
            logging.warning("Story batch %d/%d failed after provider fallback; skipping without inventing facts: %s", batch_no, total_batches, str(exc)[:220])
        if batch_no < total_batches:
            time.sleep(max(0, AI_BATCH_PAUSE_SECONDS))
    if not batch_results:
        raise RuntimeError("All story batches failed. Gemini quota may be exhausted and Groq may be rate-limited; check API keys/quotas and retry later.")

    buckets = {name: [] for name in SECTIONS}
    seen_stories = set()
    for result in batch_results:
        for section in result.get("sections", []):
            if not isinstance(section, dict):
                continue
            name = clean_text(section.get("name", ""))
            if name not in buckets:
                logging.warning("Ignored unknown AI section name: %s", name[:100])
                continue
            for story in section.get("stories", []):
                if not isinstance(story, dict):
                    continue
                headline = clean_text(story.get("headline", ""))
                url = clean_text(story.get("url", "")).rstrip("/").casefold()
                if not headline:
                    continue
                # The same event may appear under different publisher URLs.
                # Deduplicate exact URLs and very similar headlines, but keep
                # separate facts from the same broad topic when titles differ.
                duplicate = bool(url and ("url:" + url) in seen_stories)
                if not duplicate:
                    duplicate = any(
                        _near_duplicate_text(headline, prior, 0.92, 0.88)
                        for prior in seen_stories if not prior.startswith("url:")
                    )
                if duplicate:
                    logging.info("Skipping near-duplicate story: %s", headline[:140])
                    continue
                if url:
                    seen_stories.add("url:" + url)
                seen_stories.add(headline)
                buckets[name].append(story)
    selected = {name: [] for name in SECTIONS}
    cursors = {name: 0 for name in SECTIONS}
    total_selected = 0
    while total_selected < 40:
        progressed = False
        for name in SECTIONS:
            idx = cursors[name]
            if idx < len(buckets[name]) and total_selected < 40:
                selected[name].append(buckets[name][idx])
                cursors[name] += 1
                total_selected += 1
                progressed = True
        if not progressed:
            break
    final_sections = [{"name": name, "stories": selected[name]} for name in SECTIONS if selected[name]]
    story_list = []
    for section in final_sections:
        for story in section["stories"]:
            # Keep the section on each story so quiz generation can use category context.
            story["category"] = section["name"]
            story_list.append(story)
    logging.info("Merged daily bulletin: %d source-linked stories across %d sections before validation", len(story_list), len(final_sections))
    if not story_list:
        raise RuntimeError("No source-linked stories were generated from the selected articles.")
    # Let the previous provider token window cool before the independent quiz request.
    time.sleep(max(0, AI_BATCH_PAUSE_SECONDS))
    quiz = _generate_quiz_from_stories(story_list, target=QUIZ_TARGET_QUESTIONS)
    logging.info("Completed daily draft generation: %d stories; %d validated quiz questions", len(story_list), len(quiz))
    story_count = sum(len(section.get("stories", [])) for section in final_sections)
    if not allow_incomplete and (story_count < MIN_PUBLISH_STORIES or len(quiz) < MIN_PUBLISH_QUIZ_QUESTIONS):
        raise RuntimeError(
            f"Draft rejected: needs at least {MIN_PUBLISH_STORIES} source-backed stories and "
            f"{MIN_PUBLISH_QUIZ_QUESTIONS} validated MCQs; generated {story_count} stories and {len(quiz)} MCQs. "
            "Use allow_incomplete=True only for a private draft that cannot be approved until it meets the minimums."
        )
    return {"sections": final_sections, "quiz": quiz}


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

def validate_bulletin(bulletin, enforce_minimums=True):
    if not isinstance(bulletin, dict):
        raise ValueError("Invalid bulletin format.")

    raw_sections = bulletin.get("sections", [])

    if not isinstance(raw_sections, list):
        raise ValueError("Invalid sections format.")

    valid_sections = []
    seen_story_headlines = []
    seen_story_urls = set()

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

            # Keep only source-linked stories and remove repeated events even
            # when different publishers use slightly different headlines.
            normalized_url = clean_text(url).rstrip("/").casefold()
            if normalized_url in seen_story_urls:
                logging.info("Skipping repeated story URL: %s", headline[:140])
                continue
            if any(
                _near_duplicate_text(headline, prior, 0.92, 0.88)
                for prior in seen_story_headlines
            ):
                logging.info("Skipping near-duplicate story headline: %s", headline[:140])
                continue
            seen_story_urls.add(normalized_url)
            seen_story_headlines.append(headline)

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
                "category": section_name,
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

    # Validate every quiz item and apply the configurable maximum (default 100).
    validated_quiz = validate_quiz(bulletin.get("quiz", []))
    validated_quiz = validated_quiz[:MAX_PUBLISH_QUIZ_QUESTIONS]
    story_count = sum(len(section["stories"]) for section in valid_sections)
    if enforce_minimums and story_count < MIN_PUBLISH_STORIES:
        raise ValueError(
            f"Bulletin rejected: {story_count} valid stories; at least {MIN_PUBLISH_STORIES} are required."
        )
    if enforce_minimums and len(validated_quiz) < MIN_PUBLISH_QUIZ_QUESTIONS:
        raise ValueError(
            f"Bulletin rejected: {len(validated_quiz)} valid MCQs; at least {MIN_PUBLISH_QUIZ_QUESTIONS} are required."
        )
    return {"sections": valid_sections, "quiz": validated_quiz}


# =========================================================
# VALIDATE QUIZ QUESTIONS
# =========================================================

def validate_quiz(raw_quiz):
    """Validate source-linked MCQs and conservatively remove repeated questions.

    This validates structure and duplicate risk; it cannot prove a fact true
    merely because a URL is present. The generation prompt requires facts to
    be explicit in the source-backed story, and uncertain questions should be
    rejected during review rather than treated as independently verified.
    """
    if not isinstance(raw_quiz, list):
        logging.warning("Quiz validation rejected payload: expected a list, got %s", type(raw_quiz).__name__)
        return []

    valid_questions = []
    seen_question_texts = []
    seen_answer_pairs = []
    rejected = 0

    for position, question in enumerate(raw_quiz, 1):
        reason = ""
        if not isinstance(question, dict):
            reason = "not an object"
        else:
            question_text = clean_text(question.get("question", ""))
            options = question.get("options", [])
            url = question.get("url", "")
            explanation = clean_text(question.get("explanation", ""))
            supporting_fact = clean_text(question.get("supporting_fact", ""))
            supporting_source_text = clean_text(question.get("supporting_source_text", ""))
            try:
                correct_id = int(question.get("correct_option_id", -1))
            except (TypeError, ValueError):
                correct_id = -1

            if not isinstance(options, list):
                reason = "options not a list"
            else:
                options = [clean_text(option) for option in options]
                if not question_text:
                    reason = "empty question"
                elif len(options) != 4:
                    reason = f"expected 4 options, got {len(options)}"
                elif any(not option for option in options):
                    reason = "empty option"
                elif any(len(option) > 100 for option in options):
                    reason = "option exceeds Telegram's 100-character poll limit after compaction"
                elif len({option.casefold() for option in options}) != 4:
                    reason = "duplicate options"
                elif correct_id not in range(4):
                    reason = "correct_option_id must be 0..3"
                elif not safe_url(url):
                    reason = "missing/unsafe source URL"
                elif not explanation:
                    reason = "missing explanation"
                elif not (supporting_fact or supporting_source_text):
                    reason = "missing supporting fact/source context"

        if not reason:
            answer_text = options[correct_id]
            # Exact duplicates are always rejected. Near-duplicates are only
            # rejected when they also have the same correct answer, reducing
            # the chance of merging two distinct questions from one event.
            duplicate = False
            for prior_text, prior_answer in seen_answer_pairs:
                same_answer = (
                    re.sub(r"[^a-z0-9₹%]+", " ", answer_text.casefold()).strip()
                    == re.sub(r"[^a-z0-9₹%]+", " ", prior_answer.casefold()).strip()
                )
                if same_answer and _near_duplicate_text(question_text, prior_text, 0.70, 0.60):
                    duplicate = True
                    break
            if duplicate:
                reason = "duplicate or near-duplicate question with same answer"

        if reason:
            rejected += 1
            logging.warning("Quiz validation rejected item %d: %s", position, reason)
            continue

        seen_question_texts.append(question_text)
        seen_answer_pairs.append((question_text, answer_text))
        valid_questions.append({
            "question": question_text,
            "options": options,
            "correct_option_id": correct_id,
            "explanation": explanation,
            "supporting_fact": supporting_fact,
            "url": url,
            "source_title": clean_text(question.get("source_title", question_text)),
            "supporting_source_text": supporting_source_text,
            "strategy_category": clean_text(question.get("strategy_category", "")),
        })

    logging.info("Quiz validation complete: %d received, %d accepted, %d rejected", len(raw_quiz), len(valid_questions), rejected)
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


def create_story_thumbnail(story, section_name="Current Affairs"):
    """Create a compact, truthful headline card when a story has no source image."""
    try:
        width, height = 360, 220
        image = Image.new("RGB", (width, height), (246, 248, 251))
        draw = ImageDraw.Draw(image)
        palette = {
            "Banking & RBI": (31, 78, 121),
            "Economy & Finance": (0, 110, 95),
            "Insurance & IRDAI": (74, 90, 160),
            "SEBI & Capital Markets": (112, 48, 160),
            "NABARD & Rural Development": (50, 120, 75),
            "National Affairs & Government Schemes": (190, 90, 40),
            "International Affairs": (45, 90, 145),
            "Reports, Indexes & Rankings": (95, 80, 135),
            "Appointments & Awards": (145, 90, 35),
            "Defence, Science & Technology": (65, 90, 105),
            "Environment & Important Days": (40, 125, 85),
        }
        accent = palette.get(section_name, (31, 78, 121))
        draw.rounded_rectangle((8, 8, width - 8, height - 8), radius=16, fill=(255, 255, 255), outline=accent, width=3)
        draw.rounded_rectangle((8, 8, width - 8, 48), radius=12, fill=accent)
        font = ImageFont.load_default()
        label = re.sub(r"[^A-Za-z0-9 &/-]", "", str(section_name)).upper()[:42]
        draw.text((20, 22), label, fill=(255, 255, 255), font=font)
        headline = re.sub(r"[^A-Za-z0-9 ,.;:!?()&/-]", "", str(story.get("headline", "Current Affairs")))
        words = headline.split()
        lines, line = [], ""
        for word in words:
            candidate = (line + " " + word).strip()
            if len(candidate) > 34 and line:
                lines.append(line)
                line = word
            else:
                line = candidate
            if len(lines) >= 5:
                break
        if line and len(lines) < 5:
            lines.append(line)
        y = 72
        for text_line in lines[:5]:
            draw.text((22, y), text_line, fill=(35, 45, 55), font=font)
            y += 24
        draw.text((22, height - 30), "DAILY CURRENT AFFAIRS BY PH", fill=accent, font=font)
        out = BytesIO()
        image.save(out, format="JPEG", quality=68, optimize=True)
        return out.getvalue()
    except Exception as exc:
        logging.warning("Could not create local story visual: %s", str(exc)[:160])
        return None


# =========================================================
# CREATE COLOURFUL RTF DOCUMENT
# =========================================================

def create_rtf_document(bulletin):
    """
    Creates a colourful RTF document with:
    - All configured current-affairs sections
    - Detailed story notes and exam facts
    - A compact visual for every story
    - Clickable original-source links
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

    document_title = clean_text(bulletin.get("title", "DAILY CURRENT AFFAIRS"))
    document_date = clean_text(bulletin.get("date", CURRENT_DATE))

    output.append(
        rtf_paragraph(
            document_title,
            bold=True,
            size=36,
            color=1,
        )
    )

    output.append(
        rtf_paragraph(
            f"Banking Exams | {document_date}",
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

            # Prefer a relevant image attached to the source. If none is available,
            # insert a small headline-based visual card so every story has a visual.
            image_bytes = download_image(story.get("image_url", "")) if story.get("image_url") else None
            if not image_bytes:
                image_bytes = create_story_thumbnail(story, section.get("name", "Current Affairs"))
            if image_bytes:
                output.append(image_to_rtf(image_bytes, width=2.1))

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
# PERSISTENT STORAGE PATHS
# =========================================================

# Defaults are rooted beside this script, not the process working directory.
# On hosting platforms, point these variables at mounted persistent storage.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_DIR = os.path.abspath(
    os.getenv("PH_ARCHIVE_DIR", os.getenv("ARCHIVE_DIR", os.path.join(BASE_DIR, "archives")))
)


def save_rtf(bulletin, filename=None):
    """Save an editable RTF into the archive directory and return its path.

    Set PH_ARCHIVE_DIR to a persistent mounted directory on hosts where the
    application/repository filesystem is replaced during redeployments.
    """
    rtf_content = create_rtf_document(bulletin)

    filename = filename or f"Daily_Current_Affairs_{DATE_FILE}.rtf"
    filename = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(filename))
    if not filename.lower().endswith(".rtf"):
        filename += ".rtf"

    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    filepath = os.path.join(ARCHIVE_DIR, filename)
    # Atomic replacement prevents concurrent requests seeing a partial file.
    temporary_path = os.path.join(ARCHIVE_DIR, f".{filename}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temporary_path, "w", encoding="ascii", errors="strict", newline="") as file:
            file.write(rtf_content)
        os.replace(temporary_path, filepath)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            logging.warning("Could not clean temporary RTF file: %s", temporary_path)

    logging.info("RTF document saved: %s", filepath)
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

    # Do not use raise_for_status() directly: its exception string includes
    # the request URL, which contains the bot token. Report Telegram's safe
    # error description instead, without exposing credentials.
    try:
        result = response.json()
    except ValueError:
        result = {}

    if response.status_code >= 400 or not result.get("ok"):
        description = str(result.get("description") or f"HTTP {response.status_code}")
        error_code = result.get("error_code", response.status_code)
        parameters = result.get("parameters")
        detail = f"Telegram API {method} failed ({error_code}): {description}"
        if parameters:
            detail += f"; parameters={parameters}"
        raise RuntimeError(detail)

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

def build_telegram_bulletin(bulletin, date_label=None):
    """Build the requested numbered, exam-friendly Telegram story format."""
    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>",
        f"📅 <b>{html.escape(str(date_label or bulletin.get('date') or CURRENT_DATE))}</b>",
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


def send_bulletin_messages(bulletin, target_groups=None):
    """Send the bulletin to explicit target groups, or CHAT_ID for legacy callers."""
    text = build_telegram_bulletin(bulletin)
    groups = [str(x) for x in target_groups] if target_groups is not None else [str(CHAT_ID)]
    groups = list(dict.fromkeys(x.strip() for x in groups if str(x).strip()))
    if not groups:
        raise RuntimeError("No target groups selected for bulletin publication.")
    for chat_id in groups:
        for chunk in split_text(text, MAX_TELEGRAM_LENGTH):
            send_message(chat_id, chunk)
            time.sleep(1)


# =========================================================
# SEND RTF DOCUMENT
# =========================================================

def send_rtf_document(filepath, chat_id=None):
    if not os.path.isfile(filepath):
        raise FileNotFoundError(
            f"RTF file not found: {filepath}"
        )

    with open(filepath, "rb") as document:
        telegram_api(
            "sendDocument",
            payload={
                "chat_id": str(chat_id if chat_id is not None else CHAT_ID),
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

# QUIZ_SCORE_DB is retained for backward compatibility. Relative custom paths
# remain relative to the process working directory, as before. The default is
# now stable relative to this file; an existing legacy cwd database is reused
# to avoid silently creating a second, empty score database.
_DEFAULT_SCORE_DB = os.path.join(BASE_DIR, "data", "quiz_scores.sqlite3")
_LEGACY_SCORE_DB = os.path.abspath(os.path.join(os.getcwd(), "data", "quiz_scores.sqlite3"))
if os.getenv("QUIZ_SCORE_DB"):
    SCORE_DB = os.getenv("QUIZ_SCORE_DB").strip()
elif os.path.isfile(_LEGACY_SCORE_DB) and not os.path.isfile(_DEFAULT_SCORE_DB):
    SCORE_DB = _LEGACY_SCORE_DB
else:
    SCORE_DB = _DEFAULT_SCORE_DB


def approved_quiz_groups():
    """Return owner-approved groups from persistent storage plus environment configuration."""
    env_ids = [part.strip() for part in os.getenv("APPROVED_GROUP_IDS", "").split(",") if part.strip()]
    approved, revoked = [], set()
    try:
        init_score_db()
        with closing(sqlite3.connect(SCORE_DB)) as db:
            rows = db.execute("SELECT group_id, status FROM group_access").fetchall()
        for group_id, status in rows:
            if status == "approved":
                approved.append(str(group_id))
            elif status == "revoked":
                revoked.add(str(group_id))
    except Exception as exc:
        logging.warning("Could not load group access list: %s", str(exc)[:160])
    configured = [group_id for group_id in env_ids if group_id not in revoked]
    combined = list(dict.fromkeys(approved + configured))
    if not combined and CHAT_ID and str(CHAT_ID).strip() not in revoked:
        combined = [str(CHAT_ID).strip()]
    return combined


def is_group_approved(group_id):
    """Check group access before exposing archive/quiz commands in a group."""
    return str(group_id) in approved_quiz_groups()


def request_group_access(group_id, group_title, requester_id, requester_name):
    init_score_db()
    group_id = str(group_id)
    if group_id in approved_quiz_groups():
        return "approved"
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        existing = db.execute("SELECT status FROM group_access WHERE group_id=?", (group_id,)).fetchone()
        if existing and existing[0] == "approved":
            return "approved"
        db.execute("""INSERT INTO group_access
            (group_id, group_title, requested_by, requester_name, status, requested_at, approved_at)
            VALUES (?, ?, ?, ?, 'pending', ?, NULL)
            ON CONFLICT(group_id) DO UPDATE SET group_title=excluded.group_title,
                requested_by=excluded.requested_by, requester_name=excluded.requester_name,
                status='pending', requested_at=excluded.requested_at, approved_at=NULL""",
            (group_id, str(group_title or group_id), int(requester_id), str(requester_name or ""), datetime.now(IST).isoformat()))
    return "pending"


def pending_group_requests():
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db:
        return db.execute("SELECT group_id, group_title, requested_by, requester_name, requested_at FROM group_access WHERE status='pending' ORDER BY requested_at ASC").fetchall()


def approve_group_access(group_id):
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        row = db.execute("SELECT group_id FROM group_access WHERE group_id=?", (str(group_id),)).fetchone()
        if not row:
            return False
        db.execute("UPDATE group_access SET status='approved', approved_at=? WHERE group_id=?", (datetime.now(IST).isoformat(), str(group_id)))
    return True


def revoke_group_access(group_id):
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        row = db.execute("SELECT group_id FROM group_access WHERE group_id=?", (str(group_id),)).fetchone()
        if not row:
            # A configured group can be explicitly blocked by adding a revocation record.
            db.execute("INSERT INTO group_access (group_id, group_title, requested_by, requester_name, status, requested_at) VALUES (?, ?, 0, 'owner', 'revoked', ?)", (str(group_id), str(group_id), datetime.now(IST).isoformat()))
        else:
            db.execute("UPDATE group_access SET status='revoked', approved_at=NULL WHERE group_id=?", (str(group_id),))
    return True


def group_access_list():
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db:
        rows = db.execute("SELECT group_id, group_title, status FROM group_access ORDER BY group_title COLLATE NOCASE").fetchall()
    return rows


def init_score_db():
    os.makedirs(os.path.dirname(SCORE_DB) or ".", exist_ok=True)
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_polls (
            poll_id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL, chat_id TEXT NOT NULL,
            message_id INTEGER, question_no INTEGER NOT NULL, question_text TEXT NOT NULL,
            correct_option_id INTEGER NOT NULL, is_closed INTEGER NOT NULL DEFAULT 0
        )""")
        # Migrate databases created by an earlier version.
        columns = {row[1] for row in db.execute("PRAGMA table_info(quiz_polls)").fetchall()}
        if "message_id" not in columns:
            db.execute("ALTER TABLE quiz_polls ADD COLUMN message_id INTEGER")
        if "sent_at" not in columns:
            db.execute("ALTER TABLE quiz_polls ADD COLUMN sent_at TEXT")
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_answers (
            poll_id TEXT NOT NULL, user_id INTEGER NOT NULL, username TEXT NOT NULL,
            display_name TEXT NOT NULL, option_id INTEGER NOT NULL, answered_at TEXT NOT NULL,
            response_seconds REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (poll_id, user_id)
        )""")
        answer_columns = {row[1] for row in db.execute("PRAGMA table_info(quiz_answers)").fetchall()}
        if "response_seconds" not in answer_columns:
            db.execute("ALTER TABLE quiz_answers ADD COLUMN response_seconds REAL NOT NULL DEFAULT 0")
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_runs (
            quiz_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, expected_questions INTEGER NOT NULL,
            group_ids TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published',
            period TEXT NOT NULL DEFAULT 'daily', label TEXT NOT NULL DEFAULT 'DAILY CURRENT AFFAIRS QUIZ'
        )""")
        run_columns = {row[1] for row in db.execute("PRAGMA table_info(quiz_runs)").fetchall()}
        if "period" not in run_columns:
            db.execute("ALTER TABLE quiz_runs ADD COLUMN period TEXT NOT NULL DEFAULT 'daily'")
        if "label" not in run_columns:
            db.execute("ALTER TABLE quiz_runs ADD COLUMN label TEXT NOT NULL DEFAULT 'DAILY CURRENT AFFAIRS QUIZ'")
        db.execute("""CREATE TABLE IF NOT EXISTS quiz_leaderboard_posts (
            quiz_id TEXT NOT NULL, chat_id TEXT NOT NULL, sent_at TEXT NOT NULL,
            PRIMARY KEY (quiz_id, chat_id)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS period_leaderboard_posts (
            period_key TEXT NOT NULL, chat_id TEXT NOT NULL, sent_at TEXT NOT NULL,
            PRIMARY KEY (period_key, chat_id)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS group_access (
            group_id TEXT PRIMARY KEY, group_title TEXT NOT NULL DEFAULT '',
            requested_by INTEGER NOT NULL, requester_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', requested_at TEXT NOT NULL,
            approved_at TEXT
        )""")


def register_poll(poll, quiz_id, chat_id, question_no, question_text, correct_option_id, message_id):
    # sendPoll returns a Telegram Message object; the poll ID is nested under result["poll"]["id"].
    poll_object = poll.get("poll", poll) if isinstance(poll, dict) else {}
    poll_id = str(poll_object.get("id", ""))
    if not poll_id:
        raise RuntimeError("Telegram did not return a poll ID; cannot track scores safely.")
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        db.execute("""INSERT OR REPLACE INTO quiz_polls
            (poll_id, quiz_id, chat_id, message_id, question_no, question_text, correct_option_id, is_closed, sent_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)""",
            (poll_id, quiz_id, str(chat_id), int(message_id), question_no, question_text,
             int(correct_option_id), datetime.now(IST).isoformat()))


def record_poll_answer(poll_answer):
    """Persist an identifiable Telegram poll answer for its own group's scoreboard."""
    poll_id = str(getattr(poll_answer, "poll_id", "") or "")
    user = getattr(poll_answer, "user", None)
    option_ids = list(getattr(poll_answer, "option_ids", []) or [])
    if not poll_id or user is None:
        return False
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        poll_row = db.execute("SELECT sent_at FROM quiz_polls WHERE poll_id=?", (poll_id,)).fetchone()
        if not poll_row:
            return False
        if not option_ids:
            db.execute("DELETE FROM quiz_answers WHERE poll_id=? AND user_id=?", (poll_id, int(user.id)))
            return True
        # Approximate response time from poll publication to the bot receiving the answer.
        # Telegram polls stay open for 15 seconds; clamp clock/network delays to that window.
        response_seconds = 0.0
        if poll_row[0]:
            try:
                sent_at = datetime.fromisoformat(poll_row[0])
                response_seconds = max(0.0, min(15.0, (datetime.now(IST) - sent_at).total_seconds()))
            except (TypeError, ValueError):
                response_seconds = 0.0
        # Telegram quiz polls allow one answer; preserve the latest selected option.
        option_id = int(option_ids[0])
        username = str(getattr(user, "username", "") or "")
        first = str(getattr(user, "first_name", "") or "")
        last = str(getattr(user, "last_name", "") or "")
        display_name = (first + " " + last).strip() or username or f"User {user.id}"
        db.execute("""INSERT INTO quiz_answers
            (poll_id, user_id, username, display_name, option_id, answered_at, response_seconds)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(poll_id, user_id) DO UPDATE SET
                username=excluded.username, display_name=excluded.display_name,
                option_id=excluded.option_id, answered_at=excluded.answered_at,
                response_seconds=quiz_answers.response_seconds""",
            (poll_id, int(user.id), username, display_name, option_id,
             datetime.now(IST).isoformat(), response_seconds))
    return True


def leaderboard_text(chat_id, period="daily", quiz_id=None, start=None, end=None, limit=10):
    """Return a group-local leaderboard with net score, accuracy, percentile and response time."""
    init_score_db()
    where = ["p.chat_id=?", "r.status IN ('published','completed')"]
    params = [str(chat_id)]
    if quiz_id:
        where.append("r.quiz_id=?")
        params.append(str(quiz_id))
    if start:
        where.append("r.created_at>=?")
        params.append(start.isoformat())
    if end:
        where.append("r.created_at<?")
        params.append(end.isoformat())
    where_sql = " AND ".join(where)
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        runs = db.execute(
            f"SELECT r.quiz_id, r.expected_questions FROM quiz_runs r JOIN quiz_polls p ON p.quiz_id=r.quiz_id WHERE {where_sql} GROUP BY r.quiz_id",
            params,
        ).fetchall()
        total_questions = sum(int(row[1]) for row in runs)
        if not runs or total_questions <= 0:
            return f"🏆 <b>{html.escape(period.upper())} FINAL LEADERBOARD</b>\nNo quiz results are available for this group and period yet."
        rows = db.execute(f"""SELECT a.user_id, MAX(a.username), MAX(a.display_name),
                SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1 ELSE 0 END) AS correct_count,
                SUM(CASE WHEN a.option_id<>p.correct_option_id THEN 1 ELSE 0 END) AS wrong_count,
                COUNT(*) AS attempted,
                SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1.0 WHEN a.option_id<>p.correct_option_id THEN -0.25 ELSE 0.0 END) AS net_score,
                SUM(COALESCE(a.response_seconds, 0)) AS time_used_seconds
            FROM quiz_answers a JOIN quiz_polls p ON p.poll_id=a.poll_id
            JOIN quiz_runs r ON r.quiz_id=p.quiz_id
            WHERE {where_sql}
            GROUP BY a.user_id
            ORDER BY net_score DESC, correct_count DESC, attempted DESC,
                     time_used_seconds ASC, MAX(a.display_name) COLLATE NOCASE ASC""", params).fetchall()

    title = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY"}.get(period, period.upper())
    lines = [
        f"🏆 <b>{title} FINAL LEADERBOARD</b>",
        "🪷 <b>PH | CURRENT AFFAIRS INTELLIGENCE</b>",
        f"👥 Group ID: <code>{html.escape(str(chat_id))}</code>",
        f"📝 Total Questions: {total_questions}",
        "📌 Marking: +1 correct · −0.25 wrong · 0 unanswered",
        "━━━━━━━━━━━━━━━━━━",
    ]
    medals = ["🥇", "🥈", "🥉"]
    if not rows:
        lines.append("No participants have submitted identifiable answers yet.")
    else:
        # For a single quiz, compare against every unique participant who answered
        # that same quiz across all target groups, not just the current group's rows.
        # For period standings without a quiz_id, retain the current group/period scope.
        if quiz_id:
            with closing(sqlite3.connect(SCORE_DB)) as db:
                percentile_rows = db.execute("""SELECT a.user_id,
                        SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1.0
                                 WHEN a.option_id<>p.correct_option_id THEN -0.25
                                 ELSE 0.0 END) AS net_score
                    FROM quiz_answers a
                    JOIN quiz_polls p ON p.poll_id=a.poll_id
                    JOIN quiz_runs r ON r.quiz_id=p.quiz_id
                    WHERE r.quiz_id=? AND r.status IN ('published','completed')
                    GROUP BY a.user_id""", (str(quiz_id),)).fetchall()
            percentile_scores = {int(user_id): float(score or 0.0) for user_id, score in percentile_rows}
            scores = list(percentile_scores.values())
        else:
            scores = [float(row[6] or 0.0) for row in rows]
            percentile_scores = None
        participant_count = len(scores)
        display_rows = rows[:max(1, int(limit))]
        for rank, row in enumerate(display_rows, 1):
            _, username, display_name, correct_count, wrong_count, attempted, net_score, time_used_seconds = row
            name = display_name or ("@" + username if username else "Participant")
            correct_count = int(correct_count or 0)
            wrong_count = int(wrong_count or 0)
            attempted = int(attempted or 0)
            score = float(net_score or 0.0)
            unanswered = max(0, total_questions - attempted)
            score_percent = (score / total_questions * 100.0) if total_questions else 0.0
            accuracy = (correct_count / attempted * 100.0) if attempted else 0.0
            time_used_seconds = max(0, int(round(float(time_used_seconds or 0))))
            minutes, seconds = divmod(time_used_seconds, 60)
            # Standard midrank percentile: percentage of participants below this score,
            # with half credit for participants tied at the same score. Divide by N,
            # not N-1, so small groups do not misleadingly show 100.0 and 0.0.
            comparison_score = percentile_scores.get(int(row[0]), score) if percentile_scores is not None else score
            below = sum(1 for other in scores if other < comparison_score)
            equal = sum(1 for other in scores if other == comparison_score)
            percentile = ((below + 0.5 * equal) / participant_count) * 100.0 if participant_count else 0.0
            medal = medals[rank - 1] if rank <= 3 else f"{rank}."
            lines.append(
                f"{medal} <b>{html.escape(name)}</b>\n"
                f"🎯 Net Score: <b>{score:.2f}/{total_questions}</b>\n"
                f"📊 Score Percentage: {score_percent:.2f}% · 🏅 Percentile: {percentile:.1f}\n"
                f"🎯 Accuracy: {accuracy:.2f}%\n"
                f"✅ Correct: {correct_count} · ❌ Wrong: {wrong_count}\n"
                f"📝 Attempted: {attempted}/{total_questions} · ⏭️ Unanswered: {unanswered}\n"
                f"⏱️ Time Used: {minutes}:{seconds:02d}"
            )
            if rank < len(display_rows):
                lines.append("━━━━━━━━━━━━━━━━━━")
    lines.extend(["━━━━━━━━━━━━━━━━━━", "✍️ Created by Ph"])
    return "\n".join(lines)


def publish_due_leaderboards():
    """Publish one final leaderboard per group after a quiz's 15-second polls close."""
    init_score_db()
    now = datetime.now(IST)
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        runs = db.execute("SELECT quiz_id, created_at, expected_questions, group_ids, period FROM quiz_runs WHERE status='published'").fetchall()
    for quiz_id, created_at, expected, group_json, period in runs:
        try:
            created = datetime.fromisoformat(created_at)
            groups = json.loads(group_json)
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
        # created_at is set after all polls have been sent; allow their 15s windows to close.
        if (now - created).total_seconds() < 22:
            continue
        for chat_id in groups:
            with closing(sqlite3.connect(SCORE_DB)) as db, db:
                sent = db.execute("SELECT 1 FROM quiz_leaderboard_posts WHERE quiz_id=? AND chat_id=?", (quiz_id, str(chat_id))).fetchone()
            if sent:
                continue
            text = leaderboard_text(chat_id, period=period, quiz_id=quiz_id)
            try:
                send_message(chat_id, text, parse_mode="HTML")
                with closing(sqlite3.connect(SCORE_DB)) as db, db:
                    db.execute("INSERT OR IGNORE INTO quiz_leaderboard_posts (quiz_id, chat_id, sent_at) VALUES (?, ?, ?)", (quiz_id, str(chat_id), now.isoformat()))
            except Exception as exc:
                logging.warning("Leaderboard delivery failed for group %s: %s", chat_id, str(exc)[:200])
        with closing(sqlite3.connect(SCORE_DB)) as db, db:
            pending = db.execute("SELECT COUNT(*) FROM quiz_leaderboard_posts WHERE quiz_id=?", (quiz_id,)).fetchone()[0]
        if pending >= len(groups):
            with closing(sqlite3.connect(SCORE_DB)) as db, db:
                db.execute("UPDATE quiz_runs SET status='completed' WHERE quiz_id=?", (quiz_id,))
            # Publish weekly and monthly standings to every group, separately, at period end.
            day = now.date()
            is_month_end = (day + timedelta(days=1)).month != day.month
            if day.weekday() == 6:
                week_start = day - timedelta(days=day.weekday())
                week_start_dt = datetime.combine(week_start, datetime.min.time(), tzinfo=IST)
                next_day_dt = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=IST)
                for period_chat_id in groups:
                    _publish_period_leaderboard_once(period_chat_id, "weekly", week_start_dt, next_day_dt)
            if is_month_end:
                month_start = day.replace(day=1)
                month_start_dt = datetime.combine(month_start, datetime.min.time(), tzinfo=IST)
                next_day_dt = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=IST)
                for period_chat_id in groups:
                    _publish_period_leaderboard_once(period_chat_id, "monthly", month_start_dt, next_day_dt)


def _publish_period_leaderboard_once(chat_id, period, start, end):
    key = f"{period}:{start.date().isoformat()}:{end.date().isoformat()}"
    init_score_db()
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        if db.execute("SELECT 1 FROM period_leaderboard_posts WHERE period_key=? AND chat_id=?", (key, str(chat_id))).fetchone():
            return
    text = leaderboard_text(chat_id, period=period, start=start, end=end)
    try:
        send_message(chat_id, text, parse_mode="HTML")
        with closing(sqlite3.connect(SCORE_DB)) as db, db:
            db.execute("INSERT OR IGNORE INTO period_leaderboard_posts (period_key, chat_id, sent_at) VALUES (?, ?, ?)", (key, str(chat_id), datetime.now(IST).isoformat()))
    except Exception as exc:
        logging.warning("%s leaderboard delivery failed for %s: %s", period, chat_id, str(exc)[:200])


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


def validate_quiz_for_telegram(quiz):
    """Raise a clear error if any quiz item violates Telegram poll constraints."""
    poll_errors = []
    for index, item in enumerate(quiz, start=1):
        if not isinstance(item, dict):
            poll_errors.append(f"Q{index}: question record is not an object")
            continue
        question_text = clean_text(item.get("question", ""))
        options = item.get("options")
        try:
            correct_id = int(item.get("correct_option_id", -1))
        except (TypeError, ValueError):
            correct_id = -1
        if not question_text:
            poll_errors.append(f"Q{index}: question text is empty")
        elif len(f"Q{index}. {question_text}") > 300:
            poll_errors.append(f"Q{index}: question exceeds Telegram's 300-character limit")
        if not isinstance(options, list) or len(options) != 4:
            poll_errors.append(f"Q{index}: exactly 4 options (A-D) are required")
        else:
            cleaned_options = [clean_text(option) for option in options]
            for option_index, option in enumerate(cleaned_options):
                if not option:
                    poll_errors.append(f"Q{index} option {chr(65 + option_index)} is empty")
                elif len(option) > 100:
                    poll_errors.append(
                        f"Q{index} option {chr(65 + option_index)} has {len(option)} characters; maximum is 100"
                    )
            if len(set(cleaned_options)) != 4:
                poll_errors.append(f"Q{index}: all 4 options must be distinct")
        if correct_id not in range(4):
            poll_errors.append(f"Q{index}: correct answer index must be 0, 1, 2, or 3")
        if not safe_url(item.get("url", "")):
            poll_errors.append(f"Q{index}: missing or unsafe source URL")
    if poll_errors:
        preview = "\n".join(poll_errors[:12])
        if len(poll_errors) > 12:
            preview += f"\n…and {len(poll_errors) - 12} more issue(s)"
        raise RuntimeError(
            "Quiz preflight failed; nothing was sent to quiz groups. Fix these issues and approve again:\n" + preview
        )


def publish_quiz_polls(quiz, period="daily", target_groups=None):
    """Validate the complete quiz, then publish four-option polls and register scores."""
    if not quiz:
        logging.warning("No quiz questions to publish.")
        return 0

    # Preflight every poll before any quiz message is sent.
    validate_quiz_for_telegram(quiz)

    if len(quiz) < MIN_PUBLISH_QUIZ_QUESTIONS:
        raise RuntimeError(
            f"Refusing to publish an incomplete quiz: {len(quiz)} validated questions; "
            f"at least {MIN_PUBLISH_QUIZ_QUESTIONS} are required."
        )
    groups = [str(x) for x in target_groups] if target_groups is not None else approved_quiz_groups()
    groups = list(dict.fromkeys(x.strip() for x in groups if str(x).strip()))
    if not groups:
        raise RuntimeError("No approved quiz groups configured. Set APPROVED_GROUP_IDS.")

    init_score_db()
    quiz_id = datetime.now(IST).strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8]
    started_at = datetime.now(IST).isoformat()
    label = {"daily": "DAILY CURRENT AFFAIRS QUIZ", "weekly": "WEEKLY CURRENT AFFAIRS QUIZ", "monthly": "MONTHLY CURRENT AFFAIRS QUIZ"}.get(period, f"{period.upper()} CURRENT AFFAIRS QUIZ")
    with closing(sqlite3.connect(SCORE_DB)) as db, db:
        db.execute("INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, ?, ?, 'publishing', ?, ?)",
                   (quiz_id, started_at, len(quiz), json.dumps(groups), period, label))

    published = 0
    try:
        for chat_id in groups:
            send_message(chat_id, f"🪷 <b>{html.escape(label)}</b>\n📅 {html.escape(str(CURRENT_DATE))}\n📝 {len(quiz)} questions\n⏱ Each poll stays open for 15 seconds.\n🏆 A separate final leaderboard will appear in this group.\nCreated by Ph")
            for index, question in enumerate(quiz, start=1):
                # Options were shuffled once before review. Keep the saved order and matching answer index.
                options = list(question["options"])
                correct_id = int(question["correct_option_id"])
                explanation = str(question.get("explanation", ""))
                url = question.get("url", "")
                if url:
                    source_line = f"Source: {url}"
                    explanation_budget = max(0, 200 - len(source_line) - 1)
                    explanation = (explanation[:explanation_budget] + "\n" + source_line)[:200]
                else:
                    explanation = explanation[:200]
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
                logging.info("Published %s quiz %s question %d/%d to group %s", period, quiz_id, index, len(quiz), chat_id)

                # Sequential mock flow: each poll stays open for 15 seconds.
                # Telegram closes it automatically at the end of open_period.
                # Then show a 3-second transition before sending the next question.
                if index < len(quiz):
                    time.sleep(15)
                    send_message(
                        chat_id,
                        f"⏱️ <b>Q{index} closed.</b> Next question in 3 seconds…"
                    )
                    time.sleep(3)
        with closing(sqlite3.connect(SCORE_DB)) as db, db:
            db.execute("UPDATE quiz_runs SET created_at=?, status='published' WHERE quiz_id=?", (datetime.now(IST).isoformat(), quiz_id))
    except Exception:
        with closing(sqlite3.connect(SCORE_DB)) as db, db:
            db.execute("UPDATE quiz_runs SET status='partial' WHERE quiz_id=?", (quiz_id,))
        raise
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
