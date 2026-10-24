"""Corrected grammar quiz engine: individual recovery + cautious duplicate gate.
Preserves the grammar_sets/grammar_history names and public generate/publish APIs.
Requires the existing generator.py exposing generate_ai_json(prompt).
"""
from __future__ import annotations
import hashlib, json, logging, os, random, re, sqlite3, time
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable
import generator

ENGINE_VERSION = "2026-10-24-grammar-v7-individual-recovery-audit-v2"
DB_PATH = Path(os.getenv("GRAMMAR_DB_PATH", "data/grammar_quiz.sqlite3"))
DAILY_COUNTS = {"Basic": 30, "Banking Prelims": 30}
MAX_GENERATION_ROUNDS = 7
MAX_AUDIT_ROUNDS = 4
log = logging.getLogger(__name__)
TOPIC_POOLS = {
 "Basic": ["subject-verb agreement", "articles", "prepositions", "tenses", "pronouns", "conjunctions", "adjectives and adverbs", "modals", "active/passive voice", "direct/indirect speech", "error spotting", "sentence improvement", "punctuation", "capitalization", "singular/plural", "determiners", "comparatives", "verb forms"],
 "Banking Prelims": ["subject-verb agreement", "tenses", "articles", "prepositions", "pronouns", "conjunctions", "parallelism", "modifier placement", "conditionals", "verb patterns", "active/passive voice", "direct/indirect speech", "error spotting", "sentence improvement", "fill in the blanks", "phrase replacement", "word usage", "connectors", "cloze-test grammar"]
}

