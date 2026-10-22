Daily Current Affairs By Ph — updated bot package
This package implements the three agreed targets:

Telegram news messages — numbered headline, concise explanation, exam points, original source link.
RTF study notes — detailed notes with a compact visual for every story. A relevant image from the source is preferred; if unavailable, a small headline-based visual card is embedded instead of an unrelated image.
Interactive Telegram quiz polls — 25–35 verified questions when supported by source material, four options, shuffled answer content with the correct index updated, 15-second poll, explanation, answer tracking, and separate group leaderboards.
The daily news target is 30–40 stories when enough qualifying source material is available. The generator must not invent stories or facts to reach the target. RTF notes are generated for daily and monthly periods only; there is no weekly RTF command.

Files
generator.py — collection, source-grounded generation and validation, Telegram formatting, RTF generation, option shuffling, poll publishing, answer tracking and leaderboard calculations.
admin_bot.py — private owner-only /generate → /preview → /approve workflow, rejection, and archives.
public_runtime.py — public archive/category commands, quiz-poll commands, poll-answer listener and final leaderboard scheduler. It runs with the publishing bot token.
requirements.txt — Python dependencies.
test_quiz_config.py and test_requirements.py — offline checks; they do not publish anything to Telegram.
Environment variables
Required:

TELEGRAM_BOT_TOKEN — token for the admin/control bot.
TELEGRAM_ADMIN_ID — owner's numeric Telegram user ID.
MAIN_BOT_TOKEN — token for the publishing/public bot. It must be different from TELEGRAM_BOT_TOKEN.
TELEGRAM_CHAT_ID — target channel/group for the daily news bulletin and RTF document.
At least one of GEMINI_API_KEY or GROQ_API_KEY.
For independent group quiz polls and group-specific scoreboards, configure:

APPROVED_GROUP_IDS — optional comma-separated group IDs already approved by the owner, for example -1001111111111,-1002222222222,-1003333333333.
Groups can also request access in Telegram with /request_access. The request is accepted only from a verified group administrator/creator; the bot must be an administrator in the group to verify membership. The owner reviews /pending_groups, then uses /approve_group <chat_id> or /revoke_group <chat_id>. /groups lists the current group access state. These controls are stored in the persistent score database.

Optional:

ARCHIVE_DIR — defaults to data/archive.
DRAFT_FILE — defaults to data/current_draft.json.
QUIZ_SCORE_DB — defaults to data/quiz_scores.sqlite3.
GEMINI_MODEL, GROQ_MODEL, MAX_AGE_DAYS.
Never put API keys or Telegram tokens in source code or commit them to GitHub. Set them as host secrets/environment variables.

Run
Copy the package files into the same project folder in your repository/host.
Install dependencies: python -m pip install -r requirements.txt.
Configure the environment variables above.
Run python admin_bot.py on an always-on host with persistent storage.
In the private admin bot, use /status, /generate, /preview, and inspect the full draft. Use /approve only after reviewing quality; use /reject to discard it.
The admin bot starts the public/publishing bot update listener in a separate thread. Only one running process may poll updates for MAIN_BOT_TOKEN. Do not run another polling process or an old scheduled bot with that same publishing token. The admin token and publishing token must remain separate.

The bot must be a member of every configured group and have permission to post polls/messages. Non-anonymous polls are required to track identifiable participant answers. If a deployment platform sleeps/restarts or its filesystem is ephemeral, poll-answer tracking and archives may be interrupted/lost; use an always-on host with persistent storage.

Commands
News/archive
/today
/yesterday
/news YYYY-MM-DD
/archive or /archive YYYY-MM-DD
/banking, /economy, /insurance, /sebi, /nabard, /national, /international, /reports, /appointments, /defence, /environment
Interactive quiz polls
/quiz or /quiz YYYY-MM-DD — new interactive polls from the archived day's validated quiz.
/quiz_weekly — polls from the last seven days of archived quiz questions.
/quiz_monthly — polls from the current month's archived quiz questions.
Period quiz commands publish polls only in the group where the command is run. The owner-approved daily quiz is sent to the configured APPROVED_GROUP_IDS groups.

Group-specific leaderboards
/leaderboard or /leaderboard_daily
/leaderboard_weekly
/leaderboard_monthly
The final leaderboard for each quiz run is automatically posted separately in each group after the polls close. A weekly leaderboard is also posted on Sunday after a quiz closes, and a monthly leaderboard on the last calendar day of the month after a quiz closes. Commands can retrieve current period standings at any time.

Scores depend on Telegram delivering identifiable PollAnswer updates to the publishing bot. Anonymous polls cannot provide individual leaderboards.

RTF notes
/notes_daily or /notes_daily YYYY-MM-DD
/monthly_notes or /monthly_notes YYYY-MM
No weekly RTF notes are generated.

Checks
Run:

python -m py_compile admin_bot.py generator.py public_runtime.py test_quiz_config.py test_requirements.py
python test_quiz_config.py
python test_requirements.py
These are offline syntax and logic tests only. They do not verify live feed availability, API keys, Telegram permissions, a live poll, or delivery to real groups. Run a private end-to-end test before enabling the bot in production.