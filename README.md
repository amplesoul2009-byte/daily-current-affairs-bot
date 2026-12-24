# Daily Current Affairs by PH

A Python-based current affairs automation and Telegram quiz system designed for competitive-exam aspirants. The project combines source-linked news bulletins, AI-assisted question generation, human editorial review, archived study materials and quiz-based learning.

## Project goals

- Reduce repetitive work in collecting, organizing and distributing current affairs.
- Preserve source references and human editorial oversight.
- Support daily practice for SSC, UPSC and banking examinations.
- Provide reusable study materials and transparent quiz scoring.

## Architecture

```text
News sources
    -> Collection and AI-assisted generation
    -> Story and MCQ validation
    -> Private administrator review
    -> Manual approval
    -> Telegram publication and RTF archive
    -> Quiz participation and leaderboard
```

## Features

- News coverage across 21 categories, including economy, banking, national and international affairs, polity, environment, science, defence, sports and culture.
- SSC, UPSC and BANKING exam tags for stories and questions.
- Daily quiz target of 70 MCQs, with a minimum of 60 and maximum of 80.
- Publication requires at least 30 validated source-linked stories and 60 validated MCQs.
- Private draft preview and manual owner approval before publication.
- Weekly and monthly quizzes with a 35-question minimum.
- RTF bulletin generation, archive retrieval and Telegram distribution.
- Leaderboard scoring: +1 correct, -0.25 incorrect and 0 unanswered; ranking by net score.

## Repository structure

| File | Purpose |
| --- | --- |
| `generator.py` | Source collection, AI generation, validation, RTF output, publishing, quiz polls and scoring. |
| `public_runtime.py` | Public commands, archives, group access, quizzes, notes and leaderboard scheduling. |
| `admin_bot.py` | Private owner approval dashboard and publishing workflow. |
| `requirements.txt` | Python dependencies. |
| `.env.example` | Environment configuration template. |
| `test_fixes.py` | Offline smoke tests. |

## Getting started

Clone the repository and install dependencies:

```bash
git clone https://github.com/amplesoul2009-byte/daily-current-affairs-bot.git
cd daily-current-affairs-bot
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` as a configuration reference. Supply the required variables through your shell or hosting provider's environment settings. The application does not automatically load `.env` without a dotenv loader.

| Variable | Purpose |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Private administrator bot token. |
| `MAIN_BOT_TOKEN` | Separate public publishing bot token. |
| `TELEGRAM_ADMIN_ID` | Authorized owner ID. |
| `TELEGRAM_CHAT_ID` | Publishing destination. |
| `MIN_PUBLISH_QUIZ_QUESTIONS` | Minimum quiz size: 60. |
| `QUIZ_TARGET_QUESTIONS` | Target quiz size: 70. |
| `MAX_PUBLISH_QUIZ_QUESTIONS` | Maximum quiz size: 80. |

Configure at least one supported AI-provider key and approved quiz groups using the environment template.

Start the application:

```bash
python admin_bot.py
```

The administrator bot starts the public bot in a separate thread. Run only one process per Telegram bot token.

## Publication safeguards

- Incomplete drafts can be privately reviewed but cannot be approved below the publication thresholds.
- Approval revalidates stored drafts, publishing configuration and approved quiz groups.
- Administrative controls require the configured owner in a private chat.
- Administrator and public bot tokens must be separate.
- Draft state and RTF output use atomic writes.
- Partial publishing failures are marked `publishing_failed_check_channel`. Inspect the channel and archive before manual recovery to avoid duplicate posts.
- Archive dates are validated, malformed archive content is handled defensively, and duplicate polling threads within a process are prevented.
- Questions should be supported by source-linked stories rather than invented to meet numerical targets.

## Testing

```bash
python test_fixes.py
```

The existing project documentation reports previous Python syntax checks and offline smoke tests. Live Telegram delivery and AI-provider generation have not been verified in that documented test environment.

## Security and responsible use

Never commit real bot tokens, API keys or populated environment files. Review generated facts, answers, source attribution and content reuse permissions before publication. Automated validation does not guarantee factual accuracy.

## Development status

This is a development-stage project. Live integration, production reliability and academic accuracy require further qualification. The following are proposed areas for future improvement, not claims of completed functionality:

- Live integration testing and deployment qualification.
- Expanded automated tests and continuous integration.
- Improved source verification and question-quality evaluation.
- Operational monitoring and recovery documentation.

## Contributions

Bug reports and improvement suggestions are welcome through [GitHub Issues](https://github.com/amplesoul2009-byte/daily-current-affairs-bot/issues). Please avoid including credentials or private student information in reports.

## License

Check the repository for applicable licensing terms. Public repository visibility alone does not grant permission to redistribute or modify its contents.
