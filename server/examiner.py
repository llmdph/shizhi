"""问资料 → 出题 → 评分 → 继续追问或安排复习。模型不能直接改变状态。"""
import json
from enum import StrEnum

from fastapi import HTTPException
from pydantic import Field

from . import config, model
from .agent import research
from .db import database
from .materials import Chunk, Output, Sentence, cloze
from .retrieval import retrieve
from .reviews import record_answer, review_result


class State(StrEnum):
    ASKING = 'asking'
    PASSED = 'passed'
    NO_EVIDENCE = 'no_evidence'


class Lesson(Output):
    explanation: Sentence
    sources: list[int] = Field(max_length=6)
    question: Sentence | None
    reference: Sentence | None


class Grade(Output):
    score: int = Field(ge=0, le=100)
    feedback: Sentence
    follow_up: Sentence | None


class InterviewGrade(Grade):
    interview_feedback: Sentence


def require(row):
    if row is None:
        raise HTTPException(404, '没有找到这项学习内容。')
    return row


def read_thread(db, thread_id: int) -> dict:
    row = require(db.execute('''SELECT id,material_id,topic_id,mode,state,query,explanation,
        sources,question,created FROM threads WHERE id=?''', (thread_id,)).fetchone())
    attempts = db.execute('''SELECT turn,answer,score,feedback,follow_up,report FROM attempts
                             LEFT JOIN voice_reports USING(thread_id,turn)
                             WHERE thread_id=? ORDER BY turn''', (thread_id,)).fetchall()
    history = []
    for attempt in attempts:
        item = dict(attempt)
        report = item.pop('report')
        if report:
            item['voice'] = json.loads(report)
        history.append(item)
    return {**row, 'sources': json.loads(row['sources']), 'attempts': history,
            'pass_score': config.PASS_SCORE,
            'review': review_result(db, thread_id) if history else None}


