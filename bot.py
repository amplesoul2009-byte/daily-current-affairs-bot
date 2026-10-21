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
# CONFIGURATION
# =========================================================

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip()

# Optional image-generation endpoint.
# Must be compatible with the configured provider/API.
IMAGE_API_URL = os.getenv("IMAGE_API_URL", "")
IMAGE_API_KEY = os.getenv("IMAGE_API_KEY", "")
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)
TODAY = NOW.strftime("%d %B %Y")
CURRENT_DATE = TODAY  # Used by the RTF and Telegram delivery layers.
DATE_FILE = NOW.strftime("%d-%m-%Y")

BOT_NAME = "Daily Current Affairs By Ph"
MAX_FEED_ITEMS = 300
MAX_AGE_DAYS = 7
TARGET_STORY_COUNT = 40
MAX_TELEGRAM_LENGTH = 3500
MAX_IMAGES_PER_BULLETIN = 10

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
    ("PIB", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1"),
    ("RBI", "https://www.rbi.org.in/pressreleases_rss.xml"),
    ("The Hindu National",
     "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("The Hindu Business",
     "https://www.thehindu.com/business/feeder/default.rss"),
    ("The Hindu International",
     "https://www.thehindu.com/news/international/feeder/default.rss"),
    ("The Hindu Science",
     "https://www.thehindu.com/sci-tech/feeder/default.rss"),
    ("The Hindu Environment",
     "https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss"),
    ("Indian Express India",
     "https://indianexpress.com/section/india/feed/"),
    ("Indian Express World",
     "https://indianexpress.com/section/world/feed/"),
    ("Indian Express Business",
     "https://indianexpress.com/section/business/feed/"),
    ("Business Standard",
     "https://www.business-standard.com/rss/latest.rss"),
    ("Economic Times Economy",
     "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms"),
    ("Economic Times Banking",
     "https://economictimes.indiatimes.com/industry/banking/finance/banking/rssfeeds/13358259.cms"),
    ("Livemint Economy", "https://www.livemint.com/rss/economy"),
    # Mint's published RSS feed paths (see https://www.livemint.com/rss)
    ("Mint News", "https://www.livemint.com/rss/newsRSS"),
    ("Mint Money", "https://www.livemint.com/rss/moneyRSS"),
    ("Mint Insurance", "https://www.livemint.com/rss/insuranceRSS"),
    ("Mint Markets", "https://www.livemint.com/rss/marketsRSS"),
    ("Mint Companies", "https://www.livemint.com/rss/companiesRSS"),
    # Reputed news-channel feeds; individual feeds may occasionally be unavailable.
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
    value = re.sub(r"<[^>]*>", " ", str(value or ""))
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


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
            candidates.append(media.get("url", ""))

    for media in entry.get("media_thumbnail", []):
        if isinstance(media, dict):
            candidates.append(media.get("url", ""))

    for link in entry.get("links", []):
        if (
            isinstance(link, dict)
            and "image" in link.get("type", "").lower()
        ):
            candidates.append(link.get("href", ""))

    for candidate in candidates:
        if safe_url(candidate):
            return candidate

    return ""


# =========================================================
# COLLECT NEWS
# =========================================================

def collect_news():
    articles = []
    seen_urls = set()
    seen_titles = set()
    cutoff = NOW - timedelta(days=MAX_AGE_DAYS)

    for source, feed_url in RSS_FEEDS:
        try:
            logging.info("Reading RSS: %s", source)

            response = SESSION.get(
                feed_url,
                timeout=20,
            )
            response.raise_for_status()

            feed = feedparser.parse(response.content)

            for entry in feed.entries:
                title = clean_text(entry.get("title", ""))
                url = entry.get("link", "").strip()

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

                # A summary may be empty; the original article
                # remains the source of truth.
                articles.append({
                    "title": title,
                    "summary": summary[:1800],
                    "source": source,
                    "url": url,
                    "published": (
                        published.strftime("%d %b %Y")
                        if published else "Date unavailable"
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

    logging.info("Collected %d unique articles from %d feeds", len(articles), len(RSS_FEEDS))
    if len(articles) < TARGET_STORY_COUNT:
        logging.warning(
            "Only %d source articles collected; target is at least %d. "
            "Check feed availability before expecting 40 stories.",
            len(articles), TARGET_STORY_COUNT
        )
    return articles[:MAX_FEED_ITEMS]


# =========================================================
# AI PROVIDERS — GEMINI, GROQ, THEN OPENROUTER
# =========================================================

SYSTEM_PROMPT = (
    "Return one valid JSON object only. Use only supplied source material. "
    "Never invent facts, figures, dates, people, events, or sources."
)


def call_gemini(prompt):
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing")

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
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 16384,
                "responseMimeType": "application/json",
            },
        },
        timeout=120,
    )
    if not response.ok:
        raise RuntimeError(
            f"Gemini HTTP {response.status_code}: {response.text[:350]}"
        )

    payload = response.json()
    candidates = payload.get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini returned no candidates")
    parts = candidates[0].get("content", {}).get("parts", [])
    result = "".join(part.get("text", "") for part in parts)
    if not result.strip():
        raise RuntimeError(
            "Gemini returned empty text (finish reason: "
            + str(candidates[0].get("finishReason", "unknown")) + ")"
        )
    return result


def call_openai_compatible(provider, api_key, model, endpoint, prompt):
    """Call a chat-completions-compatible provider and return its text."""
    if not api_key:
        raise RuntimeError(f"{provider} API key is missing")

    response = SESSION.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            **({"HTTP-Referer": "https://github.com/amplesoul2009-byte/daily-current-affairs-bot",
                "X-Title": "Daily Current Affairs By Ph"}
               if provider == "OpenRouter" else {}),
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 16384,
            "response_format": {"type": "json_object"},
        },
        timeout=120,
    )
    if not response.ok:
        # Do not print or expose API keys in error logs.
        raise RuntimeError(
            f"{provider} HTTP {response.status_code}: {response.text[:350]}"
        )

    payload = response.json()
    choices = payload.get("choices", [])
    if not choices:
        raise RuntimeError(f"{provider} returned no choices")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(f"{provider} returned empty text")
    return content


def call_groq(prompt):
    return call_openai_compatible(
        "Groq", GROQ_KEY, GROQ_MODEL,
        "https://api.groq.com/openai/v1/chat/completions", prompt
    )


def call_openrouter(prompt):
    return call_openai_compatible(
        "OpenRouter", OPENROUTER_KEY, OPENROUTER_MODEL,
        "https://openrouter.ai/api/v1/chat/completions", prompt
    )


