#!/usr/bin/env python3
"""Persistent command/access/quiz-approval service for Daily Current Affairs By Ph.

Run this as the always-on service on FadeHost or another persistent host.
The scheduled GitHub Actions job only generates/publishes content and does not
poll getUpdates, so this service is the single long-polling process.
"""
import os, json, time, logging, hashlib
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
OWNER_ID = str(os.getenv("TELEGRAM_ADMIN_ID", "")).strip()
CHANNEL_ID = str(os.getenv("TELEGRAM_CHAT_ID", "")).strip()
REPO = os.getenv("GITHUB_REPOSITORY", "amplesoul2009-byte/daily-current-affairs-bot").strip()
BRANCH = os.getenv("GITHUB_BRANCH", "main").strip()
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
DATA_DIR = Path(os.getenv("BOT_DATA_DIR", "data"))
STATE_FILE = DATA_DIR / "admin_state.json"
TZ = ZoneInfo("Asia/Kolkata")
API = f"https://api.telegram.org/bot{TOKEN}"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}"
session = requests.Session()
session.headers.update({"User-Agent": "DailyCurrentAffairsByPh/1.0"})
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

def load_state():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                return state
        except Exception:
            pass
    return {"pending_groups": {}, "approved_groups": [], "revoked_groups": [], "approved_quiz_digests": []}

def save_state(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(STATE_FILE)

STATE = load_state()

def api(method, payload=None, timeout=35):
    r = session.post(f"{API}/{method}", data=payload or {}, timeout=timeout)
    r.raise_for_status()
    obj = r.json()
    if not obj.get("ok"):
        raise RuntimeError(obj.get("description", "Telegram API error"))
    return obj.get("result")

def send(chat_id, text, markup=None):
    data = {"chat_id": str(chat_id), "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if markup:
        data["reply_markup"] = json.dumps(markup, ensure_ascii=False)
    return api("sendMessage", data)

def answer_callback(callback_id, text=""):
    try:
        api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180]})
    except Exception as e:
        logging.warning("Callback acknowledgement failed: %s", e)

def fetch_json(relative_path, retries=1):
    url = f"{RAW_BASE}/{relative_path.lstrip('/')}"
    headers = {}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
        # private repos should use GitHub Contents API, but raw access often works with token.
    for attempt in range(retries + 1):
        try:
            r = session.get(url, headers=headers, timeout=20)
            if r.status_code == 200:
                return r.json()
            if r.status_code not in (404, 502, 503):
                logging.warning("Archive fetch returned HTTP %s for %s", r.status_code, relative_path)
        except Exception as e:
            logging.warning("Archive fetch error: %s", e)
        if attempt < retries:
            time.sleep(2 + attempt * 2)
    return None

def archive_for(day):
    return fetch_json(f"archives/{day.strftime('%Y-%m-%d')}.json", retries=1)

def approved_group(chat_id):
    return str(chat_id) == str(CHANNEL_ID) or str(chat_id) in set(map(str, STATE.get("approved_groups", [])))

def user_is_owner(user_id):
    return str(user_id) == OWNER_ID and bool(OWNER_ID)

def user_is_group_admin(chat_id, user_id):
    try:
        member = api("getChatMember", {"chat_id": str(chat_id), "user_id": str(user_id)})
        return member.get("status") in ("administrator", "creator")
    except Exception:
        return False

def format_story(story, index):
    import html
    title = html.escape(str(story.get("headline", "Untitled")))
    summary = html.escape(str(story.get("summary") or story.get("what_happened") or ""))
    points = story.get("exam_points") or []
    out = [f"<b>{index}. {title}</b>", summary]
    if points:
        out.append("<b>🎯 Exam Points</b>")
        out.extend("• " + html.escape(str(p)) for p in points[:4])
    url = str(story.get("url") or "")
    if url.startswith(("https://", "http://")):
        out.append('🔗 <a href="' + html.escape(url, quote=True) + '">Original source — Read More</a>')
    return "\n".join(x for x in out if x)

