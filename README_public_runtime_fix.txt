PH PUBLIC RUNTIME FIX — SAFE IN-PLACE PATCH

Files needed in your repository:
- public_runtime.py (your existing complete file)
- generator.py
- quiz_controls.py
- patch_all_public_runtime_fixed.py (this updated patcher)

Steps:
1. Upload patch_all_public_runtime_fixed.py to the same repository folder as public_runtime.py.
2. Keep quiz_controls.py beside public_runtime.py.
3. Run from the repository root:
   python patch_all_public_runtime_fixed.py public_runtime.py
4. Confirm the command prints SUCCESS and creates public_runtime.py.bak.
5. Commit public_runtime.py, quiz_controls.py, and the patcher only if you want to retain it.
6. Deploy/restart the publishing bot.

What it adds/fixes:
- Makes public_runtime.py use generator.ARCHIVE_DIR when configured, avoiding the default mismatch between archives/ and data/archive/.
- Adds quiz-control handlers while preserving the existing PollAnswerHandler.
- Adds /leaderboard_quiz [quiz_id], /leaderboard_date YYYY-MM-DD, and /leaderboard_yesterday.
- Adds these commands to /help.
- Makes a .bak backup and rolls back if syntax compilation fails.

Important:
- This patcher edits your existing public_runtime.py; it is not a replacement runtime file.
- It refuses to patch if its expected function/handler anchors are missing. If it reports an anchor error, do not delete your existing files; share the error and the relevant current section.
- Python syntax compilation was tested, and patch behavior was tested against a synthetic runtime matching the expected anchors. It has not been run against your live Telegram service or actual repository copy.
- Do not delete public_runtime.py, generator.py, quiz_controls.py, or score data. The separate score_listener.py should not be changed based on this patch alone.
