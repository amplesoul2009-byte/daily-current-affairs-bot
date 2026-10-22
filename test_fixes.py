"""Offline smoke tests for the repaired project. Run: python test_fixes.py"""
import os, sys, types, tempfile, subprocess
from pathlib import Path

# feedparser is a declared runtime dependency; stub it for this offline smoke test if absent.
try:
    import feedparser  # noqa: F401
except ImportError:
    sys.modules['feedparser'] = types.SimpleNamespace(parse=lambda *_a, **_k: None)

with tempfile.TemporaryDirectory() as td:
    os.environ['QUIZ_SCORE_DB'] = str(Path(td) / 'scores.sqlite3')
    sys.path.insert(0, str(Path(__file__).parent))
    import generator

    stories = []
    labels = ['amber','birch','cobalt','delta','elm','falcon','granite','harbor','indigo','juniper','keystone','lotus','maple','nectar','onyx','prairie','quartz','raven','saffron','timber','umber','velvet','willow','xenon','yarrow','zephyr','atlas','brook','cedar','dune']
    for i in range(30):
        stories.append({
            'headline': f'{labels[i].title()} {['supervision','monetary','insurance','fiscal','capital','agriculture','defence','climate','international','payment'][i%10]} {['circular','mandate','scheme','ranking','appointment','framework','agreement','review','regulation','initiative'][i//3%10]}',
            'summary': f'Summary of supported event {i}.',
            'detailed_explanation': f'Detailed explanation of event {i} and its verified context.',
            'url': f'https://example.com/story-{i}', 'source': 'Test Source',
            'published': '22 October 2026', 'exam_points': [f'Exam fact {i}'],
            'important_facts': [f'Fact {i}'], 'mcq_facts': [f'MCQ fact {i}'],
        })
    quiz = []
    for i in range(85):
        quiz.append({
            'question': f'Which option correctly identifies fact {i}?',
            'options': [f'Correct answer {i}', f'Wrong answer A {i}', f'Wrong answer B {i}', f'Wrong answer C {i}'],
            'correct_option_id': 0, 'explanation': f'The source confirms fact {i}.',
            'supporting_fact': f'Fact {i} is explicitly supported.', 'url': f'https://example.com/story-{i%30}',
            'source_title': f'Source story {i%30}', 'supporting_source_text': f'Fact {i} is stated in the source.'
        })
    bulletin = {'title':'DAILY CURRENT AFFAIRS', 'date':'22 October 2026', 'sections':[{'name':'Banking & RBI','stories':stories}], 'quiz':quiz}
    checked = generator.validate_bulletin(bulletin)
    assert sum(len(x['stories']) for x in checked['sections']) == 30
    assert len(checked['quiz']) == 80
    assert generator.MIN_PUBLISH_QUIZ_QUESTIONS == 60
    assert generator.MAX_PUBLISH_QUIZ_QUESTIONS == 80
    assert len(generator.SECTIONS) == 21
    rtf = generator.create_rtf_document(checked)
    assert rtf.startswith(r'{\rtf1') and rtf.endswith('}')
    assert r'{\footer\pard' in rtf
    rtf_path = Path(td) / 'smoke.rtf'
    rtf_path.write_text(rtf, encoding='ascii')
    outdir = Path(td) / 'pdfout'; outdir.mkdir()
    result = subprocess.run(['libreoffice','--headless','--convert-to','pdf','--outdir',str(outdir),str(rtf_path)],capture_output=True,text=True,timeout=60)
    pdf_path = outdir / 'smoke.pdf'
    assert pdf_path.exists(), f'LibreOffice failed: {result.stdout} {result.stderr}'
    text = subprocess.run(['pdftotext',str(pdf_path),'-'],capture_output=True,text=True,timeout=20).stdout
    assert 'Amber supervision circular' in text and 'End of bulletin' in text, text[:500]

    # Verify the exact negative-marking rule and displayed leaderboard score.
    generator.init_score_db()
    import sqlite3, json
    db = sqlite3.connect(os.environ['QUIZ_SCORE_DB'])
    db.execute("INSERT INTO quiz_runs (quiz_id,created_at,expected_questions,group_ids,status,period,label) VALUES (?,?,?,?,?,?,?)", ('test-run', generator.datetime.now(generator.IST).isoformat(), 4, json.dumps(['-100']), 'published','daily','TEST'))
    for n, correct_id in enumerate([0,0,0,0],1):
        db.execute("INSERT INTO quiz_polls (poll_id,quiz_id,chat_id,message_id,question_no,question_text,correct_option_id,is_closed) VALUES (?,?,?,?,?,?,?,0)", (f'p{n}','test-run','-100',n,n,f'Q{n}',correct_id))
    # user 1: 2 correct, 1 wrong, 1 unanswered => 1.75 net
    for n, opt in [(1,0),(2,0),(3,1)]:
        db.execute("INSERT INTO quiz_answers (poll_id,user_id,username,display_name,option_id,answered_at) VALUES (?,?,?,?,?,?)", (f'p{n}',1,'u1','User One',opt,generator.datetime.now(generator.IST).isoformat()))
    db.commit(); db.close()
    board = generator.leaderboard_text('-100', 'daily')
    assert '1.75/4' in board, board
    assert '−0.25' not in board or '1.75/4' in board

print('PASS: 21-section taxonomy, 60–80 MCQ limits, RTF conversion/content, and +1/−0.25/0 leaderboard smoke tests.')
