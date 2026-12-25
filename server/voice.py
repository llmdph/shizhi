"""语音回答。录音只在本次请求中处理，确认前只短暂保存测量结果。"""
import io
import logging
import re
import secrets
import time
import wave

import httpx
import numpy as np
from fastapi import HTTPException

from . import config, realtime

RATE = 16_000
MAX_BYTES = 120 * RATE * 2
logger = logging.getLogger(__name__)
# 仅用于单进程本地原型。每份报告绑定一道题和一轮回答。
drafts: dict[str, tuple[float, int, int, dict]] = {}


def remember(tid: int, turn: int, report: dict) -> str:
    now = time.monotonic()
    for key, (until, *_) in list(drafts.items()):
        if until <= now:
            del drafts[key]
    if len(drafts) >= 64:
        del drafts[next(iter(drafts))]
    token = secrets.token_urlsafe(24)
    drafts[token] = (now + 1800, tid, turn, report)
    return token


def pending(token: str, tid: int, turn: int) -> dict:
    record = drafts.get(token)
    if record and record[0] <= time.monotonic():
        drafts.pop(token, None)
        record = None
    if not record or record[1:3] != (tid, turn):
        raise HTTPException(409, '这份录音反馈已失效，请重新录音，或保留文字提交。')
    return record[3].copy()


def speech_segments(samples: np.ndarray) -> list[tuple[int, int]]:
    spans = []
    frame = int(RATE * 0.03)
    if len(samples) < frame:
        return spans
    frames = samples[:len(samples) // frame * frame].reshape(-1, frame)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    threshold = max(0.008, float(rms.max()) * 0.12)
    active = rms >= threshold
    runs = np.flatnonzero(np.diff(np.r_[False, active, False]))
    raw_spans = [(int(a * frame), int(min(len(samples), b * frame)))
                 for a, b in zip(runs[::2], runs[1::2])]
    # TODO(agent-learning) 用不同麦克风和噪声环境的数据校准能量门限与静音合并时长。
    for start, end in raw_spans:
        if spans and start - spans[-1][1] < RATE * 0.3:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))
    spans = [(start, end) for start, end in spans if end - start >= RATE * 0.12]
    # 保留真实的帧边界，避免在每个停顿两侧各减掉一段时长。
    return spans


