🪷 Daily Current Affairs By PH

A Telegram current-affairs project focused on banking and insurance exam preparation, including SBI PO, IBPS PO and RRB PO.

Features

- Exam-focused current affairs
- AI-powered news summaries using Gemini and Groq
- Source links for news items
- Admin draft generation and preview
- Owner approval before publishing
- RTF study notes and Telegram quiz polls, when supported by the installed code

Project Files

- "admin_bot.py" — Admin commands and approval workflow
- "generator.py" — News collection, AI generation and content creation
- "bot.py" — Main or legacy bot entry point
- "requirements.txt" — Python dependencies
- ".github/workflows/daily.yml" — GitHub Actions workflow

AI Configuration

This project is intended to use Gemini and Groq only. OpenRouter is not required.

Configure these environment variables:

GEMINI_API_KEY
GROQ_API_KEY
GEMINI_MODEL
GROQ_MODEL

Use model names available to your accounts. Model availability can change.

Never put API keys or Telegram bot tokens in this README or directly in your source code.

Telegram Configuration

Depending on the deployed code, the bot may require:

TELEGRAM_BOT_TOKEN
TELEGRAM_ADMIN_ID
MAIN_BOT_TOKEN
TELEGRAM_CHAT_ID

The admin bot token and publishing bot token may be different.

Important: GitHub Actions secrets and variables do not automatically update an external hosting service. Configure the required environment variables on the host running your admin bot, then restart the service.

Admin Workflow

1. Send "/start" to the admin bot.
2. Send "/status" to check its reported status.
3. Send "/generate" to create a draft.
4. Send "/preview" to review the draft.
5. Send "/approve" only after checking the content.
6. Send "/reject" to reject unsuitable content.

A successful status response does not prove that AI generation or publishing works.

Nothing should be published when generation fails or when no draft is available for approval.

Running the Project

Install the dependencies:

python -m pip install -r requirements.txt

Check Python syntax:

python -m py_compile admin_bot.py generator.py bot.py

These commands do not test API keys, Telegram connectivity, AI generation or publishing.

Hosting

GitHub Actions can run scheduled jobs and validation workflows, but it cannot keep a normal workflow running indefinitely after the job finishes.

If the admin bot uses Telegram long polling, run it as a persistent service on an always-on host.

Do not run two instances polling Telegram with the same bot token.

Troubleshooting

Gemini HTTP 503

The provider may be temporarily overloaded. Retry later and check that your selected model is available.

Groq HTTP 404

The requested model may be unavailable to your account. Check "GROQ_MODEL" in the actual hosting environment and restart the service.

No pending draft

Generation may have failed or the draft may not have been saved. Resolve the generation error before trying to preview or approve.

Publishing fails

Check the destination chat ID, publishing bot token, bot permissions and the deployed approval-to-publishing code.

Content Quality

- Prefer official and reliable sources.
- Include original source links.
- Do not invent facts, figures or appointments.
- Avoid duplicate or irrelevant stories.
- Review content before approving it.
- Test publishing in a private group before using your main group.
