"""对话的 HTTP 边界。模型没有这些写接口的访问权。"""
import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import attachment, config, examiner, graph_indexer, materials, model, reviews
from . import conversation as chat
from .agent import learner_memory, runs, workspace
from .db import database

router = APIRouter(prefix='/api/chats')
parser_slot = asyncio.Semaphore(1)


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class Create(Input):
    material_id: int | None = Field(None, gt=0)


class Change(Input):
    revision: int = Field(ge=0)


class Message(Change):
    text: str = Field(min_length=1, max_length=6000)


class RunMessage(Message):
    guided: bool = False


class Preferences(Change):
    title: str = Field(max_length=64)
    pinned: str = Field(max_length=1500)
    memory: str = Field(max_length=1400)
    shared: str | None = Field(None, max_length=600)
    learning: learner_memory.Changes | None = None


class SelectBooks(Change):
    material_ids: list[int] = Field(max_length=chat.MAX_BOOKS)


class Save(Change):
    material_id: int | None = Field(None, gt=0)
    title: str = Field(min_length=1, max_length=100, pattern=r'^[^\r\n]+$')
    markdown: str = Field(min_length=1, max_length=80000)


class Practice(Change):
    topic_id: int = Field(gt=0)


def linked(db, cid, mid):
    if not db.execute('SELECT 1 FROM chat_materials WHERE conversation_id=? AND material_id=?',
                      (cid, mid)).fetchone():
        raise HTTPException(409, '请先在本次对话中选择这份资料。')


def link(db, cid, mid):
    examiner.require(db.execute('SELECT id FROM materials WHERE id=?', (mid,)).fetchone())
    db.execute('INSERT INTO chat_materials VALUES(?,?)', (cid, mid))


@router.get('')
def list_chats():
    with database() as db:
        return [dict(r) for r in db.execute('''
            SELECT c.id, COALESCE(NULLIF(c.title,''),substr(r.request,1,32),'') AS title,
                   MAX(c.updated, COALESCE(r.created,c.updated)) AS updated
            FROM conversations c LEFT JOIN agent_runs r ON c.id=r.conversation_id
            ORDER BY updated DESC,c.id DESC''')]


@router.post('', status_code=201)
def create(body: Create):
    with database(write=True) as db:
        cid = db.execute('INSERT INTO conversations(updated) VALUES(?)', (config.now().isoformat(),)).lastrowid
        if body.material_id:
            link(db, cid, body.material_id)
        return chat.view(db, cid)


@router.get('/{cid}')
def read(cid: int):
    with database() as db:
        db.execute('BEGIN')
        return chat.view(db, cid)


@router.get('/{cid}/messages')
def earlier(cid: int, before: int = Query(gt=0)):
    with database() as db:
        db.execute('BEGIN')
        chat.require_chat(db, cid)
        return chat.messages(db, cid, before)


@router.get('/{cid}/memories')
def memories(cid: int):
    with database() as db:
        db.execute('BEGIN')
        chat.require_chat(db, cid)
        return learner_memory.inspect(db)


@router.delete('/{cid}')
async def remove(cid: int, revision: int):
    with database(write=True) as db:
        chat.require_chat(db, cid, revision)
        row = runs.read(db, cid)
        db.execute('DELETE FROM conversations WHERE id=?', (cid,))
    if row:
        runs.cancel(row['id'])
    return {'id': cid}


@router.put('/{cid}')
def edit(cid: int, body: Preferences):
    with database(write=True) as db:
        chat.require_chat(db, cid, body.revision)
        if body.learning is not None:
            learner_memory.edit(db, body.learning)
        if body.shared is not None and chat.shared_preference(db) != body.shared:
            db.execute('UPDATE study_preferences SET shared=? WHERE learner_id=1', (body.shared,))
            # 在其他标签中用旧偏好生成的结果不可覆盖新设置。
            db.execute('UPDATE conversations SET revision=revision+1 WHERE id<>?', (cid,))
        db.execute('UPDATE conversations SET title=?,pinned=?,memory=? WHERE id=?',
                   (body.title, body.pinned, body.memory, cid))
        chat.touch(db, cid)
        return chat.view(db, cid)


