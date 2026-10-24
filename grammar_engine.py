# -*- coding: utf-8 -*-
"""Corrected grammar quiz engine: individual recovery + cautious duplicate gate.
Preserves the grammar_sets/grammar_history names and public generate/publish APIs.
Requires the existing generator.py exposing generate_ai_json(prompt).
"""
from __future__ import annotations
import hashlib, json, logging, os, random, re, sqlite3, time, uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable
import generator

ENGINE_VERSION = "2026-10-24-grammar-gemini-audit-v9-individual-recovery"
IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("GRAMMAR_DB_PATH", str(BASE_DIR / "data" / "grammar_quiz.sqlite3"))).expanduser()
if not DB_PATH.is_absolute(): DB_PATH = BASE_DIR / DB_PATH
DAILY_COUNTS = {"Basic": 30, "Banking Prelims": 30}
MAX_GENERATION_ROUNDS = 7
MAX_AUDIT_ROUNDS = 4
log = logging.getLogger(__name__)
TOPICS = [
    "subject-verb agreement", "tenses", "articles", "prepositions", "pronouns",
    "adjectives and adverbs", "conjunctions", "modifiers", "parallelism",
    "nouns and number", "determiners", "verbs and verb forms", "conditionals",
    "active and passive voice", "direct and indirect speech", "sentence improvement",
    "error spotting", "fill in the blanks", "phrase replacement", "connectors",
    "word usage in context", "redundancy and concision", "comparison structures",
    "relative clauses", "gerunds and infinitives", "punctuation and sentence structure",
    "modal verbs", "determiners and quantifiers", "participles", "non-finite verbs",
    "question tags", "inversion", "subjunctive mood", "conditional clauses",
    "noun clauses", "adverb clauses", "adjective clauses", "sentence connectors",
    "tense consistency", "verb patterns", "phrasal verbs in context", "idioms in context",
    "subject and object pronouns", "possessives", "countable and uncountable nouns",
    "articles with proper/common nouns", "comparatives and superlatives", "word order",
    "parallel construction", "misplaced modifiers", "dangling modifiers", "concision",
    "redundant expressions", "sentence completion", "cloze-test grammar", "multiple fillers",
]
TOPIC_POOLS = {"Basic": TOPICS, "Banking Prelims": TOPICS}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS grammar_sets (
        set_id TEXT PRIMARY KEY, quiz_date TEXT NOT NULL, status TEXT NOT NULL,
        questions_json TEXT NOT NULL, created_at TEXT NOT NULL,
        approved_at TEXT, published_at TEXT, target_group TEXT, error TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS grammar_history (
        question_hash TEXT PRIMARY KEY, question TEXT NOT NULL, level TEXT NOT NULL,
        topic TEXT NOT NULL, first_seen TEXT NOT NULL, set_id TEXT NOT NULL
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS grammar_deliveries (
        set_id TEXT NOT NULL, group_id TEXT NOT NULL, status TEXT NOT NULL,
        quiz_id TEXT, started_at TEXT NOT NULL, completed_at TEXT, error TEXT,
        PRIMARY KEY (set_id, group_id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_grammar_sets_date ON grammar_sets(quiz_date)")
    c.commit()
    return c

def init_db():
    c = _connect()
    c.close()

def _norm(s):
    s=str(s or "").lower().replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", s)).strip()

def _question_hash(question): return hashlib.sha256(_norm(question).encode()).hexdigest()
def _normalize_option(option):
    # Preserve punctuation: punctuation can be the tested grammar distinction.
    return " ".join(str(option or "").casefold().split())

def _recent_questions(limit=500):
    init_db()
    with _connect() as c:
        rows = c.execute(
            "SELECT question, question_hash FROM grammar_history ORDER BY first_seen DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    questions = [str(row["question"]) for row in rows if row["question"]]
    hashes = {str(row["question_hash"]) for row in rows if row["question_hash"]}
    hashes.update(_question_hash(q) for q in questions)
    return questions, hashes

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
    try: answer=int(raw.get("correct_option_id", raw.get("answer_index")))
    except (TypeError,ValueError): raise ValueError("correct_option_id must be 0–3.")
    if answer not in range(4): raise ValueError("correct_option_id must be 0–3.")
    if not exp or len(exp)>200: raise ValueError("Explanation must contain 1–200 characters.")
    return {"question":q,"options":opts,"correct_option_id":answer,"explanation":exp,"topic":topic[:80],"difficulty":diff,"level":level,"time_limit_seconds":20}

def _deterministic_quality_check(item):
    opts=item.get("options",[]); q=str(item.get("question","")).strip()
    if len(opts)!=4 or len({_normalize_option(x) for x in opts})!=4: raise ValueError("Question has duplicate or malformed options.")
    if not q.endswith(("?",".","!", "'", '"',")")): raise ValueError("Question stem needs clear ending punctuation.")
    if re.search(r"\b(?:choose|identify|select|find)\b.*\b(?:for|of|with)\s*$",q,re.I): raise ValueError("Question stem is incomplete.")
    if item.get("correct_option_id") not in range(4): raise ValueError("Correct answer index is outside 0–3.")

def _stem_signature(q): return re.sub(r"\s+"," ",_norm(q)).strip()
def _is_near_duplicate(first, second):
    """Conservative lexical check; semantic/template repetition is audited separately."""
    a = " ".join(re.findall(r"[a-z0-9]+", str(first).casefold()))
    b = " ".join(re.findall(r"[a-z0-9]+", str(second).casefold()))
    if not a or not b: return False
    if a == b: return True
    ratio = SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    jaccard = len(ta & tb) / max(1, len(ta | tb))
    return ratio >= 0.90 or (jaccard >= 0.82 and min(len(ta), len(tb)) >= 8)

def validate_questions(raw_questions, level, expected_count=30, existing_hashes=None, existing_questions=None):
    if not isinstance(raw_questions, list) or len(raw_questions) != expected_count:
        actual = len(raw_questions) if isinstance(raw_questions, list) else "invalid"
        raise ValueError(f"{level}: expected {expected_count} questions, received {actual}.")
    hashes = set(existing_hashes or ())
    stems = list(existing_questions or [])
    cleaned = []
    for raw in raw_questions:
        item = _clean_question(raw, level)
        _deterministic_quality_check(item)
        digest = _question_hash(item["question"])
        if digest in hashes:
            raise ValueError(f"Exact duplicate question detected: {item['question'][:100]}")
        if any(_is_near_duplicate(item["question"], stem) for stem in stems):
            raise ValueError(f"Near-duplicate question detected: {item['question'][:100]}")
        hashes.add(digest); stems.append(item["question"]); cleaned.append(item)
    return cleaned

def _call_json(prompt):
    result=generator.generate_ai_json(prompt)
    if not isinstance(result,dict): raise ValueError("Generator did not return a JSON object.")
    return result

def _generate_level(level, count, topic_pool=None, recent_questions=None, repair_feedback=None, progress_callback=None):
    # Keep each valid candidate; regenerate only missing/invalid slots.
    recent = list(recent_questions or [])
    history_questions, history_hashes = _recent_questions()
    blocked_stems = list(dict.fromkeys(history_questions + recent))[-500:]
    blocked_hashes = set(history_hashes) | {_question_hash(x) for x in blocked_stems}
    accepted = []
    accepted_hashes = set()
    failures = []
    for attempt in range(1, MAX_GENERATION_ROUNDS + 1):
        missing = count - len(accepted)
        if missing <= 0: break
        if progress_callback:
            try: progress_callback({"event":"attempt", "stage":f"Generating {level} questions", "attempt":attempt, "max_attempts":MAX_GENERATION_ROUNDS, "selected":len(accepted), "target":count})
            except Exception: pass
        prompt = f'''Create exactly {missing} original English grammar MCQs for Indian competitive exams.\nLevel: {level}\nTopic pool: {json.dumps(topic_pool or TOPIC_POOLS.get(level, TOPIC_POOLS["Basic"]), ensure_ascii=False)}\nAvoid these question stems and close paraphrases: {json.dumps((blocked_stems + [x["question"] for x in accepted])[-180:], ensure_ascii=False)}\nRepair guidance: {json.dumps((repair_feedback or [])[-12:], ensure_ascii=False)}\nReturn JSON only: {{"questions":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","topic":"...","difficulty":"Easy|Moderate|Difficult|Advanced"}}]}}\nRequirements: exactly four distinct options, one unambiguous answer, zero-based answer index, explanation 1–200 characters, question <=280 characters, options <=100 characters, complete natural question stem, no duplicate stems, no dialect-dependent or disputed rules. Generate only the {missing} missing questions. Attempt {attempt}/{MAX_GENERATION_ROUNDS}.'''
        try:
            result = generator.generate_ai_json(prompt)
            raw_list = result.get("questions") if isinstance(result, dict) else None
            if not isinstance(raw_list, list): raise ValueError("Generator response has no questions list.")
        except Exception as exc:
            failures.append(f"attempt {attempt}: {str(exc)[:130]}")
            continue
        for raw in raw_list:
            if len(accepted) >= count: break
            try:
                item = _clean_question(raw, level)
                _deterministic_quality_check(item)
                digest = _question_hash(item["question"])
                if digest in blocked_hashes or digest in accepted_hashes:
                    raise ValueError("Exact duplicate question stem.")
                compare_stems = blocked_stems + [x["question"] for x in accepted]
                if any(_is_near_duplicate(item["question"], stem) for stem in compare_stems):
                    raise ValueError("Near-duplicate question stem.")
                accepted.append(item); accepted_hashes.add(digest)
            except (ValueError, TypeError, KeyError) as exc:
                failures.append(str(exc)[:150])
    if len(accepted) != count:
        raise ValueError(f"{level}: recovered {len(accepted)}/{count} valid questions after {MAX_GENERATION_ROUNDS} attempts. Last issues: {' | '.join(failures[-6:])}")
    return accepted

def _audit_questions(questions, level, recent_questions=None):
    """Independent Gemini audit. Unavailable/malformed audit output is a hard failure."""
    compact = [{"index":i,"question":q["question"],"options":q["options"],"marked_correct_option_id":q["correct_option_id"],"explanation":q["explanation"],"topic":q.get("topic","")} for i,q in enumerate(questions)]
    prompt = ("You are a strict English grammar examiner for Indian competitive exams. Independently verify grammar, one defensible answer, answer key, explanation, naturalness, and ambiguity. Compare all items with one another and recent history for exact/near paraphrase duplicates and repeated tested constructions; do not flag broad-topic overlap alone. Flag every doubtful item, but do not reject valid alternatives. Do not rewrite. Return JSON only: {\"issues\":[{\"index\":0,\"reason\":\"specific reason\"}]}. Use {\"issues\":[]} only if all pass.\n" + f"Level: {level}\nItems: {json.dumps(compact, ensure_ascii=False)}\nRecent stems: {json.dumps((recent_questions or [])[-150:], ensure_ascii=False)}")
    raw = generator.call_gemini(prompt)
    if not isinstance(raw, str): raise ValueError(f"{level}: Gemini audit returned non-text; refusing to save draft.")
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n",1)[-1]
        if raw.endswith("```"): raw = raw[:-3].strip()
    try: result = json.loads(raw)
    except json.JSONDecodeError as exc: raise ValueError(f"{level}: Gemini audit returned invalid JSON; refusing to save draft.") from exc
    issues = result.get("issues") if isinstance(result,dict) else None
    if not isinstance(issues,list): raise ValueError(f"{level}: Gemini audit schema invalid; refusing to save draft.")
    output=[]; seen=set()
    for issue in issues:
        if not isinstance(issue,dict): raise ValueError(f"{level}: malformed Gemini audit issue.")
        try: idx=int(issue.get("index"))
        except (TypeError,ValueError) as exc: raise ValueError(f"{level}: invalid Gemini audit index.") from exc
        if idx not in range(len(questions)): raise ValueError(f"{level}: out-of-range Gemini audit index {idx}.")
        if idx not in seen: output.append({"index":idx,"reason":str(issue.get("reason","quality issue"))[:180]}); seen.add(idx)
    return output

def _replace_indices(questions, indices, level, recent_questions, blocked_hashes, repair_feedback=None, progress_callback=None):
    slots = sorted(set(i for i in indices if 0 <= i < len(questions)))
    if not slots: return list(questions)
    excluded = set(slots)
    retained = [q for i,q in enumerate(questions) if i not in excluded]
    rejected_stems = [questions[i]["question"] for i in slots]
    recent = list(recent_questions) + [q["question"] for q in retained] + rejected_stems
    feedback = list(repair_feedback or []) + ["Replace these rejected questions; do not paraphrase them: " + "; ".join(rejected_stems)]
    replacements = _generate_level(level, len(slots), TOPIC_POOLS.get(level), recent, feedback, progress_callback)
    result = list(questions)
    for slot, replacement in zip(slots, replacements): result[slot] = replacement
    return result

def _audit_and_repair(questions, level, recent_questions, blocked_hashes, progress_callback=None):
    current = list(questions)
    for round_no in range(1, MAX_AUDIT_ROUNDS + 1):
        bad = {}
        seen_hashes = set(blocked_hashes)
        seen_stems = list(recent_questions)
        for i, raw in enumerate(current):
            try:
                item = _clean_question(raw, level); _deterministic_quality_check(item)
                digest = _question_hash(item["question"])
                if digest in seen_hashes or any(_is_near_duplicate(item["question"], s) for s in seen_stems):
                    raise ValueError("Duplicate or near-duplicate stem")
                seen_hashes.add(digest); seen_stems.append(item["question"]); current[i] = item
            except (ValueError, TypeError, KeyError) as exc: bad[i] = str(exc)
        if bad:
            current = _replace_indices(current, list(bad), level, recent_questions, blocked_hashes,
                                       [f"Q{i+1}: {reason}" for i,reason in bad.items()], progress_callback)
            continue
        issues = _audit_questions(current, level, recent_questions)
        if not issues:
            if progress_callback:
                try: progress_callback({"event":"stage","stage":f"{level} audit passed","detail":f"{len(current)}/{len(current)} questions passed"})
                except Exception: pass
            return current
        indices = sorted({int(x["index"]) for x in issues})
        if progress_callback:
            try: progress_callback({"event":"stage","stage":f"Repairing {level} audit failures","detail":f"Replacing {len(indices)} rejected question(s), round {round_no}/{MAX_AUDIT_ROUNDS}"})
            except Exception: pass
        if round_no == MAX_AUDIT_ROUNDS: break
        feedback = [f"Q{int(x['index'])+1}: {x['reason']}" for x in issues]
        current = _replace_indices(current, indices, level, recent_questions, blocked_hashes, feedback, progress_callback)
    raise ValueError(f"{level}: audit/repair did not pass after {MAX_AUDIT_ROUNDS} rounds. No draft saved.")

def _save_draft(quiz_date, questions):
    set_id = uuid.uuid4().hex
    now = datetime.now(IST).isoformat()
    payload = json.dumps(questions, ensure_ascii=False)
    with _connect() as db:
        db.execute("INSERT INTO grammar_sets(set_id, quiz_date, status, questions_json, created_at) VALUES(?,?,?,?,?)", (set_id, quiz_date, "draft", payload, now))
        for item in questions:
            db.execute("INSERT OR IGNORE INTO grammar_history(question_hash, question, level, topic, first_seen, set_id) VALUES(?,?,?,?,?,?)", (_question_hash(item["question"]), item["question"], item["level"], item.get("topic","Grammar"), now, set_id))
    return set_id, now

def generate_daily_set(force=False, progress_callback=None):
    """Generate 30 Basic + 30 Banking Prelims questions, audit, and save draft only."""
    init_db(); today = datetime.now(IST).date().isoformat()
    selected_by_level = {"Basic": 0, "Banking Prelims": 0}
    validated_by_level = {"Basic": 0, "Banking Prelims": 0}
    def report(stage, progress, detail="", event="stage", selected=None, validated=None):
        if selected is not None:
            # Explicit selected count is the current level's count, set by the caller.
            pass
        if progress_callback:
            try:
                payload = {
                    "event": event, "stage": stage, "detail": detail, "progress": progress,
                    "selected": sum(selected_by_level.values()), "target": 60,
                    "basic_selected": selected_by_level["Basic"],
                    "prelims_selected": selected_by_level["Banking Prelims"],
                    "validated": sum(validated_by_level.values()),
                    "basic_validated": validated_by_level["Basic"],
                    "prelims_validated": validated_by_level["Banking Prelims"],
                }
                progress_callback(payload)
            except Exception: pass
    def level_progress(data, level, base_progress):
        try:
            selected_by_level[level] = max(selected_by_level[level], min(DAILY_COUNTS[level], int(data.get("selected", 0))))
            attempt = data.get("attempt", 1); maximum = data.get("max_attempts", MAX_GENERATION_ROUNDS)
            report(data.get("stage", f"Generating {level} questions"), base_progress,
                   data.get("detail", f"Generation attempt {attempt}/{maximum}"), "attempt")
        except Exception:
            report(f"Generating {level} questions", base_progress, "Generating and validating candidates", "attempt")
    with _connect() as db:
        existing = db.execute("SELECT * FROM grammar_sets WHERE quiz_date=? ORDER BY created_at DESC LIMIT 1", (today,)).fetchone()
    if existing:
        try: existing_questions = json.loads(existing["questions_json"])
        except Exception as exc: raise RuntimeError("Today's existing set has invalid JSON; preserving it and refusing to overwrite.") from exc
        counts = {lvl:sum(1 for q in existing_questions if isinstance(q,dict) and q.get("level")==lvl) for lvl in DAILY_COUNTS}
        is_current = len(existing_questions)==60 and all(counts[k]==v for k,v in DAILY_COUNTS.items())
        if existing["status"] in {"publishing","partial"}: raise RuntimeError(f"Today's set is {existing['status']}; inspect delivery before generating another.")
        if existing["status"]=="draft" and not force: raise RuntimeError("A draft already exists for today. Review it or use force=True to create a separate draft.")
    recent_questions, history_hashes = _recent_questions(500)
    all_questions=[]; all_hashes=set(history_hashes); all_stems=list(recent_questions)
    for level_idx,(level,count) in enumerate(DAILY_COUNTS.items()):
        base_progress = 5 if level_idx==0 else 42
        report(f"Generating {level} questions", base_progress, f"Recovering individual valid candidates; target {count}")
        pool = TOPIC_POOLS.get(level, TOPIC_POOLS["Basic"])
        candidates = _generate_level(level,count,pool,all_stems,progress_callback=lambda data, lvl=level, p=base_progress: level_progress(data, lvl, p))
        selected_by_level[level] = len(candidates)
        candidates = _audit_and_repair(candidates,level,all_stems,all_hashes,progress_callback)
        if len(candidates)!=count: raise ValueError(f"{level}: expected {count}, got {len(candidates)}; no draft saved.")
        # Check the level against history and all earlier accepted levels; replace only the conflicting slot.
        for pass_no in range(3):
            issues=[]; local_hashes=set(); local_stems=[]
            for i,item in enumerate(candidates):
                digest=_question_hash(item["question"])
                if digest in all_hashes or digest in local_hashes or any(_is_near_duplicate(item["question"],s) for s in all_stems+local_stems): issues.append(i)
                else: local_hashes.add(digest); local_stems.append(item["question"])
            if not issues: break
            if pass_no==2: raise ValueError(f"{level}: duplicate repair did not pass; no draft saved.")
            candidates=_replace_indices(candidates,issues,level,all_stems,all_hashes,["Avoid duplicates flagged by final structural check"],progress_callback)
            candidates=_audit_and_repair(candidates,level,all_stems,all_hashes,progress_callback)
        all_questions.extend(candidates); all_hashes.update(_question_hash(q["question"]) for q in candidates); all_stems.extend(q["question"] for q in candidates)
        selected_by_level[level] = len(candidates); validated_by_level[level] = len(candidates)
        report(f"{level} questions validated", 36 if level_idx==0 else 72, f"{len(candidates)}/{count} passed")
    if len(all_questions)!=60 or sum(q["level"]=="Basic" for q in all_questions)!=30 or sum(q["level"]=="Banking Prelims" for q in all_questions)!=30:
        raise RuntimeError("Internal count mismatch; expected exactly 30 Basic + 30 Banking Prelims.")
    # Final combined audit catches cross-level semantic/template repetitions. Repair only flagged indices.
    for round_no in range(1,4):
        report("Final combined-set audit",76+(round_no-1)*5,f"Auditing all 60 questions; round {round_no}/3",selected=60,validated=60)
        issues=_audit_questions(all_questions,"combined Basic + Banking Prelims set",recent_questions)
        if not issues: break
        indices=sorted({int(x["index"]) for x in issues})
        if round_no==3: raise ValueError("Combined-set audit failed after 3 rounds; no draft saved: "+"; ".join(f"Q{x['index']+1}: {x['reason']}" for x in issues[:6]))
        by_level={}
        for idx in indices: by_level.setdefault(all_questions[idx]["level"],[]).append(idx)
        for level, slots in by_level.items():
            other_stems=recent_questions+[q["question"] for i,q in enumerate(all_questions) if i not in set(slots)]+[all_questions[i]["question"] for i in slots]
            feedback=[f"Q{i+1}: "+next((x["reason"] for x in issues if int(x["index"])==i),"quality issue") for i in slots]
            replacements=_generate_level(level,len(slots),TOPIC_POOLS.get(level),other_stems,feedback,progress_callback)
            for idx,replacement in zip(slots,replacements): all_questions[idx]=replacement
    else:
        raise ValueError("Combined-set audit failed; no draft saved.")
    # Revalidate every final item with duplicate checks across the entire set and history.
    seen_hashes=set(history_hashes); seen_stems=list(recent_questions)
    for i,item in enumerate(all_questions):
        cleaned=_clean_question(item,item["level"]); _deterministic_quality_check(cleaned)
        digest=_question_hash(cleaned["question"])
        if digest in seen_hashes or any(_is_near_duplicate(cleaned["question"],s) for s in seen_stems):
            raise ValueError(f"Final duplicate detected at question {i+1}; no draft saved.")
        seen_hashes.add(digest); seen_stems.append(cleaned["question"]); all_questions[i]=cleaned
    # Shuffle options without changing answer meaning.
    for item in all_questions:
        correct_text=item["options"][item["correct_option_id"]]
        random.shuffle(item["options"])
        item["correct_option_id"]=item["options"].index(correct_text)
    selected_by_level.update({"Basic": 30, "Banking Prelims": 30}); validated_by_level.update({"Basic": 30, "Banking Prelims": 30})
    report("Saving unapproved grammar draft",96,"All checks passed; saving 60 questions")
    set_id,now=_save_draft(today,all_questions)
    report("Draft saved — ready for human review",100,"60/60 questions saved; nothing published","completed")
    return {"set_id":set_id,"quiz_date":today,"status":"draft","questions":all_questions,"created_at":now}

def get_latest_set():
    init_db()
    with _connect() as db: row=db.execute("SELECT * FROM grammar_sets ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row: return None
    result=dict(row); result["questions"]=json.loads(result.pop("questions_json")); return result

def get_set(set_id=None):
    init_db()
    with _connect() as db:
        row=db.execute("SELECT * FROM grammar_sets WHERE set_id=?",(set_id,)).fetchone() if set_id else db.execute("SELECT * FROM grammar_sets ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row: return None
    result=dict(row); result["questions"]=json.loads(result.pop("questions_json")); return result

def set_status(set_id,status,**fields):
    allowed={"draft","approved","publishing","published","partial","rejected"}
    if status not in allowed: raise ValueError(f"Unsupported grammar-set status: {status}")
    allowed_fields={"approved_at","published_at","target_group","error"}
    assignments=["status=?"]; values=[status]
    for key,value in fields.items():
        if key not in allowed_fields: raise ValueError(f"Unsupported field: {key}")
        assignments.append(f"{key}=?"); values.append(value)
    values.append(set_id); init_db()
    with _connect() as db:
        cur=db.execute(f"UPDATE grammar_sets SET {', '.join(assignments)} WHERE set_id=?",values)
        if cur.rowcount!=1: raise ValueError("Grammar set not found.")

def status_summary():
    latest=get_latest_set()
    if not latest: return "No grammar set exists yet. Use /grammar_generate to create today's draft."
    qs=latest["questions"]; counts={lvl:sum(1 for q in qs if q.get("level")==lvl) for lvl in DAILY_COUNTS}
    return f"Grammar set: {latest['quiz_date']} | Status: {latest['status']} | Basic {counts['Basic']}/30, Prelims {counts['Banking Prelims']}/30, Total {len(qs)}/60 | ID {latest['set_id'][:8]}"

def ensure_legacy_delivery(set_id, group_id, published_at=None):
    """Backfill a delivery record for a group published by the pre-tracking version."""
    if not group_id:
        return
    init_db()
    with _connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO grammar_deliveries (set_id, group_id, status, started_at, completed_at) VALUES (?, ?, 'published', ?, ?)",
            (set_id, str(group_id), published_at or datetime.now(IST).isoformat(), published_at or datetime.now(IST).isoformat()),
        )


def repair_known_question_issues(set_id):
    """Repair the three specifically identified defects in the saved 60-question set."""
    draft = get_set(set_id)
    if not draft:
        raise RuntimeError("Grammar set not found.")
    changed = False
    for q in draft["questions"]:
        question = str(q.get("question", ""))
        explanation = str(q.get("explanation", ""))
        # Fix the malformed option that would produce: "has has always reviewed".
        if "auditor has" in question.lower() and "reviewed the financial statements" in question.lower():
            for i, option in enumerate(q.get("options", [])):
                if str(option).strip().lower() == "has always":
                    q["options"][i] = "always"
                    changed = True
            q["question"] = re.sub(r"\s+", " ", question).strip()
        # Replace the known placeholder explanation with a useful exam-focused explanation.
        if "standard vocabulary options" in explanation.lower() or "selecting a standard replacement test" in explanation.lower():
            q["explanation"] = "Choose the option that best preserves the sentence's intended meaning and grammatical structure. Eliminate choices that do not fit the context."
            changed = True
        # Correct the false blanket rule about comparative adjectives requiring 'the'.
        if "more feasible" in question.lower() and ("comparative degree" in explanation.lower() or "must be used with the" in explanation.lower()):
            q["explanation"] = "Use 'more feasible' to compare two choices. The article 'the' is not automatically required with every comparative; use it only in structures where the grammar and meaning call for it."
            changed = True
        # Every question has the same fixed timer, regardless of difficulty label.
        if q.get("time_limit_seconds") != 20:
            q["time_limit_seconds"] = 20
            changed = True
    if changed:
        init_db()
        with _connect() as db:
            db.execute("UPDATE grammar_sets SET questions_json=? WHERE set_id=?", (json.dumps(draft["questions"], ensure_ascii=False), set_id))
    return draft, changed


def publish_to_group(set_id, group_id):
    """Publish the same approved question set to each approved group at most once."""
    draft = get_set(set_id)
    if not draft or draft["status"] != "publishing":
        raise RuntimeError("Grammar set must be marked publishing before delivery.")
    group_id = str(group_id)
    if group_id not in {str(x) for x in generator.approved_quiz_groups()}:
        raise RuntimeError("Selected group is not currently approved.")

    # Legacy safeguard: the old version tracked only one target group globally.
    if draft.get("status") == "published" and str(draft.get("target_group") or "") == group_id:
        raise RuntimeError("This set was already published to this group. Duplicate delivery is blocked.")

    repair_known_question_issues(set_id)
    draft = get_set(set_id)
    questions = draft["questions"]
    if len(questions) != 60 or sum(q.get("level") == "Basic" for q in questions) != 30 or sum(q.get("level") == "Banking Prelims" for q in questions) != 30:
        raise RuntimeError("Expected exactly 30 Basic + 30 Banking Prelims questions.")
    for idx, q in enumerate(questions, 1):
        if len(f"Q{idx}. {q['question']}") > 300:
            raise RuntimeError(f"Question {idx} exceeds Telegram's limit.")
        if len(q.get("options", [])) != 4 or any(not x or len(x) > 100 for x in q["options"]):
            raise RuntimeError(f"Question {idx} has invalid options.")
        if int(q.get("correct_option_id", -1)) not in range(4):
            raise RuntimeError(f"Question {idx} has invalid answer index.")
        q["time_limit_seconds"] = 20
        if len(q.get("explanation", "")) > 200:
            raise RuntimeError(f"Question {idx} explanation exceeds Telegram's limit.")

    now = datetime.now(IST).isoformat()
    init_db()
    with _connect() as db:
        prior = db.execute("SELECT status FROM grammar_deliveries WHERE set_id=? AND group_id=?", (set_id, group_id)).fetchone()
        if prior:
            raise RuntimeError(f"Delivery to this group is already recorded as '{prior['status']}'. Duplicate delivery is blocked.")
        db.execute("INSERT INTO grammar_deliveries (set_id, group_id, status, started_at) VALUES (?, ?, 'publishing', ?)", (set_id, group_id, now))

    quiz_id = datetime.now(IST).strftime("%Y%m%d") + "-grammar-" + uuid.uuid4().hex[:8]
    generator.init_score_db()
    with sqlite3.connect(generator.SCORE_DB) as db:
        db.execute("INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, 60, ?, 'publishing', 'grammar', 'DAILY ENGLISH GRAMMAR')", (quiz_id, now, json.dumps([group_id])))
    sent = 0
    try:
        generator.send_message(group_id, f"🪷 <b>DAILY ENGLISH GRAMMAR QUIZ</b>\n📅 {draft['quiz_date']}\n🟢 Basic: 30 | 🔵 Banking Prelims: 30\n60 questions • 20 seconds each\nCreated by PH")
        for index, q in enumerate(questions, 1):
            payload = {"chat_id": group_id, "question": f"Q{index}. {q['question']}", "options": json.dumps(q["options"], ensure_ascii=False), "type": "quiz", "correct_option_id": str(int(q["correct_option_id"])), "is_anonymous": "false", "allows_multiple_answers": "false", "explanation": str(q.get("explanation", ""))[:200], "open_period": "20"}
            result = generator.telegram_api("sendPoll", payload=payload)
            generator.register_poll(result, quiz_id, group_id, index, q["question"], int(q["correct_option_id"]), result.get("message_id"))
            sent += 1
            # Every poll auto-closes after 20 seconds. The gap is only between questions.
            if index < len(questions):
                time.sleep(20)
                generator.send_message(group_id, f"⏱️ <b>Question {index} has closed.</b> Question {index + 1} starts in 3 seconds…")
                time.sleep(3)
        # Telegram closes the final poll automatically after its 20-second open period.
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET created_at=?, status='published' WHERE quiz_id=?", (datetime.now(IST).isoformat(), quiz_id))
        with _connect() as db:
            db.execute("UPDATE grammar_deliveries SET status='published', quiz_id=?, completed_at=? WHERE set_id=? AND group_id=?", (quiz_id, datetime.now(IST).isoformat(), set_id, group_id))
    except Exception as exc:
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET status='partial' WHERE quiz_id=?", (quiz_id,))
        with _connect() as db:
            db.execute("UPDATE grammar_deliveries SET status='partial', quiz_id=?, error=? WHERE set_id=? AND group_id=?", (quiz_id, str(exc)[:500], set_id, group_id))
        raise
    return sent