def pitch_span(samples: np.ndarray) -> float | None:
    """每 40 毫秒估计一个基频，用第 10 至 90 百分位之差描述相对起伏。"""
    # TODO(agent-learning) 用标注过的中文口语校准清浊音判断和倍频误差。
    size = 640
    if len(samples) < size:
        return None
    frames = samples[:len(samples)//size*size].reshape(-1, size)
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = frames[np.mean(frames**2, axis=1) > 1e-6]
    if len(frames) < 30:
        return None
    # 限制在约 70–400 Hz。归一化自相关只保留周期明显的有声帧。
    spectrum = np.fft.rfft(frames, n=2048)
    corr = np.fft.irfft(abs(spectrum)**2, n=2048)[:, :231]
    energy = np.pad(np.cumsum(frames**2, axis=1), ((0, 0), (1, 0)))
    lags = np.arange(231)
    similarity = 2 * corr / (energy[:, size-lags] + energy[:, -1:] - energy[:, lags] + 1e-9)
    peaks = ((similarity[:, 1:-1] >= similarity[:, :-2]) &
             (similarity[:, 1:-1] > similarity[:, 2:]))
    values = np.where(peaks, similarity[:, 1:-1], 0)[:, 39:228]
    best = values.max(axis=1, keepdims=True)
    periods = 40 + np.argmax(values >= best * 0.9, axis=1)
    voiced = periods[best[:, 0] >= 0.65]
    if len(voiced) < max(30, len(frames) * 0.2):
        return None
    low, high = np.percentile(voiced, [10, 90])
    return round(float(12 * np.log2(high / low)), 1)


def timed_words(words: object, size: int, transcript: str = '') -> list[tuple[int, int]]:
    """将词级秒数转为采样点，丢弃标点，时间轴不完整或异常时整体回退。"""
    if not isinstance(words, list) or len(words) > 8000:
        return []
    spans = []
    previous_start = -1
    for word in words:
        if not isinstance(word, dict) or not isinstance(word.get('text'), str):
            return []
        if not any(ch.isalnum() for ch in word['text']):
            continue
        a, b = word.get('start'), word.get('end')
        if not all(type(t) in (int, float) and 0 <= t <= size / RATE + 0.03 for t in (a, b)):
            return []
        start, end = round(a * RATE), min(size, round(b * RATE))
        if start >= end or start < previous_start:
            return []
        previous_start = start
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
        else:
            spans.append((start, end))
    # 缺少部分词时，时间轴上的空隙可能仍有人声。忽略大小写、空格和标点后核对全文。
    if transcript:
        expected = ''.join(ch for ch in transcript if ch.isalnum())
        actual = ''.join(ch for word in words for ch in word['text'] if ch.isalnum())
        if expected.casefold() != actual.casefold():
            return []
    return spans


def describe(samples: np.ndarray, spans: list[tuple[int, int]], text: str, words=None) -> dict:
    # 语速含句间停顿，剔除录音首尾空白。英文为主时不按中文字数估算。
    times = timed_words(words, len(samples), text)
    timeline = times or spans
    length = (timeline[-1][1] - timeline[0][0]) / RATE
    pauses = [{'at': round(end / RATE, 3), 'seconds': round((start - end) / RATE, 3)}
              for (_, end), (start, _) in zip(timeline, timeline[1:]) if start - end >= RATE * 0.6]
    chinese = len(re.findall(r'[\u3400-\u9fff]', text))
    speed = round(60 * chinese / length) if length >= 5 and chinese >= 10 and chinese >= sum(
        c.isalnum() for c in text) * 0.8 else None
    span = pitch_span(np.concatenate([samples[a:b] for a, b in spans])) if length >= 3 else None
    tips = []
    if length < 5:
        tips.append('回答较短。试着再补一句理由或例子，便于观察表达节奏。')
    if pauses:
        longest = max(pauses, key=lambda p: p['seconds'])
        if longest['seconds'] >= 1.5:
            tips.append(f"第 {longest['at']:.1f} 秒附近停了 {longest['seconds']:.1f} 秒。回听这里，若是在找词，可以先说结论，再分点说明。")
    if length >= 18 and not pauses:
        tips.append('几个要点连在一起时，可以在结论和例子之间停一拍。')
    if span is not None:
        if span < 3:
            tips.append('这次音高变化较小。试着突出结论里的关键词，比较两次回听的区别。')
        else:
            tips.append('回听结论和举例的交界处，注意音调的变化能否帮听者听出重点。')
    if speed and speed >= 320:
        tips.append('这次说得较快。讲到数字、专业词或关键结果时，试着稍微放慢。')
    return {'seconds': round(length, 3), 'pauses': pauses, 'pitch_span': span,
            'timing': 'words' if times else 'volume',
            'characters_per_minute': speed, 'tips': tips}


def cloud_host() -> str:
    try:
        url = httpx.URL(config.VOICE_BASE_URL)
    except (httpx.InvalidURL, ValueError, UnicodeError):
        return ''
    if (config.VOICE_PROVIDER != 'cloud' or not config.VOICE_BASE_URL.startswith('https://')
            or not url.host or url.userinfo or url.query or url.fragment
            or any(c in config.VOICE_BASE_URL for c in ('?', '#', ' ', '\\'))
            or config.VOICE_STT_PATH not in ('/stt', '/audio/transcriptions')
            or not config.VOICE_API_KEY or not config.VOICE_MODEL):
        return ''
    return url.netloc.decode('ascii')


def transcribe_cloud(raw: bytes) -> tuple[str, object]:
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as wav:
        wav.setparams((1, 2, RATE, 0, 'NONE', ''))
        wav.writeframes(raw)
    try:
        # 只提交录音和转写参数。资料、问题和学习记录不附在请求里。
        options = {'format': 'true', 'language': 'zh'} if config.VOICE_STT_PATH == '/stt' else {'response_format': 'json'}
        response = httpx.post(config.VOICE_BASE_URL + config.VOICE_STT_PATH,
                              headers={'Authorization': 'Bearer ' + config.VOICE_API_KEY},
                              files={'file': ('answer.wav', audio.getvalue(), 'audio/wav')},
                              data={'model': config.VOICE_MODEL, **options},
                              follow_redirects=False, timeout=httpx.Timeout(90, connect=8))
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError) as exc:
        raise HTTPException(502, '云端语音识别没有成功，请稍后重试或改用文字回答。') from exc
    if not isinstance(result, dict) or not isinstance(result.get('text'), str):
        raise HTTPException(502, '语音服务没有返回可用的文字。')
    return result['text'].strip(), result.get('words')


def validate_consent(consent_host: str | None, delivery: bool):
    host = cloud_host()
    if not host:
        raise HTTPException(503, '语音服务设置不完整，请先用文字回答。')
    if host != consent_host or (delivery and not config.VOICE_REALTIME_MODEL):
        raise HTTPException(409, '语音服务设置已变化，请重新打开练习后确认。')


def analyze(raw: bytes, consent_host: str | None = None) -> tuple[str, dict]:
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, '每次录音最多两分钟。')
    if len(raw) < RATE or len(raw) % 2:
        raise HTTPException(422, '录音太短或不完整，请重新录音。')
    validate_consent(consent_host, False)
    samples = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768
    spans = speech_segments(samples)
    if not spans:
        raise HTTPException(422, '没有听清人声，请靠近麦克风再试一次。')
    text, words = transcribe_cloud(raw)
    if not any(ch.isalnum() for ch in text):
        raise HTTPException(422, '没有识别出回答，请重新录音或用文字回答。')
    return text, describe(samples, spans, text, words)


def analyze_delivery(raw: bytes, consent_host: str | None, seconds: float) -> dict | None:
    try:
        validate_consent(consent_host, True)
        feedback = realtime.analyze(raw, RATE)
        if seconds < 5:
            feedback['confidence'] = feedback['tension'] = '难以判断'
            feedback['evidence'] = '回答不足五秒，无法可靠判断这两项听感。'
        return feedback
    except Exception as exc:
        # 上游异常可能包含请求头或录音内容，只记异常类型，保留可编辑的识别稿。
        logger.warning('语气分析未完成 (%s)', type(exc).__name__)
        return None