async def begin(material_id: int, topic_id: int | None, query: str | None, *, on_created=None) -> dict:
    mode = 'ai' if config.MODEL else 'local'
    with database() as db:
        material = require(db.execute('SELECT title,summary FROM materials WHERE id=?',
                                      (material_id,)).fetchone())
        topics = db.execute('SELECT * FROM topics WHERE material_id=?', (material_id,)).fetchall()
        topic = None
        if topic_id is not None:
            topic = require(next((t for t in topics if t['id'] == topic_id), None))
            active = db.execute('''SELECT id FROM threads WHERE topic_id=? AND mode=?
                AND query IS NULL AND state='asking' ORDER BY id DESC LIMIT 1''', (topic_id, mode)).fetchone()
            if active and not on_created:
                return read_thread(db, active['id'])
            source = db.execute('''SELECT number,heading,body FROM chunks WHERE material_id=?
                                  AND number=?''', (material_id, topic['source'])).fetchone()
            initial = [dict(source)]
    session = research.Research(query, [])
    if topic is None:
        # 资料考官只能依据本资料回答。自由提问允许补全检索词，指定考点仍使用固定原文。
        if research.skip_read(query):
            initial = []
            session.remaining = 0
        else:
            decision = await research.route({'request': query, 'materials': [material], 'attachments': []}, [])
            term = decision.query if config.SEARCH_ASSIST and config.MODEL and decision.mode != 'skip' else query
            session.accept(term, extra=False)
            initial = await retrieve(material_id, term)
    evidence = {s['number']: s for s in initial}

    async def lookup(text):
        found = await retrieve(material_id, text, 3)
        evidence.update({r['number']: r for r in found})
        return found

    async def search(text: str) -> list[dict]:
        return await lookup(text) if session.accept(text, extra=True) else []

    def passages():
        return [{'ref': s['number'], 'body': s['heading'] + '\n' + s['body']} for s in evidence.values()]

    review = await session.review(passages, lookup)
    if review:
        evidence = {n: evidence[n] for n in review.relevant}
    initial = list(evidence.values())

    def check(lesson: Lesson):
        if not lesson.sources:
            if topic is not None or lesson.question or lesson.reference:
                raise ValueError('没有依据时不应出题，指定考点练习必须引用原文。')
        elif not lesson.question or not lesson.reference or not set(lesson.sources) <= evidence.keys():
            raise ValueError('必须提供问题、参考答案，并且只引用已读到的片段编号。')
        elif topic and topic['source'] not in lesson.sources:
            raise ValueError('必须依据指定考点出题。')

    if config.MODEL:
        instruction = ('你是耐心的学习教练。先用中文根据原文解答用户的问题，再用一个迁移应用题检查理解。'
            '资料不足且有查阅工具时可补查缺失内容。若 evidence_complete 为 false，说明依据不足的部分。'
            'sources 填所用原文编号，最相关的放在第一位。'
            '原文不能支持回答时，请解释原因并返回空 sources，question 和 reference 为 null。'
            '如果是指定考点练习，请直接出一道简洁的问题，explanation 只说明考查目标，不能透露答案。'
            'reference 是仅供评分使用的参考答案，必须有原文依据。')
        lesson = await model.structured(instruction, {
            'title': material['title'], 'summary': material['summary'][:900],
            'query': query, 'topic': topic['title'] if topic else None,
            'suggested_question': topic['question'] if topic and topic['reference'] != topic['blank'] else None,
            'evidence_complete': review.enough if review else None,
            'sources': initial}, Lesson, search=search if session.remaining and not review else None, check=check)
    elif initial:
        source = initial[0]
        question, reference = cloze(Chunk(**source))
        lesson = Lesson(explanation=source['body'] if query else '根据学习资料，回忆原文中的关键词。',
                        sources=[source['number']], question=question, reference=reference)
    else:
        lesson = Lesson(explanation='没有找到相关原文，请换用资料里的关键词再试。',
                        sources=[], question=None, reference=None)
    sources = [evidence[n] for n in dict.fromkeys(lesson.sources)]
    if not topic and sources:
        # 同一段可能对应多个考点，不能把一次自由问答的成绩随意记给其中一个。
        candidates = [t for t in topics if t['source'] == sources[0]['number']]
        topic = candidates[0] if len(candidates) == 1 else None
    state = State.ASKING if lesson.question else State.NO_EVIDENCE
    stamp = config.now().isoformat()
    with database(write=True) as db:
        require(db.execute('SELECT id FROM materials WHERE id=?', (material_id,)).fetchone())
        db.execute('UPDATE materials SET opened=? WHERE id=?', (stamp, material_id))
        tid = db.execute('''INSERT INTO threads(material_id,topic_id,mode,state,query,explanation,
                        sources,question,reference,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                        (material_id, topic['id'] if topic else None, mode, state, query, lesson.explanation,
                         json.dumps(sources, ensure_ascii=False), lesson.question, lesson.reference, stamp, stamp)).lastrowid
        if on_created:
            on_created(db, tid)
        return read_thread(db, tid)


def check_grade(grade: Grade):
    if grade.score < config.PASS_SCORE and not grade.follow_up:
        raise ValueError('未达标时必须针对薄弱处提供追问。')
    if grade.score >= config.PASS_SCORE and grade.follow_up is not None:
        raise ValueError('已达标，follow_up 必须为 null。')


def check_turn(session: dict, turn: int):
    if session['state'] != State.ASKING or turn != len(session['attempts']) + 1:
        raise HTTPException(409, '这道题已经提交过，请重新打开练习。')


async def answer(thread_id: int, turn: int, text: str, voice: dict | None = None) -> dict:
    with database() as db:
        session = read_thread(db, thread_id)
        check_turn(session, turn)
        reference = db.execute('SELECT reference FROM threads WHERE id=?', (thread_id,)).fetchone()[0]
    if session['mode'] == 'ai':
        # TODO(agent-learning): 用评分样例测量提示词调整对同一回答的评分波动。
        instruction = (
            f'你是考官。依据原文、参考答案和历次回答，评估学习者对原题的理解，给出 0 到 100 的整数分。'
            f'评分考虑正确性、完整性和推理。用中文给出具体反馈。低于 {config.PASS_SCORE} 分时，'
            '反馈只肯定已答对的部分，指出一个仍需思考的方向。follow_up 只问一个简短的问题。'
            '未达标时，所有字段都不得说出学习者尚未答出的结论、关键数字、条件或步骤，也不要引用包含答案的原文。'
            '例如缺少期限时，可以问“你会怎样判断是否超期？”，不要报出具体期限。'
            '达标时说明答对的依据，follow_up 为 null。')
        if voice is not None:
            instruction += ('这是面试口述后的校对稿。内容分独立评定，不因口语表达或转写误差扣分。'
                            '另用 interview_feedback 点评是否直接回答、依据和例子是否具体，'
                            '引用一句回答给出一条可操作的改进建议。不得推测声音、性格或情绪。'
                            '需要追问时，像面试官一样就遗漏处问一个简短的具体问题。')
        history = [{k: v for k, v in item.items() if k != 'voice'} for item in session['attempts'][-5:]]
        grade = await model.structured(instruction,
            {'sources': session['sources'], 'original_question': session['question'],
             'reference': reference, 'history': history, 'answer': text},
            InterviewGrade if voice is not None else Grade, check=check_grade)
        if voice is not None:
            voice['interview_feedback'] = grade.interview_feedback
    else:
        correct = reference.casefold() in text.casefold()
        hint = f'共 {len(reference)} 个字符' if len(reference) < 2 or turn == 1 else f'首字是“{reference[0]}”'
        grade = Grade(score=100 if correct else 0,
                      feedback='关键词正确，记住了！' if correct else f'还没找到原文中的关键词，{hint}。',
                      follow_up=None if correct else session['question'])
    state = State.PASSED if grade.score >= config.PASS_SCORE else State.ASKING
    with database(write=True) as db:
        # 等待模型时不占用写锁，提交前重新核对轮次，防止并发回答重复计分。
        current = read_thread(db, thread_id)
        if current['state'] != State.ASKING or len(current['attempts']) + 1 != turn:
            raise HTTPException(409, '这道题已有新回答，请重新打开练习。')
        moment = config.now()
        db.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?,?)',
                   (thread_id, turn, text, grade.score, grade.feedback, grade.follow_up, moment.isoformat()))
        if voice is not None:
            db.execute('INSERT INTO voice_reports VALUES(?,?,?)',
                       (thread_id, turn, json.dumps(voice, ensure_ascii=False)))
        db.execute('UPDATE threads SET state=?, updated=? WHERE id=?', (state, moment.isoformat(), thread_id))
        db.execute('''UPDATE conversations SET updated=?,revision=revision+1
                      WHERE id IN (SELECT conversation_id FROM chat_messages WHERE thread_id=?)''',
                   (moment.isoformat(), thread_id))
        if current['topic_id'] is not None:
            record_answer(db, current['topic_id'], thread_id, turn, grade.score, current['mode'], moment)
        return read_thread(db, thread_id)
