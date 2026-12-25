"""FSRS-4.5 长期间隔公式，配合拾知的按日复习和内容分映射。纯计算，不访问数据库。"""
import math
from datetime import date, datetime, timedelta

from . import config

VERSION = 'shizhi-fsrs-4.5-day-v1'
TARGET = 0.90
MAX_DAYS = 36500
FACTOR = 19 / 81  # 令 R(S) = 0.9
GRADES = {'again': 1, 'hard': 2, 'good': 3, 'easy': 4}
# FSRS-4.5 的通用初始参数，按论文及参考实现的 w[0] ... w[16] 顺序。
W = (0.4, 0.6, 2.4, 5.8, 4.93, 0.94, 0.86, 0.01, 1.49, 0.14, 0.94,
     2.18, 0.05, 0.34, 1.26, 0.29, 2.61)


def rate(score: int, turn: int, mode: str) -> str:
    """拾知的评分规则。离线填空只有对错，不能从满分推断答得轻松。"""
    if score < config.PASS_SCORE:
        return 'again'
    if turn > 1 or score < 85:
        return 'hard'
    if mode == 'ai' and score >= 95:
        return 'easy'
    return 'good'


def recall(days: int, stability: float) -> float:
    """R(t,S)，t 为跨过的本地日历天数，S 为回忆率降到 90% 所需天数。"""
    return (1 + FACTOR * max(0, days) / max(0.1, stability)) ** -0.5


def estimate(last_review_at: str | None, stability: float, today: date) -> float | None:
    if not last_review_at:
        return None  # 新考点没有观测，不能宣称已记住。
    elapsed = (today - date.fromisoformat(last_review_at[:10])).days
    return recall(elapsed, stability)


def interval(stability: float, target: float = TARGET) -> int:
    """把 R(t,S)=target 反解成天数。日程按最近的整数天安排，至少隔一天。"""
    if not 0 < target < 1:
        raise ValueError('目标回忆率应在 0 和 1 之间。')
    days = stability / FACTOR * (target ** -2 - 1)
    return min(MAX_DAYS, max(1, math.floor(days + 0.5)))


def _difficulty(value: float) -> float:
    return min(10.0, max(1.0, value))


def _stability(d: float, s: float, r: float, grade: int) -> float:
    # 使用答题前的 D、S、R。答错时降低稳定性，避免遗忘反而延长间隔。
    if grade == 1:
        forgotten = W[11] * d ** -W[12] * ((s + 1) ** W[13] - 1) * math.exp(W[14] * (1 - r))
        return min(s, forgotten)
    # 成功想起时，距离上次复习越久、R 越低，通常获益越大。
    modifier = W[15] if grade == 2 else W[16] if grade == 4 else 1.0
    gain = math.exp(W[8]) * (11 - d) * s ** -W[9] * math.expm1(W[10] * (1 - r))
    return s * (1 + gain * modifier)


def advance(previous: dict, rating: str, moment: datetime) -> dict:
    """每天每个考点只用第一次作答调整间隔。追问仍然单独计分、留痕。"""
    today = moment.date()
    last = previous['last_review_at']
    if last and last[:10] >= today.isoformat():
        return previous
    grade = GRADES[rating]
    if last is None:
        d = W[4] - W[5] * (grade - 3)
        s = W[grade - 1]
    else:
        old_d, old_s = previous['difficulty'], max(previous['stability'], 0.1)
        r = estimate(last, old_s, today)
        # 难度向通用水平轻微回归，减少长期偏移。
        d = W[7] * W[4] + (1 - W[7]) * (old_d - W[6] * (grade - 3))
        s = _stability(old_d, old_s, r, grade)
    s = min(float(MAX_DAYS), max(0.1, s))
    # 拾知保留当场追问，未达标时次日再练，不运行分钟级学习步骤。
    days = 1 if rating == 'again' else interval(s)
    stamp = moment.isoformat()
    return {
        **previous, 'difficulty': _difficulty(d), 'stability': s, 'retrievability': 1.0,
        'last_review_at': stamp, 'due_at': (today + timedelta(days=days)).isoformat(),
        'review_count': previous['review_count'] + 1,
        'lapse_count': previous['lapse_count'] + int(last is not None and rating == 'again'),
        'last_rating': rating, 'algorithm_version': VERSION, 'updated_at': stamp,
    }


# TODO(agent-learning): 只取每日首次作答，对比预测回忆率与真实达标率，再评估个性化参数。