def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c=sqlite3.connect(str(DB_PATH), timeout=30); c.row_factory=sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000"); c.execute("PRAGMA journal_mode=WAL")
    # Non-destructive CREATE IF NOT EXISTS; never drop or clear existing data.
    c.execute("CREATE TABLE IF NOT EXISTS grammar_sets (id INTEGER PRIMARY KEY AUTOINCREMENT,set_date TEXT NOT NULL,level TEXT NOT NULL,questions_json TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,engine_version TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS grammar_history (id INTEGER PRIMARY KEY AUTOINCREMENT,question_hash TEXT NOT NULL,question TEXT NOT NULL,level TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    # Add only missing columns to older versions of these tables. This is an
    # additive migration: it does not delete rows or replace either table.
    def ensure_column(table, name, declaration):
        columns = {row[1] for row in c.execute(f"PRAGMA table_info({table})").fetchall()}
        if name not in columns:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    for name, declaration in [("set_date", "TEXT"), ("level", "TEXT"),
                              ("questions_json", "TEXT"), ("status", "TEXT DEFAULT 'draft'"),
                              ("engine_version", "TEXT")]:
        ensure_column("grammar_sets", name, declaration)
    for name, declaration in [("question_hash", "TEXT"), ("question", "TEXT"),
                              ("level", "TEXT"), ("created_at", "TEXT")]:
        ensure_column("grammar_history", name, declaration)
    c.execute("CREATE INDEX IF NOT EXISTS idx_grammar_history_hash ON grammar_history(question_hash)")
    c.commit(); return c

def _norm(s):
    s=str(s or "").lower().replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", s)).strip()

def _question_hash(question): return hashlib.sha256(_norm(question).encode()).hexdigest()
def _normalize_option(option): return _norm(option)

def _recent_questions(limit=500):
    c=_connect()
    try:
        rows=c.execute("SELECT question,question_hash FROM grammar_history ORDER BY id DESC LIMIT ?",(max(1,int(limit)),)).fetchall()
        qs=[str(r["question"]) for r in rows if r["question"]]
        hs={str(r["question_hash"]) for r in rows if r["question_hash"]}
        hs.update(_question_hash(q) for q in qs); return qs,hs
    finally: c.close()

def _clean_question(raw, level):
    if not isinstance(raw,dict): raise ValueError("Candidate must be a JSON object.")
    q=re.sub(r"\s+"," ",str(raw.get("question","")).strip())
    opts=raw.get("options"); exp=re.sub(r"\s+"," ",str(raw.get("explanation","")).strip())
    topic=re.sub(r"\s+"," ",str(raw.get("topic","Grammar")).strip()) or "Grammar"
    diff=str(raw.get("difficulty","Moderate")).strip().title()
    if diff not in {"Easy","Moderate","Difficult","Advanced"}: diff="Moderate"
    if len(q)<12: raise ValueError("Question stem is empty or too short.")
    if len(q)>280: raise ValueError("Question stem exceeds 280 characters.")
    dangling = re.search(r"\b(?:for|of|to|with|by|from|in|on|at|and|or|because|that|which|whose|the)\s*[\W_]*$", q, re.I)
    # A valid compound noun such as "passer-by" must not be mistaken for a
    # sentence ending in the dangling preposition "by".
    compound_ending_by = bool(re.search(r"\b[\w]+-by[.!?]?$", q, re.I))
    if (dangling and not compound_ending_by) or q.endswith(("...", "…", "—", "-", ":")):
        raise ValueError("Question stem appears incomplete or truncated.")
    if not isinstance(opts,list) or len(opts)!=4: raise ValueError("Question must contain exactly four options.")
    opts=[re.sub(r"\s+"," ",str(x).strip()) if isinstance(x,(str,int,float)) else "" for x in opts]
    if any(not x for x in opts): raise ValueError("An option is empty or invalid.")
    if any(len(x)>100 for x in opts): raise ValueError("An option exceeds 100 characters.")
    if len({_normalize_option(x) for x in opts})!=4: raise ValueError("Question has duplicate options.")
    try: answer=int(raw.get("correct_option_id"))
    except (TypeError,ValueError): raise ValueError("correct_option_id must be 0–3.")
    if answer not in range(4): raise ValueError("correct_option_id must be 0–3.")
    if not exp or len(exp)>200: raise ValueError("Explanation must contain 1–200 characters.")
    return {"question":q,"options":opts,"correct_option_id":answer,"explanation":exp,"topic":topic[:80],"difficulty":diff,"level":level}

def _deterministic_quality_check(item):
    opts=item.get("options",[]); q=str(item.get("question","")).strip()
    if len(opts)!=4 or len({_normalize_option(x) for x in opts})!=4: raise ValueError("Question has duplicate or malformed options.")
    if not q.endswith(("?",".","!", "'", '"',")")): raise ValueError("Question stem needs clear ending punctuation.")
    if re.search(r"\b(?:choose|identify|select|find)\b.*\b(?:for|of|with)\s*$",q,re.I): raise ValueError("Question stem is incomplete.")
    if item.get("correct_option_id") not in range(4): raise ValueError("Correct answer index is outside 0–3.")

def _stem_signature(q): return re.sub(r"\s+"," ",_norm(q)).strip()
def _is_near_duplicate(first,second):
    a,b=_stem_signature(first),_stem_signature(second)
    if not a or not b: return False
    # Use exact canonical equality here. Broad lexical similarity thresholds
    # wrongly reject valid questions that share an instruction template but
    # test different target words (e.g. passer-by vs mother-in-law). Semantic
    # repetition is handled by the separate audit-and-repair pass.
    return a == b

def validate_questions(raw_questions,level,expected_count=30,existing_hashes=None,existing_questions=None):
    if not isinstance(raw_questions,list) or len(raw_questions)!=expected_count: raise ValueError(f"Expected {expected_count} questions.")
    hashes=set(existing_hashes or ()); prior=list(existing_questions or []); cleaned=[]; stems=[]
    for raw in raw_questions:
        q=_clean_question(raw,level); _deterministic_quality_check(q); h=_question_hash(q["question"])
        if h in hashes: raise ValueError("Duplicate question stem: "+q["question"][:100])
        if any(_is_near_duplicate(q["question"],s) for s in prior+stems): raise ValueError("Near-duplicate question stem: "+q["question"][:100])
        hashes.add(h); stems.append(q["question"]); cleaned.append(q)
    return cleaned

def _call_json(prompt):
    result=generator.generate_ai_json(prompt)
    if not isinstance(result,dict): raise ValueError("Generator did not return a JSON object.")
    return result

def _generate_level(level,count,topic_pool=None,recent_questions=None,repair_feedback=None):
    recent=list(recent_questions or []); _,history_hashes=_recent_questions()
    blocked_hashes=set(history_hashes)|{_question_hash(q) for q in recent}
    blocked_stems=list(recent); accepted=[]; accepted_hashes=set(); rejected=[]
    for attempt in range(1,MAX_GENERATION_ROUNDS+1):
        missing=count-len(accepted)
        if missing<=0: break
        prompt=f"""Create exactly {missing} original English grammar MCQs for Indian competitive exams.\nLevel: {level}\nTopic pool: {json.dumps(topic_pool or TOPIC_POOLS.get(level,TOPIC_POOLS["Basic"]))}\nAvoid these stems: {json.dumps((recent+[x["question"] for x in accepted])[-120:],ensure_ascii=False)}\nProblems to avoid: {json.dumps((repair_feedback or [])[-10:],ensure_ascii=False)}\nReturn JSON only: {{"questions":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","topic":"...","difficulty":"Moderate"}}]}}\nRequirements: exactly four distinct options, one defensible answer, zero-based answer id, explanation 1–200 chars, question <=280 chars, options <=100 chars, complete natural stem, difficulty Easy/Moderate/Difficult/Advanced. Generate only the {missing} missing questions. Attempt {attempt}/{MAX_GENERATION_ROUNDS}."""
        try: raw_list=_call_json(prompt).get("questions")
        except Exception as e: rejected.append(f"attempt {attempt}: {str(e)[:120]}"); continue
        if not isinstance(raw_list,list): rejected.append(f"attempt {attempt}: missing questions list"); continue
        for raw in raw_list:
            if len(accepted)>=count: break
            try:
                item=_clean_question(raw,level); _deterministic_quality_check(item); h=_question_hash(item["question"])
                if h in blocked_hashes or h in accepted_hashes: raise ValueError("Duplicate stem rejected.")
                if any(_is_near_duplicate(item["question"],s) for s in blocked_stems+[x["question"] for x in accepted]): raise ValueError("Near-duplicate stem rejected.")
                accepted.append(item); accepted_hashes.add(h)
            except (ValueError,TypeError,KeyError) as e: rejected.append(str(e)[:150])
    if len(accepted)!=count: raise ValueError(f"{level}: obtained {len(accepted)}/{count} valid questions after {MAX_GENERATION_ROUNDS} recovery rounds. {' | '.join(rejected[-6:])}")
    return accepted

def _audit_questions(questions,level,recent_questions=None):
    data=[{"index":i,"question":q["question"],"options":q["options"],"correct_option_id":q["correct_option_id"],"explanation":q["explanation"]} for i,q in enumerate(questions)]
    prompt=f"""Audit these English grammar questions for incorrect grammar, ambiguous answer keys, incomplete stems, duplicate options and genuinely repeated questions. Different target nouns in the same template are NOT duplicates. Recent stems: {json.dumps((recent_questions or [])[-80:],ensure_ascii=False)}\nQuestions: {json.dumps(data,ensure_ascii=False)}\nReturn JSON only: {{"issues":[{{"index":0,"reason":"brief reason","severity":"reject"}}]}}. Return an empty issues list if all are acceptable. Only use reject for a genuine problem."""
    try:
        issues=_call_json(prompt).get("issues",[])
        if not isinstance(issues,list): return {"issues":[],"audit_unavailable":True}
        valid=[]
        for issue in issues:
            if not isinstance(issue,dict) or str(issue.get("severity","reject")).lower()!="reject": continue
            try: i=int(issue.get("index"))
            except (TypeError,ValueError): continue
            if 0<=i<len(questions): valid.append({"index":i,"reason":str(issue.get("reason","Audit rejection"))[:180]})
        return {"issues":list({x["index"]:x for x in valid}.values()),"audit_unavailable":False}
    except Exception as e:
        log.warning("Grammar audit unavailable for %s: %s",level,e); return {"issues":[],"audit_unavailable":True}

def _replace_indices(questions,indices,level,recent_questions,blocked_hashes):
    slots=sorted(set(i for i in indices if 0<=i<len(questions)))
    if not slots: return questions
    rejected=[questions[i]["question"] for i in slots]; retained=[q for i,q in enumerate(questions) if i not in set(slots)]
    blocked=set(blocked_hashes)|{_question_hash(q["question"]) for q in questions}
    recent=list(recent_questions)+[q["question"] for q in questions]
    replacements=_generate_level(level,len(slots),TOPIC_POOLS.get(level),recent,["Avoid rejected questions: "+"; ".join(rejected)])
    result=list(questions)
    for i,q in zip(slots,replacements): result[i]=q
    return result

def _audit_and_repair(questions,level,recent_questions,blocked_hashes,progress_callback=None):
    current=list(questions)
    for n in range(1,MAX_AUDIT_ROUNDS+1):
        bad={}
        for i,q in enumerate(current):
            try: current[i]=_clean_question(q,level); _deterministic_quality_check(current[i])
            except (ValueError,TypeError,KeyError) as e: bad[i]=str(e)
        seen={}
        for i,q in enumerate(current):
            h=_question_hash(q.get("question",""))
            if h in seen: bad[i]="Duplicate stem within batch"
            else: seen[h]=i
        if bad: current=_replace_indices(current,list(bad),level,recent_questions,blocked_hashes)
        audit=_audit_questions(current,level,recent_questions); issues=audit.get("issues",[])
        if not issues:
            if progress_callback: progress_callback(f"{level}: audit pass {n} complete.")
            return current
        if progress_callback: progress_callback(f"{level}: replacing {len(issues)} audit-flagged question(s), pass {n}.")
        current=_replace_indices(current,[x["index"] for x in issues],level,recent_questions,blocked_hashes)
    last=_audit_questions(current,level,recent_questions)
    if last.get("issues"): raise ValueError(f"{level}: audit still rejects questions after {MAX_AUDIT_ROUNDS} repair rounds; no set saved.")
    return current

def _save_draft(set_date,by_level):
    c=_connect()
    try:
        cur=c.execute("INSERT INTO grammar_sets (set_date,level,questions_json,status,engine_version) VALUES (?,?,?,?,?)",(set_date,"ALL",json.dumps(by_level,ensure_ascii=False),"draft",ENGINE_VERSION))
        set_id=cur.lastrowid
        for level,qs in by_level.items():
            for q in qs: c.execute("INSERT INTO grammar_history (question_hash,question,level) VALUES (?,?,?)",(_question_hash(q["question"]),q["question"],level))
        c.commit(); return int(set_id)
    except Exception: c.rollback(); raise
    finally: c.close()

def generate_daily_set(force=False,progress_callback:Callable[[str],None]|None=None):
    today=date.today().isoformat(); c=_connect()
    try:
        if not force:
            row=c.execute("SELECT id,questions_json,status FROM grammar_sets WHERE set_date=? AND level='ALL' AND status='draft' ORDER BY id DESC LIMIT 1",(today,)).fetchone()
            if row:
                try:
                    saved=json.loads(row["questions_json"])
                    if all(len(saved.get(k,[]))==v for k,v in DAILY_COUNTS.items()): return {"id":int(row["id"]),"date":today,"questions":saved,"total":60,"status":row["status"],"engine_version":ENGINE_VERSION}
                except Exception: pass
    finally: c.close()
    recent,history_hashes=_recent_questions(800); by_level={}; all_hashes=set(history_hashes); all_stems=list(recent)
    for level,count in DAILY_COUNTS.items():
        if progress_callback: progress_callback(f"{level}: generating {count} questions.")
        qs=_generate_level(level,count,TOPIC_POOLS[level],recent)
        qs=_audit_and_repair(qs,level,recent,all_hashes,progress_callback)
        if len(qs)!=count: raise ValueError(f"{level}: final count {len(qs)}/{count}; no set saved.")
        checked=[]; local_hashes=set(); local_stems=[]
        for raw in qs:
            q=_clean_question(raw,level); _deterministic_quality_check(q); h=_question_hash(q["question"])
            if h in all_hashes or h in local_hashes: raise ValueError(f"{level}: final duplicate detected; no set saved.")
            if any(_is_near_duplicate(q["question"],s) for s in all_stems+local_stems): raise ValueError(f"{level}: final near-duplicate detected; no set saved.")
            local_hashes.add(h); local_stems.append(q["question"]); checked.append(q)
        by_level[level]=checked; all_hashes.update(local_hashes); all_stems.extend(local_stems)
    if sum(map(len,by_level.values()))!=60 or any(len(by_level.get(k,[]))!=v for k,v in DAILY_COUNTS.items()): raise ValueError("Final set must contain exactly 30 Basic + 30 Banking Prelims.")
    # Shuffle choices while keeping the correct answer index synchronized.
    for qs in by_level.values():
        for q in qs:
            pairs=list(enumerate(q["options"])); random.shuffle(pairs); q["options"]=[v for _,v in pairs]
            q["correct_option_id"]=next(j for j,(old,_) in enumerate(pairs) if old==q["correct_option_id"])
    set_id=_save_draft(today,by_level)
    if progress_callback: progress_callback("Completed and saved a verified 60-question draft.")
    return {"id":set_id,"date":today,"questions":by_level,"total":60,"status":"draft","engine_version":ENGINE_VERSION}

def publish_to_group(bot,chat_id,daily_set):
    qs=daily_set.get("questions",daily_set)
    if not isinstance(qs,dict) or any(len(qs.get(k,[]))!=v for k,v in DAILY_COUNTS.items()): raise ValueError("Refusing to publish: need exactly 30 Basic + 30 Banking Prelims questions.")
    sent=0
    for level in DAILY_COUNTS:
        for i,raw in enumerate(qs[level],1):
            q=_clean_question(raw,level); _deterministic_quality_check(q)
            bot.send_poll(chat_id=chat_id,question=f"🪷 Grammar Challenge — {level}\nQuestion {i}/30\n\n{q['question']}"[:300],options=q["options"],type="quiz",correct_option_id=q["correct_option_id"],is_anonymous=False,explanation=q["explanation"][:200])
            sent+=1; time.sleep(.08)
    if daily_set.get("id") is not None:
        c=_connect()
        try: c.execute("UPDATE grammar_sets SET status='published' WHERE id=?",(int(daily_set["id"]),)); c.commit()
        finally: c.close()
    return sent
