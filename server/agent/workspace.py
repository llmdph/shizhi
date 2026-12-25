"""单学习空间的只读视图。只在工具实际执行时读取所需数据。"""
import asyncio
import json
import re
from typing import Literal

from pydantic import Field, model_validator

from .. import config, retrieval, reviews
from ..db import database
from . import learner_memory
from .tools import Arguments, ReadTool, Registry, SearchInput

PAGE = 12
LOCAL_ONLY = re.compile(r'(?:只|仅|限于)(?:用|看|查|参考|根据|使用|检索|限|在|从|基于|我|的|这|里|\s){0,8}'
                        r'(?:当前|本次|本轮|这次|本|这段|选中|所选|已选|关联)(?:的)?(?:会话|对话|资料|附件|文件|聊天)'
                        r'|(?:别|不要|不用|禁止|不许).{0,6}(?:其他|其它|别的|跨|历史|以前|过去|之前)(?:的)?(?:对话|会话|资料|聊天|记录)')


class PageInput(Arguments):
    keyword: str = Field(default='', max_length=80, description='可选，按原文短词或日期筛选，不填时按顺序浏览')
    offset: int = Field(default=0, ge=0, le=10_000_000)


class StudyInput(PageInput):
    section: Literal['materials', 'topics', 'practice', 'reviews', 'concepts', 'relations']
    course_id: int | None = Field(default=None, gt=0, le=2**63-1)
    material_id: int | None = Field(default=None, gt=0, le=2**63-1)


class HistoryInput(PageInput):
    section: Literal['conversations', 'messages', 'files']
    conversation_id: int | None = Field(default=None, gt=0, le=2**63-1)


class WorkspaceSearch(SearchInput):
    scope: Literal['materials', 'files', 'all'] | None = Field(default=None,
        description='默认只查资料库。查附件用 files，明确要一起查时用 all。指定附件编号时只查该附件。')
    course_id: int | None = Field(default=None, gt=0, le=2**63-1)
    material_id: int | None = Field(default=None, gt=0, le=2**63-1)
    file_id: int | None = Field(default=None, gt=0, le=2**63-1)
    overview: bool = Field(default=False, description='概览时，对没有命中关键词的资料也抽取代表段落')

    @model_validator(mode='after')
    def check_scope(self):
        if self.file_id and (self.course_id or self.material_id or self.scope == 'materials'):
            raise ValueError('附件独立于资料库，请单独查询。')
        if self.scope == 'files' and (self.course_id or self.material_id):
            raise ValueError('查附件不能指定课程或资料。')
        return self


def overview():
    """只取学习统计和提醒设置，不包含资料或对话内容。"""
    today = config.now().date()
    with database() as db:
        db.execute('BEGIN')
        result = dict(db.execute('''SELECT name,push_time,daily_limit,
        (SELECT COUNT(*) FROM courses) AS course_count,
        (SELECT COUNT(*) FROM materials) AS material_count,
        (SELECT COUNT(*) FROM topics) AS topic_count,
        (SELECT COUNT(last_pass) FROM topics) AS mastered,
        (SELECT COUNT(*) FROM attempts) AS attempt_count,
        (SELECT COUNT(*) FROM conversations) AS conversation_count,
        (SELECT COUNT(*) FROM chat_files WHERE status='ready') AS file_count,
        (SELECT COUNT(*) FROM reviews WHERE day=?1) AS today_scheduled,
        (SELECT COUNT(completed) FROM reviews WHERE day=?1) AS today_completed
        FROM settings WHERE id=1''', (today.isoformat(),)).fetchone())
        result['pass_score'] = config.PASS_SCORE
        result['week'], result['streak'] = reviews.activity(db, today)
    return result


def expression(raw):
    """只拿已保存的表达反馈，不带音频或供应商字段。"""
    report = json.loads(raw)
    result = {k: report[k] for k in ('seconds', 'pitch_span', 'characters_per_minute', 'tips') if k in report}
    result['pause_count'] = len(report.get('pauses') or [])
    delivery = report.get('delivery') or {}
    result.update({k: delivery[k] for k in ('tone', 'emphasis', 'fluency', 'confidence', 'tension',
                                           'evidence', 'suggestion') if k in delivery})
    return result