@router.put('/{cid}/materials')
def select_books(cid: int, body: SelectBooks):
    with database(write=True) as db:
        chat.require_chat(db, cid, body.revision)
        db.execute('DELETE FROM chat_materials WHERE conversation_id=?', (cid,))
        for mid in dict.fromkeys(body.material_ids):
            link(db, cid, mid)
        chat.touch(db, cid)
        return chat.view(db, cid)


@router.post('/{cid}/messages')
async def send(cid: int, body: Message):
    return await chat.respond(cid, body.revision, body.text)


def start_run(cid, body: RunMessage | None = None, resume_id: int | None = None,
              *, steer_id: int | None = None, supplement: Message | None = None):
    if not config.MODEL:
        raise HTTPException(503, '暂时没有连接对话服务。')
    with database(write=True) as db:
        old = runs.read(db, cid)
        checkpoint = '[]'
        additions = []
        if steer_id is not None:
            if not old or old['id'] != steer_id or old['status'] != 'running':
                raise HTTPException(409, '回答已经结束或有变化，补充内容已留在输入框，请确认后再发。')
            chat.require_chat(db, cid, supplement.revision)
            additions = [*json.loads(old['supplements']), supplement.text]
            if len(additions) > 12 or len('\n\n'.join([old['request'], *additions])) > 6000:
                raise HTTPException(422, '每轮最多补充 12 次，问题和补充合计最多 6000 字。可以停止后修改问题。')
            checkpoint = runs.retained(old['checkpoint'])
        elif resume_id is not None:
            if not old or old['id'] != resume_id or not runs.snapshot(old)['can_resume']:
                raise HTTPException(409, '这次回答已结束或对话有变化，请重新载入。')
            additions = json.loads(old['supplements'])
            checkpoint = old['checkpoint']
        if resume_id is not None or steer_id is not None:
            body = RunMessage(text=old['request'], revision=old['revision'], guided=bool(old['guided']))
        chat.require_chat(db, cid, body.revision)
        if steer_id is None:
            runs.ensure_idle(db, cid)
        if db.execute("SELECT 1 FROM chat_files WHERE conversation_id=? AND status='pending'", (cid,)).fetchone():
            raise HTTPException(409, '请等附件读取完成后发送。')
        if steer_id is None and db.execute("SELECT count(*) FROM agent_runs WHERE status='running'").fetchone()[0] >= 4:
            raise HTTPException(429, '已有几段对话正在回答，请稍后再试。')
        # TODO(agent-learning): 比较取消后重启与等当前工具结束再切换两种策略的延迟。
        # 在同一写事务中更换任务编号。旧任务即使忽略取消，也无法再保存步骤或提交回答。
        db.execute('DELETE FROM agent_runs WHERE conversation_id=?', (cid,))
        db.execute("""INSERT INTO agent_runs(conversation_id,revision,request,guided,status,checkpoint,created,supplements)
                      VALUES(?,?,?,?,'running',?,?,?)""",
                   (cid, body.revision, body.text, body.guided, checkpoint, config.now().isoformat(),
                    json.dumps(additions, ensure_ascii=False)))
        row = runs.read(db, cid)
    if steer_id is not None:
        runs.cancel(steer_id)
    return runs.launch(row, chat.respond)


@router.post('/{cid}/runs', status_code=202)
async def start(cid: int, body: RunMessage):
    return start_run(cid, body)


@router.post('/{cid}/runs/{rid}/resume', status_code=202)
async def resume(cid: int, rid: int):
    return start_run(cid, resume_id=rid)


@router.post('/{cid}/runs/{rid}/steer', status_code=202)
async def steer(cid: int, rid: int, body: Message):
    return start_run(cid, steer_id=rid, supplement=body)


