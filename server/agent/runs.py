"""单进程任务。数据库保存可恢复步骤，订阅者只接收当前可见进度和临时回答。"""
import asyncio
import json
import logging
from contextlib import suppress

from fastapi import HTTPException

from .. import config
from ..db import database
from .runtime import ModelError
from .tools import ReadTool

active: dict[int, 'Run'] = {}
log = logging.getLogger(__name__)


def read(db, cid: int, rid: int | None = None):
    return db.execute('''SELECT r.*, c.revision AS current_revision
        FROM agent_runs r JOIN conversations c ON c.id=r.conversation_id
        WHERE r.conversation_id=? AND (? IS NULL OR r.id=?)''', (cid, rid, rid)).fetchone()


def visible_steps(steps):
    return [{key: step[key] for key in ('label', 'done', 'count', 'ok') if key in step} for step in steps]


def progress(steps):
    refs = {tuple(ref) for step in steps for ref in step.get('refs', [])}
    return {
        'steps_done': sum(bool(step.get('done')) for step in steps),
        'steps_total': len(steps),
        'evidence_count': len(refs),
    }


def retained(checkpoint):
    """保留最近四个成功的查阅，不把上次尚未执行的计划带到新方向。"""
    steps = [s for s in json.loads(checkpoint) if s['done'] and s.get('ok')]
    for step in steps:
        step.pop('review', None)  # 新要求要重新判断证据，不能沿用原问题的结论。
        step.pop('skip_read', None)
    return json.dumps([{**s, 'origin': 'previous'} for s in steps[-4:]], ensure_ascii=False)


def snapshot(row):
    running = row['status'] == 'running'
    supplements = json.loads(row['supplements'])
    steps = json.loads(row['checkpoint'])
    return {'id': row['id'], 'status': row['status'], 'text': row['request'],
            'supplements': supplements,
            'guided': bool(row['guided']), 'error': row['error'],
            'can_resume': not running and row['status'] != 'completed' and row['revision'] == row['current_revision'],
            'steps': visible_steps(steps), **progress(steps), 'preview': '',
            'stage': ('正在按补充要求调整' if supplements else '正在准备') if running else ''}


def current(db, cid: int):
    row = read(db, cid)
    if row and row['status'] != 'completed':
        return snapshot(row)
    return None


def ensure_idle(db, cid):
    row = read(db, cid)
    if row and row['status'] == 'running':
        raise HTTPException(409, '这段对话还在回答中，请等待完成或先停止。')


def recover():
    with database(write=True) as db:
        db.execute("UPDATE agent_runs SET status='interrupted' WHERE status='running'")


class Run:
    def __init__(self, row):
        self.id = row['id']
        self.cid = row['conversation_id']
        self.guided = bool(row['guided'])
        self.steps = json.loads(row['checkpoint'])
        self.skip_read = False
        self.info = snapshot(row)
        self.supplements = self.info['supplements']
        self.changed = asyncio.Event()
        self.task: asyncio.Task | None = None

    def publish(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def stage(self, label: str, *, keep_preview=False):
        self.info['stage'] = label
        if not keep_preview:
            self.info['preview'] = ''
        self.publish()

    def preview(self, text):
        if self.info['preview'] != text:
            self.info.update(preview=text, stage='正在写回答')
            self.publish()

    def save(self):
        # 不保存工具返回正文、评分依据、模型推理或未通过校验的草稿。
        with database(write=True) as db:
            updated = db.execute("""UPDATE agent_runs SET checkpoint=?
                WHERE id=? AND status='running' AND revision=(
                    SELECT revision FROM conversations WHERE id=agent_runs.conversation_id)""",
                (json.dumps(self.steps, ensure_ascii=False), self.id))
            if not updated.rowcount:
                raise HTTPException(409, '对话已经更新，请重新发送。')
        self.info['steps'] = visible_steps(self.steps)
        self.info.update(progress(self.steps))
        self.publish()

    def add(self, tool: ReadTool, arguments: dict, origin: str):
        step = {'name': tool.name, 'arguments': arguments, 'label': tool.label, 'origin': origin, 'done': False}
        if self.skip_read:
            step['skip_read'] = True
        self.steps.append(step)
        return step

    async def perform(self, tool: ReadTool, arguments: dict, step=None):
        if step is None:
            step = self.add(tool, arguments, 'model')
            self.save()
        self.stage('正在' + tool.label)
        await asyncio.sleep(0)  # 让出执行权，允许停止请求和页面进度先被处理。
        result = await tool.handler(**arguments)
        step['ok'] = 'error' not in result
        step['done'] = True
        if 'sources' in result:
            step['refs'] = [[r['kind'], r['id'], r['number']] for r in result['sources']]
        for key in ('topics', 'matches', 'sources', 'items'):
            if key in result:
                step['count'] = len(result[key])
                break
        self.save()
        return result

    def complete(self, db):
        # 与消息、纪要、对话版本一起提交，停止和完成只能有一个成功。
        updated = db.execute("""UPDATE agent_runs SET status='completed',checkpoint='[]',request='',supplements='[]'
            WHERE id=? AND status='running'""", (self.id,))
        if not updated.rowcount:
            raise HTTPException(409, '本次回答已停止。')

    def finish(self, status, error=''):
        with database(write=True) as db:
            db.execute("""UPDATE agent_runs SET status=?,error=? WHERE id=? AND status='running'""",
                       (status, error, self.id))

    async def execute(self, respond, revision, text):
        try:
            async with asyncio.timeout(300):
                await respond(self.cid, revision, text, run=self)
        except asyncio.CancelledError:
            self.finish('interrupted')
            raise
        except TimeoutError:
            self.finish('failed', '回答用时过长，已保留完成的步骤。')
        except ModelError as exc:
            self.finish('failed', str(exc))
        except HTTPException:
            self.finish('failed', '对话已更新，请用最新内容重新发送。')
        except Exception as exc:
            log.error('学习任务 %s 中断，异常类型 %s', self.id, type(exc).__name__)
            self.finish('failed', '这次回答没有完成，请稍后继续。')


def launch(row, respond):
    run = Run(row)
    active[run.id] = run

    def done(task):
        active.pop(run.id, None)
        run.publish()

    run.task = asyncio.create_task(run.execute(respond, row['revision'], row['request']))
    run.task.add_done_callback(done)
    return run.info.copy()


def cancel(rid):
    run = active.get(rid)
    if run:
        run.task.cancel()
        run.publish()


async def shutdown():
    tasks = [r.task for r in active.values()]
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task
    recover()


async def stream(cid, rid):
    # 发送完整快照。重连不依赖丢失的增量，不重启模型调用，慢客户端不会积压队列。
    while True:
        run = active.get(rid)
        if run and run.cid == cid and not run.task.done() and not run.task.cancelling():
            data = run.info
            changed = run.changed
        else:
            with database() as db:
                row = read(db, cid, rid)
                data = snapshot(row) if row else {'status': 'gone'}
            changed = None
        yield 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'
        if not changed:
            return
        try:
            await asyncio.wait_for(changed.wait(), 15)
        except TimeoutError:
            yield ': keep-alive\n\n'
