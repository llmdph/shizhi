"""合成资料、临时数据库和固定模型响应，覆盖检索决策、补查与恢复。"""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from docs.eval_rag import CASES, evaluate, score
from server import config, model, retrieval
from server.agent import research
from server.db import database
from server.main import app


def message(**data):
    return {'role': 'assistant', 'content': json.dumps(data, ensure_ascii=False)}


def route(query, mode='lookup'):
    return message(mode=mode, query=query)


def review(refs, more='', enough=True):
    return message(enough=enough, relevant=refs, next_query=more)


def reply(refs):
    return message(answer='根据原文回答。' if refs else '没有查到依据。', memory='Redis 网络',
                   citations=refs, insufficient_evidence=not refs)


def tool_call(query):
    return {'role': 'assistant', 'tool_calls': [{'id': 'x', 'type': 'function', 'function': {
        'name': 'search_material', 'arguments': json.dumps({'query': query})}}]}


class Decisions(unittest.IsolatedAsyncioTestCase):
    async def test_metrics_and_no_requests_in_offline_benchmark(self):
        import contextlib
        import io
        self.assertEqual(score([1, 2, 3], {2, 4}, 3), (1, .5, .5))
        self.assertEqual(score([1, 2], {3}, 2), (0, 0., 0.))
        with patch.object(model, 'request', side_effect=AssertionError), contextlib.redirect_stdout(io.StringIO()):
            baseline, paired = await evaluate()
        self.assertEqual(len(baseline), len(CASES))
        self.assertEqual(paired, [])
        self.assertEqual(retrieval.blend_order([4, 2, 0], 6, 3), [0, 1, 4])
        self.assertEqual(retrieval.blend_order([1, 3, 2], 5, 3), [0, 1, 3])

    async def test_duplicate_query_and_invalid_evidence_do_not_loop(self):
        with patch.multiple(config, SEARCH_ASSIST=True, MODEL='test'), patch.object(
                model, 'chat', AsyncMock(side_effect=[
                    review([], 'ＲＥＤＩＳ ？', False), review([2]), review([]), review([1, 1]),
                    model.ModelError('offline'), asyncio.CancelledError()])):
            session = research.Research('解释 Redis', [])
            session.accept('redis', extra=False)
            search = AsyncMock()
            sources = lambda: [{'ref': 1, 'body': '一段'}]
            self.assertFalse((await session.review(sources, search)).enough)
            for _ in range(4):
                self.assertIsNone(await session.review(sources, search))
            with self.assertRaises(asyncio.CancelledError):
                await session.review(sources, search)
            search.assert_not_called()

    async def test_history_fallback_and_no_read(self):
        history = [{'role': 'user', 'content': 'Redis 是如何工作的？'}]
        context = {'request': '那它有什么缺点？', 'attachments': [], 'materials': [], 'memory': '旧话题'}
        with patch.multiple(config, SEARCH_ASSIST=True, MODEL='test'), patch.object(
                model, 'chat', AsyncMock(side_effect=[model.ModelError('offline'), route(' '), route('x' * 161)])):
            for _ in range(3):
                self.assertIn('Redis', (await research.route(context, history)).query)
        self.assertTrue(research.skip_read({'original': '别查资料', 'supplements': ['讲得简单点']}))
        self.assertFalse(research.skip_read({'original': '别查资料', 'supplements': ['请重新查资料']}))


