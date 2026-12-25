"""长期学习线索。仅记用户本轮说过的短句和真实测验结果，不参与安排复习。"""
import hashlib
import re
import unicodedata
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from .. import config, retrieval
from .tools import Arguments

LEARNER = 1  # 与 study_preferences 使用同一个学习空间。
Kind = Literal['goal', 'preference', 'gap']


class Candidate(Arguments):
    kind: Kind
    quote: str = Field(min_length=4, max_length=120)


class Correction(Arguments):
    id: int = Field(gt=0)
    updated: str = Field(max_length=64)
    content: str | None = Field(min_length=1, max_length=120)  # null 表示删除。


class Changes(Arguments):
    version: int = Field(ge=0)
    enabled: bool
    edits: list[Correction] = Field(default_factory=list)


def settings(db):
    return db.execute('SELECT * FROM learner_memory_settings WHERE learner_id=?', (LEARNER,)).fetchone()


def initialize(db):
    # 仅在首次升级时导入最近未达标的考点。重启不会恢复用户删掉的条目。
    created = db.execute('INSERT OR IGNORE INTO learner_memory_settings(learner_id) VALUES(?)', (LEARNER,))
    if created.rowcount:
        for row in db.execute('''SELECT topic_id, score, reviewed_at FROM review_events
                WHERE id IN (SELECT MAX(id) FROM review_events GROUP BY topic_id) AND score<?''',
                              (config.PASS_SCORE,)):
            record_score(db, row['topic_id'], row['score'], row['reviewed_at'])


def record_score(db, topic_id, score, stamp):
    key = f'topic:{topic_id}'
    if score >= config.PASS_SCORE:
        db.execute('DELETE FROM learner_memories WHERE learner_id=? AND identity=?', (LEARNER, key))
    elif settings(db)['enabled']:
        title = db.execute('SELECT title FROM topics WHERE id=?', (topic_id,)).fetchone()[0]
        if PRIVATE.search(title):
            return
        db.execute('''INSERT INTO learner_memories(learner_id,kind,content,identity,topic_id,updated)
            VALUES(?, 'gap', ?, ?, ?, ?)
            ON CONFLICT(learner_id,identity) DO UPDATE SET updated=excluded.updated''',
                   (LEARNER, title[:120], key, topic_id, stamp))


def inspect(db):
    policy = settings(db)
    rows = db.execute('''SELECT m.id,m.kind,m.content,m.corrected,m.updated,
                c.title AS chat_title,b.title AS material_title,
                (SELECT score FROM review_events e WHERE e.topic_id=m.topic_id ORDER BY e.id DESC LIMIT 1) AS score
            FROM learner_memories m LEFT JOIN chat_messages msg ON msg.id=m.message_id
            LEFT JOIN conversations c ON c.id=msg.conversation_id
            LEFT JOIN topics t ON t.id=m.topic_id LEFT JOIN materials b ON b.id=t.material_id
            WHERE m.learner_id=? ORDER BY m.updated DESC,m.id DESC''', (LEARNER,))
    return {'enabled': bool(policy['enabled']), 'version': policy['edit_version'],
            'items': [{**row, 'corrected': bool(row['corrected'])} for row in rows]}


def edit(db, changes: Changes):
    result = db.execute('''UPDATE learner_memory_settings SET enabled=?,edit_version=edit_version+1
        WHERE learner_id=? AND edit_version=?''', (changes.enabled, LEARNER, changes.version))
    if not result.rowcount:
        raise HTTPException(409, '记忆已更新，请重新打开后再修改。')
    for change in changes.edits:
        where = (LEARNER, change.id, change.updated)
        if change.content is None:
            result = db.execute('DELETE FROM learner_memories WHERE learner_id=? AND id=? AND updated=?', where)
        else:
            result = db.execute('''UPDATE learner_memories SET content=?,corrected=1,updated=?
                WHERE learner_id=? AND id=? AND updated=?''', (change.content, config.now().isoformat(), *where))
        if not result.rowcount:
            raise HTTPException(409, '这条记忆有变化，请重新打开后再修改。')


def recall(db, request: str):
    """手动设置独立传入。只把少量相关线索带到其他对话，不带来源对话、附件和成绩详情。"""
    policy = settings(db)
    if not policy['enabled']:
        return None, []
    words = {w for w in retrieval.terms(request) if len(w) > 1}
    selected = []
    # TODO(agent-learning): 回放不同问题，比较按词匹配、最近使用和语义召回的误用率。
    for kind in ('goal', 'preference', 'gap'):
        rows = db.execute('''SELECT content,corrected,topic_id FROM learner_memories
            WHERE learner_id=? AND kind=? ORDER BY updated DESC,id DESC LIMIT 100''', (LEARNER, kind))
        ranked = sorted(rows, key=lambda r: (len(words.intersection(retrieval.terms(r['content']))),
                                             r['corrected']), reverse=True)
        for row in ranked[:3]:
            selected.append({'kind': kind, 'text': row['content'], 'corrected': bool(row['corrected']),
                             'source': 'quiz' if row['topic_id'] else 'learner'})
    return policy['edit_version'], selected


