import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import attachment, chat_api, config, examiner, graph_indexer, materials, memory, model, reviews, voice
from .db import database, init_db
from .agent import runs
from .examples import EXAMPLES
from .knowledge import graph_progress, read_graph

listeners: set[asyncio.Event] = set()
MAX_MATERIAL_BATCH_FILES = 20


def notify():
    for event in listeners:
        event.set()


async def initialize():
    init_db()
    with database() as db:
        if db.execute('SELECT initialized FROM settings').fetchone()[0]:
            return
    items = []
    if config.SEED_EXAMPLES:
        items = [await materials.prepare('', text, example=True) for text in EXAMPLES]
    with database(write=True) as db:
        if db.execute('UPDATE settings SET initialized=1 WHERE initialized=0').rowcount:
            for item in items:
                materials.save(db, item, example=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await initialize()
    chat_api.recover_uploads()
    runs.recover()
    reviews.schedule(config.now())
    tasks = [asyncio.create_task(reviews.scheduler(notify)),
             asyncio.create_task(graph_indexer.worker(notify))]
    try:
        yield
    finally:
        await runs.shutdown()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title='拾知', lifespan=lifespan)
app.state.notify = notify
app.include_router(chat_api.router)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse({'detail': '请检查输入内容的长度和格式。'}, status_code=422)


@app.exception_handler(model.ModelError)
async def model_error(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=502)


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Settings(Input):
    name: str = Field(min_length=1, max_length=16)
    push_time: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
    daily_limit: int = Field(ge=1, le=30)


class Import(BaseModel):
    title: str = Field(default='', max_length=100)
    markdown: str = Field(min_length=1, max_length=80000)
    course_id: int | None = Field(default=None, gt=0)


class CourseInput(Input):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=500)


class Start(Input):
    material_id: int = Field(gt=0)
    topic_id: int | None = Field(default=None, gt=0)
    query: str | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode='after')
    def either(self):
        if (self.topic_id is None) == (self.query is None):
            raise ValueError('请选择一个考点或输入问题。')
        return self


class Answer(Input):
    turn: int = Field(gt=0)
    answer: str = Field(min_length=1, max_length=4000)
    voice_id: str | None = Field(default=None, min_length=1, max_length=64)


@app.get('/api/overview')
async def overview():
    moment = config.now()
    with database() as db:
        settings = db.execute('SELECT name,push_time,daily_limit FROM settings').fetchone()
        books = db.execute('''SELECT m.id,m.title,m.example,m.opened,
                 COUNT(t.id) AS total, COUNT(t.last_pass) AS mastered FROM materials m
                 LEFT JOIN topics t ON t.material_id=m.id GROUP BY m.id ORDER BY m.opened DESC,m.id''')
        daily = db.execute('''SELECT r.topic_id,t.title,t.material_id,m.title AS material,r.completed
             FROM reviews r JOIN topics t ON t.id=r.topic_id JOIN materials m ON t.material_id=m.id
             WHERE r.day=? ORDER BY r.completed IS NOT NULL,r.rowid''', (moment.date().isoformat(),))
        week, streak = reviews.activity(db, moment.date())
        return {'now': moment.isoformat(), 'settings': dict(settings), 'ai': bool(config.MODEL),
                'materials': [dict(row) for row in books], 'reviews': [dict(row) for row in daily],
                'week': week, 'streak': streak, 'pass_score': config.PASS_SCORE}


@app.put('/api/settings')
async def update_settings(body: Settings):
    with database(write=True) as db:
        db.execute('UPDATE settings SET name=?, push_time=?,daily_limit=?',
                   (body.name, body.push_time, body.daily_limit))
    reviews.schedule(config.now())
    notify()
    return body


@app.get('/api/events')
async def events():
    async def stream():
        changed = asyncio.Event()
        listeners.add(changed)
        try:
            yield 'event: ready\ndata: {}\n\n'
            while True:
                try:
                    await asyncio.wait_for(changed.wait(), 20)
                    changed.clear()
                    yield 'event: changed\ndata: {}\n\n'
                except TimeoutError:
                    yield ': keep-alive\n\n'
        finally:
            listeners.discard(changed)
    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


def organization_issue(error: str | None) -> str:
    """Keep provider messages and internal validation details out of the material list."""
    error = error or ''
    if '429' in error:
        return '整理请求太多，请稍后再试。'
    if '401' in error or '403' in error:
        return '暂时无权使用整理服务，请联系管理员。'
    if '连接' in error:
        return '暂时连不上整理服务，请稍后再试。'
    if '校验' in error or '依据' in error:
        return '部分内容无法与原文对应，请再试一次。'
    if '不完整' in error or '没有得到完整' in error:
        return '没有收到完整的整理结果，请再试一次。'
    return '整理服务暂时不可用，请稍后再试。'


