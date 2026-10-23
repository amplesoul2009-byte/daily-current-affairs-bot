PH GRAMMAR QUIZ FIX — SAFE INTEGRATION

Files in this bundle:
1. quiz_controls.py — replace the existing quiz_controls.py with this file.
2. apply_grammar_quiz_fix.py — safely patches your existing public_runtime.py in place.

What it changes:
- Adds /grammar_quiz to start the newest explicitly approved English grammar set in the group where the command is sent.
- Only verified group administrators/creators can start, pause, resume, cancel, or inspect the controlled quiz.
- The group must already be owner-approved for bot access.
- A draft/rejected/published grammar set will not be selected; the set must have status 'approved'.
- Uses the grammar question's timer (Easy 10s, Moderate 15s, Difficult 20s, Advanced 25s; defaults safely if missing).
- Keeps existing Current Affairs commands and PollAnswerHandler intact.
- Adds the command to /help.

INSTALL:
1. Back up your current quiz_controls.py and public_runtime.py.
2. Replace quiz_controls.py with the included version in the same folder as public_runtime.py, generator.py, and grammar_engine.py.
3. Put apply_grammar_quiz_fix.py beside public_runtime.py.
4. Run: python apply_grammar_quiz_fix.py public_runtime.py
   It creates public_runtime.py.bak and rolls back if syntax compilation fails.
5. Commit the changed quiz_controls.py and public_runtime.py (and patcher only if you want to keep it) to your repository.
6. Restart/redeploy the bot process so handlers are registered.
7. In the approved Telegram group, a group admin sends: /grammar_quiz

IMPORTANT:
- Approving a grammar set in the private admin bot does not automatically publish it. After deployment, a group administrator must send /grammar_quiz in the intended approved group to start it.
- This controlled command only starts sets whose status is exactly 'approved'. If the private admin bot has already changed the set to 'publishing', 'published', or 'partial', review that set's status before attempting another run.
- This is syntax-checked, but not live-tested against Telegram or your hosted database/token.
