DAILY CURRENT AFFAIRS BY PH â€” COMPLETE UPDATE PACKAGE
======================================================

PACKAGE CONTENTS
- bot.py: scheduled news collection, AI-assisted source-grounded summaries,
  Telegram publication, image handling, detailed RTF + PDF study notes,
  daily archive JSON, quiz draft generation and creator approval buttons.
- admin_bot.py: always-on Telegram command service, quiz approval callback
  handler, archive commands, and group-access approval controls.
- .github/workflows/daily.yml: daily GitHub Actions workflow and archive persistence.
- requirements.txt: Python dependencies.

IMPORTANT ARCHITECTURE
----------------------
Use ONE long-polling service for Telegram getUpdates: admin_bot.py.
The GitHub Actions job runs bot.py on schedule, sends news and study files,
writes archives/, and exits. It no longer waits/polls for quiz approval.
The always-on admin_bot.py process handles the approval button and sends quiz
polls after creator approval.

1) GITHUB REPOSITORY
--------------------
Repository: amplesoul2009-byte/daily-current-affairs-bot

Upload/replace these files in the repository:
- bot.py
- admin_bot.py
- requirements.txt
- .github/workflows/daily.yml

Keep other project files unless instructed otherwise. Ensure the workflow
is on the main branch (the workflow checks out main).

2) GITHUB ACTIONS SECRETS
-------------------------
Settings -> Secrets and variables -> Actions -> Repository secrets:

Required:
- TELEGRAM_BOT_TOKEN = the bot token from BotFather
- TELEGRAM_CHAT_ID = the target Telegram channel/group chat ID
- TELEGRAM_ADMIN_ID = the creator's numeric Telegram user ID

At least one text-model key is needed:
- GEMINI_API_KEY
- GROQ_API_KEY
- OPENROUTER_API_KEY

Optional repository variables:
- GEMINI_MODEL (default gemini-2.5-flash)
- GROQ_MODEL (default llama-3.3-70b-versatile)
- OPENROUTER_MODEL (default openai/gpt-4o-mini)

Optional image-generation secrets/variables:
- IMAGE_API_URL
- IMAGE_API_KEY
- IMAGE_MODEL

The image-generation endpoint must support the request format used in bot.py.
If no image endpoint is configured, the bot uses images available in source feeds.
Missing images do not stop news publishing.

3) DEPLOY admin_bot.py ON AN ALWAYS-ON HOST
-------------------------------------------
Run admin_bot.py as a persistent worker/service, not as a scheduled GitHub Action.
Set these environment variables on the host:
- TELEGRAM_BOT_TOKEN
- TELEGRAM_ADMIN_ID
- TELEGRAM_CHAT_ID
- GITHUB_REPOSITORY=amplesoul2009-byte/daily-current-affairs-bot
- GITHUB_BRANCH=main
- BOT_DATA_DIR=data

Persist the data/ directory on the host. It stores approved/pending group requests
and processed quiz digests. If the repository is private, provide a GitHub token
with read access as GITHUB_TOKEN and adjust raw archive fetching to use the
GitHub Contents API if raw URLs do not authenticate in your host environment.

Only admin_bot.py should call getUpdates. Do not run another polling bot process
with the same token. The scheduled bot.py sends the private quiz draft with
approval buttons; admin_bot.py processes the button.

4) GROUP ACCESS
---------------
- A real group admin sends /request_access in the group.
- The creator receives a request containing the group ID.
- Creator runs /approve_group CHAT_ID in a private chat with the bot.
- Creator can revoke with /revoke CHAT_ID and list groups with /groups.
- /pending lists pending access requests.

The service verifies the requester is a Telegram group administrator. The owner ID
must be set correctly. The service's data/ folder must be persistent.

5) COMMANDS
-----------
/start, /help, /status, /myid
/today
/banking
/economy
/national
/international
/insurance
/weekly
/monthly
/notes
/quiz
/request_access
/pending       (creator)
/approve_group CHAT_ID  (creator)
/revoke CHAT_ID         (creator)
/groups                 (creator)

Commands retrieve published archives from the public GitHub raw archive path.
The /notes command links to the archived PDF for the current date.

6) DAILY WORKFLOW
-----------------
The scheduled workflow runs at 01:30 UTC (07:00 India time).
It collects feeds, creates the source-linked bulletin, publishes Telegram news,
generates an editable RTF and a printable PDF, saves a JSON archive, and writes
a pending quiz. The workflow commits archives/ back to main so future runs can
build weekly/monthly compilations and commands can retrieve earlier dates.

7) TESTING CHECKLIST
--------------------
- Run Actions -> Daily Current Affairs -> Run workflow.
- Confirm Actions finishes successfully.
- Confirm Telegram receives news posts, an RTF file, and a PDF file.
- Confirm archives/YYYY-MM-DD.json, archives/Daily_Current_Affairs_YYYY-MM-DD.rtf,
  archives/Daily_Current_Affairs_YYYY-MM-DD.pdf and archives/pending_quiz.json
  are committed.
- Confirm admin_bot.py is running and responds to /start and /status.
- Approve a quiz from the creator's private chat and verify quiz polls appear.
- Test /today, /weekly, /monthly and group /request_access.
- Verify source URLs are original links and that repeated stories are removed.

LIMITATIONS / HONESTY
---------------------
- Feed availability varies; the bot should publish fewer stories rather than
  fabricate content to fill a quota.
- Detailed summaries are limited by what is present in feed/article content.
  Verify important rates, rankings, eligibility and dates against the source.
- Source images are only available when the feed exposes an image URL; AI
  illustrations require an explicitly configured compatible image endpoint.
- The command service uses a persistent local data/ directory for access state.
  Keep that storage between host restarts.
- A scheduled job cannot guarantee a fixed number of high-quality stories when
  the source feeds do not contain enough reliable exam-relevant material.