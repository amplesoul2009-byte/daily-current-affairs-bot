DAILY CURRENT AFFAIRS BY PH — VALIDATED PACKAGE

FILES
- admin_bot.py: private owner-only control bot. Commands: /start, /help, /admin, /status, /generate, /preview, /approve, /reject.
- generator.py: RSS collection, source-linked story generation/validation, Telegram message delivery, RTF creation, quiz polls.
- bot.py: retained full legacy code for reference, but its main entry point is a safety stop. Do NOT use it to publish.
- requirements.txt: dependencies.
- .github/workflows/daily.yml: scheduled syntax/integration check only. It DOES NOT generate or publish news.

REQUIRED ENVIRONMENT VARIABLES ON AN ALWAYS-ON HOST
- TELEGRAM_BOT_TOKEN: token for a separate admin/control bot.
- TELEGRAM_ADMIN_ID: your numeric Telegram user ID.
- MAIN_BOT_TOKEN: token for the publishing bot (must differ from TELEGRAM_BOT_TOKEN).
- TELEGRAM_CHAT_ID: target channel/group ID; publishing bot must be an administrator there.
- At least one of OPENROUTER_API_KEY, GROQ_API_KEY, GEMINI_API_KEY.

RUN ON THE ALWAYS-ON HOST
1. Keep admin_bot.py, generator.py and requirements.txt in the same folder.
2. Install dependencies: python -m pip install -r requirements.txt
3. Add the environment variables above using the host's secrets settings.
4. Start command: python admin_bot.py
5. In Telegram, send /status, then /generate, /preview. Only after reviewing the draft use /approve. Use /reject to discard it.

IMPORTANT
- Do not run two polling processes with the same Telegram bot token.
- GitHub Actions is not an always-on Telegram polling host. The workflow only checks syntax/integration. The admin bot must run on an always-on host.
- This setup generates a draft when you run /generate; it does not automatically generate a draft every morning.
- Draft state is stored at data/current_draft.json. Use persistent storage on the host if drafts must survive restarts.
- Publishing can partially succeed if Telegram errors mid-send. Check the channel before retrying.
- Static validation was performed. A live Telegram/API end-to-end test has NOT been performed in this environment.
