import sqlite3
from contextlib import contextmanager

from . import config, memory


@contextmanager
def database(*, write: bool = False):
    db = sqlite3.connect(config.DB_PATH, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    try:
        with db:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
    finally:
        db.close()


def initialize_states(db, stamp: str, material_id: int | None = None):
    """只补齐缺失状态。保留旧计划，不伪造历史事件或用新算法重算已安排的日期。"""
    db.execute("""
        INSERT INTO learner_item_states(topic_id,difficulty,stability,retrievability,last_review_at,
                                        due_at,review_count,algorithm_version,updated_at)
        SELECT t.id, ?, CASE WHEN t.last_pass IS NULL THEN 0 ELSE MAX(1,t.interval) END,
               1, t.last_pass, t.due,
               CASE WHEN t.last_pass IS NULL THEN 0 ELSE MAX(1,t.repetitions,(
                   SELECT COUNT(DISTINCT substr(h.updated,1,10)) FROM threads h
                   WHERE h.topic_id=t.id AND h.state='passed'
               )) END, ?, ?
        FROM topics t LEFT JOIN learner_item_states s ON s.topic_id=t.id
        WHERE s.topic_id IS NULL AND (? IS NULL OR t.material_id=?)
    """, (memory.W[4], memory.VERSION, stamp, material_id, material_id))


def init_db():
    from .agent import learner_memory

    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.execute('PRAGMA journal_mode = WAL')
        db.executescript((config.ROOT / 'server/schema.sql').read_text(encoding='utf-8'))
        db.execute('BEGIN IMMEDIATE')
        material_columns = {r['name'] for r in db.execute('PRAGMA table_info(materials)')}
        if 'course_id' not in material_columns:
            db.execute('ALTER TABLE materials ADD COLUMN course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL')
        db.execute('CREATE INDEX IF NOT EXISTS material_course ON materials(course_id, created DESC, id DESC)')
        if 'supplements' not in {r['name'] for r in db.execute('PRAGMA table_info(agent_runs)')}:
            db.execute("ALTER TABLE agent_runs ADD COLUMN supplements TEXT NOT NULL DEFAULT '[]'")
        learner_memory.initialize(db)
        initialize_states(db, config.now().isoformat())
