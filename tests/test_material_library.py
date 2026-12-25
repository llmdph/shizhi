"""资料管理接口的离线测试，使用独立数据库，不启动后台任务。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from server import config, graph_indexer
from server.db import database, init_db
from server.main import app


class MaterialLibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = patch.multiple(config, DB_PATH=Path(directory.name) / 'study.sqlite3',
                                  MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, MODEL_ID='test', EMBED_ID='test')
        settings.start()
        self.addCleanup(settings.stop)
        init_db()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def add_material(self, title):
        response = self.client.post('/api/materials', json={
            'title': title, 'markdown': '## 甲\n第一段练习的正文。\n\n## 乙\n第二段练习的正文。',
        })
        self.assertEqual(response.status_code, 201)
        return response.json()['id']

    def books(self):
        response = self.client.get('/api/materials')
        self.assertEqual(response.status_code, 200)
        return response.json()['items']

    def test_list_and_practice_priority(self):
        self.assertEqual(self.books(), [])
        mid = self.add_material('第一份')
        other = self.add_material('第二份')
        with database(write=True) as db:
            first, second = [row[0] for row in db.execute(
                'SELECT id FROM topics WHERE material_id=? ORDER BY id', (mid,))]
            db.execute("UPDATE topics SET last_pass='2025-01-01',due='2025-01-02' WHERE id=?", (first,))
            db.execute("UPDATE topics SET due='2025-01-03' WHERE id=?", (second,))
            db.execute('DELETE FROM graph_index_jobs WHERE material_id=?', (other,))
            db.execute('UPDATE materials SET example=1 WHERE id=?', (other,))
        rows = self.books()
        self.assertEqual([item['id'] for item in rows], [other, mid])
        self.assertEqual(rows[0]['status'], 'not_started')
        book = rows[1]
        self.assertEqual((book['total_chunks'], book['total'], book['mastered']), (2, 2, 1))
        self.assertEqual(book['status'], 'waiting')
        self.assertEqual(book['practice_topic_id'], second)
        self.assertNotIn('markdown', book)
        self.assertNotIn('reference', book)
        result = self.client.post('/api/threads', json={'material_id': mid, 'topic_id': second})
        self.assertEqual(result.json()['topic_id'], second)
        with database(write=True) as db:
            db.execute("UPDATE topics SET last_pass='2025-01-01' WHERE id=?", (second,))
        self.assertEqual(self.books()[1]['practice_topic_id'], first)

    def test_progress_retry_and_removal(self):
        mid = self.add_material('整理中')
        other = self.add_material('保留')
        url = f'/api/materials/{mid}/graph-index'
        with database() as db:
            chunks = [dict(row) for row in db.execute(
                'SELECT number,heading,body FROM chunks WHERE material_id=?', (mid,))]
        graph_indexer.mark_running(mid, chunks)
        with database(write=True) as db:
            db.execute("UPDATE graph_index_jobs SET status='running' WHERE material_id=?", (mid,))
            db.execute("""UPDATE graph_chunk_index SET status='complete'
                          WHERE material_id=? AND chunk_number=1""", (mid,))
        book = self.books()[1]
        self.assertEqual((book['status'], book['indexed_chunks']), ('running', 1))
        self.assertEqual(self.books()[0]['indexed_chunks'], 0)
        self.assertEqual(self.client.get(url).json()['indexed_chunks'], 1)
        graph_indexer.fail_job(mid, graph_indexer.MAX_ATTEMPTS, ValueError('test'))
        book = self.books()[1]
        self.assertEqual((book['status'], book['failed_chunks']), ('failed', 1))
        self.assertIn('原文', book['error'])
        with patch.multiple(config, MODEL='test', EMBED_MODEL='test'):
            self.assertEqual(self.client.post(url).json()['status'], 'pending')
        book = self.books()[1]
        self.assertIsNone(book['error'])
        self.assertEqual(book['indexed_chunks'], 1)
        self.assertEqual(self.client.delete(f'/api/materials/{mid}').status_code, 200)
        self.assertEqual([item['id'] for item in self.books()], [other])
        self.assertEqual(self.client.get(url).status_code, 404)
        with database() as db:
            for table in ('topics', 'chunks', 'graph_chunk_index', 'graph_index_jobs'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table} WHERE material_id=?',
                                            (mid,)).fetchone()[0], 0)
