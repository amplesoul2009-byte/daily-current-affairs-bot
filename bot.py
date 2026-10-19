import os
import re
import json
import html
import logging
import tempfile
import textwrap
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape as xml_escape

import requests
import feedparser
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, PageBreak, KeepTogether,
    HRFlowable
)

# ============================================================
# DAILY CURRENT AFFAIRS BY PH
# SBI PO / IBPS PO | Telegram + PDF + RTF
# ============================================================

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()

OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

IST = ZoneInfo("Asia/Kolkata")
TODAY = datetime.now(IST).date()
DATE_LABEL = TODAY.strftime("%d %B %Y")
MAX_FEED_ITEMS = 150
MAX_TELEGRAM_LENGTH = 3800
REQUEST_TIMEOUT = 25

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
log = logging.getLogger("daily-current-affairs")

# Keep RSS sources varied. A feed may be temporarily unavailable; failures are skipped.
RSS_FEEDS = [
    ("PIB", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1"),
    ("RBI", "https://www.rbi.org.in/pressreleases_rss.aspx"),
    ("The Hindu - National", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("The Hindu - Business", "https://www.thehindu.com/business/feeder/default.rss"),
    ("The Hindu - International", "https://www.thehindu.com/news/international/feeder/default.rss"),
    ("The Hindu - Science", "https://www.thehindu.com/sci-tech/feeder/default.rss"),
    ("The Hindu - Environment", "https://www.thehindu.com/sci-tech/energy-and-environment/feeder/default.rss"),
    ("Indian Express - India", "https://indianexpress.com/section/india/feed/"),
    ("Indian Express - World", "https://indianexpress.com/section/world/feed/"),
    ("Indian Express - Business", "https://indianexpress.com/section/business/feed/"),
    ("Indian Express - Explained", "https://indianexpress.com/section/explained/feed/"),
    ("Business Standard", "https://www.business-standard.com/rss/latest.rss"),
    ("Economic Times - Economy", "https://economictimes.indiatimes.com/news/economy/rssfeeds/13713316.cms"),
    ("Economic Times - Banking", "https://economictimes.indiatimes.com/industry/banking/finance/banking/rssfeeds/13358259.cms"),
    ("Economic Times - Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("Livemint - Economy", "https://www.livemint.com/rss/economy"),
    ("Livemint - Money", "https://www.livemint.com/rss/money"),
    ("PIB - English", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1"),
]

SECTION_NAMES = [
    "Banking & RBI",
    "Economy & Finance",
    "National Affairs & Government Schemes",
    "International Affairs",
    "Reports, Indexes & Rankings",
    "Appointments & Awards",
    "Defence, Science & Technology",
    "Environment & Important Days",
]

SECTION_EMOJI = {
    "Banking & RBI": "🏦",
    "Economy & Finance": "💰",
    "National Affairs & Government Schemes": "🇮🇳",
    "International Affairs": "🌍",
    "Reports, Indexes & Rankings": "📊",
    "Appointments & Awards": "👔",
    "Defence, Science & Technology": "🛡️",
    "Environment & Important Days": "🌱",
}


def clean_text(value):
    value = re.sub(r"<[^>]+>", " ", str(value or ""))
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def safe_html(value):
    return html.escape(str(value or ""), quote=True)


def telegram_api(method):
    return f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"


def send_telegram_message(text):
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID GitHub secret.")
    response = requests.post(
        telegram_api("sendMessage"),
        data={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
        timeout=REQUEST_TIMEOUT,
    )
    if not response.ok:
        raise RuntimeError(f"Telegram sendMessage failed: {response.status_code} {response.text[:500]}")
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram sendMessage error: {payload}")
    return payload


def send_document(path, caption):
    with open(path, "rb") as document:
        response = requests.post(
            telegram_api("sendDocument"),
            data={"chat_id": CHAT_ID, "caption": caption[:900]},
            files={"document": (os.path.basename(path), document)},
            timeout=60,
        )
    if not response.ok:
        raise RuntimeError(f"Telegram sendDocument failed: {response.status_code} {response.text[:500]}")
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram sendDocument error: {payload}")
    return payload


def entry_date(entry):
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=timezone.utc).astimezone(IST)
            except Exception:
                pass
    return None


def collect_news():
    items = []
    seen_links = set()
    seen_titles = set()
    headers = {"User-Agent": "DailyCurrentAffairsByPh/1.0 (exam-preparation news aggregator)"}
    cutoff = datetime.now(IST) - timedelta(days=4)

    for source_name, url in RSS_FEEDS:
        try:
            response = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            parsed = feedparser.parse(response.content)
            if not parsed.entries:
                log.warning("No RSS entries: %s", source_name)
                continue

            added_from_feed = 0
            for entry in parsed.entries:
                title = clean_text(entry.get("title", ""))
                link = str(entry.get("link", "")).strip()
                summary = clean_text(entry.get("summary", entry.get("description", "")))
                published = entry_date(entry)
                if not title or not link or not link.startswith(("http://", "https://")):
                    continue
                # Older entries are retained only when feed dates are unavailable.
                if published and published < cutoff:
                    continue

                title_key = re.sub(r"[^a-z0-9]+", "", title.lower())
                if link in seen_links or title_key in seen_titles:
                    continue
                seen_links.add(link)
                seen_titles.add(title_key)
                items.append({
                    "index": len(items) + 1,
                    "title": title[:350],
                    "summary": summary[:900],
                    "source": source_name,
                    "url": link,
                    "published": published.strftime("%Y-%m-%d %H:%M IST") if published else "Date not supplied by feed",
                })
                added_from_feed += 1
                if len(items) >= MAX_FEED_ITEMS:
                    break
            log.info("%s: added %s stories", source_name, added_from_feed)
        except Exception as exc:
            log.warning("Feed unavailable (%s): %s", source_name, str(exc)[:220])

        if len(items) >= MAX_FEED_ITEMS:
            break

    log.info("Collected %s unique RSS stories", len(items))
    return items


def build_ai_prompt(news):
    news_text = json.dumps(news, ensure_ascii=False)
    return f"""
You are an extremely careful current-affairs editor for Indian banking competitive exams:
SBI PO Mains and IBPS PO Mains.

DATE FOR THE BULLETIN: {DATE_LABEL}

Select the most important and exam-relevant stories ONLY from the supplied RSS records.
The records' title, summary, source and URL are the only allowed evidence. Never invent,
assume, extrapolate, or add facts that are not supported by the supplied records.
Do not use your prior knowledge to add changing facts, rates, dates, names, amounts or claims.
Never create a story that is not present in the supplied records.
Avoid duplicate or near-duplicate coverage of the same event. Prefer official sources and
reputable national business/news sources. Do not use trivial crime, celebrity gossip,
routine local incidents, opinion-only items, or low-value filler.

TARGET: 5 items in EACH of these 8 sections (40 items total), and up to 8 items per section
when there is enough genuinely important material. If the supplied records do not contain
enough suitable stories for a section, return fewer for that section. Quality and accuracy
are more important than reaching a quota. Never fabricate items to fill a section.
A story must be assigned to only one best-fit section.

Sections (use exact names):
{json.dumps(SECTION_NAMES, ensure_ascii=False)}

For each selected item:
- headline: concise, accurate headline based on source title
- what_happened: 1-2 short sentences supported by the source title/summary
- exam_points: 1-3 concise factual points supported by the source title/summary only
- source_index: integer "index" of exactly one supplied record; source URL will be taken from that record
- importance: "High" or "Very High"
- key_terms: optional short list of entities/terms already supported by the record

Output ONLY valid JSON in this exact structure:
{{
  "sections": [
    {{
      "name": "Banking & RBI",
      "items": [
        {{
          "headline": "...",
          "what_happened": "...",
          "exam_points": ["..."],
          "source_index": 1,
          "importance": "High",
          "key_terms": ["..."]
        }}
      ]
    }}
  ]
}}

Include all 8 section objects even if a section has zero items. Do not include markdown fences,
introductory text, a conclusion, a quiz, or a "current RBI rates" table unless the records
explicitly support it. Never create static GK, rates, or appointments from memory.

RSS RECORDS:
{news_text}
""".strip()


": {"type": "json_object"},
        },def call_openrouter(prompt):
    if not OPENROUTER_KEY:
        return None

    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {OPENROUTER_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/amplesoul2009-byte/daily-current-affairs-bot",
            "X-Title": "Daily Current Affairs By Ph",
        },
        json={
            "model": OPENROUTER_MODEL,
            "temperature": 0.1,
            "max_tokens": 12000,
            "messages": [
                {
                    "role": "system",
                    "content": "Return only valid JSON. Be conservative and source-grounded.",
                },
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
        },
        timeout=90,
    )

    if not response.ok:
        raise RuntimeError(
            f"OpenRouter HTTP {response.status_code}: {response.text[:400]}"
        )

    data = response.json()
    return data["choices"][0]["message"]["content"]


def call_groq(prompt):
    if not GROQ_KEY:
        return None

    response = requests.post(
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
                    "content": "Return only valid JSON. Be conservative and source-grounded.",
                },
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
        },
        timeout=90,
    )

    if not response.ok:
        raise RuntimeError(
            f"Groq HTTP {response.status_code}: {response.text[:400]}"
        )

    data = response.json()
    return data["choices"][0]["message"]["content"] (prompt):
    if not GROQ_KEY:
        return None
    response = requests.post(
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
                {"role": "system", "content": "Return only valid JSON. Be conservative and source-grounded."},
                {"role": "user", "content": prompt},
            ],
            "response_format
        timeout=90,
    )
    if not response.ok:
        raise RuntimeError(f"Groq HTTP {response.status_code}: {response.text[:400]}")
    data = response.json()
    return data["choices"][0]["message"]["content"]