def require_course(db, course_id: int | None):
    if course_id is None:
        return None
    row = db.execute('SELECT id FROM courses WHERE id=?', (course_id,)).fetchone()
    if not row:
        raise HTTPException(404, '课程不存在。')
    return row


@app.get('/api/courses')
def list_courses():
    with database() as db:
        rows = db.execute('''
            SELECT c.id,c.name,c.description,c.created,c.updated,
                   COUNT(DISTINCT m.id) AS material_count,
                   COUNT(t.id) AS topic_count,
                   COUNT(t.last_pass) AS mastered
            FROM courses c
            LEFT JOIN materials m ON m.course_id=c.id
            LEFT JOIN topics t ON t.material_id=m.id
            GROUP BY c.id
            ORDER BY c.updated DESC,c.id DESC
        ''')
        return [dict(row) for row in rows]


@app.post('/api/courses', status_code=201)
def add_course(body: CourseInput):
    stamp = config.now().isoformat()
    with database(write=True) as db:
        row = db.execute('''INSERT INTO courses(name,description,created,updated)
                            VALUES(?,?,?,?)''', (body.name, body.description, stamp, stamp))
        course = db.execute('SELECT * FROM courses WHERE id=?', (row.lastrowid,)).fetchone()
    notify()
    return {**dict(course), 'material_count': 0, 'topic_count': 0, 'mastered': 0}


@app.put('/api/courses/{course_id}')
def edit_course(course_id: int, body: CourseInput):
    stamp = config.now().isoformat()
    with database(write=True) as db:
        require_course(db, course_id)
        db.execute('UPDATE courses SET name=?,description=?,updated=? WHERE id=?',
                   (body.name, body.description, stamp, course_id))
        course = db.execute('SELECT * FROM courses WHERE id=?', (course_id,)).fetchone()
    notify()
    return dict(course)


@app.delete('/api/courses/{course_id}')
def remove_course(course_id: int):
    with database(write=True) as db:
        require_course(db, course_id)
        db.execute('DELETE FROM courses WHERE id=?', (course_id,))
    notify()
    return {'id': course_id}


