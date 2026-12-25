"""Offline reader, knowledge and retrieval checks. No real study data or external calls."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from server import config, graph_indexer as indexer, model, retrieval
from server.db import database, init_db
from server.main import app


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.multiple(config, DB_PATH=Path(temp.name) / 'study.sqlite3',
                                         MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, MODEL_ID='test', EMBED_ID='test'))
        init_db()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.text = '# 总论\n\n## 甲\n起点说明终站。\n\n## 乙\n终站的实际应用。'
        self.mid = self.client.post('/api/materials', json={'markdown': self.text}).json()['id']
        self.url = '/api/materials/' + str(self.mid)
        self.chunks = self.client.get(self.url).json()['chunks']

    def seed(self):
        def concept(name):
            return indexer.NodeFact(name=name, node_type='concept', description=name + '释义', quote=name)
        a, b = concept('起点'), concept('终站')
        edge = indexer.EdgeFact(source=a.name, target=b.name, relation_type='explains',
                                quote='起点说明终站', description='说明', confidence=1.0)
        facts = indexer.GraphBatch(chunks=[
            indexer.ChunkFacts(source=1, nodes=[a, b], edges=[edge]),
            indexer.ChunkFacts(source=2, nodes=[b], edges=[]),
        ])
        indexer.validate_batch(facts, self.chunks)
        indexer.save_batch(self.mid, self.chunks, facts,
                           {indexer.node_key(a): [1., 0.], indexer.node_key(b): [0., 1.]})
        indexer.finish_job(self.mid)

    def test_read_before_and_after(self):
        self.assertEqual(self.client.get(self.url).json()['markdown'], self.text)
        self.assertEqual(self.chunks[1]['body'], '终站的实际应用。')
        self.assertEqual(self.client.get(self.url + '/knowledge').json()['concepts'], [])
        self.assertEqual(self.client.get('/api/materials/9999/knowledge').status_code, 404)
        self.seed()
        graph = self.client.get(self.url + '/knowledge').json()
        self.assertEqual(graph['status'], 'complete')
        summary = self.client.get('/api/materials').json()['items'][0]
        self.assertEqual((summary['concept_count'], summary['relation_count']), (2, 1))
        self.assertEqual(len(graph['concepts']), 2)
        self.assertEqual(graph['relations'][0]['label'], '解释')
        self.assertEqual(graph['relations'][0]['sources'], [{'number': 1, 'quote': '起点说明终站'}])
        self.assertNotIn('embedding', str(graph))
        other = self.client.post('/api/materials', json={'markdown': self.text}).json()['id']
        self.assertEqual(self.client.get(f'/api/materials/{other}/knowledge').json()['concepts'], [])
        self.assertEqual(len(asyncio.run(retrieval.retrieve(other, '起点'))), 1)

    def test_retrieve_neighbor_then_invalidate_source(self):
        self.seed()
        get = lambda: [r['number'] for r in asyncio.run(retrieval.retrieve(self.mid, '起点'))]
        self.assertEqual(get(), [1, 2])
        response = self.client.post('/api/threads', json={'material_id': self.mid, 'query': '起点'})
        self.assertEqual(response.json()['sources'][0], self.chunks[0])
        with database(write=True) as db:
            db.execute("UPDATE chunks SET body='已修改' WHERE material_id=? AND number=2", (self.mid,))
        self.assertEqual(get(), [1])
        graph = self.client.get(self.url + '/knowledge').json()
        self.assertEqual([s['number'] for s in graph['concepts'][1]['sources']], [1])
        with patch.object(config, 'MODEL_ID', 'new'):
            self.assertEqual(self.client.get(self.url + '/knowledge').json()['concepts'], [])
            summary = self.client.get('/api/materials').json()['items'][0]
            self.assertEqual((summary['concept_count'], summary['relation_count']), (0, 0))
        with database(write=True) as db:
            db.execute("UPDATE chunks SET body='改写' WHERE material_id=? AND number=1", (self.mid,))
        summary = self.client.get('/api/materials').json()['items'][0]
        self.assertEqual((summary['concept_count'], summary['relation_count']), (0, 0))

    def test_outdated_progress_and_reorganize(self):
        self.seed()
        with database(write=True) as db:
            db.execute("UPDATE chunks SET heading='修订' WHERE material_id=? AND number=2", (self.mid,))
        for response in (self.client.get(self.url + '/knowledge').json(),
                         self.client.get(self.url + '/graph-index').json(),
                         self.client.get('/api/materials').json()['items'][0]):
            self.assertEqual((response['status'], response['indexed_chunks']), ('outdated', 1))
        with patch.multiple(config, MODEL='test', EMBED_MODEL='test', EMBED_ID='changed'):
            summary = self.client.get('/api/materials').json()['items'][0]
            self.assertEqual((summary['status'], summary['indexed_chunks']), ('outdated', 0))
            self.assertEqual(self.client.post(self.url + '/graph-index').json()['status'], 'pending')
            self.assertEqual(self.client.get(self.url + '/knowledge').json()['concepts'], [])

    def test_valid_empty_result_is_complete(self):
        facts = indexer.GraphBatch(chunks=[
            indexer.ChunkFacts(source=c['number'], nodes=[], edges=[]) for c in self.chunks
        ])
        indexer.save_batch(self.mid, self.chunks, facts, {})
        indexer.finish_job(self.mid)
        result = self.client.get(self.url + '/knowledge').json()
        self.assertEqual((result['status'], result['indexed_chunks'], result['concepts']), ('complete', 2, []))

    def test_examiner_receives_related_passages_and_returns_only_its_citations(self):
        from server.examiner import Lesson
        self.seed()
        lesson = Lesson(explanation='仅依据原文', sources=[2], question='实际应用是什么？', reference='参考')
        with patch.object(config, 'MODEL', 'offline-test'), patch.object(
                model, 'structured', AsyncMock(return_value=lesson)) as ask:
            response = self.client.post('/api/threads', json={'material_id': self.mid, 'query': '起点'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(ask.await_args.args[1]['sources'], self.chunks)
            self.assertEqual(response.json()['sources'], [self.chunks[1]])

    def test_rerank_before_examiner_limit_and_restore_original_shape(self):
        self.seed()
        with patch.multiple(config, RERANK_URL='https://offline.invalid/v1', RERANK_KEY='test',
                            RERANK_MODEL='test'), patch.object(model, 'request', AsyncMock(
                return_value={'results': [{'index': 1, 'relevance_score': 0.85}]})) as post:
            self.assertEqual(asyncio.run(retrieval.retrieve(self.mid, '起点', 1)), [self.chunks[1]])
            self.assertEqual(len(post.await_args.args[2]['documents']), 2)
            post.side_effect = model.ModelError('offline')
            self.assertEqual(asyncio.run(retrieval.retrieve(self.mid, '起点', 1)), [self.chunks[0]])

    def test_partial_results_and_retry(self):
        self.seed()
        indexer.mark_running(self.mid, self.chunks[1:])
        indexer.fail_job(self.mid, indexer.MAX_ATTEMPTS, model.ModelError('service 429'))
        partial = self.client.get(self.url + '/knowledge').json()
        self.assertEqual((partial['status'], partial['indexed_chunks']), ('failed', 1))
        self.assertIn('太多', partial['error'])
        self.assertTrue(partial['concepts'])
        self.assertEqual({s['number'] for c in partial['concepts'] for s in c['sources']}, {1})
        with patch.multiple(config, MODEL='test', EMBED_MODEL='test'):
            self.client.post(self.url + '/graph-index')
        retry = self.client.get(self.url + '/knowledge').json()
        self.assertEqual((retry['status'], retry['error']), ('pending', None))
        self.assertEqual(partial['concepts'], retry['concepts'])

    def test_concept_vector_and_unavailable_service(self):
        self.seed()
        self.assertEqual(len(retrieval.rank_material(self.mid, 'xyz', [1., 0.], 4)), 2)
        with database(write=True) as db:
            db.execute("UPDATE chunks SET embedding_model='test',embedding=x'0000803f00000000'")
        with patch.object(config, 'EMBED_MODEL', 'test'), patch.object(
                model, 'embed_query', AsyncMock(side_effect=model.ModelError('offline'))):
            self.assertEqual(len(asyncio.run(retrieval.retrieve(self.mid, '起点'))), 2)