def generate_ai_data(news):
    if not news:
        raise RuntimeError("No current RSS stories were collected. Check feed access.")
    prompt = build_ai_prompt(news)
    errors = []
    for provider, fn in (("OpenRouter", call_openrouter), ("Groq", call_groq)):
        try:
            raw = fn(prompt)
            if raw:
                data = json.loads(raw)
                log.info("Bulletin drafted successfully using %s", provider)
                return data
        except Exception as exc:
            errors.append(f"{provider}: {str(exc)[:250]}")
            log.warning("%s generation failed: %s", provider, str(exc)[:250])
    raise RuntimeError(
        "Could not generate bulletin. Check API keys/model availability. " + " | ".join(errors)
    )


def validate_bulletin(data, news):
    source_by_index = {int(item["index"]): item for item in news}
    output = []
    seen_sources = set()
    seen_headlines = set()
    raw_sections = data.get("sections", [])
    sections_by_name = {
        clean_text(section.get("name", "")): section
        for section in raw_sections if isinstance(section, dict)
    }

    for section_name in SECTION_NAMES:
        raw_section = sections_by_name.get(section_name, {})
        valid_items = []
        raw_items = raw_section.get("items", []) if isinstance(raw_section, dict) else []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            try:
                source_index = int(item.get("source_index"))
            except (TypeError, ValueError):
                continue
            source = source_by_index.get(source_index)
            if not source:
                continue

            headline = clean_text(item.get("headline", ""))[:280]
            what_happened = clean_text(item.get("what_happened", ""))[:900]
            exam_points = item.get("exam_points", [])
            if isinstance(exam_points, str):
                exam_points = [exam_points]
            if not isinstance(exam_points, list):
                exam_points = []
            exam_points = [clean_text(point)[:350] for point in exam_points if clean_text(point)][:3]

            source_key = source["url"].rstrip("/")
            headline_key = re.sub(r"[^a-z0-9]+", "", headline.lower())
            if not headline or not what_happened or not exam_points:
                continue
            if source_key in seen_sources or headline_key in seen_headlines:
                continue

            # Keep the original source title visible so users can cross-check the AI summary.
            valid_items.append({
                "section": section_name,
                "headline": headline,
                "what_happened": what_happened,
                "exam_points": exam_points,
                "importance": "Very High" if str(item.get("importance", "")).lower() == "very high" else "High",
                "source_title": source["title"],
                "source_name": source["source"],
                "source_url": source["url"],
                "published": source["published"],
                "key_terms": [
                    clean_text(term)[:80]
                    for term in (item.get("key_terms", []) if isinstance(item.get("key_terms", []), list) else [])
                    if clean_text(term)
                ][:5],
            })
            seen_sources.add(source_key)
            seen_headlines.add(headline_key)

        output.append({"name": section_name, "items": valid_items})

    total = sum(len(section["items"]) for section in output)
    log.info("Validated %s distinct items across %s sections", total, len(output))
    return output


