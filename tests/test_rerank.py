"""离线验证跨来源融合、正文去重、精排索引及故障回退。"""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from server import config, model, retrieval
from server.retrieval import Passage


class FusionTests(unittest.TestCase):
    def test_each_channel_votes_only_once_per_body(self):
        a = Passage('material', 1, 1, '甲', '示例　Ａ')
        b = Passage('material', 2, 1, '乙', '示例 A')
        c = Passage('file', 1, 1, '', '另一段')
        ranked = retrieval.fuse([[(a, 1), (b, 1), (c, 1)], [(c, 1)]])
        self.assertEqual(ranked, [c, a])
        self.assertEqual(retrieval.distinct([a, a, b, c], 2), [a, c])

    def test_long_overlap_and_meaningful_changes(self):
        base = ('深度学习通过多层神经网络从数据中提取表示。'
                '训练时先做前向计算并求损失，再通过反向传播求得各参数的梯度。'
                '在验证集上跟踪泛化表现，有助于发现过拟合。'
                '学习率过大可能导致损失震荡，过小又会降低收敛速度。建议训练20轮。')
        bodies = [base, base + '（摘录）', base.replace('20', '30'),
                  base.replace('建议', '不建议'), '可使用', '不可使用',
                  base + '\nx = 1', base + '\n    x = 1']
        items = [Passage('file', 1, n, '', body) for n, body in enumerate(bodies, 1)]
        self.assertEqual(retrieval.distinct(items, 8), [items[0], *items[2:]])

    def test_different_copies_cannot_pool_votes_across_channels(self):
        a = Passage('material', 1, 1, '甲', '深度学习')
        b = Passage('file', 1, 1, '', a.body)
        c = Passage('material', 2, 1, '乙', '图像识别')
        self.assertEqual(retrieval.fuse([[(c, 1), (a, 1), (a, 1)], [(b, 1)]]), [c, b])
        self.assertEqual(retrieval.fuse([[(c, 1), (a, 1), (b, 1)], [(a, 1)]]), [a, c])

    def test_chat_samples_only_unrepresented_sources_after_hits(self):
        files = {1: [str(i) for i in range(12)], 2: ['天气']}
        self.assertEqual(retrieval.rank_sources([], files, '神经网络', []), [])
        selected = retrieval.rank_sources([], files, '神经网络', [], sample=True)
        self.assertEqual([p.body for p in selected[:2]], ['0', '天气'])
        self.assertEqual(selected[-1].number, 12)
        mixed = retrieval.rank_sources([], files, '天气', [], sample=True)
        self.assertEqual([p.body for p in mixed[:2]], ['天气', '0'])
        self.assertEqual([p.body for p in retrieval.rank_sources([], files, '天气', [])], ['天气'])


class RerankTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.multiple(config, RERANK_URL='https://offline.invalid/v1',
                                         RERANK_KEY='test', RERANK_MODEL='Qwen3-Reranker-8B', EMBED_MODEL=''))
        self.request = self.enterContext(patch.object(model, 'request', new_callable=AsyncMock))
        self.pool = [Passage('material', 1, i, '章节', str(i)) for i in range(1, 4)]

    async def test_unsorted_results_and_ties_use_local_text(self):
        self.request.return_value = {'results': [
            {'index': 2, 'relevance_score': 0.2, 'document': '伪造正文'},
            {'index': 1, 'relevance_score': 0.9}, {'index': 0, 'relevance_score': 0.2}]}
        chosen = await retrieval.select_passages('问题', self.pool, 8)
        self.assertEqual(chosen, [self.pool[1], self.pool[0], self.pool[2]])
        self.request.assert_awaited_once_with('https://offline.invalid/v1/rerank', 'test', {
            'model': 'Qwen3-Reranker-8B', 'query': '问题', 'top_n': 3,
            'documents': ['章节\n1', '章节\n2', '章节\n3']})

    async def test_rejected_responses_fall_back_as_a_whole(self):
        row = {'index': 2, 'relevance_score': 1}
        cases = [None, {}, {'results': None}, {'results': [row]}, {'results': [row, row]},
                 {'results': [row, None]}, {'results': [row, {}]}]
        cases += [{'results': [row, {'index': i, 'relevance_score': s}]} for i, s in (
            (-1, 0), (3, 1), (True, 1), ('0', 1), (0, True), (0, 'bad'), (0, float('nan')),
            (0, float('inf')), (0, None))]
        for data in cases:
            with self.subTest(data=data):
                self.request.return_value = data
                self.assertEqual(await retrieval.select_passages('问题', self.pool, 2), self.pool[:2])
        self.assertEqual(self.request.await_count, len(cases))

    async def test_timeout_http_failure_and_cancellation(self):
        for problem in (model.ModelError('429'), httpx.ConnectError('offline'), TimeoutError()):
            self.request.side_effect = problem
            self.assertEqual(await retrieval.select_passages('问题', self.pool, 2), self.pool[:2])

        async def stall(*args):
            await asyncio.Event().wait()

        self.request.side_effect = stall
        with patch.object(model, 'RERANK_TIMEOUT', 0.01):
            self.assertEqual(await retrieval.select_passages('问题', self.pool, 2), self.pool[:2])
        self.request.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await retrieval.select_passages('问题', self.pool, 2)

    async def test_skip_unnecessary_calls(self):
        for field in ('RERANK_MODEL', 'RERANK_URL', 'RERANK_KEY'):
            with patch.object(config, field, ''):
                self.assertEqual(await retrieval.select_passages('问题', self.pool, 2), self.pool[:2])
        for pool in ([], self.pool[:1]):
            self.assertEqual(await retrieval.select_passages('问题', pool, 4), pool)
        self.assertEqual(await retrieval.select_passages('问题', self.pool, 0), [])
        self.request.assert_not_called()

    async def test_pool_cap_and_top_n_before_and_after_fallback(self):
        files = {1: ['深度学习材料' + str(n) for n in range(60)]}
        with patch.object(retrieval, 'POOL_LIMIT', 12):
            self.request.return_value = {'results': [{'index': 11, 'relevance_score': 0.8}]}
            chosen = await retrieval.retrieve_sources([], files, '深度学习', 1)
            payload = self.request.await_args.args[2]
            self.assertEqual((len(payload['documents']), payload['top_n']), (12, 1))
            self.assertEqual(chosen[0].body, payload['documents'][11])
            self.request.side_effect = model.ModelError('offline')
            chosen = await retrieval.retrieve_sources([], files, '深度学习', 1)
            self.assertEqual(chosen[0].body, payload['documents'][0])
            self.assertEqual(self.request.await_count, 2)
