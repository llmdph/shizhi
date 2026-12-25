"""临时数据库 + 模拟模型。执行真实的 HTTP 路由、任务、查阅、校验和存储。"""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from server import config, conversation, model, retrieval
from server.agent import runs
from server.agent.context import history_budget, priorities, recall
from server.agent.stream import assemble, preview_answer
from server.db import database
from server.main import app


def answer(**values):
    return {'role': 'assistant', 'content': json.dumps(values, ensure_ascii=False)}


def action(name, **arguments):
    return {'name': name, 'arguments': arguments}


def call(name, **arguments):
    return {'role': 'assistant', 'content': None,
            'tool_calls': [{'id': 't1', 'type': 'function', 'function': {
                'name': name, 'arguments': json.dumps(arguments)}}]}


class Runs(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(config, DB_PATH=Path(folder) / 'offline.db', MODEL='',
                                         SEED_EXAMPLES=False, EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, MODEL_ID='', EMBED_ID=''))
        self.client = self.enterContext(TestClient(app))
        self.mid = self.client.post('/api/materials', json={
            'title': '并发', 'markdown': '## 互斥锁\n一把锁只允许一个线程进入临界区。'}).json()['id']
        self.cid = self.client.post('/api/chats', json={'material_id': self.mid}).json()['id']
        self.path = f'/api/chats/{self.cid}'
        self.request = {'revision': 0, 'text': '帮我找出该复习什么，再出一题。', 'guided': True}
        self.plan = answer(steps=[action('review_priorities'), action('search_material', query='临界区')])
        self.reply = answer(answer='还没测过，先试一题。', citations=[1], memory='学习并发')
        self.enterContext(patch.object(config, 'MODEL', 'offline'))
        self.plan_chat = self.enterContext(patch.object(model, 'chat', AsyncMock(return_value=self.plan)))
        self.chat = self.enterContext(patch.object(model, 'stream_chat', AsyncMock(return_value=self.reply)))

    def start(self, **overrides):
        response = self.client.post(self.path + '/runs', json={**self.request, **overrides})
        self.assertEqual(response.status_code, 202, response.text)
        return self.path + '/runs/' + str(response.json()['id'])

    def terminal(self, url):
        response = self.client.get(url + '/events')
        self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
        return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')][-1]

    def test_plan_adaptive_lookup_repair_and_commit(self):
        self.chat.side_effect = [call('get_progress', material_id=self.mid),
                                 answer(answer='临时稿', citations=[100], memory='错误'), self.reply]
        url = self.start()
        self.assertEqual(self.terminal(url)['status'], 'completed')
        self.assertEqual(self.terminal(url)['status'], 'completed')
        self.assertEqual(self.client.post(url + '/stop').json()['status'], 'completed')
        self.assertEqual(self.client.post(url + '/resume').status_code, 409)
        history = self.client.get(self.path).json()
        self.assertEqual([m['role'] for m in history['messages']], ['user', 'assistant'])
        self.assertEqual(history['memory'], '学习并发')
        self.assertIsNone(history['run'])
        result = history['messages'][1]
        self.assertEqual(len(result['steps']), 3)
        self.assertEqual(result['citations'][0]['id'], self.mid)
        self.assertTrue(all(s['done'] and s['ok'] for s in result['steps']))
        context = json.loads(self.chat.await_args.args[0][1]['content'])
        self.assertEqual(context['observations'][0]['result']['topics'][0]['reason'], '还没测过')
        self.assertEqual(context['observations'][1]['result']['sources'], [{'ref': 1}])
        self.assertNotIn('reference', json.dumps(context))
        self.assertEqual(self.chat.await_count, 3)
        self.assertEqual(self.plan_chat.await_count, 1)
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT checkpoint FROM agent_runs').fetchone()[0], '[]')

    def test_stop_during_model_then_resume_without_replanning_or_reranking(self):
        waiting = threading.Event()

        async def wait(messages, tools, preview):
            preview('尚未通过检查的回答')
            waiting.set()
            await asyncio.Event().wait()

        self.chat.side_effect = wait
        url = self.start()
        self.assertTrue(waiting.wait(5))
        self.assertEqual(self.client.post(self.path + '/runs', json=self.request).status_code, 409)
        stop = self.client.post(url + '/stop').json()
        self.assertTrue(stop['can_resume'])
        self.assertEqual(stop['status'], 'stopped')
        self.assertEqual(len(stop['steps']), 2)
        self.assertNotIn('arguments', str(stop))
        self.assertEqual(self.terminal(url)['status'], 'stopped')
        view = self.client.get(self.path).json()
        self.assertEqual(view['messages'], [])
        self.assertEqual(view['memory'], '')
        with database() as db:
            checkpoint = db.execute('SELECT checkpoint FROM agent_runs').fetchone()[0]
            self.assertNotIn('一把锁只允许', checkpoint)
            self.assertNotIn('尚未通过', checkpoint)
        self.chat.side_effect = None
        with patch.object(retrieval, 'retrieve_sources', side_effect=AssertionError('不应重新检索')):
            resumed = self.client.post(url + '/resume')
            self.assertEqual(resumed.status_code, 202)
            self.assertNotEqual(resumed.json()['id'], stop['id'])
            new = self.path + '/runs/' + str(resumed.json()['id'])
            self.assertEqual(self.terminal(new)['status'], 'completed')
        self.assertEqual(self.plan_chat.await_count, 1)
        self.assertEqual(len(self.client.get(self.path).json()['messages']), 2)
        self.assertEqual(self.client.post(url + '/resume').status_code, 409)
        self.assertEqual(self.terminal(url)['status'], 'gone')

    def test_workspace_plan_and_resume_without_linking_or_copying_documents(self):
        cid = self.client.post('/api/chats', json={}).json()['id']
        self.path = f'/api/chats/{cid}'
        self.plan_chat.return_value = answer(steps=[action('browse_study', section='materials'),
            action('search_workspace', query='临界区', material_id=self.mid)])
        self.chat.side_effect = model.ModelError('模拟中断')
        url = self.start(text='在我的资料中查临界区')
        self.assertEqual(self.terminal(url)['status'], 'failed')
        with database() as db:
            checkpoint = db.execute('SELECT checkpoint FROM agent_runs WHERE conversation_id=?', (cid,)).fetchone()[0]
            self.assertNotIn('只允许一个线程', checkpoint)
            self.assertEqual(json.loads(checkpoint)[1]['refs'], [['material', self.mid, 1]])
        self.chat.side_effect = None
        with patch.object(retrieval, 'retrieve_sources', side_effect=AssertionError('不应重新查阅')):
            resumed = self.client.post(url + '/resume').json()
            self.assertEqual(self.terminal(self.path + '/runs/' + str(resumed['id']))['status'], 'completed')
        view = self.client.get(self.path).json()
        self.assertFalse(view['materials'])
        self.assertEqual(view['messages'][-1]['citations'][0]['id'], self.mid)
        self.assertEqual(self.client.get(f'{self.path}/sources/material/{self.mid}/1').status_code, 200)

    def test_unrelated_sources_do_not_force_false_citation(self):
        self.chat.return_value = answer(answer='没有相关原文。', memory='', insufficient_evidence=True)
        self.assertEqual(self.terminal(self.start())['status'], 'completed')
        self.assertEqual(self.client.get(self.path).json()['messages'][-1]['citations'], [])

    def test_changing_context_before_commit_drops_preview_and_answer(self):
        async def change(messages, tools, preview):
            preview('临时结果')
            with database(write=True) as db:
                conversation.touch(db, self.cid)
            return self.reply

        self.chat.side_effect = change
        url = self.start()
        info = self.terminal(url)
        self.assertEqual(info['status'], 'failed')
        self.assertFalse(info['can_resume'])
        self.assertFalse(info['preview'])
        self.assertEqual(self.client.get(self.path).json()['messages'], [])

    def test_context_change_blocks_resume_and_wrong_chat_has_no_access(self):
        self.chat.side_effect = model.ModelError('回答中断')
        url = self.start(guided=False)
        self.assertEqual(self.terminal(url)['status'], 'failed')
        self.plan_chat.assert_not_called()
        other = self.client.post('/api/chats', json={}).json()
        wrong = url.replace(self.path, '/api/chats/' + str(other['id']))
        self.assertEqual(self.client.post(wrong + '/stop').status_code, 404)
        self.assertEqual(self.terminal(wrong), {'status': 'gone'})
        self.assertEqual(self.client.post(wrong + '/resume').status_code, 409)
        self.client.put(self.path + '/materials', json={'material_ids': [], 'revision': 0})
        self.assertFalse(self.client.get(self.path).json()['run']['can_resume'])
        self.assertEqual(self.client.post(url + '/resume').status_code, 409)
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertIsNone(self.client.get(self.path).json()['run'])

    def test_untrusted_plan_rejected_before_first_action(self):
        for bad in [action('delete_material', material_id=self.mid),
                    action('get_progress', material_id=self.mid + 999),
                    action('search_material', query='词', extra='不允许')]:
            self.plan_chat.return_value = answer(steps=[action('review_priorities'), bad])
            self.assertEqual(self.terminal(self.start())['status'], 'failed')
            self.assertEqual(self.client.get(self.path).json()['run']['steps'], [])
        self.chat.assert_not_called()
        self.assertEqual(self.plan_chat.await_count, 6)
        self.assertEqual(self.client.get(self.path).json()['messages'], [])
        self.assertEqual(self.client.get('/api/materials').json()['total'], 1)

    def test_restart_requires_explicit_resume(self):
        with database(write=True) as db:
            rid = db.execute("""INSERT INTO agent_runs(conversation_id,revision,request,guided,status,created)
                   VALUES(?,0,'复习',0,'running',?)""", (self.cid, config.now().isoformat())).lastrowid
        runs.recover()
        view = self.client.get(self.path).json()
        self.assertEqual(view['run']['status'], 'interrupted')
        self.chat.assert_not_called()
        next_run = self.client.post(f'{self.path}/runs/{rid}/resume').json()
        self.assertEqual(self.terminal(self.path + '/runs/' + str(next_run['id']))['status'], 'completed')
        self.assertEqual(self.chat.await_count, 1)

    def test_steer_twice_then_stop_resume_and_ignore_late_response(self):
        waiting = [threading.Event() for _ in range(3)]
        contexts = []

        async def slow(messages, tools, preview):
            index = len(contexts)
            contexts.append(json.loads(messages[-1]['content']))
            preview('这段预览不能提交')
            waiting[index].set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                # 模拟已发出的请求在取消后仍然返回。
                return answer(answer='过期回答', memory='旧目标', citations=[1])

        self.chat.side_effect = slow
        first = self.start()
        self.assertTrue(waiting[0].wait(5))
        one = {'text': '我更喜欢用生活例子讲解。', 'revision': 0}
        two = {'text': '先别出题，只说重点。', 'revision': 0}
        with patch.object(retrieval, 'retrieve_sources', side_effect=AssertionError('不能重复检索')):
            sent = self.client.post(first + '/steer', json=one)
            self.assertEqual(sent.status_code, 202, sent.text)
            second = self.path + '/runs/' + str(sent.json()['id'])
            self.assertTrue(waiting[1].wait(5))
            self.assertEqual(self.terminal(first), {'status': 'gone'})
            self.assertEqual(self.client.post(first + '/steer', json=one).status_code, 409)
            self.assertEqual(self.client.post(first + '/stop').status_code, 404)
            sent = self.client.post(second + '/steer', json=two)
            third = self.path + '/runs/' + str(sent.json()['id'])
            self.assertTrue(waiting[2].wait(5))
            stop = self.client.post(third + '/stop').json()
            self.assertEqual(stop['supplements'], [one['text'], two['text']])
            self.assertEqual(self.client.post(third + '/steer', json=one).status_code, 409)
            self.assertEqual(self.client.get(self.path).json()['messages'], [])
            self.assertFalse(self.client.get(self.path + '/memories').json()['items'])
            self.chat.side_effect = None
            resumed = self.client.post(third + '/resume').json()
            url = self.path + '/runs/' + str(resumed['id'])
            self.assertEqual(self.terminal(url)['status'], 'completed')
        self.assertEqual(self.client.post(url + '/steer', json=one).status_code, 409)
        self.assertEqual(self.plan_chat.await_count, 3)
        self.assertEqual(contexts[-1]['request'], {'original': self.request['text'],
                                                   'supplements': [one['text'], two['text']]})
        self.assertEqual(json.loads(self.chat.await_args.args[0][-1]['content'])['request'], contexts[-1]['request'])
        view = self.client.get(self.path).json()
        self.assertEqual(view['revision'], 1)
        self.assertEqual([m['content'] for m in view['messages']],
                         [self.request['text'], one['text'], two['text'], '还没测过，先试一题。'])
        self.assertTrue(view['messages'][1]['supplement'])
        self.assertEqual(view['messages'][-1]['remembered'], 1)
        self.assertEqual(len(view['messages'][-1]['steps']), 2)
        with database() as db:
            self.assertEqual(runs.read(db, self.cid)['supplements'], '[]')

    def test_steer_during_planning_and_reject_stale_or_unrelated_requests(self):
        waiting = threading.Event()

        async def planning(messages, tools):
            if not waiting.is_set():
                waiting.set()
                await asyncio.Event().wait()
            return answer(steps=[action('get_progress', material_id=self.mid)])

        self.plan_chat.side_effect = planning
        self.chat.return_value = answer(answer='还没有记录。', memory='')
        url = self.start()
        self.assertTrue(waiting.wait(5))
        data = {'revision': 0, 'text': '只看成绩'}
        cid = self.client.post('/api/chats', json={}).json()['id']
        other = url.replace(self.path, f'/api/chats/{cid}')
        self.assertEqual(self.client.post(other + '/steer', json=data).status_code, 409)
        for payload, code in [({'revision': 2}, 409), ({'text': ' '}, 422), ({'text': '字' * 6000}, 422)]:
            self.assertEqual(self.client.post(url + '/steer', json={**data, **payload}).status_code, code)
        changed = self.client.post(url + '/steer', json=data).json()
        self.assertEqual(self.terminal(self.path + '/runs/' + str(changed['id']))['status'], 'completed')
        self.assertEqual(self.plan_chat.await_count, 2)
        plan = json.loads(self.plan_chat.await_args.args[0][-1]['content'])
        self.assertEqual(plan['request']['supplements'], ['只看成绩'])
        self.assertEqual(len(self.client.get(self.path).json()['messages'][-1]['steps']), 1)

    def test_steer_during_lookup_discards_unfinished_steps(self):
        waiting = threading.Event()

        async def embed(query):
            waiting.set()
            await asyncio.Event().wait()

        self.plan_chat.side_effect = [
            answer(steps=[action('search_material', query='没查完'), action('review_priorities')]),
            answer(steps=[action('get_progress', material_id=self.mid)])]
        self.chat.return_value = answer(answer='只看成绩。', memory='')
        with patch.object(config, 'EMBED_MODEL', 'fake'), patch.object(model, 'embed_query', embed):
            url = self.start()
            self.assertTrue(waiting.wait(5))
            changed = self.client.post(url + '/steer', json={'revision': 0, 'text': '换成查看测验进度'}).json()
            self.assertEqual(self.terminal(self.path + '/runs/' + str(changed['id']))['status'], 'completed')
        steps = self.client.get(self.path).json()['messages'][-1]['steps']
        self.assertEqual([step['label'] for step in steps], ['查看练习记录'])

    def test_steer_plain_chat_preserves_input_without_replanning(self):
        waiting = threading.Event()

        async def slow(messages, tools, preview):
            waiting.set()
            await asyncio.Event().wait()

        self.chat.side_effect = slow
        url = self.start(guided=False)
        self.assertTrue(waiting.wait(5))
        self.chat.side_effect = None
        with patch.object(retrieval, 'retrieve_sources', side_effect=AssertionError('不重复检索')):
            changed = self.client.post(url + '/steer', json={'revision': 0, 'text': '精简一点'}).json()
            self.assertEqual(self.terminal(self.path + '/runs/' + str(changed['id']))['status'], 'completed')
        self.plan_chat.assert_not_called()
        context = json.loads(self.chat.await_args.args[0][-1]['content'])
        self.assertEqual(context['request']['supplements'], ['精简一点'])
        self.assertEqual(context['sources'][0]['ref'], 1)

    def test_new_direction_can_drop_previous_evidence(self):
        waiting = threading.Event()

        async def slow(messages, tools, preview):
            waiting.set()
            await asyncio.Event().wait()

        self.chat.side_effect = slow
        url = self.start()
        self.assertTrue(waiting.wait(5))
        self.plan_chat.return_value = answer(steps=[action('get_progress', material_id=self.mid)])
        self.chat.side_effect = None
        self.chat.return_value = answer(answer='还没测过。', memory='')
        sent = self.client.post(url + '/steer', json={'revision': 0, 'text': '只看成绩，不再查阅原文。'})
        new = self.path + '/runs/' + str(sent.json()['id'])
        self.assertEqual(self.terminal(new)['status'], 'completed')
        plan = json.loads(self.plan_chat.await_args.args[0][-1]['content'])
        self.assertEqual(len(plan['previous']), 2)
        context = json.loads(self.chat.await_args.args[0][-1]['content'])
        self.assertEqual([o['name'] for o in context['observations']], ['get_progress'])
        self.assertFalse(context['sources'])
        self.assertNotIn('一把锁只允许', str(context))

    def test_manual_preferences_span_chats_but_history_stays_local(self):
        self.client.put(self.path, json={'revision': 0, 'title': '', 'pinned': '本次约定', 'memory': '本次纪要',
                                         'shared': '多举生活例子'})
        with database(write=True) as db:
            conversation.post(db, self.cid, 'user', '偏门词条斑马线')
            for i in range(12):
                conversation.post(db, self.cid, 'assistant', str(i))
        other = self.client.post('/api/chats', json={}).json()
        self.assertEqual(other['shared'], '多举生活例子')
        self.assertEqual(other['memory'] + other['pinned'], '')
        self.assertTrue(recall(self.cid, '斑马线')['matches'])
        self.assertFalse(recall(other['id'], '斑马线')['matches'])
        self.client.put(self.path, json={'revision': 1, 'title': '', 'pinned': '', 'memory': '', 'shared': ''})
        self.assertEqual(self.client.get('/api/chats/' + str(other['id'])).json()['shared'], '')
        self.assertLess(history_budget({'text': '例' * 23000}), history_budget({}))