def telegram_story(item, number):
    points = "\n".join(f"   • {safe_html(p)}" for p in item["exam_points"])
    source = f'<a href="{safe_html(item["source_url"])}">🔗 Original source</a>'
    return (
        f"<b>{number}. {safe_html(item['headline'])}</b>\n"
        f"📌 <b>What happened?</b>\n{safe_html(item['what_happened'])}\n"
        f"🎯 <b>Exam points:</b>\n{points}\n"
        f"{source}\n"
        "──────────────────"
    )


def build_telegram_messages(sections):
    header = (
        "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
        f"📅 <b>{safe_html(DATE_LABEL)}</b>\n"
        "🏦 <b>BANKING &amp; GA EXAM BULLETIN</b>\n"
        "🎯 SBI PO • IBPS PO Mains\n\n"
        "🏆 <b>HIGH-IMPORTANCE EXAM POINTS</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
    )
    all_blocks = []
    number = 0
    counts = {}
    for section in sections:
        counts[section["name"]] = len(section["items"])
        if not section["items"]:
            continue
        all_blocks.append(f"{SECTION_EMOJI[section['name']]} <b>{safe_html(section['name'].upper())}</b>")
        for item in section["items"]:
            number += 1
            all_blocks.append(telegram_story(item, number))
        all_blocks.append("")

    if number == 0:
        raise RuntimeError("AI did not return any valid news items. No bulletin was sent.")

    shortage = [f"{name}: {count}/5" for name, count in counts.items() if count < 5]
    footer = "\n🪷 <b>Created by Ph</b>"
    if shortage:
        footer += "\n\nℹ️ <i>Some sections have fewer than 5 suitable stories in the available feeds. No news was invented.</i>"
    messages = []
    current = header
    for block in all_blocks:
        candidate = current + block + "\n\n"
        if len(candidate) + len(footer) > MAX_TELEGRAM_LENGTH and current != header:
            messages.append(current.rstrip())
            current = (
                f"🪷 <b>DAILY CURRENT AFFAIRS BY PH</b> 🪷\n"
                f"📅 <b>{safe_html(DATE_LABEL)}</b> • Continued\n\n"
            )
            candidate = current + block + "\n\n"
        if len(candidate) + len(footer) > MAX_TELEGRAM_LENGTH:
            # Keep a long story safe; source link remains included.
            block = block[:1200]
            candidate = current + block + "\n\n"
        current = candidate

    if current.strip():
        messages.append(current.rstrip() + footer)
    return messages, counts


