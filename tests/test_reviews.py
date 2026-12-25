"""使用独立数据库、固定本地日历和模拟的评分结果，禁止访问真实服务。"""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from server import config, memory, reviews, model
from server.db import database, init_db
from server.examiner import Grade
from server.main import app


class FormulaTests(unittest.TestCase):
    def test_curve_and_target(self):
        self.assertAlmostEqual(memory.recall(0, 10), 1)
        self.assertAlmostEqual(memory.recall(10, 10), 0.9)
        self.assertLess(memory.recall(20, 10), 0.9)
        self.assertEqual(memory.interval(10), 10)
        self.assertLess(memory.interval(10, .95), memory.interval(10, .90))
        self.assertEqual(memory.interval(.4), 1)
        self.assertEqual(memory.interval(99999), memory.MAX_DAYS)
        self.assertIsNone(memory.estimate(None, 0, date.today()))

    def test_rating_boundaries(self):
        self.assertEqual([memory.rate(x, 1, 'ai') for x in (79, 80, 84, 85, 94, 95, 100)],
                         ['again', 'hard', 'hard', 'good', 'good', 'easy', 'easy'])
        self.assertEqual(memory.rate(100, 2, 'ai'), 'hard')
        self.assertEqual(memory.rate(100, 1, 'local'), 'good')

    def test_stability_and_difficulty_change(self):
        when = datetime.fromisoformat('2026-12-25T08:00:00+08:00')
        prior = dict(last_review_at='2026-12-15', difficulty=5, stability=10, review_count=3, lapse_count=0)
        states = [memory.advance(prior, r, when) for r in memory.GRADES]
        spans = [state['stability'] for state in states]
        self.assertEqual(spans, sorted(spans))
        self.assertLess(spans[0], 10)
        self.assertGreater(spans[1], 10)
        self.assertGreater(states[0]['difficulty'], states[3]['difficulty'])
        self.assertEqual(states[0]['lapse_count'], 1)
        self.assertEqual(states[0]['due_at'], '2026-12-26')
        self.assertEqual(memory.advance(states[0], 'easy', when), states[0])


class FlowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.now = datetime.fromisoformat('2026-12-24T08:10:00+08:00')
        self.enterContext(patch.multiple(config, DB_PATH=Path(directory)/'test.sqlite3',
                                         MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False, now=lambda: self.now))
        init_db()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.mid = self.client.post('/api/materials', json={
            'markdown': '## 记忆\n记忆需要经常练习。\n## 读书\n读书时应该注意思考。'}).json()['id']
        self.topic = self.detail()[0]['id']

    def detail(self):
        return self.client.get(f'/api/materials/{self.mid}').json()['topics']

    def begin(self):
        response = self.client.post('/api/threads', json={'material_id': self.mid, 'topic_id': self.topic})
        self.assertEqual(response.status_code, 200)
        return response.json()['id']

    def submit(self, tid, turn=1, answer='记忆'):
        return self.client.post(f'/api/threads/{tid}/answers', json={'turn': turn, 'answer': answer})

    def daily(self):
        return self.client.get('/api/overview').json()['reviews']

    def test_initial_good_same_day_repeat_and_next_due(self):
        self.assertEqual(self.detail()[0]['review_count'], 0)
        tid = self.begin()
        first = self.submit(tid).json()
        self.assertEqual(first['state'], 'passed')
        self.assertEqual(first['review']['due'], '2026-12-26')
        self.assertTrue(first['review']['counted'])
        self.assertIsNotNone(next(i for i in self.daily() if i['topic_id'] == self.topic)['completed'])
        self.assertEqual(self.submit(tid).status_code, 409)
        self.assertFalse(self.submit(self.begin()).json()['review']['counted'])
        self.assertEqual(self.detail()[0]['review_count'], 1)
        with database(write=True) as db:
            db.execute("UPDATE topics SET due='2099-01-01' WHERE id=?", (self.topic,))
        self.now += timedelta(days=1)
        reviews.schedule(self.now)
        self.assertNotIn(self.topic, [r['topic_id'] for r in self.daily()])
        self.now += timedelta(days=1)
        self.assertEqual(reviews.schedule(self.now.replace(hour=7)), 0)
        self.assertGreater(reviews.schedule(self.now), 0)
        self.assertEqual(reviews.schedule(self.now), 0)
        self.assertEqual(self.daily()[0]['topic_id'], self.topic)
        self.assertAlmostEqual(self.detail()[0]['retrievability'], memory.recall(2, 2.4))
        second = self.submit(self.begin()).json()
        self.assertEqual(second['review']['due'], '2027-01-02')
        self.assertEqual(self.client.get(f'/api/threads/{tid}').json()['review'], first['review'])
        with database() as db:
            events = db.execute('SELECT * FROM review_events ORDER BY id').fetchall()
            self.assertEqual(len(events), 3)
            self.assertEqual(events[-1]['algorithm_version'], memory.VERSION)
            self.assertAlmostEqual(json.loads(events[-1]['previous_state'])['retrievability'],
                                   memory.recall(2, 2.4))
            self.assertEqual(json.loads(events[-1]['next_state'])['review_count'], 2)

    def test_wrong_then_correct_and_lapse(self):
        tid = self.begin()
        wrong = self.submit(tid, answer='忘了').json()
        self.assertEqual(wrong['state'], 'asking')
        self.assertEqual(wrong['review']['rating'], 'again')
        self.assertEqual(wrong['review']['due'], '2026-12-25')
        self.assertIsNone(self.daily()[0]['completed'])
        self.assertEqual(self.detail()[0]['lapse_count'], 0)
        correct = self.submit(tid, turn=2).json()
        self.assertEqual(correct['review'], dict(due='2026-12-25', rating='hard', counted=False,
                                                 day_rating='again'))
        self.assertEqual(self.detail()[0]['review_count'], 1)
        self.assertEqual(self.detail()[0]['last_pass'], '2026-12-24')
        self.now += timedelta(days=1)
        reviews.schedule(self.now)
        self.submit(self.begin(), answer='没印象')
        self.assertEqual(self.detail()[0]['lapse_count'], 1)
        self.assertEqual(self.detail()[0]['due'], '2026-12-26')
        self.client.delete(f'/api/materials/{self.mid}')
        with database() as db:
            for table in ('review_events', 'learner_item_states', 'reviews'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_migrate_legacy_once(self):
        with database(write=True) as db:
            db.execute('DELETE FROM learner_item_states WHERE topic_id=?', (self.topic,))
            db.execute("""UPDATE topics SET due='2026-12-30',interval=9,repetitions=3,
                          last_pass='2026-12-21' WHERE id=?""", (self.topic,))
        init_db()
        with database(write=True) as db:
            db.execute("UPDATE topics SET due='2000-01-01' WHERE id=?", (self.topic,))
        init_db()
        topic = self.detail()[0]
        self.assertEqual((topic['due'], topic['review_count'], topic['stability']), ('2026-12-30', 3, 9))
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 0)

    def test_limit_and_low_recall_first(self):
        with database(write=True) as db:
            db.execute('DELETE FROM reviews')
            db.execute('UPDATE settings SET daily_limit=1')
            db.execute("""UPDATE learner_item_states SET due_at='2026-12-24',last_review_at='2026-12-20',
                           stability=CASE WHEN topic_id=? THEN 8 ELSE 2 END""", (self.topic,))
        self.assertEqual(reviews.schedule(self.now), 1)
        self.assertNotEqual(self.daily()[0]['topic_id'], self.topic)
        self.assertEqual(reviews.schedule(self.now), 0)

    def test_ai_score_and_atomic_rollback(self):
        tid = self.begin()
        with database(write=True) as db:
            db.execute("UPDATE threads SET mode='ai' WHERE id=?", (tid,))
        grade = Grade(score=96, feedback='答对了', follow_up=None)
        with patch.object(model, 'structured', AsyncMock(return_value=grade)):
            with patch.object(memory, 'advance', side_effect=RuntimeError('test')):
                with self.assertRaises(RuntimeError):
                    self.submit(tid)
            self.assertEqual(self.client.get(f'/api/threads/{tid}').json()['attempts'], [])
            self.assertEqual(self.detail()[0]['review_count'], 0)
            plan = self.submit(tid).json()['review']
        self.assertEqual((plan['rating'], plan['due']), ('easy', '2026-12-30'))