class Streaming(unittest.IsolatedAsyncioTestCase):
    async def test_compatible_gateway_stream_and_json_fallback(self):
        payload = answer(answer='一段内容', memory='纪要')
        event = json.dumps({'choices': [{'delta': {'content': payload['content']}}]})
        for response in [httpx.Response(200, headers={'content-type': 'text/event-stream'},
                                        text=f'data: {event}\n\ndata: [DONE]\n\n'),
                         httpx.Response(200, json={'choices': [{'message': payload}]})]:
            requests = []

            def gateway(request):
                requests.append(json.loads(request.content))
                return response

            client = httpx.AsyncClient(transport=httpx.MockTransport(gateway))
            with patch.object(httpx, 'AsyncClient', return_value=client), patch.multiple(
                    config, MODEL='offline', BASE_URL='https://offline.invalid/v1', API_KEY=''):
                result = await model.stream_chat([], [], lambda _: None)
            self.assertEqual(result, payload)
            self.assertEqual(len(requests), 1)
            self.assertTrue(requests[0]['stream'])

    async def test_escaped_text_and_private_fields(self):
        self.assertEqual(preview_answer('{"answer":"x\\n\\u4e'), 'x\n')
        self.assertEqual(preview_answer('{"answer":"\\u4e2d\\"文","memory":"隐藏"}'), '中"文')
        self.assertEqual(preview_answer('{"memory":"隐藏","answer":"正文"}'), '')
        self.assertEqual(preview_answer('{"draft":{"answer":"不能显示"}}'), '')

        async def lines():
            for delta in [{'reasoning_content': '不应展示'}, {'content': '{"answer":"你好'},
                          {'content': '，世界","memory":"隐藏"}'}]:
                yield 'data: ' + json.dumps({'choices': [{'delta': delta}]})
            yield 'data: [DONE]'

        seen = []
        message = await assemble(lines(), seen.append)
        self.assertEqual(seen[-1], '你好，世界')
        self.assertNotIn('隐藏', str(seen))
        self.assertNotIn('不应展示', str(seen))
        self.assertIn('隐藏', message['content'])

    async def test_incremental_function_arguments_and_interruption(self):
        async def lines(done):
            for data in [{'id': 'a', 'function': {'name': 'get_progress', 'arguments': '{"material_'}},
                         {'function': {'arguments': 'id":1}'}}]:
                delta = {'tool_calls': [{'index': 0, **data}]}
                yield 'data: ' + json.dumps({'choices': [{'delta': delta}]})
            if done:
                yield 'data: [DONE]'

        seen = []
        result = await assemble(lines(True), seen.append)
        self.assertEqual(result['tool_calls'][0]['function']['arguments'], '{"material_id":1}')
        self.assertFalse(seen)
        with self.assertRaises(model.ModelError):
            await assemble(lines(False), seen.append)

    def test_untested_is_distinct_from_failed(self):
        rows = [{'id': i, 'due': '2026-12-24', 'last_score': s} for i, s in enumerate([None, 92, 45])]
        ranked = priorities({1: rows}, '2026-12-24')
        self.assertEqual([r['reason'] for r in ranked], ['最近未达标', '已到复习日', '还没测过'])
        rows[0]['last_pass'] = '2026-12-20'
        self.assertEqual(priorities({1: rows}, '2026-12-24')[1]['reason'], '已到复习日')