def rtf_escape(value):
    value = str(value or "")
    out = []
    for char in value:
        code = ord(char)
        if char == "\\":
            out.append(r"\\")
        elif char == "{":
            out.append(r"\{")
        elif char == "}":
            out.append(r"\}")
        elif char == "\n":
            out.append(r"\line ")
        elif code < 128:
            out.append(char)
        elif code <= 0xFFFF:
            signed = code if code <= 32767 else code - 65536
            out.append(r"\u" + str(signed) + "?")
        else:
            # RTF stores UTF-16 code units, so encode supplementary characters as a surrogate pair.
            value = code - 0x10000
            high = 0xD800 + (value >> 10)
            low = 0xDC00 + (value & 0x3FF)
            out.append(r"\u" + str(high - 65536) + "?")
            out.append(r"\u" + str(low - 65536) + "?")
    return "".join(out)


def rtf_link(label, url):
    # Standard RTF hyperlink field; URL is escaped for RTF field instructions.
    safe_url = str(url).replace("\\", "\\\\").replace('"', '\\"')
    return (
        r'{\field{\*\fldinst{HYPERLINK "' + safe_url + r'"}}'
        r'{\fldrslt{\ul\cf3 ' + rtf_escape(label) + r'}}}'
      )

def create_rtf(path, sections, counts):
    lines = [
        r"{\rtf1\ansi\deff0",
        r"{\fonttbl{\f0 Aptos;}{\f1 Arial;}}",
        r"{\colortbl;\red25\green55\blue109;\red0\green128\blue100;\red0\green102\blue204;\red90\green90\blue90;\red210\green90\blue20;}",
        r"\viewkind4\uc1\paperw11906\paperh16838\margl1000\margr1000\margt900\margb900",
        r"\f0\fs22\cf1\b\qc",
        rtf_escape("DAILY CURRENT AFFAIRS BY PH"),
        r"\line\fs28 " + rtf_escape(DATE_LABEL),
        r"\line\fs22 BANKING & GA EXAM BULLETIN",
        r"\line SBI PO • IBPS PO MAINS\par",
        r"\pard\qc\cf5\b " + rtf_escape("HIGH-IMPORTANCE EXAM POINTS ONLY") + r"\par",
        r"\pard\sa180\cf4 " + rtf_escape("Target: 5+ items per section when sufficient verified source material is available.") + r"\par",
        r"\pard\brdrb\brdrs\brdrw15\brdrcf1\sa200\par",
    ]
    story_no = 0
    for section in sections:
        if not section["items"]:
            continue
        lines.append(r"\pard\keepn\sb300\sa140\fs28\cf1\b " + rtf_escape(SECTION_EMOJI[section["name"]] + " " + section["name"].upper()) + r"\par")
        for item in section["items"]:
            story_no += 1
            lines.append(r"\pard\keepn\sb180\sa80\fs23\cf1\b " + rtf_escape(f"{story_no}. {item['headline']}") + r"\par")
            lines.append(r"\pard\sa60\fs21\cf4\b " + rtf_escape("WHAT HAPPENED? ") + r"\b0 " + rtf_escape(item["what_happened"]) + r"\par")
            lines.append(r"\pard\sa40\fs21\cf2\b " + rtf_escape("EXAM POINTS") + r"\par")
            for point in item["exam_points"]:
                lines.append(r"\pard\li360\fi-180\sa40\fs21\cf0 " + rtf_escape("• " + point) + r"\par")
            lines.append(r"\pard\sa80\fs20\cf4 " + rtf_escape("Source: " + item["source_name"] + " | ") + rtf_link("Open original source", item["source_url"]) + r"\par")
            lines.append(r"\pard\brdrb\brdrs\brdrw5\brdrcf4\sa120\par")
    lines.extend([
        r"\pard\qc\sb300\sa100\fs22\cf1\b " + rtf_escape("🪷 Created by Ph") + r"\par",
        r"\pard\qc\fs18\cf4 " + rtf_escape("Prepared for SBI PO and IBPS PO exam revision.") + r"\par",
        "}",
    ])
    with open(path, "w", encoding="ascii", errors="strict") as f:
        f.write("\n".join(lines))


