"""离线重放对话、工具调用和测验。只用临时数据库，不要求供应商密钥。"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from server import attachment, config, graph_indexer, model
from server.agent import learner_memory, workspace
from server.db import database, init_db
from server.main import app


def reply(answer='让我们继续。', memory='准备后端面试', **kwargs):
    return {'role': 'assistant', 'content': json.dumps(dict(answer=answer, memory=memory, **kwargs))}


def call(name, **kwargs):
    return {'role': 'assistant', 'content': None, 'tool_calls': [{
        'id': 'use-' + name, 'type': 'function',
        'function': {'name': name, 'arguments': json.dumps(kwargs)}}]}


class Conversations(unittest.TestCase):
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
        self.new()

    def new(self, **body):
        self.data = self.client.post('/api/chats', json=body).json()
        self.url = '/api/chats/' + str(self.data['id'])

    def post(self, suffix, values, method='POST'):
        response = self.client.request(method, self.url + suffix, json={
            'revision': self.data['revision'], **values})
        self.assertEqual(response.status_code, 200, response.text)
        self.data = response.json()
        return self.data

    def persist(self, title='并发', text='互斥锁保证同一时间只有一个线程进入临界区。', mid=None):
        data = self.post('/save', {'title': title, 'markdown': text, 'material_id': mid})
        return data['messages'][-1]['material_id']

    def upload(self, name, content):
        response = self.client.post(self.url + '/files', content=content,
                                    params={'revision': self.data['revision'], 'name': name})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()['files'][-1]['status'], 'pending')
        self.data = self.client.get(self.url).json()
        return self.data['files'][-1]

    def test_context_scope_and_revision(self):
        self.post('', {'title': '面试', 'pinned': '多给例子', 'memory': ''}, 'PUT')
        stale = self.data['revision']
        prompts = []

        async def capture(messages, tools):
            prompts.append(messages.copy())
            return reply()

        with patch.object(config, 'MODEL', 'fake'), patch.object(model, 'chat', capture):
            self.post('/messages', {'text': '我是做后端的'})
            self.post('/messages', {'text': '继续上次的话题'})
            init_db()
            self.assertEqual(self.client.get(self.url).json()['memory'], '准备后端面试')
            self.assertEqual(prompts[1][1:3], [{'role': 'user', 'content': '我是做后端的'},
                                                {'role': 'assistant', 'content': '让我们继续。'}])
            second = json.loads(prompts[1][-1]['content'])
            self.assertEqual((second['memory'], second['pinned']), ('准备后端面试', '多给例子'))
            self.assertEqual(self.client.post(self.url + '/messages', json={
                'text': '重复提交', 'revision': stale}).status_code, 409)
            self.new()
            self.post('/messages', {'text': '新对话'})
            self.assertEqual(len(prompts[2]), 2)
            self.assertEqual(json.loads(prompts[2][-1]['content'])['memory'], '')
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 0)

    def profile(self):
        return self.client.get(self.url + '/memories').json()

    def edit_profile(self, profile, enabled, *edits):
        self.post('', {'title': '', 'pinned': '', 'memory': '', 'learning': {
            'enabled': enabled, 'version': profile['version'],
            'edits': [{'id': item['id'], 'updated': item['updated'], 'content': text} for item, text in edits]
        }}, 'PUT')

    def test_profile_evidence_dedup_correction_pause_and_source_deletion(self):
        facts = [{'kind': 'goal', 'quote': '我的目标是通过后端面试'},
                 {'kind': 'preference', 'quote': '我喜欢先举例再讲原理'},
                 {'kind': 'gap', 'quote': '我总是分不清线程和进程'}]
        text = '。'.join(f['quote'] for f in facts)
        with patch.object(config, 'MODEL', 'offline'), patch.object(
                model, 'chat', AsyncMock(return_value=reply(memories=facts))) as chat:
            self.post('/messages', {'text': text})
            self.assertEqual(chat.await_count, 1)
            self.assertEqual(self.data['messages'][-1]['remembered'], 3)
            self.post('/messages', {'text': text})
            self.assertNotIn('remembered', self.data['messages'][-1])
            original, revision = self.url, self.data['revision']
            self.new()
            chat.side_effect = [call('recall_learning', keyword='面试'), reply(memories=[])]
            self.post('/messages', {'text': '帮我规划三周学习'})
            messages = chat.await_args.args[0]
            ctx = json.loads(messages[1]['content'])
            self.assertNotIn('learner_memory', ctx)
            self.assertNotIn('后端面试', messages[1]['content'])
            self.assertEqual({m['text'] for m in json.loads(messages[-1]['content'])['items']}, {f['quote'] for f in facts})
            self.assertEqual(ctx['memory'], '')
            profile = self.profile()
            items = {item['kind']: item for item in profile['items']}
            self.assertEqual(len(profile['items']), 3)
            self.edit_profile(profile, True, (items['goal'], '实际在准备前端面试'), (items['gap'], None))
            chat.side_effect = [call('recall_learning', keyword='面试'), reply(memories=facts)]
            self.post('/messages', {'text': facts[0]['quote']})
            self.assertEqual(len(self.profile()['items']), 2)
            ctx = json.loads(chat.await_args.args[0][-1]['content'])
            self.assertEqual({m['text'] for m in ctx['items']}, {'实际在准备前端面试', facts[1]['quote']})
            self.edit_profile(self.profile(), False)
            chat.side_effect = None
            self.post('/messages', {'text': text})
            self.assertNotIn('recall_learning', [t['function']['name'] for t in chat.await_args.args[1]])
            self.assertFalse(json.loads(chat.await_args.args[0][-1]['content'])['memory_enabled'])
            self.assertNotIn('learner_memory', json.loads(chat.await_args.args[0][-1]['content']))
            self.assertEqual(len(self.profile()['items']), 2)
            init_db()
            self.assertFalse(self.profile()['enabled'])
            self.assertEqual(self.client.delete(original, params={'revision': revision}).status_code, 200)
            self.assertEqual(self.profile()['items'], [])
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 0)

    def test_profile_rejects_invented_private_temporary_and_invalid_candidates(self):
        self.upload('学习.md', '我的目标是准备教师资格考试。'.encode())
        bad = [{'kind': 'goal', 'quote': '我的目标是准备教师资格考试'},
               {'kind': 'preference', 'quote': '我喜欢先看代码'}, {'kind': 'score', 'quote': '非法分类'}]
        with patch.object(config, 'MODEL', 'offline'), patch.object(
                model, 'chat', AsyncMock(return_value=reply(memories=bad))) as chat:
            for text in ('请看附件', '这次我喜欢先看代码', '我喜欢先看代码。不要记录。',
                         '我喜欢先看代码。密码是示例', '例如“我喜欢先看代码”'):
                self.post('/messages', {'text': text})
            self.assertEqual(chat.await_count, 5)
            self.assertEqual(self.profile()['items'], [])
            chat.return_value = reply(memories=[])
            self.post('/messages', {'text': '我不懂举例子这句话的意思'})
            self.assertEqual(self.profile()['items'], [])

    def test_edit_in_another_chat_beats_inflight_extraction(self):
        other = self.client.post('/api/chats', json={}).json()
        other_path = '/api/chats/' + str(other['id'])
        change = {'title': '', 'memory': '', 'pinned': '', 'revision': 0,
                  'learning': {'version': 0, 'enabled': False, 'edits': []}}

        async def disable(messages, tools):
            self.assertEqual(self.client.put(other_path, json=change).status_code, 200)
            return reply(memories=[{'kind': 'goal', 'quote': '我想学线性代数'}])

        with patch.object(config, 'MODEL', 'offline'), patch.object(model, 'chat', disable):
            self.post('/messages', {'text': '我想学线性代数'})
        self.assertEqual(self.profile()['items'], [])
        self.assertFalse(self.profile()['enabled'])
        self.assertEqual(self.client.put(self.url, json={**change, 'revision': 1}).status_code, 409)

    def test_measured_gaps_follow_attempts_including_same_day_pass(self):
        self.persist()
        topic = self.client.get(self.url + '/topics').json()[0]['topics'][0]['id']
        self.post('/practice', {'topic_id': topic})
        url = f"/api/threads/{self.data['messages'][-1]['thread']['id']}/answers"
        self.assertEqual(self.profile()['items'], [])
        for turn in (1, 2):
            result = self.client.post(url, json={'turn': turn, 'answer': '还不清楚'})
            self.assertEqual(result.json()['state'], 'asking')
            items = self.profile()['items']
            self.assertEqual(len(items), 1)
            self.assertEqual((items[0]['kind'], items[0]['score'], items[0]['material_title']), ('gap', 0, '并发'))
        result = self.client.post(url, json={'turn': 3, 'answer': '互斥锁保证同一时间只有一个线程进入临界区。'})
        self.assertEqual(result.json()['state'], 'passed')
        self.assertFalse(self.profile()['items'])
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT review_count FROM learner_item_states').fetchone()[0], 1)

    def test_upgrade_recovers_old_runs_and_only_backfills_gaps_once(self):
        mid = self.persist()
        topic = self.client.get(self.url + '/topics').json()[0]['topics'][0]['id']
        self.post('/practice', {'topic_id': topic})
        url = f"/api/threads/{self.data['messages'][-1]['thread']['id']}/answers"
        self.assertEqual(self.client.post(url, json={'turn': 1, 'answer': '不知道'}).status_code, 200)
        self.data = self.client.get(self.url).json()
        with database(write=True) as db:
            # 在临时库中模拟旧版表，已保存的回答和练习事件必须保持原样。
            db.execute('DROP TABLE learner_memories')
            db.execute('DROP TABLE learner_memory_settings')
            db.execute('ALTER TABLE agent_runs DROP COLUMN supplements')
            db.execute("""INSERT INTO agent_runs(conversation_id,revision,request,guided,status,created)
                       VALUES(?,?,'还没完成的任务',0,'stopped',?)""",
                       (self.data['id'], self.data['revision'], config.now().isoformat()))
        init_db()
        task = self.client.get(self.url).json()['run']
        self.assertEqual((task['text'], task['supplements']), ('还没完成的任务', []))
        profile = self.profile()
        self.assertEqual(len(profile['items']), 1)
        self.edit_profile(profile, True, (profile['items'][0], None))
        init_db()
        self.assertFalse(self.profile()['items'])
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT material_id FROM topics').fetchone()[0], mid)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_rerank_merges_selected_materials_and_files_before_assigning_refs(self):
        self.persist('私有资料', '深度学习不应跨对话查阅。')
        self.new()
        mid = self.persist('教材', '深度学习用多层网络学习表示。')
        other = self.persist('补充', '深度学习可以用于语音识别。')
        self.upload('教材副本.txt', '深度学习用多层网络学习表示。'.encode())
        file = self.upload('图片.txt', '深度学习可以用于图像分类。'.encode())

        async def rank(url, key, payload):
            docs = payload['documents']
            self.assertEqual(len(docs), 3)
            self.assertEqual(sum('多层网络' in doc for doc in docs), 1)
            self.assertNotIn('跨对话', ''.join(docs))
            return {'results': [{'index': next(i for i, doc in enumerate(docs) if word in doc),
                                 'relevance_score': score}
                                for word, score in [('图像', 0.9), ('语音', 0.8), ('多层', 0.7)]]}

        with patch.multiple(config, MODEL='test', RERANK_MODEL='fake', RERANK_KEY='test',
                            RERANK_URL='https://offline.invalid/v1', EMBED_MODEL='test'), patch.object(
                model, 'embed_query', AsyncMock(return_value=[])) as embed, patch.object(
                model, 'request', AsyncMock(side_effect=rank)) as post, patch.object(
                model, 'chat', AsyncMock(return_value=reply(citations=[1, 2]))) as chat:
            result = self.post('/messages', {'text': '深度学习'})
        post.assert_awaited_once()
        embed.assert_awaited_once_with('深度学习')
        sources = json.loads(chat.await_args.args[0][-1]['content'])['sources']
        self.assertEqual([(s['ref'], s['kind'], s['id'], s['number']) for s in sources],
                         [(1, 'file', file['id'], 1), (2, 'material', other, 1), (3, 'material', mid, 1)])
        self.assertEqual([s['id'] for s in result['messages'][-1]['citations']], [file['id'], other])

    def test_tool_loop_citation_and_confirmed_append(self):
        mid = self.persist()
        topic = self.client.get(self.url + '/topics').json()[0]['topics'][0]['id']
        draft = {'material_id': mid, 'title': '死锁', 'markdown': '线程互相等待对方释放资源形成死锁。'}
        responses = [call('search_material', query='互斥锁'), call('get_progress', material_id=mid),
                     reply('先预览再保存。', draft=draft, quiz_topic_id=topic, citations=[1])]
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', new=AsyncMock(side_effect=responses)) as llm:
            result = self.post('/messages', {'text': '帮我补充笔记并检查掌握情况'})
            turns = llm.await_args_list[-1].args[0]
            self.assertEqual([m['role'] for m in turns], ['system','assistant','user','assistant','tool','assistant','tool'])
            self.assertIn('互斥锁', json.loads(turns[4]['content'])['sources'][0]['body'])
            self.assertEqual(turns[6]['tool_call_id'], 'use-get_progress')
            self.assertNotIn('reference', turns[6]['content'])
            self.assertEqual(result['messages'][-1]['quiz']['id'], topic)
            self.assertEqual(result['messages'][-1]['draft'], draft)
            self.assertEqual(result['materials'][0]['total'], 1)
            self.assertIn('互斥锁', self.client.get(f'{self.url}/sources/material/{mid}/1').json()['body'])
        self.post('/practice', {'topic_id': topic})
        session = self.data['messages'][-1]['thread']
        self.assertNotIn('reference', session)
        response = self.client.post(f"/api/threads/{session['id']}/answers",
                                    json={'turn': 1, 'answer': '我还不清楚'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['state'], 'asking')
        self.data = self.client.get(self.url).json()
        self.assertIsNotNone(self.data['messages'][-1]['thread']['review'])
        with database() as db:
            before = dict(db.execute('SELECT * FROM learner_item_states WHERE topic_id=?', (topic,)).fetchone())
        self.post('/save', draft)
        detail = self.client.get(f'/api/materials/{mid}').json()
        self.assertEqual([t['source'] for t in detail['topics']], [1, 2])
        self.assertEqual(detail['topics'][0]['id'], topic)
        self.assertIn('## 死锁', detail['markdown'])
        with database() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM learner_item_states WHERE topic_id=?', (topic,)).fetchone()), before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM learner_item_states').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 1)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertEqual(self.client.delete(self.url, params={'revision': self.data['revision']}).status_code, 200)
        self.assertEqual(self.client.get(f"/api/threads/{session['id']}").json()['attempts'][0]['score'], 0)
        self.assertEqual(self.client.get(f'/api/materials/{mid}').status_code, 200)

    def test_long_history_and_manual_memory(self):
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', new=AsyncMock(return_value=reply())) as llm:
            for i in range(21):
                self.post('/messages', {'text': f'第{i}条消息'})
            self.assertEqual(len(self.data['messages']), 40)
            self.assertTrue(self.data['more'])
            page = self.client.get(self.url + '/messages', params={'before': self.data['messages'][0]['id']}).json()
            self.assertEqual(page['messages'][0]['content'], '第0条消息')
            self.assertFalse(page['more'])
            self.post('', {'title': '学习记录', 'pinned': '只问一题', 'memory': '已经换成前端面试'}, 'PUT')
            self.post('/messages', {'text': '接着聊'})
            prompt = llm.await_args.args[0]
            self.assertEqual(len(prompt), 14)
            self.assertEqual(prompt[1]['content'], '第15条消息')
            self.assertEqual(json.loads(prompt[-1]['content'])['memory'], '已经换成前端面试')
            self.assertEqual(json.loads(prompt[-1]['content'])['pinned'], '只问一题')

    def test_repair_bad_citation_and_pass_quiz(self):
        self.persist()
        topic = self.client.get(self.url + '/topics').json()[0]['topics'][0]['id']
        self.post('/practice', {'topic_id': topic})
        session = self.data['messages'][-1]['thread']
        response = self.client.post(f"/api/threads/{session['id']}/answers",
                                    json={'turn': 1, 'answer': '互斥锁保证同一时间只有一个线程进入临界区。'})
        self.assertEqual(response.json()['state'], 'passed')
        self.data = self.client.get(self.url).json()
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat',
              new=AsyncMock(side_effect=[reply(citations=[99]), reply(citations=[1])])) as llm:
            self.post('/messages', {'text': '刚才答得怎么样'})
            prompt = llm.await_args.args[0]
            self.assertIn('校验未通过', prompt[-1]['content'])
            self.assertIn('passed', prompt[2]['content'])
            self.assertEqual(self.data['materials'][0]['mastered'], 1)
            self.assertEqual(self.data['messages'][-1]['citations'][0]['ref'], 1)
        with database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_events').fetchone()[0], 1)

    def test_attachment_is_scoped_until_saved(self):
        file = self.upload('示例.md', '# 时钟\n逻辑时钟描述事件之间的顺序。'.encode())
        self.assertEqual(file['status'], 'ready')
        self.assertEqual(self.client.get('/api/materials').json()['items'], [])
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', new=AsyncMock(return_value=reply(citations=[1]))) as llm:
            self.post('/messages', {'text': '文档讲了什么'})
            self.assertIn('逻辑时钟', llm.await_args.args[0][-1]['content'])
        source = f"/sources/file/{file['id']}/1"
        self.assertIn('逻辑时钟', self.client.get(self.url + source).json()['body'])
        old = self.url
        revision = self.data['revision']
        self.new()
        self.assertEqual(self.client.get(self.url + source).status_code, 404)
        self.assertEqual(self.client.get(self.url + '/files/' + str(file['id'])).status_code, 404)
        self.assertEqual(self.client.delete(old + '/files/' + str(file['id']), params={'revision': revision}).status_code, 200)
        self.assertEqual(self.client.get(old + source).status_code, 404)

    def test_lazy_workspace_and_scope_restrictions(self):
        self.persist('隐藏的书名', '不会自动带入的正文。')
        self.client.post('/api/courses', json={'name': '隐藏的课名'})
        self.new()
        with (patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', AsyncMock(return_value=reply())) as llm,
              patch.object(workspace, 'overview') as stats, patch.object(workspace, 'browse') as browse,
              patch.object(workspace, 'candidates') as search, patch.object(learner_memory, 'recall') as recall):
            self.post('/messages', {'text': '举例说明什么是二分查找'})
            before = llm.await_args.args[0][-1]['content']
            self.assertNotIn('隐藏的', before)
            self.assertNotIn('不会自动带入', before)
            self.assertNotIn('study', json.loads(before))
            self.assertIn('list_courses', [t['function']['name'] for t in llm.await_args.args[1]])
            for text in ['仅参考本次对话', '只看选中的资料', '不要查资料，讲故事', '你好！']:
                self.post('/messages', {'text': text})
                self.assertFalse(llm.await_args.args[1])
            for read in (stats, browse, search, recall):
                read.assert_not_called()

    def test_course_list_is_an_explicit_read_and_includes_empty_courses(self):
        mid = self.persist('教材', '## 甲\n请勿将课程正文放进目录。\n\n## 乙\n第二章正文。')
        course = self.client.post('/api/courses', json={'name': '高等数学'}).json()['id']
        self.client.post('/api/courses', json={'name': '空课程'})
        with database(write=True) as db:
            db.execute('UPDATE materials SET course_id=? WHERE id=?', (course, mid))
        self.new()
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', AsyncMock(side_effect=[
                call('list_courses'), reply('有两门课')])) as llm, patch.object(workspace, 'overview') as stats:
            self.post('/messages', {'text': '你能看到到我课程吗'})
            turns = llm.await_args.args[0]
            self.assertNotIn('高等数学', turns[1]['content'])
            self.assertNotIn('课程正文', turns[-1]['content'])
            self.assertEqual(json.loads(turns[-1]['content'])['total'], 2)
            rows = {i['name']: i for i in json.loads(turns[-1]['content'])['items']}
            self.assertEqual(rows['高等数学']['material_count'], 1)
            self.assertEqual(rows['高等数学']['topic_count'], 2)
            self.assertEqual(rows['空课程']['material_count'], 0)
            stats.assert_not_called()
            self.assertFalse(self.data['materials'])
        for i in range(12):
            self.client.post('/api/courses', json={'name': f'课程 {i}'})
        page = workspace.browse('courses')
        self.assertEqual((page['next_offset'], page['total']), (12, 14))
        self.assertEqual(len(workspace.browse('courses', offset=12)['items']), 2)
        self.assertEqual(workspace.browse('courses', keyword='高等')['items'][0]['id'], course)
        self.assertEqual(workspace.browse('materials', course_id=course)['items'][0]['id'], mid)

    def test_cross_chat_citations_allow_only_the_posted_passage(self):
        mid = self.persist('并发教材', '## 读写锁\n多人读取可并行。\n\n## 其他\n未引用的内容。')
        file = self.upload('时钟.txt', ('逻辑时钟' + '甲' * 1200).encode())
        old, revision = self.url, self.data['revision']
        self.new()
        file_path = self.url + f"/sources/file/{file['id']}/"
        book_path = self.url + f'/sources/material/{mid}/'
        self.assertEqual(self.client.get(file_path + '1').status_code, 404)
        self.assertEqual(self.client.get(book_path + '1').status_code, 409)
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', AsyncMock(side_effect=[
                call('search_workspace', query='读写锁', material_id=mid), reply(citations=[1]),
                call('search_workspace', query='逻辑时钟', file_id=file['id']), reply(citations=[1])])):
            self.post('/messages', {'text': '查找书中的读写锁'})
            self.post('/messages', {'text': '找一下之前附件里的逻辑时钟'})
        self.assertFalse(self.data['materials'])
        self.assertFalse(self.data['files'])
        self.assertIn('多人读取', self.client.get(book_path + '1').json()['body'])
        self.assertEqual(self.client.get(book_path + '2').status_code, 409)
        self.assertIn('逻辑时钟', self.client.get(file_path + '1').json()['body'])
        self.assertEqual(self.client.get(file_path + '2').status_code, 404)
        self.assertEqual(self.client.get(self.url + '/files/' + str(file['id'])).status_code, 404)
        self.assertEqual(self.client.delete(old, params={'revision': revision}).status_code, 200)
        self.assertEqual(self.client.get(file_path + '1').status_code, 404)

    def test_workspace_history_and_practice_do_not_expose_private_fields(self):
        mid = self.persist()
        topic = self.client.get(self.url + '/topics').json()[0]['topics'][0]['id']
        self.post('/practice', {'topic_id': topic})
        tid = self.data['messages'][-1]['thread']['id']
        self.client.post(f'/api/threads/{tid}/answers', json={'turn': 1, 'answer': '还不清楚'})
        with database(write=True) as db:
            db.execute('INSERT INTO voice_reports VALUES(?,?,?)', (tid, 1, json.dumps({
                'delivery': {'tone': '平稳', 'raw': '不可见'}, 'audio': '不可见'})))
            db.execute("UPDATE threads SET reference='不可见'")
            db.execute('INSERT OR IGNORE INTO reviews(day,topic_id) VALUES(?,?)', (config.now().date().isoformat(), topic))
            for text in ['之前讨论过哈希表', '密码不可见']:
                db.execute("INSERT INTO chat_messages(conversation_id,role,content,created) VALUES(?,'user',?,?)",
                           (self.data['id'], text, config.now().isoformat()))
        self.new()
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', AsyncMock(side_effect=[
                call('get_study_overview'), call('browse_study', section='practice', material_id=mid),
                call('browse_study', section='reviews'), call('search_study_history', section='messages'), reply()])) as llm:
            self.post('/messages', {'text': '回顾我的历史、练习和今日复习'})
            reads = [json.loads(t['content']) for t in llm.await_args.args[0] if t['role'] == 'tool']
            self.assertEqual(reads[0]['attempt_count'], 1)
            self.assertEqual(reads[1]['items'][0]['voice']['tone'], '平稳')
            self.assertEqual(reads[1]['items'][0]['score'], 0)
            self.assertEqual(reads[2]['items'][0]['topic_id'], topic)
            self.assertIn('哈希表', str(reads[3]))
            self.assertNotIn('不可见', str(reads))
            self.assertNotIn('reference', str(reads))
        self.assertEqual(workspace.browse('topics')['items'][0]['last_score'], 0)
        for key in ('relations', 'concepts', 'conversations', 'files', 'memories'):
            self.assertIn('items', workspace.browse(key, keyword='查找'))

    def test_workspace_shortlist_finds_older_books_and_separates_attachment_scope(self):
        original = self.persist('早期教材', '水仙花数是一个自幂数。')
        for i in range(13):
            self.assertEqual(self.client.post('/api/materials', json={
                'title': f'后续资料{i}', 'markdown': '这份资料只介绍二分查找。'}).status_code, 201)
        file = self.upload('补充.txt', '这里也有水仙花数。'.encode())
        books, files = workspace.candidates('水仙花数', None, None, None)
        self.assertIn(original, books)
        self.assertLessEqual(len(books), workspace.PAGE)
        self.assertFalse(files)
        books, files = workspace.candidates('水仙花数', None, None, None, 'files')
        self.assertFalse(books)
        self.assertIn(file['id'], files)
        with self.assertRaises(ValueError):
            workspace.WorkspaceSearch(query='水仙花数', material_id=original, file_id=file['id'])

    def test_repeated_workspace_tool_ends_lookup_before_repeating_sql(self):
        self.client.post('/api/courses', json={'name': '物理'})
        with (patch.object(config, 'MODEL', 'test'), patch.object(workspace, 'browse', wraps=workspace.browse) as read,
              patch.object(model, 'chat', AsyncMock(side_effect=[call('list_courses'),
                  call('list_courses', offset=0, keyword=''), reply('物理')])) as llm):
            self.post('/messages', {'text': '我有哪些课？'})
            read.assert_called_once()
            self.assertEqual(llm.await_args.args[1], [])
            self.assertIn('本轮查阅已结束', llm.await_args.args[0][-1]['content'])
            self.assertEqual(self.data['messages'][-1]['content'], '物理')

    def test_documents_and_invalid_files(self):
        bad = self.upload('wrong.pdf', b'not pdf')
        self.assertEqual(bad['status'], 'failed')
        self.assertNotIn('Traceback', bad['error'])
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as doc:
            doc.writestr('word/document.xml', '<w:document xmlns:w="urn:word"><w:body><w:p><w:r>'
                         '<w:t>文档内容</w:t></w:r></w:p></w:body></w:document>')
        file = self.upload('记录.docx', data.getvalue())
        self.assertEqual(file['status'], 'ready', file)
        self.assertEqual(self.client.get(self.url + '/files/' + str(file['id'])).json()['body'], '文档内容')
        for name, data, status in [('a.mp3', b'no', 415), ('a.md', b'x' * (attachment.MAX_BYTES + 1), 413)]:
            self.assertEqual(self.client.post(self.url + '/files', content=data, params={
                'revision': self.data['revision'], 'name': name}).status_code, status)

    def test_reject_bad_tools_and_fabricated_references(self):
        mid = self.persist()
        self.new()
        self.persist('另一份', '另一份完全独立的资料。')
        total = len(self.data['messages'])
        body = {'text': '帮我看看', 'revision': self.data['revision']}
        with patch.object(config, 'MODEL', 'test'):
            for output, count in [(call('delete_material', material_id=mid), 1), (reply(citations=[77]), 2),
                                  (call('search_material', query='看看'), 3)]:
                with patch.object(model, 'chat', new=AsyncMock(return_value=output)) as llm:
                    self.assertEqual(self.client.post(self.url + '/messages', json=body).status_code, 502)
                    self.assertEqual(llm.await_count, count)
            with patch.object(model, 'chat', new=AsyncMock(side_effect=[call('get_progress', material_id=mid), reply()])) as llm:
                self.post('/messages', {'text': '看看练习'})
                self.assertIn('error', json.loads(llm.await_args.args[0][-1]['content']))
        self.assertEqual(len(self.data['messages']), total + 2)
        self.assertEqual(self.client.post(self.url + '/save', json={
            'title': '补充', 'markdown': '不应写入', 'material_id': mid,
            'revision': self.data['revision']}).status_code, 409)
        self.assertEqual(self.client.get('/api/materials').json()['total'], 2)

    def test_concurrent_turn_rollback_and_graph_requeue(self):
        mid = self.persist()
        with database(write=True) as db:
            db.execute("UPDATE graph_index_jobs SET status='running',started_at='2020-01-01'")
        self.persist('补充', '增加新的示例。', mid)
        graph_indexer.finish_job(mid)
        self.assertEqual(graph_indexer.status(mid)['status'], 'pending')

        async def during_call(messages, tools):
            with database(write=True) as db:
                db.execute("UPDATE conversations SET pinned='新内容', revision=revision+1")
            return reply()
        with patch.object(config, 'MODEL', 'test'), patch.object(model, 'chat', during_call):
            self.assertEqual(self.client.post(self.url + '/messages', json={
                'revision': self.data['revision'], 'text': '并发'}).status_code, 409)
        result = self.client.get(self.url).json()
        self.assertEqual(result['pinned'], '新内容')
        self.assertEqual(result['messages'], self.data['messages'])