@router.post('/{cid}/runs/{rid}/stop')
async def stop(cid: int, rid: int):
    with database(write=True) as db:
        row = examiner.require(runs.read(db, cid, rid))
        if row['status'] == 'running':
            db.execute("UPDATE agent_runs SET status='stopped' WHERE id=?", (rid,))
        result = runs.snapshot(runs.read(db, cid, rid))
    runs.cancel(rid)
    return result


@router.delete('/{cid}/runs/{rid}')
def dismiss(cid: int, rid: int):
    with database(write=True) as db:
        if not db.execute("""DELETE FROM agent_runs WHERE id=? AND conversation_id=?
                             AND status IN ('stopped','failed','interrupted')""", (rid, cid)).rowcount:
            raise HTTPException(409, '这次回答有变化，请重新载入。')
    return {'id': rid}


@router.get('/{cid}/runs/{rid}/events')
async def events(cid: int, rid: int):
    return StreamingResponse(runs.stream(cid, rid), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


def recover_uploads():
    with database(write=True) as db:
        db.execute("""UPDATE chat_files SET status='failed',error='读取中断，请移除后重新添加。'
                      WHERE status='pending'""")


async def parse_file(cid: int, fid: int, data: bytes, extension: str):
    async with parser_slot:
        with database() as db:
            if not db.execute('SELECT 1 FROM chat_files WHERE id=? AND conversation_id=?',
                              (fid, cid)).fetchone():
                return
        text, error = '', None
        try:
            text = await asyncio.to_thread(attachment.parse, data, extension)
        except attachment.InvalidDocument as exc:
            error = str(exc)
        except Exception:
            error = '文件读取失败，请换一份文件。'
        with database(write=True) as db:
            result = db.execute('''UPDATE chat_files SET body=?,status=?,error=?
                                   WHERE id=? AND conversation_id=?''',
                                (text, 'failed' if error else 'ready', error, fid, cid))
            if result.rowcount:
                chat.touch(db, cid)


@router.post('/{cid}/files', status_code=202)
async def upload(cid: int, revision: int, request: Request, tasks: BackgroundTasks,
                 name: str = Query(min_length=1, max_length=180)):
    name = name.replace('\\', '/').split('/')[-1].strip()
    extension = Path(name).suffix.casefold()
    if extension not in attachment.EXTENSIONS or not name.isprintable():
        raise HTTPException(415, '请选择 Markdown、TXT、PDF 或 DOCX 文件。')
    with database() as db:
        chat.require_chat(db, cid, revision)
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > attachment.MAX_BYTES:
            raise HTTPException(413, '单个文件不能超过 4 MB。')
        data.extend(block)
    if not data:
        raise HTTPException(422, '文件是空的。')
    with database(write=True) as db:
        chat.require_chat(db, cid, revision)
        if db.execute('SELECT COUNT(*) FROM chat_files WHERE conversation_id=?', (cid,)).fetchone()[0] >= chat.MAX_FILES:
            raise HTTPException(409, '每段对话最多保留 4 个附件，请先移除一个。')
        if db.execute("SELECT COUNT(*) FROM chat_files WHERE status='pending'").fetchone()[0] >= 4:
            raise HTTPException(429, '还有几个文件在读取，请稍后再试。')
        fid = db.execute('INSERT INTO chat_files(conversation_id,name) VALUES(?,?)', (cid, name)).lastrowid
        chat.touch(db, cid)
        tasks.add_task(parse_file, cid, fid, bytes(data), extension)
        return chat.view(db, cid)


@router.get('/{cid}/files/{fid}')
def file_text(cid: int, fid: int):
    with database() as db:
        return dict(examiner.require(db.execute("""SELECT name,body FROM chat_files
            WHERE conversation_id=? AND id=? AND status='ready'""", (cid, fid)).fetchone()))


@router.delete('/{cid}/files/{fid}')
def remove_file(cid: int, fid: int, revision: int):
    with database(write=True) as db:
        chat.require_chat(db, cid, revision)
        if not db.execute('DELETE FROM chat_files WHERE conversation_id=? AND id=?', (cid, fid)).rowcount:
            raise HTTPException(404, '已经移除了这个附件。')
        chat.touch(db, cid)
        return chat.view(db, cid)


@router.get('/{cid}/sources/{kind}/{key}/{number}')
def source(cid: int, kind: str, key: int, number: int):
    with database() as db:
        db.execute('BEGIN')
        chat.require_chat(db, cid)
        # 未关联的资料与其他对话的附件，只允许打开本对话已发布回答实际引用的那一段。
        cited = db.execute('''SELECT 1 FROM chat_messages h, json_each(h.details,'$.citations') ref
            WHERE h.conversation_id=? AND h.role='assistant' AND json_extract(ref.value,'$.kind')=?
            AND json_extract(ref.value,'$.id')=? AND json_extract(ref.value,'$.number')=? LIMIT 1''',
            (cid, kind, key, number)).fetchone() is not None
        if kind == 'material':
            if not cited:
                linked(db, cid, key)
            return dict(examiner.require(db.execute('''SELECT heading,body FROM chunks
                WHERE material_id=? AND number=?''', (key, number)).fetchone()))
        if kind == 'file':
            item = examiner.require(db.execute('''SELECT name,body FROM chat_files WHERE status='ready'
                                 AND (conversation_id=? OR ?) AND id=?''', (cid, cited, key)).fetchone())
            parts = workspace.file_passages(item['body'])
            if 1 <= number <= len(parts):
                return {'heading': item['name'], 'body': parts[number - 1]}
        raise HTTPException(404, '无法找到这段原文。')


@router.post('/{cid}/save')
async def save(cid: int, body: Save, request: Request):
    mid = body.material_id
    with database() as db:
        chat.require_chat(db, cid, body.revision)
        if mid:
            linked(db, cid, mid)
        elif len(chat.books(db, cid)) >= chat.MAX_BOOKS:
            raise HTTPException(409, '请先移除一份关联资料，再新建资料。')
    markdown = f'## {body.title}\n\n{body.markdown}' if mid else body.markdown
    try:
        item = await materials.prepare(body.title, markdown)
        with database(write=True) as db:
            chat.require_chat(db, cid, body.revision)
            if mid:
                linked(db, cid, mid)
                materials.append_section(db, mid, item)
                title = db.execute('SELECT title FROM materials WHERE id=?', (mid,)).fetchone()[0]
                notice = f'已在《{title}》末尾补充「{body.title}」'
                db.execute('''UPDATE conversations SET revision=revision+1 WHERE id<>?
                              AND id IN (SELECT conversation_id FROM chat_materials WHERE material_id=?)''',
                           (cid, mid))
            else:
                mid = materials.save(db, item)
                link(db, cid, mid)
                notice = f'已新增并关联《{item.title}》'
            graph_indexer.enqueue(db, mid)
            chat.post(db, cid, 'note', notice + f'，新增 {len(item.digest.topics)} 个考点。', {'material_id': mid})
            chat.touch(db, cid)
            result = chat.view(db, cid)
    except model.ModelError as exc:
        raise HTTPException(502, '暂时无法整理这份资料，内容已保留在编辑框里，请重试。') from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    reviews.schedule(config.now())
    request.app.state.notify()
    return result


@router.get('/{cid}/topics')
def practice_options(cid: int):
    with database() as db:
        db.execute('BEGIN')
        chat.require_chat(db, cid)
        return [{**b, 'topics': chat.topics(db, b['id'])} for b in chat.books(db, cid)]


@router.post('/{cid}/practice')
async def practice(cid: int, body: Practice, request: Request):
    with database() as db:
        chat.require_chat(db, cid, body.revision)
        topic = examiner.require(db.execute('SELECT material_id,title FROM topics WHERE id=?',
                                            (body.topic_id,)).fetchone())
        mid = topic['material_id']
        linked(db, cid, mid)

    def attach(db, tid):
        chat.require_chat(db, cid, body.revision)
        linked(db, cid, mid)
        chat.post(db, cid, 'quiz', topic['title'], thread_id=tid)
        chat.touch(db, cid)

    await examiner.begin(mid, body.topic_id, None, on_created=attach)
    request.app.state.notify()
    return read(cid)
