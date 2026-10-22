# Daily Current Affairs By Ph — repaired project

## Included files
- `generator.py` — source collection, AI generation, validation, RTF, Telegram publishing, quiz polls and scoring.
- `public_runtime.py` — public commands, archive retrieval, group access, quiz commands, notes and leaderboard scheduler.
- `admin_bot.py` — private owner approval dashboard and workflow.
- `requirements.txt` — Python dependencies.
- `.env.example` — environment-variable template; copy it to `.env` and fill in your own values.
- `test_fixes.py` — offline smoke tests.

## Main fixes
1. The admin bot now uses a fixed approval gate: **at least 30 valid source-linked stories AND at least 60 valid MCQs**. It no longer requires quiz count to equal stories + 5.
2. Under-minimum drafts can be generated and privately previewed, but approval is blocked until both thresholds are met. Strict validation remains available by default for other callers.
3. Approval revalidates the stored draft and checks publishing configuration and approved quiz groups before sending any bulletin content.
4. Admin controls now require the configured owner to use the private chat, preventing accidental draft leakage in group chats.
5. Publishing/admin tokens are checked to ensure they are separate.
6. The draft state is written atomically; failed/partial publishing is marked so the bot will not blindly retry and duplicate content.
7. Archive retrieval validates date strings and closes the RTF file handle correctly.
8. The public runtime prevents duplicate polling threads within a process and handles malformed archive content defensively.
9. Daily quiz generation targets 70 MCQs (hard minimum 60, maximum 80); weekly/monthly quiz commands retain their 35-question minimum.
10. Leaderboard scoring is +1 correct, −0.25 incorrect, 0 unanswered, with net score as the primary ranking value.
11. RTF output uses an atomic write and a corrected footer destination.

## Install and run
1. Install dependencies: `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and configure your environment variables in your host's secret/environment settings. The application does not automatically load `.env` unless you add a dotenv loader.
3. Keep `TELEGRAM_BOT_TOKEN` (private admin bot) separate from `MAIN_BOT_TOKEN` (public publishing bot).
4. Configure `TELEGRAM_ADMIN_ID`, `TELEGRAM_CHAT_ID`, at least one AI key, and approved quiz groups.
5. Run `python admin_bot.py`. It starts the admin bot and the public bot in a separate thread.
6. Keep only one process running for each Telegram bot token.

## Validation notes
Python syntax checks and offline smoke tests were run in the provided environment. Live Telegram delivery and live AI-provider generation have not been verified because they require your own credentials and Telegram configuration. Install `python-telegram-bot` from `requirements.txt` before running the bot.

## Important publication behavior
The admin flow can retain an incomplete draft for private review, but `/approve` will not publish it until both minimums are met. If Telegram returns an error after some messages were sent, the workflow is marked `publishing_failed_check_channel`; inspect the channel and archive before manual recovery to avoid duplicate posts.


## Daily SSC + UPSC + Banking coverage update

- The bulletin taxonomy now has 21 categories spanning banking, economy, national affairs, international affairs, polity, environment, science/defence, reports/data, appointments/awards, sports, health/education, business, geography, social issues, transport, and culture/heritage.
- Stories and MCQs can carry `SSC`, `UPSC`, and/or `BANKING` exam tags.
- The daily quiz hard minimum is 60 validated MCQs, default target is 70, and maximum is 80. Questions must be supported by the included source-linked stories; the bot must not invent questions to meet the target.
- Publication still requires at least 30 validated source-linked stories and 60 validated MCQs. The admin bot keeps manual approval before publishing.
- `.env.example` includes `MIN_PUBLISH_QUIZ_QUESTIONS=60`, `QUIZ_TARGET_QUESTIONS=70`, and `MAX_PUBLISH_QUIZ_QUESTIONS=80`.
