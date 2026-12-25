"""项目根目录执行 python -m docs.demo_chat 。仅替换模型网络边界，重放真实的检索与存储流程。"""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from server import config, conversation, materials, model
from server.db import database, init_db


def display(title, value):
    print('\n' + title)
    print(json.dumps(value, ensure_ascii=False, indent=2))


def tool_request(call_id, name, **arguments):
    return {'role': 'assistant', 'content': None, 'tool_calls': [{
        'id': call_id, 'type': 'function', 'function': {
            'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)}}]}


def answer(**fields):
    return {'role': 'assistant', 'content': json.dumps(fields, ensure_ascii=False)}


async def replay():
    init_db()
    book = await materials.prepare('并发笔记', '## 互斥锁\n互斥锁使同一时刻只有一个线程进入临界区。')
    with database(write=True) as db:
        mid = materials.save(db, book)
        topic = db.execute('SELECT id FROM topics WHERE material_id=?', (mid,)).fetchone()[0]
        cid = db.execute('INSERT INTO conversations(updated) VALUES(?)', (config.now().isoformat(),)).lastrowid
        db.execute('INSERT INTO chat_materials VALUES(?,?)', (cid, mid))

    # 每行代表模拟供应商的一次响应。可在第一条 answer 前插入一条错误引用，观察修正请求。
    responses = iter([
        tool_request('a', 'search_material', query='临界区'),
        tool_request('b', 'get_progress', material_id=mid),
        answer(answer='互斥锁限制能同时进入临界区的线程数量。这个考点还没测过，可以做一道题。',
               memory='用户准备后端面试，正在学互斥锁，尚未作答。', citations=[1], quiz_topic_id=topic),
        answer(answer='想象一间只有一把钥匙的会议室。拿到钥匙才能进，用完要归还。',
               memory='用户准备后端面试，正在用会议室钥匙的例子理解互斥锁，尚未作答。'),
    ])

    async def fake_chat(messages, tools):
        last = messages[-1]
        print('\n本次请求的消息顺序', ' → '.join(m['role'] for m in messages))
        print('本次可选工具', [tool['function']['name'] for tool in tools])
        if last['role'] == 'user':
            if len(messages) > 2:
                display('最近的原话', messages[1:-1])
            try:
                display('本轮输入', json.loads(last['content']))
            except ValueError:
                print('校验反馈', last['content'])
        else:
            display('工具返回，编号 ' + last['tool_call_id'], json.loads(last['content']))
        result = next(responses)
        display('模拟模型返回', result.get('tool_calls') or json.loads(result['content']))
        return result

    with patch.object(config, 'MODEL', 'offline'), patch.object(model, 'chat', fake_chat):
        print('第一轮，模拟模型连续调用两个只读工具。')
        first = await conversation.respond(cid, 0, '我在准备后端面试。互斥锁是什么？我掌握得怎么样？')
        print('\n第二轮，问题没有提到互斥锁，请观察输入中的 memory 和历史原话。')
        second = await conversation.respond(cid, first['revision'], '换一个生活里的例子呢？')
    with database() as db:
        display('最终持久化结果', {
            '可见消息数': len(second['messages']),
            '对话纪要': second['memory'],
            '评分次数': db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0],
        })


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder, patch.multiple(
            config, DB_PATH=Path(folder) / 'demo.db', MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, MODEL_ID='', EMBED_ID=''):
        asyncio.run(replay())
