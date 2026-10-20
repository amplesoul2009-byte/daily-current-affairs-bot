DAILY CURRENT AFFAIRS BY PH â€” DEPLOYMENT NOTES

Files in this package:
- bot.py: updated scheduled publishing script.
- .github/workflows/daily.yml: scheduled/manual GitHub Actions workflow with archive persistence.
- requirements.txt: Python dependencies.

Install/replace in repository amplesoul2009-byte/daily-current-affairs-bot:
1. Replace the repository's bot.py with this package's bot.py.
2. Replace .github/workflows/daily.yml with this package's workflow.
3. Replace/merge requirements.txt with this package's requirements.
4. In GitHub repository Settings > Secrets and variables > Actions, ensure these secrets exist:
   TELEGRAM_BOT_TOKEN
   TELEGRAM_CHAT_ID
   TELEGRAM_ADMIN_ID
   GEMINI_API_KEY (optional)
   OPENROUTER_API_KEY (optional)
   GROQ_API_KEY (optional)
5. Optional model variables under Actions > Variables:
   GEMINI_MODEL = gemini-2.5-flash
   OPENROUTER_MODEL = openai/gpt-4o-mini
   GROQ_MODEL = llama-3.3-70b-versatile
6. Ensure the workflow's GITHUB_TOKEN has read/write repository contents permission. The workflow declares permissions: contents: write.
7. Run Actions > Daily Current Affairs > Run workflow and inspect the logs.

IMPORTANT LIMITATIONS â€” READ BEFORE DEPLOYING:
- This is a scheduled GitHub Actions job, not a continuously running bot server.
- Archives persist because the workflow commits archives/ back to main after a run.
- Weekly/monthly RTF compilations are archive-based and are triggered on Monday / the first day of the month. A monthly compilation includes the last 30 calendar days available, not a strict calendar-month query.
- Daily quiz approval uses Telegram getUpdates polling for up to 30 minutes. Do NOT run another process (for example admin_bot.py) polling getUpdates with the SAME bot token at the same time. Telegram allows only one active long-poll consumer per token. If admin_bot.py uses this token, the approval flow may conflict; these need to be consolidated or moved to callback/webhook handling before both can run together.
- Group access request/approval commands are not added to this scheduled bot.py. Those belong to the separate always-on admin service and require coordinated polling/webhook architecture.
- Weekly/monthly quiz poll publication is not implemented in this build. It creates the daily quiz approval/poll flow and weekly/monthly RTF compilations only.
- The AI output is validated against collected source URLs and feed summaries; it does not fetch every article's full text. Review factual detail and links before treating any AI-generated explanation as authoritative. It deliberately publishes fewer items if too few pass validation rather than filling the target with unsupported stories.
- This script outputs RTF notes, not PDF files.
