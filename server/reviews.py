import asyncio
import json
from datetime import date, datetime, timedelta

from . import config, memory
from .agent import learner_memory
from .db import database, initialize_states


def record_answer(db, topic_id: int, thread_id: int, turn: int, score: int, mode: str, moment: datetime):
    """由评分事务调用。同一天的追问与加练保留事件，只有第一次作答调整计划。"""
    today = moment.date().isoformat()
    stamp = moment.isoformat()
    row = db.execute('SELECT * FROM learner_item_states WHERE topic_id=?', (topic_id,)).fetchone()
    if row is None:
        # 兼容升级后尚未初始化的旧考点。
        mid = db.execute('SELECT material_id FROM topics WHERE id=?', (topic_id,)).fetchone()[0]
        initialize_states(db, stamp, mid)
        row = db.execute('SELECT * FROM learner_item_states WHERE topic_id=?', (topic_id,)).fetchone()
    before = dict(row)
    rating = memory.rate(score, turn, mode)
    after = memory.advance(before, rating, moment)
    if after['review_count'] > before['review_count']:
        db.execute('''UPDATE learner_item_states SET difficulty=:difficulty,stability=:stability,
            retrievability=:retrievability,last_review_at=:last_review_at,due_at=:due_at,
            review_count=:review_count,lapse_count=:lapse_count,last_rating=:last_rating,
            algorithm_version=:algorithm_version,updated_at=:updated_at WHERE topic_id=:topic_id''', after)
        # 旧字段仅供兼容读取，调度不再读取 ease 或 repetitions。
        days = (date.fromisoformat(after['due_at']) - moment.date()).days
        db.execute('UPDATE topics SET due=?,interval=? WHERE id=?', (after['due_at'], days, topic_id))

    # 事件中保存实际作答前的估计，包括跨天产生的衰减。当前状态只需保存复习后的基准。
    before['retrievability'] = memory.estimate(before['last_review_at'], before['stability'], moment.date())
    db.execute('''INSERT INTO review_events(topic_id,thread_id,reviewed_at,rating,score,attempts,
        previous_due_at,next_due_at,previous_state,next_state,algorithm_version)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
        (topic_id, thread_id, stamp, rating, score, turn, before['due_at'], after['due_at'],
         json.dumps(before), json.dumps(after), memory.VERSION))
    learner_memory.record_score(db, topic_id, score, stamp)
    if score >= config.PASS_SCORE:
        db.execute('UPDATE topics SET last_pass=? WHERE id=?', (today, topic_id))
        db.execute('UPDATE reviews SET completed=? WHERE day=? AND topic_id=? AND completed IS NULL',
                   (stamp, today, topic_id))


def review_result(db, thread_id: int) -> dict | None:
    """回看练习时显示当时的建议，后来的练习不会改写它。"""
    event = db.execute('''SELECT rating,next_due_at,previous_state,next_state FROM review_events
                          WHERE thread_id=? ORDER BY id DESC LIMIT 1''', (thread_id,)).fetchone()
    if not event:
        return None
    before, after = json.loads(event['previous_state']), json.loads(event['next_state'])
    return {'due': event['next_due_at'], 'rating': event['rating'],
            'counted': before['review_count'] != after['review_count'],
            'day_rating': after['last_rating']}


def schedule(moment: datetime) -> int:
    """到提醒时刻后补齐今天的名额。同类资料先安排学过且更容易遗忘的考点。"""
    today = moment.date()
    day = today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    with database(write=True) as db:
        prefs = db.execute('SELECT * FROM settings').fetchone()
        if moment.strftime('%H:%M') < prefs['push_time']:
            return 0
        total = db.execute('SELECT COUNT(*) FROM reviews WHERE day=?', (day,)).fetchone()[0]
        remaining = prefs['daily_limit'] - total
        if remaining <= 0:
            return 0
        db.create_function('recall_today', 2, lambda last, s: memory.estimate(last, s, today),
                           deterministic=True)
        result = db.execute('''INSERT INTO reviews(day,topic_id)
            SELECT ?,t.id FROM learner_item_states s JOIN topics t ON t.id=s.topic_id
            JOIN materials m ON m.id=t.material_id
            WHERE s.due_at<? AND NOT EXISTS(SELECT 1 FROM reviews r WHERE r.day=? AND r.topic_id=t.id)
            ORDER BY m.example, s.last_review_at IS NULL, recall_today(s.last_review_at,s.stability),
                     s.due_at, t.id LIMIT ?''', (day, tomorrow, day, remaining))
        return result.rowcount


def activity(db, today: date) -> tuple[list[dict], int]:
    rows = db.execute('''SELECT substr(created,1,10) AS day, COUNT(*) AS count
                         FROM attempts GROUP BY day ORDER BY day DESC''').fetchall()
    counts = {row['day']: row['count'] for row in rows}
    week = []
    for days in reversed(range(7)):
        day = (today - timedelta(days=days)).isoformat()
        week.append({'date': day, 'count': counts.get(day, 0)})
    cursor = today if today.isoformat() in counts else today - timedelta(days=1)
    streak = 0
    while cursor.isoformat() in counts:
        streak += 1
        cursor -= timedelta(days=1)
    return week, streak


async def scheduler(notify):
    day = config.now().date()
    while True:
        await asyncio.sleep(15)
        moment = config.now()
        if schedule(moment) or moment.date() != day:
            notify()
        day = moment.date()