class ChatResearch(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(config, DB_PATH=Path(folder) / 'study.db',
                                         SEARCH_ASSIST=True, SEED_EXAMPLES=False,
                                         MODEL='', EMBED_MODEL='', RERANK_MODEL='', MODEL_ID='', EMBED_ID=''))
        self.client = self.enterContext(TestClient(app))
        self.mid = self.client.post('/api/materials', json={
            'title': '缓存', 'markdown': '## Redis\nRedis 命令由主线程执行。\n\n## 网络\n多线程读写减少网络开销。'
        }).json()['id']
        self.cid = self.client.post('/api/chats', json={'material_id': self.mid}).json()['id']
        self.url = f'/api/chats/{self.cid}'
        self.enterContext(patch.object(config, 'MODEL', 'test'))
        self.chat = self.enterContext(patch.object(model, 'chat', AsyncMock()))
        self.stream = self.enterContext(patch.object(model, 'stream_chat', AsyncMock()))
        self.lookup = self.enterContext(patch.object(retrieval, 'retrieve_sources',
                                                    wraps=retrieval.retrieve_sources))

    def post(self, text, revision=0):
        response = self.client.post(self.url + '/messages', json={'revision': revision, 'text': text})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['messages'][-1]

    def start(self, text, guided=False):
        result = self.client.post(self.url + '/runs', json={'text': text, 'revision': 0, 'guided': guided})
        self.assertEqual(result.status_code, 202)
        return self.url + '/runs/' + str(result.json()['id'])

    def finish(self, url):
        events = self.client.get(url + '/events').text
        end = [json.loads(line[6:]) for line in events.splitlines() if line.startswith('data: ')][-1]
        self.assertEqual(end['status'], 'completed', end)
        return self.client.get(self.url).json()['messages'][-1]

    def test_skip_casual_opt_out_and_model_skip(self):
        self.chat.side_effect = [message(answer='你好', memory=''), message(answer='好的', memory=''),
                                 route('', 'skip'), message(answer='精简版', memory='')]
        for revision, question in enumerate(['你好！', '不要查资料，讲故事', '把上一段精简成一句话']):
            self.assertFalse(self.post(question, revision)['lookups'])
            names = [t['function']['name'] for t in self.chat.await_args.args[1]]
            self.assertNotIn('search_material', names)
            self.assertNotIn('review_priorities', names)
        self.lookup.assert_not_called()
        self.assertEqual(self.chat.await_count, 4)

    def test_followup_uses_history_then_two_corrections_and_only_valid_citations(self):
        self.chat.side_effect = [route('Redis'), review([1]), reply([1]),
                                 route('zzz'), review([], 'Redis', False),
                                 review([1], '网络开销', False), review([2], '多余', True),
                                 reply([1]), reply([2])]
        self.post('Redis 如何执行命令？')
        result = self.post('那它为什么需要多线程？', 1)
        prompt = self.chat.await_args_list[3].args[0]
        self.assertIn('Redis 如何执行命令', prompt[1]['content'])
        self.assertEqual([c.args[2] for c in self.lookup.await_args_list], ['Redis', 'zzz', 'Redis', '网络开销'])
        self.assertEqual(result['citations'][0]['number'], 2)
        self.assertEqual(self.chat.await_count, 9)
        self.assertNotIn('search_material', [t['function']['name'] for t in self.chat.await_args.args[1]])

    def test_no_evidence_after_budget_refuses_wrong_source(self):
        self.chat.side_effect = [route('Redis'), review([], '磁盘', False), review([], '快照', False),
                                 review([], '第四次查询', False), reply([1]), reply([])]
        result = self.post('根据资料解释快照')
        self.assertEqual(self.lookup.await_count, 3)
        self.assertFalse(result['citations'])
        self.assertEqual(self.chat.await_count, 6)

    def test_unavailable_assessment_and_model_search_share_budget(self):
        self.chat.side_effect = [route('Redis'), review([1], '网络', False), model.ModelError('offline'),
                                 tool_call('读写'), tool_call('超限'), reply([1])]
        self.post('Redis 的网络读写')
        self.assertEqual([c.args[2] for c in self.lookup.await_args_list], ['Redis', '网络', '读写'])
        self.assertIn('error', json.loads(self.chat.await_args.args[0][-1]['content']))

    def test_guided_review_and_resume_without_additional_model_requests(self):
        self.chat.side_effect = [message(steps=[{'name': 'search_material', 'arguments': {'query': 'Redis'}}]),
                                 review([1], '网络', False), review([2])]
        waiting = threading.Event()

        async def stall(*args):
            waiting.set()
            await asyncio.Event().wait()

        self.stream.side_effect = stall
        url = self.start('对照原文讲解网络', True)
        self.assertTrue(waiting.wait(5))
        self.client.post(url + '/stop')
        with database() as db:
            checkpoint = db.execute('SELECT checkpoint FROM agent_runs').fetchone()[0]
            self.assertNotIn('减少网络开销', checkpoint)
        self.stream.side_effect = None
        self.stream.return_value = reply([2])
        resumed = self.client.post(url + '/resume').json()
        result = self.finish(self.url + '/runs/' + str(resumed['id']))
        self.assertEqual(self.lookup.await_count, 2)
        self.assertEqual(self.chat.await_count, 3)
        self.assertEqual(result['citations'][0]['number'], 2)
        self.assertEqual(len(result['steps']), 2)
        self.assertNotIn('query', str(result['steps']))

    def test_steer_changes_subject_during_review(self):
        waiting = threading.Event()

        async def decide(messages, tools):
            if self.chat.await_count == 1:
                return route('Redis')
            if self.chat.await_count == 2:
                waiting.set()
                await asyncio.Event().wait()
            if self.chat.await_count == 3:
                return route('网络')
            return review([1])

        self.chat.side_effect = decide
        self.stream.return_value = reply([1])
        url = self.start('Redis')
        self.assertTrue(waiting.wait(5))
        changed = self.client.post(url + '/steer', json={'revision': 0, 'text': '改为只看网络'}).json()
        result = self.finish(self.url + '/runs/' + str(changed['id']))
        self.assertEqual(result['citations'][0]['number'], 2)
        self.assertEqual([c.args[2] for c in self.lookup.await_args_list], ['Redis', '网络'])

    def test_style_change_reuses_both_completed_searches(self):
        waiting = threading.Event()

        async def stall(*args):
            waiting.set()
            await asyncio.Event().wait()

        self.chat.side_effect = [route('Redis'), review([1], '网络', False), review([2]), review([2])]
        self.stream.side_effect = stall
        url = self.start('Redis 的网络开销')
        self.assertTrue(waiting.wait(5))
        self.stream.side_effect = None
        self.stream.return_value = reply([2])
        changed = self.client.post(url + '/steer', json={'revision': 0, 'text': '请精简一点'}).json()
        result = self.finish(self.url + '/runs/' + str(changed['id']))
        self.assertEqual(result['citations'][0]['number'], 2)
        self.assertEqual(self.lookup.await_count, 2)
        self.assertEqual(self.chat.await_count, 4)

    def test_stop_inside_second_followup_then_resume_keeps_limit(self):
        waiting = threading.Event()

        async def stall(*args, **kwargs):
            if args[2] == '第三个词':
                waiting.set()
                await asyncio.Event().wait()
            return []

        self.lookup.side_effect = stall
        self.chat.side_effect = [route('起始词'), review([], '第二个词', False),
                                 review([], '第三个词', False), review([], '第四个词', False)]
        self.stream.return_value = reply([])
        url = self.start('帮我查资料')
        self.assertTrue(waiting.wait(5))
        self.client.post(url + '/stop')
        self.lookup.side_effect = None
        resumed = self.client.post(url + '/resume').json()
        result = self.finish(self.url + '/runs/' + str(resumed['id']))
        self.assertEqual([c.args[2] for c in self.lookup.await_args_list],
                         ['起始词', '第二个词', '第三个词', '第三个词'])
        self.assertFalse(result['citations'])

    def test_overview_samples_material_without_keyword_matches(self):
        self.chat.side_effect = [route('zzz', 'overview'), review([1]), reply([1])]
        result = self.post('概括这份教材')
        self.assertTrue(self.lookup.await_args.kwargs['sample'])
        self.assertTrue(result['citations'])

    def test_guided_greeting_skips_plan_and_lookup(self):
        self.stream.return_value = message(answer='你好', memory='')
        result = self.finish(self.start('你好！', True))
        self.chat.assert_not_called()
        self.lookup.assert_not_called()
        self.assertEqual(result['steps'], [])

    def test_explicit_opt_out_takes_precedence_over_model_routing(self):
        self.chat.return_value = message(answer='好的', memory='')
        for revision, question in enumerate(['不需要查我上传的讲义', '无需检索，凭常识说说', '先不看教材']):
            self.post(question, revision)
        self.lookup.assert_not_called()
        self.assertEqual(self.chat.await_count, 3)

    def test_guided_empty_plan_leaves_sources_empty(self):
        self.chat.return_value = message(steps=[])
        self.stream.return_value = message(answer='好的', memory='')
        result = self.finish(self.start('只把上一段写得简短些', True))
        self.assertEqual(result['steps'], [])
        self.lookup.assert_not_called()

    def test_query_rewrite_never_replaces_learner_message(self):
        rewrite = 'Redis 多线程网络读写'
        original = '那它如何减少网络开销？'
        self.chat.side_effect = [route('Redis'), review([1]), reply([1]),
                                 route(rewrite), review([1]), reply([1])]
        self.post('Redis 为什么快？')
        self.post(original, 1)
        self.assertEqual(self.lookup.await_args.args[2], rewrite)
        self.assertEqual(json.loads(self.chat.await_args.args[0][-1]['content'])['request'], original)
        self.assertEqual(self.client.get(self.url).json()['messages'][-2]['content'], original)

    def test_examiner_retrieves_missing_evidence(self):
        self.chat.side_effect = [route('zzz'), review([], '网络', False), review([2]),
                                 message(explanation='网络', sources=[2], question='为什么？', reference='减少开销')]
        response = self.client.post('/api/threads', json={'material_id': self.mid, 'query': '讲解网络'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([s['number'] for s in response.json()['sources']], [2])
        self.assertEqual(self.chat.await_count, 4)
