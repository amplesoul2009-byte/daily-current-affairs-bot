DAILY CURRENT AFFAIRS BY PH — ADD-ON VOCABULARY MODULE

SAFETY / PRESERVATION
- This is an additive module. It does not replace or edit generator.py, grammar_engine.py, admin_bot.py, public_runtime.py, or quiz_controls.py.
- New files: vocabulary_engine.py, vocabulary_admin.py, data/vocabulary_sources.txt.example.
- Independent SQLite DB: data/vocabulary_quiz.sqlite3. No grammar tables are read or modified.

WHAT IT BUILDS
- 15 daily editorial vocabulary words with part of speech, English meaning, Hindi and Kannada meanings, synonyms, antonyms, original example sentence, and exact The Hindu source URL.
- 35 quiz polls: 20 vocabulary (10 sec), 5 para-jumbles (25 sec), 5 antonyms (10 sec), 5 synonyms (10 sec).
- Draft -> preview -> manual approval -> explicit group confirmation -> publish.
- Separate word-history duplicate prevention and per-group delivery records. If delivery is partial/uncertain, automatic repeat is blocked.

SOURCE REQUIREMENT
1. Copy data/vocabulary_sources.txt.example to data/vocabulary_sources.txt on the bot host.
2. Paste dated The Hindu article/editorial URLs AND relevant article text/excerpts.
3. The generator refuses to invent sources and requires every generated word's source URL to appear in the source file. Review all output manually.

ADDITIVE INTEGRATION INTO EXISTING admin_bot.py (DO NOT REPLACE THE FILE)
1. Add this import next to the other imports:
   from vocabulary_admin import install_vocabulary_handlers
2. In main(), after the existing grammar command handlers are registered and BEFORE the existing general CallbackQueryHandler(button_handler), add:
   install_vocabulary_handlers(application, is_admin)
3. Save the existing file as-is apart from those two additions, then restart the admin bot. Do not overwrite it with this add-on.

COMMANDS (private admin bot)
/vocab_generate — generate a draft only; never publishes
/vocab_preview — inspect all words, sources, questions and answer keys
/vocab_approve — approve the latest draft, no publishing
/vocab_publish <group_id> — asks for a second confirmation before publishing
/vocab_status — status and delivery summary
Use existing /groups to view approved group IDs.

VALIDATION
- Exact counts: 15 words; 20/5/5/5 quiz questions.
- Four distinct options and a valid correct-option index per question.
- Duplicate words across published sets are blocked.
- All poll durations are set to the agreed values.
- The actual source content must be supplied in data/vocabulary_sources.txt; this module does not scrape The Hindu automatically.

DEPENDENCIES
Uses existing generator.py for configured AI JSON generation, generator.IST, generator.BOT_TOKEN, and generator.approved_quiz_groups(). It expects python-telegram-bot version compatible with the current project.
