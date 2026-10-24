"""Add-on Telegram admin handlers for the separate vocabulary module.

Integration is additive: import install_vocabulary_handlers in admin_bot.py and call
install_vocabulary_handlers(application, is_admin) before its general button_handler.
No existing module/file needs to be replaced.
"""
from __future__ import annotations
import asyncio, logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes
import generator
import vocabulary_engine as ve
logger=logging.getLogger(__name__)

async def _authorized(update, is_admin):
    if not is_admin(update):
        if update.effective_message: await update.effective_message.reply_text("⛔ This command is restricted to the authorized administrator.")
        return False
    return True

async def vocab_generate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update, context.application.bot_data['vocab_is_admin']): return
    msg=await update.effective_message.reply_text("⏳ Generating vocabulary from the supplied The Hindu source material… Nothing will be published.")
    try:
        draft=await asyncio.to_thread(ve.generate_daily_set)
        total=sum(len(v) for v in draft['quizzes'].values())
        await msg.edit_text(f"✅ VOCABULARY DRAFT GENERATED — NOT PUBLISHED\nDate: {draft['quiz_date']}\nWords: {len(draft['words'])}/15\nQuiz questions: {total}/35\nDraft ID: {draft['set_id'][:8]}\n\nUse /vocab_preview, then /vocab_approve after reviewing the sources, meanings and answer keys.")
    except Exception as exc:
        logger.exception("Vocabulary generation failed")
        await msg.edit_text("❌ VOCABULARY GENERATION FAILED — NOTHING PUBLISHED\n\n"+str(exc)[:2500])

async def vocab_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update, context.application.bot_data['vocab_is_admin']): return
    d=ve.get_latest_set()
    if not d: await update.effective_message.reply_text("No vocabulary draft. Use /vocab_generate first."); return
    lines=[f"🪷 VOCABULARY PREVIEW\nDate: {d['quiz_date']} | Status: {d['status']} | ID: {d['set_id'][:8]}","\nWORDS"]
    for i,w in enumerate(d['words'],1):
        lines.append(f"{i}. {w['word']} ({w['part_of_speech']}) — {w['meaning']}\nHindi: {w['hindi']} | Kannada: {w['kannada']}\nSyn: {', '.join(w['synonyms'])} | Ant: {', '.join(w['antonyms'])}\nSource: {w['source_title']} — {w['source_url']}")
    for cat,qs in d['quizzes'].items():
        lines.append(f"\n{cat.upper()} — {len(qs)} questions")
        for i,q in enumerate(qs,1):
            lines.append(f"{i}. {q['question']}\n"+" | ".join(f"{'✓' if j==q['correct_option_id'] else '•'} {chr(65+j)}. {opt}" for j,opt in enumerate(q['options']))+f"\nAnswer: {chr(65+q['correct_option_id'])}. {q['options'][q['correct_option_id']]}\nWhy: {q['explanation']}\nTime: {q['time_limit_seconds']}s")
    chunks=[]; current=''
    for line in lines:
        if len(current)+len(line)+2>3500 and current: chunks.append(current); current=''
        current+=(line+'\n\n')
    if current:chunks.append(current)
    for i,chunk in enumerate(chunks,1): await update.effective_message.reply_text(f"Preview {i}/{len(chunks)}\n\n{chunk}",disable_web_page_preview=True)

async def vocab_approve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update, context.application.bot_data['vocab_is_admin']): return
    d=ve.get_latest_set()
    if not d: await update.effective_message.reply_text("No vocabulary draft. Use /vocab_generate first."); return
    if d['status']!='draft': await update.effective_message.reply_text(f"Cannot approve: current status is {d['status']}."); return
    if len(d['words'])!=15 or sum(len(v) for v in d['quizzes'].values())!=35:
        await update.effective_message.reply_text("Approval blocked: expected 15 words and 35 quiz questions."); return
    ve.set_status(d['set_id'],'approved',approved_at=generator.datetime.now(generator.IST).isoformat())
    await update.effective_message.reply_text("✅ VOCABULARY SET APPROVED — NOT PUBLISHED\nUse /groups to find an approved group ID, then /vocab_publish <group_id>.")