@app.get('/api/materials')
def list_materials(page: int = Query(1, ge=1), page_size: int = Query(12, ge=1, le=50),
                  query: str = Query('', max_length=120), status: str = Query('all'),
                  sort: str = Query('created'), course_id: int | None = Query(None, gt=0)):
    with database() as db:
        db.execute('BEGIN')
        progress = graph_progress(db)
        clauses = ['1=1']
        params: list[object] = []
        if query.strip():
            clauses.append('(m.title LIKE ? OR m.summary LIKE ?)')
            value = '%' + query.strip() + '%'
            params.extend([value, value])
        if course_id is not None:
            clauses.append('m.course_id=?')
            params.append(course_id)
        order_by = {
            'created': 'm.created DESC,m.id DESC',
            'opened': 'm.opened DESC,m.id DESC',
            'title': 'm.title COLLATE NOCASE ASC,m.id DESC',
            'remaining': '(COALESCE(t.total,0)-COALESCE(t.mastered,0)) DESC,m.created DESC,m.id DESC',
        }.get(sort, 'm.created DESC,m.id DESC')
        rows = db.execute("""
            WITH practice AS (
                SELECT t.material_id, t.id,
                       COUNT(*) OVER (PARTITION BY material_id) AS total,
                       COUNT(last_pass) OVER (PARTITION BY material_id) AS mastered,
                       ROW_NUMBER() OVER (
                           PARTITION BY material_id ORDER BY last_pass IS NOT NULL, COALESCE(s.due_at,t.due), t.id
                       ) AS priority
                FROM topics t LEFT JOIN learner_item_states s ON s.topic_id=t.id
            )
            SELECT m.id, m.title, m.example, m.created, m.opened,
                   m.course_id, c.name AS course_name,
                   COALESCE(t.total, 0) AS total, COALESCE(t.mastered, 0) AS mastered,
                   t.id AS practice_topic_id
            FROM materials m
            LEFT JOIN courses c ON c.id=m.course_id
            LEFT JOIN practice t ON t.material_id=m.id AND t.priority=1
            WHERE """ + ' AND '.join(clauses) + " ORDER BY " + order_by, params)
        result = []
        for row in rows:
            state = progress[row['id']]
            item = {**row, **state,
                    'error': organization_issue(state['error']) if state['status'] == 'failed' else None}
            result.append(item)
        if status == 'active':
            result = [item for item in result if item['status'] in ('pending', 'running')]
        elif status == 'idle':
            result = [item for item in result if item['status'] in ('not_started', 'waiting', 'outdated')]
        elif status in {'not_started', 'waiting', 'pending', 'running', 'complete', 'failed', 'outdated'}:
            result = [item for item in result if item['status'] == status]
        total = len(result)
        start = (page - 1) * page_size
        return {'items': result[start:start + page_size], 'page': page, 'page_size': page_size,
                'total': total, 'total_pages': max(1, (total + page_size - 1) // page_size)}


@app.post('/api/materials', status_code=201)
async def add_material(body: Import):
    try:
        item = await materials.prepare(body.title, body.markdown)
    except model.ModelError as exc:
        raise HTTPException(502, organization_issue(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with database(write=True) as db:
        require_course(db, body.course_id)
        mid = materials.save(db, item, course_id=body.course_id)
        graph_indexer.enqueue(db, mid)
    reviews.schedule(config.now())
    notify()
    return {'id': mid}


@app.post('/api/materials/files', status_code=201)
async def add_material_files(files: list[UploadFile] = File(...),
                             course_id: int | None = Query(None, gt=0)):
    if not files:
        raise HTTPException(422, '请选择至少一份资料。')
    if len(files) > MAX_MATERIAL_BATCH_FILES:
        raise HTTPException(422, f'一次最多选择 {MAX_MATERIAL_BATCH_FILES} 份资料，请分批导入。')
    results = []
    imported = 0
    with database() as db:
        require_course(db, course_id)
    for upload in files:
        name = (upload.filename or '未命名资料.md').replace('\\', '/').split('/')[-1].strip()
        extension = Path(name).suffix.casefold()
        try:
            data = await upload.read(attachment.MAX_BYTES + 1)
            text = await asyncio.to_thread(attachment.parse, data, extension)
            item = await materials.prepare(Path(name).stem[:100], text)
            with database(write=True) as db:
                mid = materials.save(db, item, course_id=course_id)
                graph_indexer.enqueue(db, mid)
            imported += 1
            results.append({'name': name, 'id': mid, 'status': 'imported'})
        except attachment.InvalidDocument as exc:
            results.append({'name': name, 'status': 'failed', 'error': str(exc)})
        except model.ModelError as exc:
            results.append({'name': name, 'status': 'failed', 'error': organization_issue(str(exc))})
        except ValueError as exc:
            results.append({'name': name, 'status': 'failed', 'error': str(exc)})
        except Exception:
            results.append({'name': name, 'status': 'failed', 'error': '这份资料导入失败，请稍后重试。'})
    if imported:
        reviews.schedule(config.now())
        notify()
    return {'items': results, 'imported': imported, 'failed': len(results) - imported}


@app.get('/api/materials/{mid}')
async def detail(mid: int):
    with database() as db:
        material = examiner.require(db.execute('SELECT * FROM materials WHERE id=?', (mid,)).fetchone())
        today = config.now().date()
        topics = db.execute('''SELECT t.id,t.section,t.title,t.source,t.last_pass,COALESCE(s.due_at,t.due) AS due,
                               s.last_review_at,s.stability,s.review_count,s.lapse_count,s.difficulty,s.last_rating
                               FROM topics t LEFT JOIN learner_item_states s ON s.topic_id=t.id
                               WHERE t.material_id=? ORDER BY t.id''', (mid,))
        history = db.execute('''SELECT id,query,question,state,updated FROM threads
                              WHERE material_id=? ORDER BY updated DESC LIMIT 8''', (mid,))
        chunks = db.execute('''SELECT number,heading,body FROM chunks
                               WHERE material_id=? ORDER BY number''', (mid,))
        return {**material, 'topics': [
                    {**t, 'retrievability': memory.estimate(t['last_review_at'], t['stability'], today)}
                    for t in topics
                ], 'history': [dict(t) for t in history],
                'chunks': [dict(c) for c in chunks]}


@app.get('/api/materials/{mid}/knowledge')
def knowledge(mid: int):
    with database() as db:
        db.execute('BEGIN')
        progress = examiner.require(graph_progress(db, mid).get(mid))
        progress['error'] = organization_issue(progress['error']) if progress['status'] == 'failed' else None
        chunks = db.execute('SELECT number,heading,body FROM chunks WHERE material_id=?', (mid,))
        return {'material_id': mid, **progress, **read_graph(db, mid, chunks)}


@app.get('/api/materials/{mid}/graph-index')
async def graph_index_status(mid: int):
    with database() as db:
        examiner.require(db.execute('SELECT id FROM materials WHERE id=?', (mid,)).fetchone())
    return graph_indexer.status(mid)


@app.post('/api/materials/{mid}/graph-index')
async def retry_graph_index(mid: int):
    with database(write=True) as db:
        examiner.require(db.execute('SELECT id FROM materials WHERE id=?', (mid,)).fetchone())
        graph_indexer.enqueue(db, mid)
    notify()
    return graph_indexer.status(mid)


@app.post('/api/materials/{mid}/open')
async def open_material(mid: int):
    with database(write=True) as db:
        if not db.execute('UPDATE materials SET opened=? WHERE id=?', (config.now().isoformat(), mid)).rowcount:
            raise HTTPException(404, '资料不存在。')
    notify()
    return {'id': mid}


@app.delete('/api/materials/{mid}')
async def remove_material(mid: int):
    with database(write=True) as db:
        db.execute('''UPDATE conversations SET revision=revision+1 WHERE id IN
                      (SELECT conversation_id FROM chat_materials WHERE material_id=?)''', (mid,))
        if not db.execute('DELETE FROM materials WHERE id=?', (mid,)).rowcount:
            raise HTTPException(404, '资料不存在。')
    reviews.schedule(config.now())
    notify()
    return {'id': mid}


@app.get('/api/threads')
async def history(before: int | None = None):
    with database() as db:
        rows = db.execute('''SELECT s.id,s.material_id,m.title AS material,s.state,s.query,s.question,
             s.updated,s.mode,(SELECT score FROM attempts WHERE thread_id=s.id ORDER BY turn DESC LIMIT 1) AS score
             FROM threads s JOIN materials m ON m.id=s.material_id
             WHERE (? IS NULL OR s.id < ?) ORDER BY s.id DESC LIMIT 40''', (before, before))
        return [dict(row) for row in rows]


def with_voice_settings(result: dict):
    host = voice.cloud_host()
    return {**result, 'voice_host': host, 'voice_delivery': bool(host and config.VOICE_REALTIME_MODEL)}


@app.get('/api/threads/{tid}')
async def thread(tid: int):
    with database() as db:
        return with_voice_settings(examiner.read_thread(db, tid))


@app.post('/api/threads')
async def start(body: Start):
    result = await examiner.begin(body.material_id, body.topic_id, body.query)
    notify()
    return with_voice_settings(result)


voice_lock = asyncio.Lock()


@app.post('/api/threads/{tid}/voice')
async def preview_voice(tid: int, turn: int, request: Request):
    if request.headers.get('content-type') != 'application/octet-stream':
        raise HTTPException(415, '录音格式不支持，请重新录音。')
    with database() as db:
        examiner.check_turn(examiner.read_thread(db, tid), turn)
    host = request.headers.get('x-voice-host')
    delivery = request.headers.get('x-voice-delivery') == '1'
    voice.validate_consent(host, delivery)
    # 固定为 16 kHz 单声道有符号 16 位小端 PCM，流式限长，禁止落临时文件。
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > voice.MAX_BYTES:
            raise HTTPException(413, '每次录音最多两分钟。')
        raw.extend(chunk)
    if voice_lock.locked():
        raise HTTPException(429, '正在处理另一段录音，请稍后重试。')
    async with voice_lock:
        recording = bytes(raw)
        text, report = await asyncio.to_thread(voice.analyze, recording, host)
        # 先完成转写，再检查页面是否仍在等待。用户取消后不启动下一次发送。
        if await request.is_disconnected():
            return JSONResponse(None, status_code=499)
        if delivery:
            report['delivery'] = await asyncio.to_thread(voice.analyze_delivery, recording, host, report['seconds'])
            if await request.is_disconnected():
                return JSONResponse(None, status_code=499)
        token = voice.remember(tid, turn, report)
    return JSONResponse({'voice_id': token, 'transcript': text, 'report': report},
                        headers={'Cache-Control': 'no-store'})


@app.post('/api/threads/{tid}/answers')
async def submit(tid: int, body: Answer):
    report = voice.pending(body.voice_id, tid, body.turn) if body.voice_id else None
    result = await examiner.answer(tid, body.turn, body.answer, report)
    if body.voice_id:
        voice.drafts.pop(body.voice_id, None)
    notify()
    return with_voice_settings(result)


static = config.ROOT / 'web/dist'
if static.is_dir():
    app.mount('/', StaticFiles(directory=static, html=True), name='web')