def browse(section, keyword='', course_id=None, material_id=None, conversation_id=None, offset=0):
    # SQL 片段只来自以下固定分支。模型只能填写筛选值。
    params = {'kw': keyword, 'course': course_id, 'book': material_id, 'chat': conversation_id,
              'learner': learner_memory.LEARNER, 'offset': offset, 'limit': PAGE + 1}
    chats = section in ('conversations', 'messages', 'files')
    where = ' WHERE (:course IS NULL OR m.course_id=:course) AND (:book IS NULL OR m.id=:book)'
    if chats:
        where = ' WHERE (:chat IS NULL OR c.id=:chat)'
    if section == 'courses':
        sql = '''SELECT c.id,c.name,c.description,COUNT(DISTINCT m.id) AS material_count,
            COUNT(t.id) AS topic_count,COUNT(t.last_pass) AS mastered,COUNT(*) OVER () AS total_courses
            FROM courses c LEFT JOIN materials m ON m.course_id=c.id LEFT JOIN topics t ON t.material_id=m.id'''
        where = ' WHERE 1=1'
        match, order = "c.name||' '||c.description", ' GROUP BY c.id ORDER BY c.updated DESC,c.id DESC'
    elif section == 'materials':
        sql = '''SELECT m.id,m.title,m.example,m.course_id,c.name AS course,m.created,
            substr(m.summary,1,350) AS summary,COUNT(t.id) AS topic_count,COUNT(t.last_pass) AS mastered
            FROM materials m LEFT JOIN courses c ON c.id=m.course_id LEFT JOIN topics t ON t.material_id=m.id'''
        match = "m.title||' '||COALESCE(c.name,'')||' '||m.created"
        order = ' GROUP BY m.id ORDER BY m.opened DESC,m.id DESC'
    elif section == 'topics':
        sql = '''SELECT m.id AS material_id,m.title AS material,t.id,t.section,t.title,t.source,t.last_pass,
            COALESCE(s.due_at,t.due) AS due,s.last_review_at,s.review_count,s.lapse_count,
            (SELECT score FROM review_events e WHERE e.topic_id=t.id ORDER BY e.id DESC LIMIT 1) AS last_score
            FROM topics t JOIN materials m ON m.id=t.material_id
            LEFT JOIN learner_item_states s ON s.topic_id=t.id'''
        match = "m.title||' '||t.section||' '||t.title||' '||COALESCE(s.due_at,t.due)"
        order = ' ORDER BY (last_score IS NOT NULL AND last_score<:pass) DESC,due,t.id'
        params['pass'] = config.PASS_SCORE
    elif section == 'practice':
        sql = '''SELECT m.id AS material_id,m.title AS material,h.id AS thread_id,h.topic_id,h.state,
            substr(h.query,1,240) AS query,substr(h.explanation,1,400) AS explanation,
            substr(h.question,1,400) AS question,a.turn,substr(a.answer,1,600) AS answer,a.score,
            substr(a.feedback,1,350) AS feedback,substr(a.follow_up,1,240) AS follow_up,
            COALESCE(a.created,h.created) AS created,v.report FROM threads h JOIN materials m ON m.id=h.material_id
            LEFT JOIN attempts a ON a.thread_id=h.id LEFT JOIN voice_reports v USING(thread_id,turn)'''
        match = "m.title||' '||COALESCE(h.query,'')||' '||COALESCE(h.question,'')||' '||COALESCE(a.answer,'')||' '||COALESCE(a.created,h.created)"
        order = ' ORDER BY created DESC,h.id DESC,a.turn DESC'
    elif section == 'reviews':
        sql = '''SELECT r.day,r.completed,t.title,r.topic_id,m.id AS material_id,m.title AS material,
            COALESCE(s.due_at,t.due) AS next_due FROM reviews r JOIN topics t ON t.id=r.topic_id
            JOIN materials m ON m.id=t.material_id LEFT JOIN learner_item_states s ON s.topic_id=t.id'''
        match, order = "r.day||' '||m.title||' '||t.title", ' ORDER BY r.day DESC,r.completed IS NOT NULL,t.id'
    elif section == 'conversations':
        sql = 'SELECT c.id,c.title,c.updated FROM conversations c'
        match, order = "c.title||' '||c.updated", ' ORDER BY c.updated DESC,c.id DESC'
    elif section == 'messages':
        sql = '''SELECT c.id AS conversation_id,c.title,h.role,h.created,
            substr(h.content,max(1,instr(lower(h.content),lower(:kw))-180),800) AS excerpt
            FROM chat_messages h JOIN conversations c ON c.id=h.conversation_id'''
        match, order = "h.content||' '||h.created", ' ORDER BY h.id DESC'
    elif section == 'files':
        sql = '''SELECT f.id,f.name,f.conversation_id,length(f.body) AS size FROM chat_files f
                 JOIN conversations c ON c.id=f.conversation_id'''
        where += " AND f.status='ready'"
        match, order = 'f.name', ' ORDER BY f.id DESC'
    elif section == 'memories':
        sql = '''SELECT kind,content,corrected,updated,CASE WHEN topic_id IS NULL THEN 'learner' ELSE 'quiz' END AS source
            FROM learner_memories'''
        where = ''' WHERE learner_id=:learner AND EXISTS (SELECT 1 FROM learner_memory_settings
                     WHERE learner_id=:learner AND enabled=1)'''
        match, order = 'content', ' ORDER BY updated DESC,id DESC'
    elif section == 'concepts':
        sql = '''SELECT m.id AS material_id,m.title AS material,n.name,n.node_type,n.description
                 FROM graph_nodes n JOIN materials m ON m.id=n.material_id'''
        match, order = "n.name||' '||n.description", ' ORDER BY n.id DESC'
    elif section == 'relations':
        sql = '''SELECT m.id AS material_id,m.title AS material,a.name AS source,b.name AS target,
                 e.relation_type,e.description FROM graph_edges e JOIN materials m ON m.id=e.material_id
                 JOIN graph_nodes a ON a.id=e.source_node_id JOIN graph_nodes b ON b.id=e.target_node_id'''
        match, order = "a.name||' '||b.name||' '||e.description", ' ORDER BY e.id DESC'
    else:
        return {'error': '没有这类学习记录。'}
    if keyword:
        where += f' AND instr(lower({match}),lower(:kw))>0'
    with database() as db:
        rows = db.execute(sql + where + order + ' LIMIT :limit OFFSET :offset', params).fetchall()
    items = []
    size = 0
    for row in rows[:PAGE]:
        item = dict(row)
        raw = item.pop('report', None)
        if raw:
            item['voice'] = expression(raw)
        if chats:
            for key in ('title', 'excerpt'):
                if key in item and learner_memory.PRIVATE.search(item[key]):
                    item[key] = '已略去可能含隐私的内容'
        size += len(json.dumps(item, ensure_ascii=False))
        if size > 8000 and items:
            break
        items.append(item)
    result = {'items': items, 'next_offset': offset + len(items) if len(rows) > len(items) else None}
    if section == 'courses':
        result['total'] = items[0]['total_courses'] if items else 0
        for item in items:
            del item['total_courses']
    return result


