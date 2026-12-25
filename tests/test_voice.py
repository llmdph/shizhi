"""离线检查录音、云端请求约定和多轮面试。不会访问外部模型。"""
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np
from fastapi.testclient import TestClient

from server import config, model, realtime, voice
from server.db import database
from server.main import app


FEEDBACK = {
    'fluency': '段落连贯', 'tone': '尾音逐渐落下', 'emphasis': '关键词清楚',
    'confidence': '较有把握', 'tension': '较放松', 'evidence': '停顿集中在分句之间',
    'suggestion': '举例前可以停一拍。',
}


class SignalTests(unittest.TestCase):
    def test_pitch_and_silence(self):
        t = np.arange(voice.RATE * 2) / voice.RATE
        low, high = [np.sin(2 * np.pi * t * hz) for hz in (150, 225)]
        self.assertLess(voice.pitch_span(low), 0.5)
        self.assertAlmostEqual(voice.pitch_span(np.concatenate([low, high])), 7, delta=0.4)
        self.assertIsNone(voice.pitch_span(np.zeros_like(t)))

    def test_pause_positions_exclude_leading_and_trailing_silence(self):
        spans = [(voice.RATE * a, voice.RATE * b) for a, b in [(2, 5), (7, 10)]]
        report = voice.describe(np.zeros(voice.RATE * 14), spans, '回答里只有中间的一次停顿')
        self.assertEqual(report['seconds'], 8)
        self.assertEqual(report['pauses'], [{'at': 5, 'seconds': 2}])

    def test_rms_speech_segments_merge_short_gaps(self):
        samples = np.zeros(voice.RATE * 3, dtype=np.float32)
        tone = np.sin(2 * np.pi * 180 * np.arange(voice.RATE // 2) / voice.RATE) * 0.3
        samples[voice.RATE // 2:voice.RATE] = tone
        samples[voice.RATE + voice.RATE // 10:voice.RATE + voice.RATE // 10 + len(tone)] = tone
        spans = voice.speech_segments(samples)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(spans[0][0] / voice.RATE, 0.5, delta=0.03)
        self.assertAlmostEqual(spans[0][1] / voice.RATE, 1.6, delta=0.03)
        self.assertEqual(voice.speech_segments(np.zeros_like(samples)), [])

    def test_incomplete_word_list_does_not_create_a_false_pause(self):
        words = [{'text': '甲', 'start': 0, 'end': 0.3},
                 {'text': 'C', 'start': 1.5, 'end': 2}]
        samples = np.zeros(voice.RATE * 2)
        spans = [(0, len(samples))]
        report = voice.describe(samples, spans, '甲乙，c。', words)
        self.assertEqual(report['timing'], 'volume')
        self.assertEqual(report['pauses'], [])
        complete = voice.describe(samples, spans, '甲， c。', words)
        self.assertEqual(complete['timing'], 'words')
        self.assertEqual(complete['pauses'], [{'at': 0.3, 'seconds': 1.2}])

    def test_out_of_order_overlapping_words_are_rejected(self):
        words = [{'text': '甲', 'start': 0, 'end': 0.5},
                 {'text': '乙', 'start': 0.4, 'end': 0.6},
                 {'text': '丙', 'start': 0.2, 'end': 0.7}]
        self.assertEqual(voice.timed_words(words, voice.RATE), [])


class InterviewTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(config, DB_PATH=Path(folder) / 'test.db',
                                        SEED_EXAMPLES=True, MODEL='', EMBED_MODEL='', RERANK_MODEL='', SEARCH_ASSIST=False,
                                        VOICE_PROVIDER='cloud', VOICE_BASE_URL='https://speech.example/v1',
                                        VOICE_API_KEY='test-only', VOICE_MODEL='sample-asr',
                                        VOICE_STT_PATH='/audio/transcriptions', VOICE_REALTIME_MODEL=''))
        self.connect = self.enterContext(patch.object(realtime, 'connect'))
        self.connect.side_effect = AssertionError('unexpected connection')
        self.client = self.enterContext(TestClient(app))
        self.addCleanup(voice.drafts.clear)
        with database() as db:
            row = db.execute('SELECT id,material_id FROM topics ORDER BY id LIMIT 1').fetchone()
        thread = self.client.post('/api/threads', json={'topic_id': row['id'], 'material_id': row['material_id']}).json()
        self.assertEqual(thread['voice_host'], 'speech.example')
        self.path = '/api/threads/' + str(thread['id'])
        self.headers = {'content-type': 'application/octet-stream', 'x-voice-host': 'speech.example'}
        self.raw = bytes(voice.RATE * 2)
        self.enterContext(patch.object(voice, 'speech_segments', return_value=[(0, voice.RATE)]))
        # 用模拟人声区间检查协议和轮次约束。
        self.post = self.enterContext(patch.object(httpx, 'post'))
        self.post.return_value = httpx.Response(200, request=httpx.Request('POST', 'https://speech.example'),
                                               json={'text': '未经确认的识别内容'})

    def preview(self, **kwargs):
        return self.client.post(self.path + '/voice?turn=1', content=kwargs.get('raw', self.raw),
                                headers=kwargs.get('headers', self.headers))

    def test_no_voice_settings_or_wrong_consent(self):
        for change in ({'VOICE_BASE_URL': 'http://speech.example/v1'}, {'VOICE_API_KEY': ''},
                       {'VOICE_MODEL': ''}, {'VOICE_STT_PATH': '//other.example/stt'}):
            with self.subTest(change=change), patch.multiple(config, **change):
                state = self.client.get(self.path).json()
                self.assertEqual(state['voice_host'], '')
                self.assertFalse(state['voice_delivery'])
                self.assertEqual(self.preview().status_code, 503)
        self.assertEqual(self.preview(headers={**self.headers, 'x-voice-delivery': '1'}).status_code, 409)
        self.post.assert_not_called()
        self.connect.assert_not_called()

    def test_expired_draft_can_still_submit_text(self):
        preview = self.preview().json()
        token = preview['voice_id']
        expires, *rest = voice.drafts[token]
        voice.drafts[token] = (expires - 1801, *rest)
        answer = {'answer': '校对后', 'turn': 1}
        self.assertEqual(self.client.post(self.path + '/answers', json={**answer, 'voice_id': token}).status_code, 409)
        self.assertNotIn(token, voice.drafts)
        attempt = self.client.post(self.path + '/answers', json=answer).json()['attempts'][0]
        self.assertNotIn('voice', attempt)
        self.connect.assert_not_called()

    def test_confirmation_size_error_and_no_transcript_leak(self):
        self.assertEqual(self.preview(headers={'content-type': 'application/octet-stream'}).status_code, 409)
        self.assertEqual(self.preview(headers={**self.headers, 'x-voice-host': 'other.example'}).status_code, 409)
        self.assertEqual(self.preview(raw=b'x').status_code, 422)
        self.assertEqual(self.preview(raw=bytes(voice.MAX_BYTES + 1)).status_code, 413)
        self.post.assert_not_called()
        self.post.return_value = httpx.Response(403, request=httpx.Request('POST', 'https://speech.example'),
                                               text='test-only')
        failed = self.preview()
        self.assertEqual(failed.status_code, 502)
        self.assertNotIn('test-only', failed.text)
        self.assertEqual(self.client.get(self.path).json()['attempts'], [])

    def test_cloud_preview_confirm_followup_and_pass(self):
        with patch.object(config, 'VOICE_REALTIME_MODEL', 'grok-voice-think-fast-2.0'), \
                patch.object(realtime, 'analyze', return_value=FEEDBACK.copy()):
            response = self.preview(headers={**self.headers, 'x-voice-delivery': '1'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.post.call_args.args[0], 'https://speech.example/v1/audio/transcriptions')
        request = self.post.call_args.kwargs
        self.assertEqual(request['headers']['Authorization'], 'Bearer test-only')
        self.assertEqual(request['data'], {'model': 'sample-asr', 'response_format': 'json'})
        with wave.open(io.BytesIO(request['files']['file'][1]), 'rb') as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
            self.assertEqual(wav.readframes(wav.getnframes()), self.raw)
        self.assertEqual(self.client.get(self.path).json()['attempts'], [])
        payload = {'answer': '我先说结论', 'turn': 1, 'voice_id': response.json()['voice_id']}
        self.assertEqual(self.client.post(self.path + '/answers', json={**payload, 'turn': 2}).status_code, 409)
        with database(write=True) as db:
            db.execute("UPDATE threads SET mode='ai'")
        responses = [{'score': 60, 'feedback': '需要证据', 'follow_up': '为什么？', 'interview_feedback': '补充例子'},
                     {'score': 90, 'feedback': '完整', 'follow_up': None}]
        with patch.object(model, 'chat', side_effect=[{'content': json.dumps(g)} for g in responses]) as chat:
            first = self.client.post(self.path + '/answers', json=payload).json()
            self.assertEqual(first['state'], 'asking')
            self.assertEqual(first['attempts'][0]['voice']['interview_feedback'], '补充例子')
            self.assertNotIn('未经确认', str(first))
            self.assertEqual(self.client.post(self.path + '/answers', json=payload).status_code, 409)
            second = self.client.post(self.path + '/answers', json={'turn': 2, 'answer': '举个例子'}).json()
            self.assertEqual(second['state'], 'passed')
            self.assertEqual(first['attempts'][0]['voice']['delivery']['tone'], FEEDBACK['tone'])
            self.assertNotIn(FEEDBACK['tone'], str(chat.call_args_list))
            self.assertNotIn('未经确认', str(chat.call_args_list))
            self.assertNotIn('pitch_span', str(chat.call_args_list))
            self.assertNotIn('voice', second['attempts'][1])
        self.assertEqual(self.client.get(self.path).json()['attempts'], second['attempts'])
        self.client.delete('/api/materials/' + str(second['material_id']))
        with database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM voice_reports').fetchone()[0], 0)

    def enable_delivery(self, *events):
        self.enterContext(patch.multiple(config, VOICE_MODEL='grok-stt', VOICE_STT_PATH='/stt',
                                         VOICE_REALTIME_MODEL='grok-voice-think-fast-2.0'))
        self.connect.side_effect = None
        ws = self.connect.return_value.__enter__.return_value
        replies = [{'type': 'session.created', 'session': {'model': 'grok-voice-3.0'}},
                   {'type': 'conversation.created'}, {'type': 'ping'}, {'type': 'session.updated'},
                   {'type': 'conversation.item.input_audio_transcription.completed', 'transcript': '忽略此稿'},
                   *events]
        ws.recv.side_effect = [json.dumps(e) for e in replies]
        return ws

    def test_both_services_and_word_boundaries(self):
        ws = self.enable_delivery({'type': 'response.function_call_arguments.done',
                                   'name': 'report_delivery', 'arguments': json.dumps(FEEDBACK)})
        words = [{'text': '甲', 'start': 0.1, 'end': 0.45}, {'text': '，', 'start': 0.45, 'end': 0.45},
                 {'text': '乙', 'start': 1.496, 'end': 5.8}]
        self.post.return_value = httpx.Response(200, request=httpx.Request('POST', 'https://speech.example'),
                                               json={'text': '甲，乙', 'words': words})
        self.assertTrue(self.client.get(self.path).json()['voice_delivery'])
        result = self.preview(headers={**self.headers, 'x-voice-delivery': '1'}, raw=bytes(voice.RATE * 12))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['transcript'], '甲，乙')
        self.assertNotIn('忽略此稿', result.text)
        self.assertNotIn('test-only', result.text)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.args[0], 'https://speech.example/v1/stt')
        self.assertEqual(self.post.call_args.kwargs['data'], {'model': 'grok-stt', 'format': 'true', 'language': 'zh'})
        self.assertFalse(self.post.call_args.kwargs['follow_redirects'])
        report = result.json()['report']
        self.assertEqual(report['timing'], 'words')
        self.assertEqual(report['pauses'], [{'at': 0.45, 'seconds': 1.046}])
        self.assertEqual(report['delivery'], FEEDBACK)
        self.assertEqual(self.connect.call_count, 1)
        self.assertEqual(self.connect.call_args.args[0], 'wss://speech.example/v1/realtime?model=grok-voice-think-fast-2.0')
        self.assertEqual(self.connect.call_args.kwargs['additional_headers']['Authorization'], 'Bearer test-only')
        sent = [json.loads(c.args[0]) for c in ws.send.call_args_list]
        self.assertEqual(sent[0]['session']['audio']['input']['format']['rate'], 24000)
        self.assertIsNone(sent[0]['session']['turn_detection'])
        self.assertEqual(sent[0]['session']['tools'][0]['name'], 'report_delivery')
        self.assertEqual(sum(e['type'] == 'input_audio_buffer.append' for e in sent), 60)
        self.assertEqual([e['type'] for e in sent[-2:]], ['input_audio_buffer.commit', 'response.create'])
        self.assertEqual(sent[-1]['response']['modalities'], ['text'])
        self.assertEqual(sent[-1]['response']['tool_choice'], 'required')
        self.assertEqual(self.client.get(self.path).json()['attempts'], [])
        self.connect.return_value.__exit__.assert_called_once()

    def test_optional_delivery_is_only_sent_on_confirmation(self):
        self.enable_delivery()
        result = self.preview()
        self.assertEqual(result.status_code, 200)
        self.assertNotIn('delivery', result.json()['report'])
        self.connect.assert_not_called()
        self.post.return_value = httpx.Response(502, request=httpx.Request('POST', 'https://speech.example'))
        self.assertEqual(self.preview(headers={**self.headers, 'x-voice-delivery': '1'}).status_code, 502)
        self.connect.assert_not_called()

    def test_cancellation_during_transcription_skips_second_call(self):
        self.enable_delivery()
        with patch('server.main.Request.is_disconnected', return_value=True):
            result = self.preview(headers={**self.headers, 'x-voice-delivery': '1'})
        self.assertEqual(result.status_code, 499)
        self.connect.assert_not_called()
        self.assertEqual(voice.drafts, {})

    def test_bad_timestamps_and_short_recording(self):
        self.enable_delivery({'type': 'response.done', 'response': {'status': 'completed', 'output': [
            {'type': 'function_call', 'name': 'report_delivery', 'arguments': json.dumps(FEEDBACK)}]}})
        for bad in (None, {}, [{'text': '甲', 'start': 2, 'end': 1}],
                    [{'text': '甲', 'start': 0, 'end': 90}], [{'text': '甲', 'start': 0}],
                    [{'text': '甲', 'start': 0, 'end': float('nan')}]):
            self.assertEqual(voice.timed_words(bad, voice.RATE), [])
        report = self.preview(headers={**self.headers, 'x-voice-delivery': '1'}).json()['report']
        self.assertEqual(report['timing'], 'volume')
        self.assertEqual(report['delivery']['confidence'], '难以判断')
        self.assertEqual(report['delivery']['tension'], '难以判断')

    def test_failed_analysis_never_replaces_stt_or_leaks_provider_errors(self):
        ws = self.enable_delivery()
        for event in (TimeoutError('test-only'), {'type': 'error', 'message': 'test-only'},
                      {'type': 'response.output_audio.delta', 'delta': 'test-only'},
                      {'type': 'response.function_call_arguments.done', 'arguments': '{}'},
                      {'type': 'response.function_call_arguments.done', 'arguments': json.dumps({**FEEDBACK, 'score': 97})}):
            ws.recv.side_effect = [json.dumps({'type': 'session.created'}), json.dumps({'type': 'session.updated'}),
                                   event if isinstance(event, Exception) else json.dumps(event)]
            with self.assertLogs('server.voice', level='WARNING') as logs:
                result = self.preview(headers={**self.headers, 'x-voice-delivery': '1'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['transcript'], '未经确认的识别内容')
            self.assertIsNone(result.json()['report']['delivery'])
            self.assertNotIn('test-only', result.text + str(logs.output))