def send_daily(chat_id, section_filter=None):
    day = datetime.now(TZ).date()
    data = archive_for(day)
    if not data:
        # Scheduled content may be archived with UTC/local date boundary; try yesterday.
        data = archive_for(day - timedelta(days=1))
    if not data:
        send(chat_id, "Today's archive is not available yet. Please try again after the daily publication.")
        return
    sections = data.get("sections", [])
    if section_filter:
        sections = [s for s in sections if section_filter.lower() in str(s.get("name", "")).lower()]
    sent = 0
    for sec in sections:
        stories = sec.get("stories", [])
        if not stories:
            continue
        batch = [f"📚 {sec.get('name', 'Current Affairs')}"]
        for i, story in enumerate(stories, 1):
            block = format_story(story, i)
            candidate = "\n\n".join(batch + [block])
            if len(candidate) > 3600 and len(batch) > 1:
                send(chat_id, "\n\n".join(batch))
                time.sleep(0.25)
                batch = [f"📚 {sec.get('name', 'Current Affairs')} (continued)", block]
            else:
                batch.append(block)
            sent += 1
        if len(batch) > 1:
            send(chat_id, "\n\n".join(batch))
            time.sleep(0.25)
    if sent == 0:
        send(chat_id, "No archived stories were found for that section.")
    else:
        send(chat_id, f"🪷 Daily Current Affairs By Ph\nStories sent: {sent}\nCreated by Ph")

def send_period(chat_id, days, label):
    today = datetime.now(TZ).date()
    found = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        data = archive_for(d)
        if data:
            found.append((d, data))
    if not found:
        send(chat_id, f"No saved archives are available for {label} yet.")
        return
    grouped = {}
    seen = set()
    for d, data in found:
        for sec in data.get("sections", []):
            for story in sec.get("stories", []):
                key = str(story.get("url") or story.get("headline", "")).rstrip("/").lower()
                if not key or key in seen:
                    continue
                seen.add(key)
                grouped.setdefault(sec.get("name", "Other"), []).append((d, story))
    send(chat_id, f"🪷 <b>{label}</b>\nDays with saved archives: {len(found)}\nUnique stories: {len(seen)}")
    for section, entries in grouped.items():
        chunks = [f"📚 {section}"]
        for d, item in entries:
            text = f"📅 {d:%d %b}\n" + format_story(item, len(chunks))
            if len("\n\n".join(chunks + [text])) > 3500 and len(chunks) > 1:
                send(chat_id, "\n\n".join(chunks))
                chunks = [f"📚 {section} (continued)", text]
            else:
                chunks.append(text)
        if len(chunks) > 1:
            send(chat_id, "\n\n".join(chunks))
        time.sleep(0.25)

def send_quiz_polls(chat_id, quiz):
    count = 0
    send(chat_id, "🪷 APPROVED CURRENT-AFFAIRS QUIZ\n🎯 SBI PO • IBPS PO • RRB PO")
    for i, q in enumerate(quiz, 1):
        options = q.get("options", [])
        correct = q.get("correct_option_id")
        if len(options) != 4 or not isinstance(correct, int) or not 0 <= correct <= 3:
            continue
        explanation = str(q.get("explanation", ""))[:140]
        url = q.get("url", "")
        if url:
            explanation = (explanation + "\nSource: " + str(url))[:190]
        try:
            api("sendPoll", {
                "chat_id": str(chat_id),
                "question": f"Q{i}. {q.get('question', '')}"[:300],
                "options": json.dumps(options, ensure_ascii=False),
                "type": "quiz",
                "is_anonymous": "true",
                "correct_option_id": str(correct),
                "explanation": explanation,
                "allows_multiple_answers": "false"
            })
            count += 1
            time.sleep(1.0)
        except Exception as e:
            logging.error("Poll %s failed: %s", i, e)
    send(chat_id, f"Quiz publishing finished: {count}/{len(quiz)} polls.\nCreated by Ph")