async def vocab_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update, context.application.bot_data['vocab_is_admin']): return
    await update.effective_message.reply_text(ve.status_summary())

async def vocab_publish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _authorized(update, context.application.bot_data['vocab_is_admin']): return
    d=ve.get_latest_set(); msg=update.effective_message
    if not d or d['status'] not in {'approved','published','partial'}:
        await msg.reply_text("No approved vocabulary set is ready. Use /vocab_preview and /vocab_approve first."); return
    if len(context.args)!=1:
        await msg.reply_text("Usage: /vocab_publish <approved_group_id>. Use /groups. Nothing was sent."); return
    group=str(context.args[0]).strip()
    if group not in {str(x) for x in generator.approved_quiz_groups()}:
        await msg.reply_text("⛔ That group is not currently approved. Nothing was sent."); return
    keyboard=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Confirm vocabulary publish (15 words + 35 polls)",callback_data=f"vocab_pub_yes:{d['set_id']}:{group}"),InlineKeyboardButton("Cancel",callback_data="vocab_pub_no")]])
    await msg.reply_text(f"⚠️ CONFIRM VOCABULARY PUBLISHING\nGroup: {group}\n15 words + 35 quiz polls\nVocabulary 20 × 10s; para-jumbles 5 × 25s; antonyms 5 × 10s; synonyms 5 × 10s.\n\nPublishing sends the word post first, followed by 35 polls. A partial delivery is recorded and automatic retry is blocked to prevent duplicates.",reply_markup=keyboard)

async def vocab_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q=update.callback_query
    if q is None or not str(q.data or '').startswith('vocab_pub_'): return
    if not await _authorized(update,context.application.bot_data['vocab_is_admin']):
        await q.answer(); return
    await q.answer(); data=str(q.data)
    if data=='vocab_pub_no': await q.edit_message_text("Vocabulary publishing cancelled. Nothing was sent."); return
    parts=data.split(':',2)
    if len(parts)!=3 or parts[0]!='vocab_pub_yes': await q.edit_message_text("Invalid confirmation. Nothing was sent."); return
    _,set_id,group=parts
    d=ve.get_set(set_id)
    if not d or d['status'] not in {'approved','published','partial'}: await q.edit_message_text("This set is not approved for publishing. Nothing was sent."); return
    if group not in {str(x) for x in generator.approved_quiz_groups()}: await q.edit_message_text("The group is no longer approved. Nothing was sent."); return
    await q.edit_message_text("⏳ Publishing vocabulary post and 35 quiz polls. Please do not rerun the command.")
    try:
        count=await asyncio.to_thread(ve.publish_to_group,set_id,group)
        await q.message.reply_text(f"✅ VOCABULARY PUBLISHED\nMessages/polls sent: {count}\nGroup: {group}\nSet ID: {set_id[:8]}")
    except Exception as exc:
        logger.exception("Vocabulary publishing failed or partial")
        await q.message.reply_text("⚠️ VOCABULARY PUBLISH FAILED OR PARTIAL. Duplicate retry is blocked. Check /vocab_status and the target group before any recovery.\n"+str(exc)[:700])

def install_vocabulary_handlers(application, is_admin):
    """Install only new /vocab_* handlers and a namespaced callback handler."""
    application.bot_data['vocab_is_admin']=is_admin
    for command, callback in {
        'vocab_generate':vocab_generate,'vocab_preview':vocab_preview,
        'vocab_approve':vocab_approve,'vocab_publish':vocab_publish,'vocab_status':vocab_status,
    }.items(): application.add_handler(CommandHandler(command,callback))
    application.add_handler(CallbackQueryHandler(vocab_callback,pattern=r'^vocab_pub_'))