def candidates(query, course_id, material_id, file_id, scope=None):
    """限制每次参与向量、图谱与精排的资料数。指定课程时不混入独立附件。"""
    books, files = {}, {}
    words = list(dict.fromkeys(retrieval.terms(query)))[:40]
    with database() as db:
        db.execute('BEGIN')
        if not file_id and scope != 'files':
            where = '(:course IS NULL OR m.course_id=:course) AND (:book IS NULL OR m.id=:book)'
            params = {'course': course_id, 'book': material_id, 'q': query}
            recent = db.execute(f'''SELECT m.id,m.title FROM materials m LEFT JOIN courses c ON c.id=m.course_id
                WHERE {where} ORDER BY (instr(lower(m.title),lower(:q))>0 OR instr(lower(:q),lower(m.title))>0
                    OR instr(lower(:q),lower(COALESCE(c.name,' ')))>0 AND c.id IS NOT NULL) DESC,
                    m.opened DESC,m.id DESC LIMIT :limit''', {**params, 'limit': PAGE + 1}).fetchall()
            if len(recent) > PAGE and words:
                # TODO(agent-learning): 比较先选资料和直接在全库查段落的召回率与延迟。
                params['terms'] = ' OR '.join(f'"{word}"' for word in words)
                hits = db.execute(f'''SELECT m.id,m.title FROM fulltext JOIN chunks k ON k.id=fulltext.rowid
                    JOIN materials m ON m.id=k.material_id WHERE fulltext MATCH :terms AND {where}
                    ORDER BY rank LIMIT 160''', params)
                for row in hits:
                    books[row['id']] = row['title']
                    if len(books) == 10:
                        break
            for row in recent:
                books[row['id']] = row['title']
                if len(books) == PAGE:
                    break
        if file_id or (scope in ('files', 'all') and not course_id and not material_id):
            rows = db.execute('''SELECT id,name,body FROM chat_files WHERE status='ready' AND (?1 IS NULL OR id=?1)
                ORDER BY (instr(lower(name),lower(?2))>0 OR instr(lower(body),lower(?2))>0) DESC,id DESC LIMIT 6''',
                              (file_id, query))
            for row in rows:
                files[row['id']] = (row['name'], file_passages(row['body']))
    return books, files