def handle_callback(cb):
    data = str(cb.get("data", ""))
    user = cb.get("from", {})
    uid = str(user.get("id", ""))
    mid = cb.get("message", {}).get("message_id")
    chat = cb.get("message", {}).get("chat", {})
    if not user_is_owner(uid):
        answer_callback(cb.get("id"), "Only the creator can approve.")
        return
    if data.startswith(("approve:", "reject:")):
        action, digest = data.split(":", 1)
        pending = fetch_json("archives/pending_quiz.json", retries=8)
        if not pending or pending.get("digest") != digest:
            answer_callback(cb.get("id"), "Pending quiz not found yet; retry shortly.")
            return
        if digest in STATE.get("approved_quiz_digests", []):
            answer_callback(cb.get("id"), "This quiz has already been processed.")
            return
        if action == "reject":
            STATE.setdefault("approved_quiz_digests", []).append(digest)
            save_state(STATE)
            answer_callback(cb.get("id"), "Quiz rejected.")
            send(OWNER_ID, "❌ Quiz rejected. It will not be published.")
            return
        quiz = pending.get("quiz", [])
        if not quiz:
            answer_callback(cb.get("id"), "Quiz has no valid questions.")
            return
        STATE.setdefault("approved_quiz_digests", []).append(digest)
        save_state(STATE)
        answer_callback(cb.get("id"), "Approved. Publishing quiz polls.")
        send_quiz_polls(CHANNEL_ID, quiz)
        if mid:
            try:
                api("editMessageReplyMarkup", {"chat_id": str(chat.get("id")), "message_id": str(mid), "reply_markup": json.dumps({"inline_keyboard": []})})
            except Exception:
                pass
        return
    answer_callback(cb.get("id"), "Unsupported action.")

def request_group_access(message, chat):
    user = message.get("from", {})
    uid = str(user.get("id", ""))
    chat_id = str(chat.get("id", ""))
    title = chat.get("title", "Untitled group")
    if chat.get("type") not in ("group", "supergroup"):
        send(chat_id, "Run /request_access inside the Telegram group you want approved.")
        return
    if not user_is_group_admin(chat_id, uid):
        send(chat_id, "Only a real group administrator can request bot access.")
        return
    if approved_group(chat_id):
        send(chat_id, "✅ This group already has approved access.")
        return
    STATE.setdefault("pending_groups", {})[chat_id] = {"title": title, "requested_by": uid, "requested_at": datetime.now(TZ).isoformat()}
    save_state(STATE)
    send(chat_id, "🔐 Access request submitted. The creator must approve this group.")
    if OWNER_ID:
        send(OWNER_ID, f"🔐 <b>New group access request</b>\nGroup: {title}\nChat ID: <code>{chat_id}</code>\nRequested by user ID: {uid}\n\nApprove with:\n/approve_group {chat_id}")