def parse_provider_json(raw, provider):
    cleaned = str(raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{provider} returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{provider} response was not a JSON object")
    return data


def generate_ai_json(prompt):
    """Try configured providers in order; fall through on any failure."""
    providers = [
        ("Gemini", call_gemini),
        ("Groq", call_groq),
        ("OpenRouter", call_openrouter),
    ]
    failures = []

    for provider_name, provider_call in providers:
        # Skip absent keys cleanly rather than making a doomed network call.
        key_present = {
            "Gemini": bool(GEMINI_KEY),
            "Groq": bool(GROQ_KEY),
            "OpenRouter": bool(OPENROUTER_KEY),
        }[provider_name]
        if not key_present:
            logging.warning("Skipping %s: API key is not configured.", provider_name)
            failures.append(f"{provider_name}: API key missing")
            continue

        try:
            logging.info("Generating bulletin with %s", provider_name)
            data = parse_provider_json(provider_call(prompt), provider_name)
            logging.info("AI generation succeeded with %s", provider_name)
            return data
        except Exception as exc:
            message = str(exc)[:300]
            logging.warning("%s failed; trying next provider: %s", provider_name, message)
            failures.append(f"{provider_name}: {message}")

    raise RuntimeError(
        "No AI provider returned valid JSON. " + " | ".join(failures)
    )


# =========================================================
# GENERATE NEWS BULLETIN AND QUIZ
# =========================================================

def generate_bulletin(articles):
    if not articles:
        raise RuntimeError(
            "No source articles available; refusing to invent news."
        )

    source_material = []

    for index, article in enumerate(articles[:100]):
        source_material.append({
            "source_index": index,
            "title": article["title"][:300],
            "summary": article["summary"][:1000],
            "url": article["url"],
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
- Prioritize high-importance stories for SBI PO, IBPS PO, RRB PO and insurance exams.
- Prefer RBI/banking, economy, government schemes, national policy, international organisations, reports and indices, appointments, defence, science, environment and major days.
- Exclude routine traffic advisories, local ceremonies, ordinary crime, routine weather, low-impact local events and celebrity congratulations unless nationally significant or clearly exam-relevant.
- Review all supplied articles and aim for 10–15 strong unique stories overall; include more only when genuinely important, well-supported material exists.
- Spread stories across the eight sections when suitable source material exists; never invent stories to fill a quota.
- Deduplicate repeated events even when headlines are worded differently. A story must appear in only one best-fitting section.
- Never fill a quota with trivial, duplicate, stale, or unsupported stories.
- Use only the supplied articles and preserve their source_index exactly.
- Distinguish reported claims from confirmed facts; do not turn allegations or predictions into established facts.
- For each story, write a concise 2–3 sentence what_happened summary for Telegram and a genuinely comprehensive, source-grounded detailed_summary for the RTF study notes. There is NO fixed sentence limit: make it as long as needed to cover the specific news completely.
- Also return key_highlights (3–6 short bullets), background_context (relevant verified background), exam_takeaways (exactly 5 concise revision points when evidence supports them), and accuracy_note (only when an important detail is missing or needs checking).
- Keep current-event facts separate from general background facts. Do not make up facts just to reach five points; use fewer and state that source details are unavailable if necessary.
- The detailed_summary must cover all material details about that specific news available in the supplied source: what happened, who/which institution, date and location, exact figures/rates/amounts, purpose, background, decisions, eligibility/benefits, outcomes, and implications where relevant.
- Explain important concepts needed to understand the news. For example, for an RBI repo-rate story, explain the actual policy decision and rate stated in the source, the repo-rate concept, the MPC/RBI role, and likely transmission to banks/borrowers only when supported by reliable supplied context. Clearly separate the current announcement from background facts.
- For schemes, include launch/announcement date, nodal ministry, target group, eligibility, benefits, funding/allocation and implementation details whenever present in the source. For reports/indices, include publisher, India rank, top-ranked country and report findings when supplied. For appointments, include role, person and tenure if available. For pacts, include parties, purpose, key terms and dates.
- Do not impose an arbitrary sentence limit. Do not invent missing facts or add unsupported background. If a detail is not available in the source material, omit it or clearly label it as background requiring verification.
- Give 3 to 5 specific exam_points per story, prioritising names, dates, amounts, rates, report publishers, rankings, schemes, institutions, locations, and objectives where available.
- Every story must reference a valid source_index. Avoid duplicates and keep every source link mapped to its actual supplied article.
- If fewer than 40 suitable articles exist, return all suitable stories rather than inventing news; the program will report the shortfall in logs.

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
          "what_happened": "Concise factual summary for Telegram",
          "detailed_summary": "Comprehensive source-grounded explanation with all material facts and relevant concept background; no fixed sentence limit",
          "key_highlights": ["Verified highlight 1", "Verified highlight 2"],
          "background_context": "Relevant verified background, clearly separated from the current event",
          "exam_points": ["Point 1", "Point 2", "Point 3"],
          "exam_takeaways": ["Revision point 1", "Revision point 2", "Revision point 3", "Revision point 4", "Revision point 5"],
          "accuracy_note": "Optional note about missing details requiring verification",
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

    # Map model-provided indexes to URLs from the collected feed.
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
                item["image_url"] = article.get("image_url", "")
                item["source_title"] = article["title"]

            except (KeyError, TypeError, ValueError, IndexError):
                item["url"] = ""
                item["source"] = ""
                item["image_url"] = ""
                item["source_title"] = ""

    for question in result.get("quiz", []):
        if not isinstance(question, dict):
            continue

        try:
            index = int(question["source_index"])
            article = articles[index]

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
    # ============================================================
# LAYER 2/3 — VALIDATION, IMAGES, QUIZ, AND RTF GENERATION
# ============================================================

import io
import base64
import zipfile
from pathlib import Path

from PIL import Image


# ------------------------------------------------------------
# 1. TEXT AND DATA VALIDATION
# ------------------------------------------------------------

def normalise_text(value):
    """Convert text to a safe, comparable string."""
    if value is None:
        return ""

    if not isinstance(value, str):
        value = str(value)

    value = re.sub(r"\s+", " ", value)
    return value.strip()


def valid_http_url(value):
    """Accept only ordinary HTTP/HTTPS URLs."""
    if not isinstance(value, str):
        return ""

    value = value.strip()

    try:
        parsed = urlparse(value)

        if parsed.scheme not in ("http", "https"):
            return ""

        if not parsed.netloc:
            return ""

        return value

    except Exception:
        return ""


def validate_bulletin(data):
    """
    Validate the generated bulletin against the collected source articles.
    Keep only stories and quiz questions that have source references.
    """

    if not isinstance(data, dict):
        raise ValueError("The AI response is not a JSON object.")

    raw_sections = data.get("sections", [])
    raw_quiz = data.get("quiz", [])

    if not isinstance(raw_sections, list):
        raw_sections = []

    if not isinstance(raw_quiz, list):
        raw_quiz = []

    validated_sections = []

    for section_name in SECTIONS:
        raw_section = None

        for candidate in raw_sections:
            if not isinstance(candidate, dict):
                continue

            if normalise_text(candidate.get("name")).lower() == section_name.lower():
                raw_section = candidate
                break

        stories = []

        if raw_section:
            raw_stories = raw_section.get("stories", raw_section.get("items", []))

            if not isinstance(raw_stories, list):
                raw_stories = []

            for story in raw_stories:
                if not isinstance(story, dict):
                    continue

                headline = normalise_text(story.get("headline"))
                summary = normalise_text(
                    story.get("summary") or story.get("what_happened", "")
                )
                detailed_summary = normalise_text(
                    story.get("detailed_summary") or story.get("study_notes") or summary
                )
                background_context = normalise_text(story.get("background_context", ""))
                accuracy_note = normalise_text(story.get("accuracy_note", ""))
                points = story.get("exam_points", [])
                highlights = story.get("key_highlights", [])
                takeaways = story.get("exam_takeaways", [])

                if not headline or not summary:
                    continue

                if not isinstance(points, list):
                    points = []

                points = [normalise_text(point) for point in points if normalise_text(point)][:6]
                if not isinstance(highlights, list):
                    highlights = []
                highlights = [normalise_text(x) for x in highlights if normalise_text(x)][:6]
                if not isinstance(takeaways, list):
                    takeaways = []
                takeaways = [normalise_text(x) for x in takeaways if normalise_text(x)][:5]

                source_url = valid_http_url(story.get("url"))

                if not source_url:
                    continue

                story["headline"] = headline
                story["summary"] = summary
                story["detailed_summary"] = detailed_summary
                story["background_context"] = background_context
                story["key_highlights"] = highlights
                story["exam_takeaways"] = takeaways
                story["accuracy_note"] = accuracy_note
                story["exam_points"] = points
                story["url"] = source_url
                story["source"] = normalise_text(
                    story.get("source", "Original source")
                )
                story["image_url"] = valid_http_url(
                    story.get("image_url", "")
                )

                stories.append(story)

        validated_sections.append({
            "name": section_name,
            "stories": stories
        })

    # Remove repeated headlines/events across sections while preserving first best fit.
    seen_story_keys = set()
    seen_urls = set()
    for section in validated_sections:
        unique_stories = []
        for story in section["stories"]:
            key = re.sub(r"[^a-z0-9]+", " ", story.get("headline", "").lower()).strip()
            url_key = valid_http_url(story.get("url")).rstrip("/").lower()
            if not key or key in seen_story_keys or (url_key and url_key in seen_urls):
                logging.info("Skipping duplicate story: %s", story.get("headline", ""))
                continue
            seen_story_keys.add(key)
            if url_key:
                seen_urls.add(url_key)
            unique_stories.append(story)
        section["stories"] = unique_stories

    validated_quiz = []

    for question in raw_quiz:
        if not isinstance(question, dict):
            continue

        text_question = normalise_text(question.get("question"))
        options = question.get("options")
        explanation = normalise_text(question.get("explanation"))
        supporting_fact = normalise_text(
            question.get("supporting_fact")
        )
        source_url = valid_http_url(question.get("url"))

        if not text_question or not explanation or not source_url:
            continue

        if not isinstance(options, list) or len(options) != 4:
            continue

        options = [normalise_text(option) for option in options]

        if any(not option for option in options):
            continue

        if len(set(option.lower() for option in options)) != 4:
            continue

        correct_id = question.get("correct_option_id")

        if not isinstance(correct_id, int):
            continue

        if correct_id < 0 or correct_id > 3:
            continue

        question["question"] = text_question
        question["options"] = options
        question["correct_option_id"] = correct_id
        question["explanation"] = explanation
        question["supporting_fact"] = supporting_fact
        question["url"] = source_url
        question["source_title"] = normalise_text(
            question.get("source_title", "Original source")
        )
        question["supporting_source_text"] = normalise_text(
            question.get("supporting_source_text", "")
        )

        validated_quiz.append(question)

    return {
        "date": CURRENT_DATE,
        "sections": validated_sections,
        "quiz": validated_quiz
    }


# ------------------------------------------------------------
# 2. SHUFFLE OPTIONS SAFELY
# ------------------------------------------------------------

def shuffle_quiz_options(question):
    """
    Shuffle answer options and recalculate the correct answer index.
    """

    original_options = list(question["options"])
    original_correct = question["correct_option_id"]

    indexed_options = list(enumerate(original_options))
    random.SystemRandom().shuffle(indexed_options)

    shuffled_options = []
    new_correct_id = None

    for new_index, (old_index, option) in enumerate(indexed_options):
        shuffled_options.append(option)

        if old_index == original_correct:
            new_correct_id = new_index

    question["options"] = shuffled_options
    question["correct_option_id"] = new_correct_id

    return question


# ------------------------------------------------------------
# 3. IMAGE DOWNLOAD AND CONVERSION
# ------------------------------------------------------------

IMAGE_DIRECTORY = Path(tempfile.gettempdir()) / "ph_current_affairs_images"
IMAGE_DIRECTORY.mkdir(parents=True, exist_ok=True)


def download_image(image_url, timeout=20):
    """
    Download an accessible image URL.
    Return image bytes, or None if the image cannot be downloaded.
    """

    image_url = valid_http_url(image_url)

    if not image_url:
        return None

    try:
        response = SESSION.get(
            image_url,
            timeout=timeout,
            headers={
                "User-Agent": "DailyCurrentAffairsBot/1.0"
            }
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        if not content_type.startswith("image/"):
            return None

        image_bytes = response.content

        # Avoid downloading excessively large files.
        if len(image_bytes) > 12 * 1024 * 1024:
            return None

        # Verify that the response is a readable image.
        with Image.open(io.BytesIO(image_bytes)) as image:
            image.verify()

        return image_bytes

    except Exception as exc:
        logging.warning("Image download skipped: %s", exc)
        return None


def prepare_image(image_bytes, output_name):
    """
    Resize and compress an image for embedding inside the RTF file.
    Returns the local JPEG path and image dimensions.
    """

    if not image_bytes:
        return None

    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image = image.convert("RGB")
            image.thumbnail((900, 600))

            output_path = IMAGE_DIRECTORY / (
                hashlib.sha256(
                    output_name.encode("utf-8")
                ).hexdigest()[:20] + ".jpg"
            )

            image.save(
                output_path,
                format="JPEG",
                quality=68,
                optimize=True
            )

            with Image.open(output_path) as saved:
                width, height = saved.size

            return {
                "path": str(output_path),
                "width": width,
                "height": height
            }

    except Exception as exc:
        logging.warning("Image preparation skipped: %s", exc)
        return None


# ------------------------------------------------------------
# 4. OPTIONAL AI-GENERATED ILLUSTRATIONS
# ------------------------------------------------------------

def generate_ai_illustration(headline, summary):
    """
    Generate an optional editorial illustration through a configured
    image-generation API compatible with the expected request format.

    IMAGE_API_URL must be the complete image-generation endpoint.
    If image generation is not configured or fails, return None.
    """

    if not IMAGE_API_URL or not IMAGE_API_KEY or not IMAGE_MODEL:
        return None

    prompt = (
        "Create a professional editorial illustration for an Indian "
        "competitive-exam current-affairs bulletin. "
        "Use a clean, informative, modern visual style. "
        "No text, no letters, no watermarks, no logos, no invented "
        "real-person likenesses. This must be an illustration, not a "
        "fake news photograph.\n\n"
        f"Headline: {headline}\n"
        f"Context: {summary[:700]}"
    )

    try:
        response = SESSION.post(
            IMAGE_API_URL,
            headers={
                "Authorization": f"Bearer {IMAGE_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": IMAGE_MODEL,
                "prompt": prompt,
                "n": 1,
                "size": "1024x1024",
                "response_format": "b64_json"
            },
            timeout=120
        )

        response.raise_for_status()
        result = response.json()

        image_data = result.get("data", [])

        if not image_data:
            return None

        first_image = image_data[0]

        if first_image.get("b64_json"):
            image_bytes = base64.b64decode(
                first_image["b64_json"]
            )

        elif first_image.get("url"):
            image_bytes = download_image(first_image["url"])

        else:
            return None

        if not image_bytes:
            return None

        return prepare_image(
            image_bytes,
            f"ai_{headline}"
        )

    except Exception as exc:
        logging.warning(
            "AI illustration unavailable for '%s': %s",
            headline[:80],
            exc
        )
        return None


def attach_images(bulletin):
    """
    Add available source images to stories.
    If no usable source image exists, optionally generate an illustration.
    Image failures never stop bulletin creation.

    Limit image processing to MAX_IMAGES_PER_BULLETIN stories.
    """

    image_count = 0

    for section in bulletin.get("sections", []):
        for story in section.get("stories", []):
            story["local_image"] = None

            if image_count >= MAX_IMAGES_PER_BULLETIN:
                continue

            image_url = valid_http_url(story.get("image_url", ""))

            image_bytes = download_image(image_url) if image_url else None

            if image_bytes:
                image_info = prepare_image(
                    image_bytes,
                    f"source_{story.get('headline', '')}"
                )

                if image_info:
                    story["local_image"] = image_info
                    image_count += 1
                    continue

            # Use an AI illustration only when configured.
            image_info = generate_ai_illustration(
                story.get("headline", ""),
                story.get("summary", "")
            )

            if image_info:
                story["local_image"] = image_info
                image_count += 1

    return bulletin


# ------------------------------------------------------------
# 5. RTF TEXT FORMATTING
# ------------------------------------------------------------

def rtf_escape(value):
    """Escape plain text for use inside an RTF document."""

    value = str(value or "")
    output = []

    for character in value:
        code = ord(character)

        if character == "\\":
            output.append("\\\\")
        elif character == "{":
            output.append("\\{")
        elif character == "}":
            output.append("\\}")
        elif character == "\n":
            output.append("\\line ")
        elif character == "\r":
            continue
        elif code < 128:
            output.append(character)
        elif code <= 65535:
            signed_code = code if code < 32768 else code - 65536
            output.append(f"\\u{signed_code}?")
        else:
            # Represent characters outside the BMP using UTF-16 units.
            encoded = character.encode("utf-16-le")

            for index in range(0, len(encoded), 2):
                unit = int.from_bytes(
                    encoded[index:index + 2],
                    byteorder="little"
                )

                signed_unit = unit if unit < 32768 else unit - 65536
                output.append(f"\\u{signed_unit}?")

    return "".join(output)


def rtf_hyperlink(label, url):
    """Create a clickable hyperlink in RTF."""

    url = valid_http_url(url)

    if not url:
        return rtf_escape(label)

    escaped_label = rtf_escape(label)
    escaped_url = rtf_escape(url)

    return (
        "{\\field{\\*\\fldinst{HYPERLINK \""
        + escaped_url
        + "\"}}{\\fldrslt{\\ul\\cf4 "
        + escaped_label
        + "}}}"
    )


def rtf_image(image_info):
    """Embed a prepared JPEG image inside an RTF document."""

    if not image_info:
        return ""

    try:
        image_path = Path(image_info["path"])

        if not image_path.exists():
            return ""

        with Image.open(image_path) as image:
            width, height = image.size

        image_hex = image_path.read_bytes().hex()

        # RTF image dimensions are specified in twips.
        target_width = 9000
        target_height = int(target_width * height / max(width, 1))

        if target_height > 6500:
            target_height = 6500
            target_width = int(target_height * width / max(height, 1))

        return (
            "{\\pict\\jpegblip"
            f"\\picw{width}\\pich{height}"
            f"\\picwgoal{target_width}\\pichgoal{target_height}\n"
            + image_hex
            + "}\n"
        )

    except Exception as exc:
        logging.warning("RTF image embedding skipped: %s", exc)
        return ""


# ------------------------------------------------------------
# 6. COLOURFUL RTF DOCUMENT
# ------------------------------------------------------------

def build_rtf(bulletin):
    """
    Build colourful RTF study notes with comprehensive summaries, exam points, and compact relevant images when available.
    This function creates RTF only. It does not generate a PDF.
    """

    parts = []

    parts.append(
        r"{\rtf1\ansi\deff0"
        r"{\fonttbl{\f0\fswiss Arial;}}"
        r"{\colortbl;"
        r"\red27\green49\blue92;"
        r"\red0\green120\blue105;"
        r"\red70\green70\blue70;"
        r"\red0\green90\blue190;"
        r"\red190\green70\blue20;"
        r"\red110\green70\blue150;"
        r"\red245\green247\blue250;"
        r"}"
        r"\viewkind4\uc1\paperw11906\paperh16838"
        r"\margl850\margr850\margt850\margb850 "
    )

    # Main title
    parts.append(
        r"\pard\qc\sb240\sa120"
        r"\cf1\b\fs34 Daily Current Affairs\par "
    )

    parts.append(
        r"\pard\qc\sa100"
        r"\cf2\b\fs23 SBI PO | IBPS PO Mains\par "
    )

    parts.append(
        r"\pard\qc\sa220"
        r"\cf3\fs18 "
        + rtf_escape(CURRENT_DATE)
        + r"\par "
    )

    parts.append(
        r"\pard\qc\sa240"
        r"\cf5\b\fs18 Created by Ph\par "
    )

    parts.append(
        r"\pard\brdrb\brdrs\brdrw15\brdrcf2\sa240\par "
    )

    total_stories = 0

    for section in bulletin.get("sections", []):
        section_name = normalise_text(section.get("name"))
        stories = section.get("stories", [])

        parts.append(
            r"\pard\sb260\sa140"
            r"\cf1\b\fs25 "
            + rtf_escape(section_name)
            + r"\par "
        )

        if not stories:
            parts.append(
                r"\pard\sa100\cf3\fs19 "
                r"No sufficiently source-supported stories available."
                r"\par "
            )
            continue

        for story in stories:
            total_stories += 1

            headline = normalise_text(story.get("headline"))
            summary = normalise_text(
                story.get("detailed_summary")
                or story.get("summary") or story.get("what_happened", "")
            )
            source = normalise_text(story.get("source"))
            source_url = valid_http_url(story.get("url"))

            parts.append(
                r"\pard\sb180\sa70"
                r"\cf2\b\fs22 "
                + rtf_escape(headline)
                + r"\par "
            )

            parts.append(
                r"\pard\sa100"
                r"\cf5\b\fs19 Detailed Study Summary\par "
            )
            parts.append(
                r"\pard\sa100"
                r"\cf3\fs20 "
                + rtf_escape(summary)
                + r"\par "
            )

            highlights = story.get("key_highlights", [])
            if highlights:
                parts.append(r"\pard\sa70\cf5\b\fs19 Key Highlights\par ")
                for item in highlights:
                    parts.append(r"\pard\li300\fi-180\sa50\cf3\fs19 \bullet\tab " + rtf_escape(item) + r"\par ")

            background = normalise_text(story.get("background_context", ""))
            if background:
                parts.append(r"\pard\sa70\cf5\b\fs19 Background & Context\par ")
                parts.append(r"\pard\sa100\cf3\fs20 " + rtf_escape(background) + r"\par ")

            image_block = rtf_image(story.get("local_image"))

            if image_block:
                parts.append(
                    r"\pard\qc\sa100 "
                    + image_block
                    + r"\pard\sa100 "
                )

            exam_points = story.get("exam_points", [])

            if exam_points:
                parts.append(
                    r"\pard\sa70"
                    r"\cf5\b\fs19 Exam Points\par "
                )

                for point in exam_points:
                    parts.append(
                        r"\pard\li300\fi-180\sa50"
                        r"\cf3\fs19 \bullet\tab "
                        + rtf_escape(point)
                        + r"\par "
                    )

            takeaways = story.get("exam_takeaways", [])
            if takeaways:
                parts.append(r"\pard\sa70\cf6\b\fs19 Five Quick Revision Points\par ")
                for number, item in enumerate(takeaways[:5], start=1):
                    parts.append(r"\pard\li300\fi-180\sa50\cf3\fs19 " + str(number) + ". " + rtf_escape(item) + r"\par ")

            accuracy_note = normalise_text(story.get("accuracy_note", ""))
            if accuracy_note:
                parts.append(r"\pard\sa70\cf5\b\fs18 Exam Accuracy Note\par ")
                parts.append(r"\pard\sa100\cf3\fs18 " + rtf_escape(accuracy_note) + r"\par ")

            if source_url:
                parts.append(
                    r"\pard\sa100"
                    r"\cf3\fs17 Source: "
                    + rtf_escape(source)
                    + r" | "
                    + rtf_hyperlink("Read original article", source_url)
                    + r"\par "
                )

            parts.append(
                r"\pard\brdrb\brdrs\brdrw5\brdrcf7"
                r"\sa100\par "
            )

    # Summary footer
    parts.append(
        r"\pard\qc\sb240\sa100"
        r"\cf1\b\fs20 Bulletin Summary\par "
    )

    parts.append(
        r"\pard\qc\sa80"
        r"\cf3\fs18 Total stories included: "
        + str(total_stories)
        + r"\par "
    )

    parts.append(
        r"\pard\qc\sa100"
        r"\cf2\b\fs18 Created by Ph | Daily Exam Preparation\par "
    )

    parts.append("}")

    return "".join(parts)


def save_rtf(bulletin):
    """Save the RTF document and return its path."""

    rtf_content = build_rtf(bulletin)

    filename = "Daily_Current_Affairs_" + NOW.strftime("%Y-%m-%d") + ".rtf"

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    output_path = ARCHIVE_DIR / filename

    output_path.write_bytes(
        rtf_content.encode("ascii", errors="strict")
    )

    logging.info("RTF saved: %s", output_path)

    return str(output_path)


# ============================================================
# END OF LAYER 2/3
# ============================================================
# ============================================================
# LAYER 3/3 — TELEGRAM DELIVERY AND ADMIN-APPROVED QUIZZES
# ============================================================

import json
import time
import hashlib
import logging
from pathlib import Path


# ------------------------------------------------------------
# 1. TELEGRAM API
# ------------------------------------------------------------

TELEGRAM_API = "https://api.telegram.org"


def telegram_api(method, payload=None, files=None, timeout=40):
    """Call the Telegram Bot API."""

    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing.")

    endpoint = f"{TELEGRAM_API}/bot{BOT_TOKEN}/{method}"

    try:
        response = SESSION.post(
            endpoint,
            data=payload,
            files=files,
            timeout=timeout
        )

        response.raise_for_status()
        result = response.json()

        if not result.get("ok"):
            raise RuntimeError(
                f"Telegram API error: {result.get('description', 'Unknown error')}"
            )

        return result.get("result")

    except Exception as exc:
        logging.error("Telegram method %s failed: %s", method, exc)
        raise


def send_message(chat_id, text, reply_markup=None):
    """Send a Telegram HTML message."""

    payload = {
        "chat_id": str(chat_id),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true"
    }

    if reply_markup is not None:
        payload["reply_markup"] = json.dumps(
            reply_markup,
            ensure_ascii=False
        )

    return telegram_api("sendMessage", payload=payload)


def send_document(chat_id, document_path, caption):
    """Send an RTF or PDF document to Telegram with the correct MIME type."""

    document_path = Path(document_path)

    if not document_path.exists():
        raise FileNotFoundError(
            f"RTF document not found: {document_path}"
        )

    with document_path.open("rb") as document_file:
        return telegram_api(
            "sendDocument",
            payload={
                "chat_id": str(chat_id),
                "caption": caption
            },
            files={
                "document": (
                    document_path.name,
                    document_file,
                    "application/pdf" if document_path.suffix.lower() == ".pdf" else "application/rtf"
                )
            },
            timeout=120
        )


# ------------------------------------------------------------
# 2. SEND THE DAILY BULLETIN
# ------------------------------------------------------------

def format_story_message(section_name, story, index):
    """Format one exam-focused news item with highlights and source link."""
    headline = html.escape(normalise_text(story.get("headline")))
    summary = html.escape(normalise_text(story.get("summary") or story.get("what_happened", "")))
    source = html.escape(normalise_text(story.get("source", "Original source")))
    url = valid_http_url(story.get("url"))

    lines = [f"<b>{index}. {headline}</b>", ""]
    if summary:
        lines.extend(["<b>📌 Key Highlights</b>", summary])

    points = story.get("exam_points", [])
    if isinstance(points, list) and points:
        lines.extend(["", "<b>🎯 Exam Points</b>"])
        for point in points[:5]:
            clean_point = normalise_text(point)
            if clean_point:
                lines.append("• " + html.escape(clean_point))

    if url:
        lines.extend(["", f'🔗 <a href="{html.escape(url, quote=True)}">{source} — Read More</a>'])
    return "\n".join(lines)


def send_daily_bulletin(bulletin):
    """Publish compact, grouped headline lists with clickable source links."""
    if not CHAT_ID:
        raise RuntimeError("TELEGRAM_CHAT_ID is missing.")

    send_message(
        CHAT_ID,
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>\n"
        f"📅 {html.escape(str(CURRENT_DATE))}\n"
        "🎯 <b>SBI PO | IBPS PO | RRB PO</b>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )

    total = 0
    for section in bulletin.get("sections", []):
        section_name = normalise_text(section.get("name")) or "Other Important Affairs"
        stories = section.get("stories", [])
        if not stories:
            continue

        # Batch several headlines into one category message, staying under Telegram's limit.
        header = "📚 <b>" + html.escape(section_name) + "</b>\n"
        lines = []
        message_no = 1
        for index, story in enumerate(stories, start=1):
            line = format_story_message(section_name, story, index)
            candidate = header + "\n".join(lines + [line])
            if len(candidate) > 3600 and lines:
                send_message(CHAT_ID, header + "\n".join(lines))
                time.sleep(0.4)
                message_no += 1
                lines = [f"<i>(continued {message_no})</i>", line]
            else:
                lines.append(line)
            total += 1

        if lines:
            send_message(CHAT_ID, header + "\n".join(lines))
            time.sleep(0.4)

    send_message(
        CHAT_ID,
        "━━━━━━━━━━━━━━━━━━━━\n"
        "🪷 <b>Created by Ph</b>\n"
        "📖 Read • Revise • Practise"
    )
    logging.info("Published %s news headlines in grouped category posts.", total)
    return total




def build_pdf(bulletin):
    """Create a printable PDF study guide, embedding available source images."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage, HRFlowable, KeepTogether
    from xml.sax.saxutils import escape

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    path = ARCHIVE_DIR / f"Daily_Current_Affairs_{NOW.strftime('%Y-%m-%d')}.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=16*mm, leftMargin=16*mm,
                            topMargin=15*mm, bottomMargin=15*mm,
                            title=f"Daily Current Affairs By Ph — {CURRENT_DATE}", author="Created by Ph")
    styles = getSampleStyleSheet()
    title = ParagraphStyle("PhTitle", parent=styles["Title"], fontName="Helvetica-Bold",
                           fontSize=20, leading=24, alignment=TA_CENTER,
                           textColor=colors.HexColor("#1B315C"), spaceAfter=6)
    sub = ParagraphStyle("PhSub", parent=styles["Normal"], fontSize=9, leading=12,
                         alignment=TA_CENTER, textColor=colors.HexColor("#007869"), spaceAfter=4)
    section_style = ParagraphStyle("PhSection", parent=styles["Heading1"], fontSize=14,
                                   leading=18, textColor=colors.HexColor("#1B315C"),
                                   spaceBefore=12, spaceAfter=7)
    head = ParagraphStyle("PhHead", parent=styles["Heading2"], fontSize=11, leading=14,
                          textColor=colors.HexColor("#007869"), spaceBefore=8, spaceAfter=4)
    body = ParagraphStyle("PhBody", parent=styles["BodyText"], fontSize=9, leading=12,
                          textColor=colors.HexColor("#333333"), spaceAfter=4)
    label = ParagraphStyle("PhLabel", parent=body, fontName="Helvetica-Bold",
                           textColor=colors.HexColor("#BE4614"), spaceBefore=4, spaceAfter=3)
    small = ParagraphStyle("PhSmall", parent=body, fontSize=7.5, leading=9)

    def p(text, style=body):
        return Paragraph(escape(normalise_text(text)).replace("\\n", "<br/>") or "—", style)

    flow = [Spacer(1, 6), Paragraph("DAILY CURRENT AFFAIRS BY PH", title),
            Paragraph("SBI PO • IBPS PO • RRB PO • Insurance Exams", sub),
            Paragraph(escape(str(bulletin.get("date") or CURRENT_DATE)), sub),
            Paragraph("Created by Ph", sub), Spacer(1, 5),
            HRFlowable(width="100%", thickness=1, color=colors.HexColor("#007869")), Spacer(1, 6)]
    count = 0
    for section in bulletin.get("sections", []):
        stories = section.get("stories", [])
        if not stories:
            continue
        flow.append(Paragraph(escape(normalise_text(section.get("name"))), section_style))
        for item in stories:
            count += 1
            block = [Paragraph(f"{count}. {escape(normalise_text(item.get('headline')))}", head)]
            summary = item.get("detailed_summary") or item.get("summary") or item.get("what_happened")
            if summary:
                block.extend([Paragraph("Detailed Study Summary", label), p(summary)])
            for field, heading, limit in [
                ("key_highlights", "Key Highlights", 6),
                ("exam_points", "Exam Points", 6),
                ("exam_takeaways", "Quick Revision", 5)
            ]:
                vals = item.get(field, [])
                if isinstance(vals, list) and vals:
                    block.append(Paragraph(heading, label))
                    block.extend(p((f"{i}. " if field == "exam_takeaways" else "• ") + str(v))
                                 for i, v in enumerate(vals[:limit], 1))
            background = item.get("background_context", "")
            if background:
                block.extend([Paragraph("Background & Context", label), p(background)])
            image = item.get("local_image")
            if isinstance(image, dict) and image.get("path") and Path(image["path"]).exists():
                try:
                    im = RLImage(image["path"])
                    scale = min((145*mm)/im.imageWidth, (75*mm)/im.imageHeight, 1)
                    im.drawWidth, im.drawHeight = im.imageWidth*scale, im.imageHeight*scale
                    block.extend([Spacer(1, 3), im, Spacer(1, 3)])
                except Exception as exc:
                    logging.warning("PDF image skipped: %s", exc)
            accuracy = item.get("accuracy_note", "")
            if accuracy:
                block.extend([Paragraph("Exam Accuracy Note", label), p(accuracy)])
            url = valid_http_url(item.get("url"))
            if url:
                safe_url = escape(url, {'"': '&quot;'})
                block.append(Paragraph(f'<link href="{safe_url}" color="#005ABE">Original source: {escape(normalise_text(item.get("source")) or "Read article")}</link>', small))
            block.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#D7DCE5")))
            flow.extend([KeepTogether(block), Spacer(1, 5)])
    flow.extend([Spacer(1, 8), Paragraph(f"Total stories: {count} • Created by Ph", sub)])
    doc.build(flow)
    logging.info("PDF saved: %s", path)
    return str(path)


def publish_pdf(bulletin):
    """Generate and send PDF companion notes."""
    path = build_pdf(bulletin)
    send_document(CHAT_ID, path, f"🪷 Daily Current Affairs By Ph | {CURRENT_DATE}\n📘 Printable PDF study notes\n🎯 SBI PO • IBPS PO • RRB PO")
    logging.info("PDF delivered.")
    return path


# ------------------------------------------------------------
# 3. SEND THE RTF DOCUMENT
# ------------------------------------------------------------

def publish_rtf(bulletin):
    """Create and deliver the RTF file."""

    rtf_path = save_rtf(bulletin)

    send_document(
        CHAT_ID,
        rtf_path,
        (
            f"🪷 Daily Current Affairs By Ph\n"
            f"📅 {CURRENT_DATE}\n"
            "🎯 SBI PO | IBPS PO Mains\n"
            "📝 Editable RTF document"
        )
    )

    logging.info("RTF document delivered.")

    return rtf_path


# ------------------------------------------------------------
# 4. PREPARE THE QUIZ FOR ADMIN APPROVAL
# ------------------------------------------------------------

def prepare_quiz(bulletin):
    """Validate quiz questions and shuffle options once."""

    prepared = []

    for original in bulletin.get("quiz", []):
        question = dict(original)

        try:
            question = shuffle_quiz_options(question)
        except Exception as exc:
            logging.warning("Quiz question skipped: %s", exc)
            continue

        if (
            not question.get("question")
            or len(question.get("options", [])) != 4
            or question.get("correct_option_id") not in range(4)
            or not valid_http_url(question.get("url"))
        ):
            continue

        prepared.append(question)

    return prepared


def create_quiz_digest(quiz):
    """Create a unique identifier for this quiz draft."""

    content = json.dumps(
        [
            {
                "question": item["question"],
                "options": item["options"],
                "correct": item["correct_option_id"],
                "url": item["url"]
            }
            for item in quiz
        ],
        ensure_ascii=False,
        sort_keys=True
    )

    return hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()[:16]


def build_quiz_draft(quiz):
    """Create a compact private quiz preview for the admin."""

    lines = [
        "🪷 <b>DAILY CURRENT AFFAIRS QUIZ</b>",
        f"📅 {html.escape(str(CURRENT_DATE))}",
        "",
        "Review the questions before publishing.",
        "The quiz will reach the group only after approval.",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    for index, question in enumerate(quiz, start=1):
        question_text = html.escape(question["question"])

        lines.append(
            f"\n<b>Q{index}. {question_text}</b>"
        )

        for option_index, option in enumerate(
            question["options"]
        ):
            letter = "ABCD"[option_index]

            lines.append(
                f"{letter}. {html.escape(option)}"
            )

        explanation = normalise_text(
            question.get("explanation", "")
        )

        if explanation:
            if len(explanation) > 180:
                explanation = explanation[:177] + "..."

            lines.append(
                "💡 " + html.escape(explanation)
            )

        url = valid_http_url(question.get("url"))

        if url:
            lines.append(
                f'🔗 <a href="{html.escape(url, quote=True)}">'
                "Verify source</a>"
            )

    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "⚠️ Approval publishes these questions as Telegram quiz polls."
    ])

    text = "\n".join(lines)

    # Keep the preview below Telegram's message limit.
    if len(text) > 3800:
        text = text[:3650] + (
            "\n\n<i>Preview shortened. "
            "Only the included questions will be published.</i>"
        )

    return text


# ------------------------------------------------------------
# 5. REQUEST ADMIN APPROVAL
# ------------------------------------------------------------

def request_quiz_approval(quiz, digest):
    """
    Send the quiz draft privately and display approval buttons.

    Only the configured admin can approve or reject it.
    """

    if not ADMIN_ID:
        logging.warning(
            "TELEGRAM_ADMIN_ID is missing. "
            "Quiz polls will not be published."
        )
        return None

    if not quiz:
        logging.warning("No valid quiz questions to submit.")
        return None

    keyboard = {
        "inline_keyboard": [
            [
                {
                    "text": "✅ APPROVE & PUBLISH",
                    "callback_data": f"approve:{digest}"
                },
                {
                    "text": "❌ REJECT",
                    "callback_data": f"reject:{digest}"
                }
            ]
        ]
    }

    draft_text = build_quiz_draft(quiz)

    try:
        message = send_message(
            ADMIN_ID,
            draft_text,
            reply_markup=keyboard
        )

        logging.info(
            "Quiz approval request sent to admin %s.",
            ADMIN_ID
        )

        return message

    except Exception as exc:
        logging.error(
            "Could not send quiz draft to admin: %s",
            exc
        )
        return None


# ------------------------------------------------------------
# 6. WAIT FOR AN AUTHORIZED APPROVAL
# ------------------------------------------------------------

def wait_for_quiz_decision(draft_message_id, digest, minutes=30):
    """
    Wait up to the specified number of minutes.

    Return:
        "approved"
        "rejected"
        "timeout"

    The callback must come from the configured admin and must
    refer to the exact approval message and quiz digest.
    """

    deadline = time.time() + minutes * 60
    offset = None

    logging.info(
        "Waiting up to %s minutes for admin approval.",
        minutes
    )

    while time.time() < deadline:
        remaining = int(deadline - time.time())

        if remaining <= 0:
            break

        payload = {
            "timeout": min(15, remaining),
            "allowed_updates": json.dumps(["callback_query"])
        }

        if offset is not None:
            payload["offset"] = offset

        try:
            updates = telegram_api(
                "getUpdates",
                payload=payload,
                timeout=25
            )

        except Exception as exc:
            logging.warning(
                "Approval polling error: %s",
                exc
            )
            time.sleep(3)
            continue

        if not isinstance(updates, list):
            continue

        for update in updates:
            update_id = update.get("update_id")

            if isinstance(update_id, int):
                offset = update_id + 1

            callback = update.get("callback_query")

            if not isinstance(callback, dict):
                continue

            callback_id = callback.get("id", "")
            sender = callback.get("from", {})
            message = callback.get("message", {})

            sender_id = str(sender.get("id", ""))

            # Reject any callback not sent by the configured admin.
            if sender_id != str(ADMIN_ID):
                try:
                    telegram_api(
                        "answerCallbackQuery",
                        payload={
                            "callback_query_id": callback_id,
                            "text": "You are not authorized.",
                            "show_alert": "true"
                        }
                    )
                except Exception:
                    pass

                continue

            # Only accept the buttons on the correct draft message.
            if message.get("message_id") != draft_message_id:
                continue

            chat = message.get("chat", {})

            if str(chat.get("id", "")) != str(ADMIN_ID):
                continue

            data = callback.get("data", "")

            if data == f"approve:{digest}":
                decision = "approved"
                answer_text = "Approved. Publishing quiz polls."

            elif data == f"reject:{digest}":
                decision = "rejected"
                answer_text = "Quiz rejected. Nothing will be published."

            else:
                continue

            try:
                telegram_api(
                    "answerCallbackQuery",
                    payload={
                        "callback_query_id": callback_id,
                        "text": answer_text,
                        "show_alert": "true"
                    }
                )
            except Exception as exc:
                logging.warning(
                    "Could not answer callback: %s",
                    exc
                )

            # Remove the buttons so the same draft cannot be approved
            # repeatedly through its original inline keyboard.
            try:
                telegram_api(
                    "editMessageReplyMarkup",
                    payload={
                        "chat_id": str(ADMIN_ID),
                        "message_id": draft_message_id,
                        "reply_markup": json.dumps(
                            {"inline_keyboard": []}
                        )
                    }
                )
            except Exception:
                pass

            return decision

    logging.warning("Admin approval timed out.")
    return "timeout"


# ------------------------------------------------------------
# 7. PUBLISH APPROVED QUIZ POLLS
# ------------------------------------------------------------

def publish_quiz_polls(quiz):
    """
    Publish quiz polls only after explicit admin approval.
    """

    if not quiz:
        logging.warning("No quiz questions to publish.")
        return 0

    send_message(
        CHAT_ID,
        (
            "🪷 <b>APPROVED DAILY CURRENT AFFAIRS QUIZ</b>\n"
            f"📅 {html.escape(str(CURRENT_DATE))}\n"
            "🎯 SBI PO | IBPS PO Mains"
        )
    )

    published = 0

    for index, question in enumerate(quiz, start=1):
        question_text = normalise_text(question["question"])
        options = question["options"]
        correct_id = question["correct_option_id"]

        explanation = normalise_text(
            question.get("explanation", "")
        )

        source_url = valid_http_url(question.get("url"))

        # Telegram quiz explanations have a length limit.
        if source_url:
            explanation = (
                explanation[:1000]
                + "\n\nSource: "
                + source_url
            )
        else:
            explanation = explanation[:180]

        payload = {
            "chat_id": str(CHAT_ID),
            "question": f"Q{index}. {question_text}",
            "options": json.dumps(
                options,
                ensure_ascii=False
            ),
            "type": "quiz",
            "is_anonymous": "true",
            "correct_option_id": str(correct_id),
            "explanation": explanation[:195],
            "allows_multiple_answers": "false"
        }

        try:
            telegram_api(
                "sendPoll",
                payload=payload
            )

            published += 1
            logging.info(
                "Published quiz poll %s/%s.",
                index,
                len(quiz)
            )

            time.sleep(1.2)

        except Exception as exc:
            logging.error(
                "Could not publish quiz poll %s: %s",
                index,
                exc
            )

    send_message(
        CHAT_ID,
        (
            "🪷 <b>Quiz publishing finished.</b>\n"
            f"Published polls: {published}/{len(quiz)}\n"
            "Created by Ph"
        )
    )

    return published


# ------------------------------------------------------------
# 8. MAIN WORKFLOW
# ------------------------------------------------------------

# ============================================================
# LOCAL ARCHIVE HELPERS
# ============================================================

ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", "archives"))


def archive_path_for(day):
    return ARCHIVE_DIR / f"{day.strftime('%Y-%m-%d')}.json"


def save_daily_archive(bulletin, quiz=None):
    """Save validated bulletin and quiz data locally as UTF-8 JSON."""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": NOW.strftime("%Y-%m-%d"),
        "created_at": datetime.now(IST).isoformat(),
        "sections": bulletin.get("sections", []),
        "quiz": quiz if quiz is not None else bulletin.get("quiz", []),
    }
    target = archive_path_for(NOW.date())
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)
    logging.info("Saved local daily archive: %s", target)
    return target


def load_archives(days):
    """Load available archives from the last `days` calendar days."""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    output = []
    today = datetime.now(IST).date()
    for offset in range(days - 1, -1, -1):
        path = archive_path_for(today - timedelta(days=offset))
        if not path.exists():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("sections"), list):
                output.append(obj)
        except (OSError, json.JSONDecodeError) as exc:
            logging.warning("Skipping unreadable archive %s: %s", path, exc)
    return output


def merge_archives(archives, label):
    """Combine available archive entries into the RTF bulletin schema."""
    merged = {"date": label, "sections": [], "quiz": [], "title": label}
    buckets = {name: [] for name in SECTIONS}
    seen = set()
    for archive in archives:
        day = archive.get("date", "")
        for section in archive.get("sections", []):
            name = normalise_text(section.get("name"))
            if name not in buckets:
                buckets[name] = []
            for story in section.get("stories", []):
                url = valid_http_url(story.get("url"))
                key = url or normalise_text(story.get("headline")).casefold()
                if not key or key in seen:
                    continue
                seen.add(key)
                item = dict(story)
                item["archive_date"] = day
                buckets[name].append(item)
        merged["quiz"].extend(archive.get("quiz", []))
    for name, stories in buckets.items():
        if stories:
            merged["sections"].append({"name": name, "stories": stories})
    return merged


def publish_period_rtf(days, label):
    """Publish a compilation from local archives, if any are available."""
    archives = load_archives(days)
    if not archives:
        send_message(CHAT_ID, f"No saved daily archives are available for the {html.escape(label)} compilation.")
        return None
    merged = merge_archives(archives, label)
    path = save_rtf(merged)
    send_document(CHAT_ID, path, f"🪷 Daily Current Affairs By Ph — {label}\nSaved days: {len(archives)}\nRTF compilation")
    return path


def main():
    """Run the daily current-affairs workflow."""

    logging.info("Starting Daily Current Affairs By Ph.")

    if not BOT_TOKEN:
        raise RuntimeError(
            "Configure TELEGRAM_BOT_TOKEN in GitHub Actions secrets."
        )

    if not CHAT_ID:
        raise RuntimeError(
            "Configure TELEGRAM_CHAT_ID in GitHub Actions secrets."
        )

    # Collect source articles.
    articles = collect_news()

    if not articles:
        raise RuntimeError(
            "No source articles were collected. "
            "Check the RSS feeds or network connection."
        )

    logging.info("Collected %s source articles.", len(articles))

    # Generate the bulletin using the configured text models.
    generated = generate_bulletin(articles)

    # Validate generated stories and quiz questions.
    bulletin = validate_bulletin(generated)

    story_count = sum(
        len(section.get("stories", []))
        for section in bulletin.get("sections", [])
    )

    if story_count == 0:
        raise RuntimeError(
            "No valid source-linked stories survived validation. "
            "Nothing was published."
        )

    logging.info(
        "Validated %s stories and %s quiz questions.",
        story_count,
        len(bulletin.get("quiz", []))
    )
    if story_count < TARGET_STORY_COUNT:
        logging.warning(
            "Only %d publishable stories were generated; target is %d. "
            "This can happen when feeds contain too few relevant articles or the model returns a shorter result.",
            story_count, TARGET_STORY_COUNT
        )

    # Prepare images. Failures are optional and should not stop delivery.
    try:
        attach_images(bulletin)
    except Exception as exc:
        logging.warning(
            "Optional image processing failed: %s",
            exc
        )

    # Deliver the news bulletin.
    send_daily_bulletin(bulletin)

    # Deliver editable RTF and printable PDF study notes.
    publish_rtf(bulletin)
    try:
        publish_pdf(bulletin)
    except Exception as exc:
        logging.exception("PDF generation/delivery failed; RTF was already sent: %s", exc)

    # Shuffle the quiz options before the admin reviews the draft.
    quiz = prepare_quiz(bulletin)
    try:
        save_daily_archive(bulletin, quiz)
    except Exception as exc:
        logging.exception("Could not save daily archive: %s", exc)

    # Publish archive-based study compilations on calendar boundaries.
    # The GitHub Actions workflow must commit archives/ after this run,
    # otherwise Actions' temporary filesystem will discard previous days.
    try:
        if NOW.weekday() == 0:  # Monday: latest seven calendar days
            publish_period_rtf(7, "Weekly Current Affairs")
        if NOW.day == 1:       # First day: previous 30 calendar days
            publish_period_rtf(30, "Monthly Current Affairs")
    except Exception as exc:
        logging.exception("Period compilation could not be published: %s", exc)

    if not quiz:
        logging.warning(
            "No valid quiz questions. Daily bulletin completed "
            "without quiz publication."
        )
        return

    if not ADMIN_ID:
        logging.warning(
            "TELEGRAM_ADMIN_ID is not configured. "
            "Quiz was not published."
        )
        return

    digest = create_quiz_digest(quiz)

    # Send a private draft with explicit approval controls.
    approval_message = request_quiz_approval(quiz, digest)

    if not approval_message:
        logging.warning(
            "Could not obtain admin approval. "
            "No quiz polls will be published."
        )
        return

    # Persist the pending quiz. The separate admin_bot.py process handles
    # approval callbacks, avoiding competing getUpdates polling processes.
    try:
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        pending_payload = {
            "date": NOW.strftime("%Y-%m-%d"),
            "created_at": datetime.now(IST).isoformat(),
            "digest": digest,
            "quiz": quiz,
            "status": "pending"
        }
        pending_path = ARCHIVE_DIR / "pending_quiz.json"
        temp_path = pending_path.with_suffix(".json.tmp")
        temp_path.write_text(json.dumps(pending_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(pending_path)
        logging.info("Pending quiz saved for admin_bot.py approval: %s", pending_path)
    except Exception as exc:
        logging.exception("Could not save pending quiz: %s", exc)

    logging.info("Daily workflow finished; quiz awaits admin approval.")


# ------------------------------------------------------------
# ENTRY POINT
# ------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

    main()

# ============================================================
# END OF LAYER 3/3
# ============================================================
            