def pdf_page(canvas, doc):
    canvas.saveState()
    width, height = A4
    canvas.setStrokeColor(colors.HexColor("#D8E2F0"))
    canvas.setLineWidth(0.6)
    canvas.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(18 * mm, 9 * mm, "Daily Current Affairs By Ph | SBI PO • IBPS PO")
    canvas.drawRightString(width - 18 * mm, 9 * mm, f"Page {doc.page}")
    canvas.restoreState()


def create_pdf(path, sections, counts):
    doc = SimpleDocTemplate(
        path,
        pagesize=A4,
        rightMargin=17 * mm,
        leftMargin=17 * mm,
        topMargin=17 * mm,
        bottomMargin=22 * mm,
        title=f"Daily Current Affairs By Ph - {DATE_LABEL}",
        author="Daily Current Affairs By Ph",
    )
    base = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "PH_Title", parent=base["Title"], fontName="Helvetica-Bold",
        fontSize=20, leading=25, alignment=TA_CENTER,
        textColor=colors.HexColor("#19376D"), spaceAfter=5,
    )
    subtitle_style = ParagraphStyle(
        "PH_Subtitle", parent=base["Normal"], fontName="Helvetica-Bold",
        fontSize=10, leading=14, alignment=TA_CENTER,
        textColor=colors.HexColor("#087F5B"), spaceAfter=4,
    )
    date_style = ParagraphStyle(
        "PH_Date", parent=base["Normal"], fontSize=10, leading=14,
        alignment=TA_CENTER, textColor=colors.HexColor("#475569"), spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "PH_Section", parent=base["Heading2"], fontName="Helvetica-Bold",
        fontSize=12, leading=16, textColor=colors.white,
        backColor=colors.HexColor("#19376D"), borderPadding=(7, 8, 7, 8),
        spaceBefore=12, spaceAfter=8, keepWithNext=True,
    )
    headline_style = ParagraphStyle(
        "PH_Headline", parent=base["Heading3"], fontName="Helvetica-Bold",
        fontSize=10.5, leading=14, textColor=colors.HexColor("#19376D"),
        spaceBefore=7, spaceAfter=4, keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "PH_Body", parent=base["BodyText"], fontName="Helvetica",
        fontSize=9, leading=13, textColor=colors.HexColor("#263238"),
        spaceAfter=5,
    )
    point_style = ParagraphStyle(
        "PH_Point", parent=body_style, leftIndent=12, firstLineIndent=-8,
        bulletIndent=0, spaceAfter=3,
    )
    source_style = ParagraphStyle(
        "PH_Source", parent=body_style, fontSize=8.5, leading=11,
        textColor=colors.HexColor("#0066CC"), spaceBefore=2, spaceAfter=8,
    )
    small_style = ParagraphStyle(
        "PH_Small", parent=body_style, fontSize=8, leading=11,
        textColor=colors.HexColor("#64748B"), alignment=TA_CENTER,
    )

    story = [
        Spacer(1, 5 * mm),
        Paragraph("DAILY CURRENT AFFAIRS BY PH", title_style),
        Paragraph("BANKING &amp; GA EXAM BULLETIN", subtitle_style),
        Paragraph(f"{xml_escape(DATE_LABEL)} &nbsp; | &nbsp; SBI PO • IBPS PO MAINS", date_style),
        HRFlowable(width="100%", thickness=1.4, color=colors.HexColor("#087F5B"), spaceAfter=10),
        Paragraph("<b>HIGH-IMPORTANCE EXAM POINTS ONLY</b>", subtitle_style),
        Paragraph(
            "Target: 5+ items per section when sufficient suitable source material is available. "
            "Every story links to its original source.",
            small_style,
        ),
        Spacer(1, 4 * mm),
    ]

    story_no = 0
    for section in sections:
        if not section["items"]:
            continue
        story.append(Paragraph(
            f"{xml_escape(section['name'].upper())}",
            section_style,
        ))
        for item in section["items"]:
            story_no += 1
            parts = [
                Paragraph(f"{story_no}. {xml_escape(item['headline'])}", headline_style),
                Paragraph("<b>WHAT HAPPENED?</b> " + xml_escape(item["what_happened"]), body_style),
                Paragraph("<b>EXAM POINTS</b>", body_style),
            ]
            for point in item["exam_points"]:
                parts.append(Paragraph("• " + xml_escape(point), point_style))
            url = html.escape(item["source_url"], quote=True)
            source_label = xml_escape(item["source_name"])
            parts.append(Paragraph(
                f"<b>ORIGINAL SOURCE:</b> <link href=\"{url}\" color=\"#0066CC\">{source_label} — Open report</link>",
                source_style,
            ))
            story.append(KeepTogether(parts))
            story.append(HRFlowable(width="100%", thickness=0.35, color=colors.HexColor("#D8E2F0"), spaceAfter=4))

    story.extend([
        Spacer(1, 5 * mm),
        Paragraph("Created by Ph", subtitle_style),
        Paragraph("Prepared for SBI PO and IBPS PO exam revision.", small_style),
    ])
    doc.build(story, onFirstPage=pdf_page, onLaterPages=pdf_page)