def file_passages(text: str):
    return [text[start:start + 1000] for start in range(0, len(text), 1000)]


def register(registry: Registry, search_workspace, *, memory_enabled: bool):
    """注册只提供参数规则和函数引用。没有工具调用就没有学习空间查询。"""
    async def list_courses(**args):
        return await asyncio.to_thread(browse, 'courses', **args)

    async def study_overview():
        return await asyncio.to_thread(overview)

    async def browse_records(**args):
        return await asyncio.to_thread(browse, **args)

    async def recall_learning(keyword, offset):
        if not keyword:
            return await asyncio.to_thread(browse, 'memories', offset=offset)
        with database() as db:
            db.execute('BEGIN')
            _, memories = learner_memory.recall(db, keyword)
        return {'items': memories, 'next_offset': None}

    registry.add(ReadTool('list_courses', '查看课程',
        '列出我的课程名称、简介、资料数和达标进度，含空课程。不填参数列出全部，按 next_offset 翻页。',
        PageInput, list_courses))
    registry.add(ReadTool('get_study_overview', '查看学习概况',
        '仅取全库数量统计、近一周作答、连续学习天数、达标线、今日复习进度和提醒设置。', Arguments, study_overview))
    registry.add(ReadTool('browse_study', '查看学习记录',
        '查全部或指定课程、资料。materials 资料和摘要，topics 考点进度，practice 历次作答与表达反馈，'
        'reviews 每日复习，concepts 概念，relations 关系。按 next_offset 翻页。', StudyInput, browse_records))
    registry.add(ReadTool('search_study_history', '回看历史对话',
        '仅在需要回顾其他对话时使用。conversations 对话列表，messages 消息摘录，files 已解析附件列表。'
        '按 next_offset 翻页。', HistoryInput, browse_records))
    registry.add(ReadTool('search_workspace', '查找资料和附件',
        '检索原文并返回可引用的段落。默认检索资料库，可限定课程或资料。检索已解析的对话附件时指定 file_id 或 scope=files。',
        WorkspaceSearch, search_workspace))
    if memory_enabled:
        registry.add(ReadTool('recall_learning', '查看学习记忆',
            '从学习目标、偏好和薄弱点中按 keyword 找相关线索。留空则按时间倒序浏览，按 next_offset 翻页。',
            PageInput, recall_learning))