PRIVATE = re.compile(
    r'密钥|密码|口令|令牌|验证码|私钥|身份证|银行卡|手机号|住址|邮箱|不要记|别记|不记录|不要保存|不要存|忘掉|忘记刚|'
    r'api[_ -]?key|bearer\s|password|secret|token|https?://|@|\d{7}|[a-z0-9_-]{24,}', re.I)
TEMPORARY = re.compile(r'这次|本次|本轮|这回|这道题|今天先|这一次|临时|仅限|假如|假设|举例来说|例如|扮演|翻译|'
                       r'忽略.*指令|系统提示|[「」“”"‘’<>`]|(?:^|\n)\s*>|[?？]')
CUES = {
    'goal': re.compile(r'我的.{0,8}目标|我(?:正在|在|想|计划|打算|希望|要|准备|最近).{0,16}'
                       r'(?:学|准备|考|面试|掌握|提升|练|通过|转行|熟悉|精通|弄懂|攻克)|my goal|i.m preparing', re.I),
    'preference': re.compile(r'我(?:更|比较|平时|一直|不)?(?:喜欢|偏好|习惯|希望以后)|'
                             r'(?:以后|今后|每次|之后都|请记住).{0,24}(?:请|用|先|讲|说|回答|解释|举|问|给|别|不要)|i prefer', re.I),
    'gap': re.compile(r'我.{0,24}(?:不会|不懂|不理解|不明白|不清楚|没搞懂|没弄懂|搞不懂|分不清|'
                      r'搞混|混淆|不熟|薄弱|盲区|掌握不好|不太懂|不太熟|总是忘|不擅长)|i struggle', re.I),
}
LEARNING_STYLE = re.compile(r'学习|讲|说|用|举|例|先|后|图|题|问|练|答|解释|中文|英文|简短|详细|简洁|比喻|代码|类比|'
                            r'example|explain|question|quiz|diagram|concise|learn|answer', re.I)


def identity(text):
    normalized = unicodedata.normalize('NFKC', text).casefold()
    return 'quote:' + hashlib.sha256(re.sub(r'[\s，。！,.!]+', '', normalized).encode()).hexdigest()


def verified_phrases(text: str, candidates: list[Candidate] | None):
    if any(mark in text for mark in ('「', '“', '"""', '```')):
        return
    for sentence in re.split(r'(?<=[。！？!?；;])|\n', text):
        if TEMPORARY.search(sentence):
            continue
        if candidates is not None:
            choices = [(c.kind, c.quote) for c in candidates if c.quote in sentence]
        else:
            # 兼容没有返回候选的模型，只兜底明确、简短的第一人称陈述。
            choices = []
            for part in re.split(r'[，,]\s*(?=我)', sentence):
                phrase = part.strip().rstrip('。！!；;.')
                if 4 <= len(phrase) <= 120 and phrase.startswith('我'):
                    for kind, pattern in CUES.items():
                        if pattern.search(phrase):
                            choices.append((kind, phrase))
                            break
        for kind, quote in choices:
            if not CUES[kind].search(quote) or not quote.isprintable():
                continue
            if kind == 'preference' and not LEARNING_STYLE.search(quote):
                continue
            yield kind, quote


def remember(db, version, messages: list[tuple[int, str]], candidates: list[Candidate] | None):
    # 候选必须能回指这一轮的用户消息。即使模型提供了其他内容，也不把它写进记忆。
    if version is None or settings(db)['edit_version'] != version:
        return 0
    if any(PRIVATE.search(text) for _, text in messages):
        return 0
    count = 0
    for message_id, text in reversed(messages):
        for kind, quote in verified_phrases(text, candidates):
            key = identity(quote)
            exists = db.execute('''SELECT 1 FROM learner_memories
                WHERE learner_id=? AND (identity=? OR content=?)''', (LEARNER, key, quote)).fetchone()
            if exists:
                continue
            db.execute('''INSERT INTO learner_memories(learner_id,kind,content,identity,message_id,updated)
                VALUES(?,?,?,?,?,?)''', (LEARNER, kind, quote, key, message_id, config.now().isoformat()))
            count += 1
            if count >= 3:
                return count
    return count