def handle_message(message):
    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
    user = message.get("from", {})
    uid = str(user.get("id", ""))
    text = str(message.get("text", "")).strip()
    if not text.startswith("/"):
        return
    command = text.split()[0].split("@")[0].lower()
    args = text.split()[1:]
    private = chat.get("type") == "private"
    if command in ("/start", "/help"):
        send(chat_id,
            "🪷 <b>DAILY CURRENT AFFAIRS BY PH</b>\n"
            "🎯 SBI PO • IBPS PO • RRB PO • Insurance Exams\n\n"
            "/today — Today's archived current affairs\n"
            "/banking — Banking & RBI\n/economy — Economy & Finance\n"
            "/national — National affairs & schemes\n/international — International affairs\n"
            "/insurance — Insurance-related stories\n/weekly — Last 7 days\n/monthly — Last 30 days\n"
            "/notes — Latest study notes status\n/myid — Your Telegram ID\n/status — Bot status\n"
            "/request_access — Request group access (group admins only)\n\n"
            "Only the creator can approve group access and quiz publication.")
    elif command == "/myid":
        send(chat_id, f"Your Telegram ID: <code>{uid}</code>")
    elif command == "/status":
        send(chat_id, f"🟢 Command service online\nRepository: {REPO}\nArchive source: GitHub main\nCreated by Ph")
    elif command in ("/today", "/newstoday"):
        if not private and not approved_group(chat_id):
            send(chat_id, "🔒 This group has not been approved. A group admin can use /request_access.")
        else:
            send_daily(chat_id)
    elif command == "/banking":
        if private or approved_group(chat_id): send_daily(chat_id, "Banking")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/economy":
        if private or approved_group(chat_id): send_daily(chat_id, "Economy")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/national":
        if private or approved_group(chat_id): send_daily(chat_id, "National")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/international":
        if private or approved_group(chat_id): send_daily(chat_id, "International")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/insurance":
        if private or approved_group(chat_id): send_daily(chat_id, "Insurance")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/weekly":
        if private or approved_group(chat_id): send_period(chat_id, 7, "Weekly Current Affairs")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/monthly":
        if private or approved_group(chat_id): send_period(chat_id, 30, "Monthly Current Affairs")
        else: send(chat_id, "🔒 This group has not been approved.")
    elif command == "/notes":
        day = datetime.now(TZ).date()
        rel = f"archives/Daily_Current_Affairs_{day:%Y-%m-%d}.pdf"
        url = f"{RAW_BASE}/{rel}"
        r = session.get(url, timeout=15)
        if r.status_code == 200:
            send(chat_id, "📘 Latest PDF notes:\n" + url)
        else:
            send(chat_id, "The latest PDF notes are not available in the archive yet. Try again after publication.")
    elif command == "/request_access":
        request_group_access(message, chat)
    elif command == "/pending":
        if not user_is_owner(uid):
            send(chat_id, "Only the creator can view pending requests.")
        else:
            pending = STATE.get("pending_groups", {})
            if not pending: send(chat_id, "No pending group access requests.")
            else:
                send(chat_id, "Pending groups:\n" + "\n".join(f"{v.get('title')} — {k}" for k,v in pending.items()))
    elif command == "/approve_group":
        if not user_is_owner(uid):
            send(chat_id, "Only the creator can approve groups.")
        elif not args:
            send(chat_id, "Usage: /approve_group CHAT_ID")
        else:
            gid = str(args[0])
            pending = STATE.get("pending_groups", {})
            req = pending.pop(gid, None)
            if not req:
                send(chat_id, "No pending request for that chat ID.")
            else:
                STATE.setdefault("approved_groups", []).append(gid)
                STATE["approved_groups"] = list(dict.fromkeys(map(str, STATE["approved_groups"])))
                save_state(STATE)
                send(chat_id, f"✅ Approved group: {req.get('title')} ({gid})")
                try: send(gid, "✅ This group has been approved for Daily Current Affairs By Ph.")
                except Exception: pass
    elif command == "/revoke":
        if not user_is_owner(uid): send(chat_id, "Only the creator can revoke access.")
        elif not args: send(chat_id, "Usage: /revoke CHAT_ID")
        else:
            gid = str(args[0])
            STATE["approved_groups"] = [x for x in map(str, STATE.get("approved_groups", [])) if x != gid]
            STATE.setdefault("revoked_groups", []).append(gid)
            save_state(STATE)
            send(chat_id, f"Access revoked for {gid}.")
    elif command == "/groups":
        if not user_is_owner(uid): send(chat_id, "Only the creator can view approved groups.")
        else:
            send(chat_id, "Approved groups:\n" + ("\n".join(map(str, STATE.get("approved_groups", []))) or "None"))
    elif command == "/quiz":
        pending = fetch_json("archives/pending_quiz.json", retries=2)
        if not pending or not pending.get("quiz"):
            send(chat_id, "No pending quiz is available.")
        elif not user_is_owner(uid):
            send(chat_id, "Only the creator can review or publish the quiz.")
        else:
            quiz = pending["quiz"][:10]
            send(chat_id, "Pending quiz: " + str(len(quiz)) + " questions.\nUse the approval buttons in the private draft message, or wait for the next draft.")
    else:
        send(chat_id, "Unknown command. Use /help.")

def main():
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is required.")
    if not OWNER_ID:
        logging.warning("TELEGRAM_ADMIN_ID is empty; owner-only controls are disabled.")
    # Remove any stale webhook; this service is using long polling.
    try:
        api("deleteWebhook", {"drop_pending_updates": "false"})
    except Exception as e:
        logging.warning("Could not delete webhook: %s", e)
    offset = None
    logging.info("Daily Current Affairs By Ph command service started.")
    while True:
        try:
            params = {"timeout": 25}
            if offset is not None:
                params["offset"] = offset
            updates = api("getUpdates", params, timeout=35) or []
            for update in updates:
                offset = update["update_id"] + 1
                if update.get("callback_query"):
                    handle_callback(update["callback_query"])
                elif update.get("message"):
                    handle_message(update["message"])
        except KeyboardInterrupt:
            break
        except Exception:
            logging.exception("Polling error; retrying in 5 seconds.")
            time.sleep(5)

if __name__ == "__main__":
    main()