def main():
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in GitHub Actions secrets.")
    if not OPENROUTER_KEY and not GROQ_KEY:
        raise RuntimeError("Set at least one AI key: OPENROUTER_API_KEY or GROQ_API_KEY.")

    news = collect_news()
    if not news:
        raise RuntimeError("No RSS news collected. No bulletin was sent.")
    ai_data = generate_ai_data(news)
    sections = validate_bulletin(ai_data, news)
    total = sum(len(section["items"]) for section in sections)
    if total == 0:
        raise RuntimeError("No valid stories survived validation. No bulletin was sent.")

    messages, counts = build_telegram_messages(sections)
    for message in messages:
        send_telegram_message(message)

    date_file = TODAY.strftime("%d-%m-%Y")
    with tempfile.TemporaryDirectory() as temp_dir:
        rtf_path = os.path.join(temp_dir, f"Daily_Banking_Bulletin_{date_file}.rtf")
        pdf_path = os.path.join(temp_dir, f"Daily_Banking_Bulletin_{date_file}.pdf")
        create_rtf(rtf_path, sections, counts)
        create_pdf(pdf_path, sections, counts)

        send_document(rtf_path, f"📝 Daily Banking Exam Bulletin — {DATE_LABEL} (RTF)")
        send_document(pdf_path, f"📘 Daily Banking Exam Bulletin — {DATE_LABEL} (PDF)")

    log.info("Finished. Published %s items across %s sections.", total, len(sections))
    for section in sections:
        log.info("%s: %s items", section["name"], len(section["items"]))


if __name__ == "__main__":
    main()
      
      
