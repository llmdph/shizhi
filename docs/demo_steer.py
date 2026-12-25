"""python -B -m docs.demo_steer 观察补充要求、旧回答失效、跨对话记忆。全程离线。"""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from server import chat_api, config, model
from server.agent import runs
from server.db import init_db


async def replay():
    init_db()
    cid = chat_api.create(chat_api.Create())['id']
    writing = asyncio.Event()
    goal = '我的目标是通过后端面试'
    style = '我喜欢用生活例子讲解'
    gap = '我分不清进程和线程'

    async def complete(messages, tools, preview):
        data = json.loads(next(m['content'] for m in reversed(messages) if m['role'] == 'user'))
        print('本轮要求', data['request'])
        if messages[-1]['role'] == 'tool':
            print('按需查到的长期记忆', json.loads(messages[-1]['content'])['items'])
        elif data['request'] == '建议我练什么？':
            return {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'recall', 'type': 'function', 'function': {
                    'name': 'recall_learning', 'arguments': json.dumps({'keyword': '面试'})}}]}
        if data['request'] == goal:
            preview('这段临时回答不会保存')
            writing.set()
            await asyncio.Event().wait()
        facts = [{'kind': 'goal', 'quote': goal}, {'kind': 'preference', 'quote': style},
                 {'kind': 'gap', 'quote': gap}] if isinstance(data['request'], dict) else []
        reply = {'answer': '可以想象一家餐厅和其中的几位厨师。', 'memory': '用餐厅的例子解释进程和线程。',
                 'memories': facts}
        return {'role': 'assistant', 'content': json.dumps(reply, ensure_ascii=False)}

    with patch.object(model, 'stream_chat', complete):
        first = await chat_api.start(cid, chat_api.RunMessage(revision=0, text=goal))
        await writing.wait()
        print('插话前正式消息', chat_api.read(cid)['messages'])
        second = await chat_api.steer(cid, first['id'], chat_api.Message(
            revision=0, text=f'{style}。{gap}。这次先不要出题。'))
        await runs.active[second['id']].task
        print('插话后保存的消息', [m['content'] for m in chat_api.read(cid)['messages']])
        other = chat_api.create(chat_api.Create())['id']
        print('新对话的纪要', repr(chat_api.read(other)['memory']))
        third = await chat_api.start(other, chat_api.RunMessage(revision=0, text='建议我练什么？'))
        await runs.active[third['id']].task
        assert len(chat_api.memories(other)['items']) == 3
        assert len(chat_api.read(cid)['messages']) == 3


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder, patch.multiple(
            config, DB_PATH=Path(folder) / 'demo.db', MODEL='offline', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False):
        asyncio.run(asyncio.wait_for(replay(), 10))
