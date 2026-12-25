"""python -B -m docs.demo_run 观察分步查阅、停止、继续和引用校验。全程离线。"""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from server import chat_api, config, materials, model
from server.agent import runs
from server.agent.stream import assemble
from server.db import database, init_db


def message(**data):
    return {'role': 'assistant', 'content': json.dumps(data, ensure_ascii=False)}


async def replay():
    init_db()
    item = await materials.prepare('并发笔记', '## 互斥锁\n一把锁只允许一个线程进入临界区。')
    with database(write=True) as db:
        mid = materials.save(db, item)
    cid = chat_api.create(chat_api.Create(material_id=mid))['id']
    calls = {'规划': 0, '回答': 0}

    async def plan(messages, tools):
        calls['规划'] += 1
        return message(steps=[
            {'name': 'review_priorities', 'arguments': {}},
            {'name': 'search_material', 'arguments': {'query': '临界区'}},
        ])

    async def complete(messages, tools, preview):
        calls['回答'] += 1
        observations = json.loads(messages[1]['content'])['observations']
        topic = observations[0]['result']['topics'][0]
        source = observations[1]['result']['sources'][0]
        print('  本轮读取', topic['title'], topic['reason'], '引用编号', source['ref'])
        if calls['回答'] == 1:
            preview('这条回答将在完成前停止')
            await asyncio.Event().wait()
        if calls['回答'] == 2:
            print('  故意返回不存在的引用 99')
            return message(answer='示例错误回答', memory='', citations=[99])
        print('  收到校验反馈', messages[-1]['content'][:50])
        text = message(answer='互斥锁还没测过，先做一道题。', memory='正在复习并发。',
                       citations=[source['ref']], quiz_topic_id=topic['id'])['content']

        async def chunks():
            for i in range(0, len(text), 12):
                yield 'data: ' + json.dumps({'choices': [{'delta': {'content': text[i:i + 12]}}]})
                await asyncio.sleep(0)
            yield 'data: [DONE]'

        return await assemble(chunks(), preview)

    async def watch(rid, stop_on_preview):
        async for event in runs.stream(cid, rid):
            if not event.startswith('data: '):
                continue
            data = json.loads(event[6:])
            done = [step['label'] for step in data['steps'] if step['done']]
            print(data['stage'] or data['status'], '已完成', done, data['preview'])
            if stop_on_preview and data['preview']:
                await chat_api.stop(cid, rid)

    with patch.object(config, 'MODEL', 'offline'), patch.object(model, 'chat', plan), \
            patch.object(model, 'stream_chat', complete):
        first = await chat_api.start(cid, chat_api.RunMessage(text='看看哪些内容需要练习，考考我。', revision=0, guided=True))
        await watch(first['id'], True)
        print('停止后正式消息数', len(chat_api.read(cid)['messages']))
        second = await chat_api.resume(cid, first['id'])
        await watch(second['id'], False)
        print('实际请求次数', calls)
        view = chat_api.read(cid)
        print('继续后正式消息数', len(view['messages']))
        print('最终建议测验', view['messages'][-1]['quiz']['title'])
        with database() as db:
            print('评分次数', db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0])


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory, patch.multiple(
            config, DB_PATH=Path(directory) / 'demo.db', MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, MODEL_ID='', EMBED_ID=''):
        asyncio.run(asyncio.wait_for(replay(), 10))
