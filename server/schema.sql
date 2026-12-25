CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    name TEXT NOT NULL DEFAULT '学习者',
    push_time TEXT NOT NULL DEFAULT '08:00',
    daily_limit INTEGER NOT NULL DEFAULT 3,
    initialized INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO settings(id) VALUES(1);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS course_time ON courses(updated DESC, id DESC);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, markdown TEXT NOT NULL, summary TEXT NOT NULL,
    example INTEGER NOT NULL, created TEXT NOT NULL, opened TEXT NOT NULL,
    course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    material_id INTEGER NOT NULL REFERENCES materials ON DELETE CASCADE,
    number INTEGER NOT NULL, heading TEXT NOT NULL, body TEXT NOT NULL,
    embedding_model TEXT, embedding BLOB,
    UNIQUE(material_id, number)
);
CREATE VIRTUAL TABLE IF NOT EXISTS fulltext USING fts5(terms);
CREATE TRIGGER IF NOT EXISTS remove_index AFTER DELETE ON chunks BEGIN
    DELETE FROM fulltext WHERE rowid = old.id;
END;

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materials ON DELETE CASCADE,
    section TEXT NOT NULL, title TEXT NOT NULL, source INTEGER NOT NULL,
    question TEXT NOT NULL, reference TEXT NOT NULL, blank TEXT NOT NULL,
    due TEXT NOT NULL, repetitions INTEGER NOT NULL DEFAULT 0,
    interval INTEGER NOT NULL DEFAULT 0, ease REAL NOT NULL DEFAULT 2.5,
    last_pass TEXT,
    FOREIGN KEY(material_id, source) REFERENCES chunks(material_id, number) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS topic_due ON topics(due, material_id);
CREATE TABLE IF NOT EXISTS reviews (
    day TEXT NOT NULL, topic_id INTEGER NOT NULL REFERENCES topics ON DELETE CASCADE,
    completed TEXT, PRIMARY KEY(day, topic_id)
);
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materials ON DELETE CASCADE,
    topic_id INTEGER REFERENCES topics ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK(mode IN ('ai','local')),
    state TEXT NOT NULL CHECK(state IN ('asking','passed','no_evidence')),
    query TEXT, explanation TEXT, sources TEXT NOT NULL,
    question TEXT, reference TEXT, created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS thread_material ON threads(material_id, updated);
CREATE TABLE IF NOT EXISTS attempts (
    thread_id INTEGER NOT NULL REFERENCES threads ON DELETE CASCADE,
    turn INTEGER NOT NULL, answer TEXT NOT NULL, score INTEGER NOT NULL,
    feedback TEXT NOT NULL, follow_up TEXT, created TEXT NOT NULL,
    PRIMARY KEY(thread_id, turn)
);
CREATE TABLE IF NOT EXISTS voice_reports (
    thread_id INTEGER NOT NULL, turn INTEGER NOT NULL, report TEXT NOT NULL,
    PRIMARY KEY(thread_id, turn),
    FOREIGN KEY(thread_id, turn) REFERENCES attempts(thread_id, turn) ON DELETE CASCADE
);

-- GraphRAG index. Every row is scoped to one material until knowledge-base tenancy is added.
CREATE TABLE IF NOT EXISTS graph_index_jobs (
    material_id INTEGER PRIMARY KEY REFERENCES materials(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('waiting','pending','running','complete','failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    requested_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS graph_job_status ON graph_index_jobs(status, requested_at);

CREATE TABLE IF NOT EXISTS graph_nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    node_key TEXT NOT NULL,
    node_type TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    embedding_model TEXT,
    embedding_dim INTEGER,
    embedding BLOB,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(material_id, node_key),
    UNIQUE(material_id, id),
    CHECK((embedding IS NULL AND embedding_dim IS NULL AND embedding_model IS NULL)
       OR (embedding IS NOT NULL AND embedding_dim > 0 AND embedding_model IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS graph_node_type ON graph_nodes(material_id, node_type);

CREATE TABLE IF NOT EXISTS graph_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    source_node_id INTEGER NOT NULL,
    target_node_id INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    description TEXT NOT NULL,
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK(source_node_id <> target_node_id),
    UNIQUE(material_id, source_node_id, target_node_id, relation_type),
    UNIQUE(material_id, id),
    FOREIGN KEY(material_id, source_node_id) REFERENCES graph_nodes(material_id, id) ON DELETE CASCADE,
    FOREIGN KEY(material_id, target_node_id) REFERENCES graph_nodes(material_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS graph_edge_source ON graph_edges(material_id, source_node_id);
CREATE INDEX IF NOT EXISTS graph_edge_target ON graph_edges(material_id, target_node_id);

CREATE TABLE IF NOT EXISTS graph_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL,
    chunk_number INTEGER NOT NULL,
    node_id INTEGER,
    edge_id INTEGER,
    quote TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK((node_id IS NOT NULL AND edge_id IS NULL) OR (node_id IS NULL AND edge_id IS NOT NULL)),
    FOREIGN KEY(material_id, chunk_number) REFERENCES chunks(material_id, number) ON DELETE CASCADE,
    FOREIGN KEY(material_id, node_id) REFERENCES graph_nodes(material_id, id) ON DELETE CASCADE,
    FOREIGN KEY(material_id, edge_id) REFERENCES graph_edges(material_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS graph_evidence_chunk ON graph_evidence(material_id, chunk_number);
CREATE INDEX IF NOT EXISTS graph_evidence_node ON graph_evidence(material_id, node_id);
CREATE INDEX IF NOT EXISTS graph_evidence_edge ON graph_evidence(material_id, edge_id);

CREATE TABLE IF NOT EXISTS graph_chunk_index (
    material_id INTEGER NOT NULL,
    chunk_number INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    indexer_version INTEGER NOT NULL,
    extractor_model TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','running','complete','failed')),
    indexed_at TEXT,
    error TEXT,
    PRIMARY KEY(material_id, chunk_number),
    FOREIGN KEY(material_id, chunk_number) REFERENCES chunks(material_id, number) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS graph_chunk_status ON graph_chunk_index(material_id, status);

-- Reserved for the later global-search phase. Local extraction does not populate communities yet.
CREATE TABLE IF NOT EXISTS graph_communities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    community_key TEXT NOT NULL,
    level INTEGER NOT NULL CHECK(level >= 0),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'stale' CHECK(status IN ('current','stale')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(material_id, level, community_key),
    UNIQUE(material_id, id)
);
CREATE TABLE IF NOT EXISTS graph_community_members (
    material_id INTEGER NOT NULL,
    community_id INTEGER NOT NULL,
    node_id INTEGER NOT NULL,
    PRIMARY KEY(material_id, community_id, node_id),
    FOREIGN KEY(material_id, community_id) REFERENCES graph_communities(material_id, id) ON DELETE CASCADE,
    FOREIGN KEY(material_id, node_id) REFERENCES graph_nodes(material_id, id) ON DELETE CASCADE
);

-- One memory state per topic. due_at is the local calendar day of eligibility.
-- retrievability is the post-review baseline. Compute today's estimate from last_review_at.
CREATE TABLE IF NOT EXISTS learner_item_states (
    topic_id INTEGER PRIMARY KEY REFERENCES topics(id) ON DELETE CASCADE,
    difficulty REAL NOT NULL DEFAULT 5 CHECK(difficulty >= 1 AND difficulty <= 10),
    stability REAL NOT NULL DEFAULT 0.4 CHECK(stability >= 0),
    retrievability REAL NOT NULL DEFAULT 1 CHECK(retrievability >= 0 AND retrievability <= 1),
    last_review_at TEXT,
    due_at TEXT NOT NULL,
    review_count INTEGER NOT NULL DEFAULT 0 CHECK(review_count >= 0),
    lapse_count INTEGER NOT NULL DEFAULT 0 CHECK(lapse_count >= 0),
    last_rating TEXT CHECK(last_rating IS NULL OR last_rating IN ('again','hard','good','easy')),
    algorithm_version TEXT NOT NULL DEFAULT 'dsr-v1',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS learner_item_due ON learner_item_states(due_at, topic_id);

CREATE TABLE IF NOT EXISTS review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    thread_id INTEGER REFERENCES threads(id) ON DELETE SET NULL,
    reviewed_at TEXT NOT NULL,
    rating TEXT NOT NULL CHECK(rating IN ('again','hard','good','easy')),
    score INTEGER CHECK(score IS NULL OR (score >= 0 AND score <= 100)),
    attempts INTEGER NOT NULL DEFAULT 1 CHECK(attempts > 0),
    previous_due_at TEXT,
    next_due_at TEXT NOT NULL,
    previous_state TEXT NOT NULL,
    next_state TEXT NOT NULL,
    algorithm_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS review_event_topic_time ON review_events(topic_id, reviewed_at DESC);
CREATE INDEX IF NOT EXISTS review_event_thread ON review_events(thread_id, id DESC);

-- Conversations are independent of graded threads. A quiz points at the real attempt history.
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '', memory TEXT NOT NULL DEFAULT '', pinned TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversation_time ON conversations(updated DESC);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','note','quiz')),
    content TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
    thread_id INTEGER REFERENCES threads ON DELETE SET NULL,
    created TEXT NOT NULL,
    UNIQUE(conversation_id,thread_id)
);
CREATE INDEX IF NOT EXISTS chat_history ON chat_messages(conversation_id,id);
CREATE TABLE IF NOT EXISTS chat_materials (
    conversation_id INTEGER NOT NULL REFERENCES conversations ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials ON DELETE CASCADE,
    PRIMARY KEY(conversation_id,material_id)
);
CREATE INDEX IF NOT EXISTS chat_book ON chat_materials(material_id);
CREATE TABLE IF NOT EXISTS chat_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations ON DELETE CASCADE,
    name TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','ready','failed')),
    error TEXT
);
CREATE INDEX IF NOT EXISTS chat_file_list ON chat_files(conversation_id,id);

-- The current app has a single learner. Only the learner can edit this optional preference.
CREATE TABLE IF NOT EXISTS study_preferences (
    learner_id INTEGER PRIMARY KEY REFERENCES settings(id) ON DELETE CASCADE,
    shared TEXT NOT NULL DEFAULT ''
);
INSERT OR IGNORE INTO study_preferences(learner_id) VALUES(1);

-- The learner can pause both extraction and recall without erasing existing entries.
CREATE TABLE IF NOT EXISTS learner_memory_settings (
    learner_id INTEGER PRIMARY KEY REFERENCES settings(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    edit_version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS learner_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learner_memory_settings(learner_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('goal','preference','gap')),
    content TEXT NOT NULL,
    identity TEXT NOT NULL,
    message_id INTEGER REFERENCES chat_messages(id) ON DELETE CASCADE,
    topic_id INTEGER REFERENCES topics(id) ON DELETE CASCADE,
    corrected INTEGER NOT NULL DEFAULT 0 CHECK(corrected IN (0,1)),
    updated TEXT NOT NULL,
    CHECK((message_id IS NOT NULL AND topic_id IS NULL)
       OR (kind='gap' AND topic_id IS NOT NULL AND message_id IS NULL)),
    UNIQUE(learner_id,identity)
);
CREATE INDEX IF NOT EXISTS learner_memory_recent ON learner_memories(learner_id,kind,updated DESC);
CREATE INDEX IF NOT EXISTS learner_memory_message ON learner_memories(message_id);
CREATE INDEX IF NOT EXISTS learner_memory_topic ON learner_memories(topic_id);

-- Only the latest run per conversation. Completed steps live on the final message.
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    request TEXT NOT NULL,
    supplements TEXT NOT NULL DEFAULT '[]',
    guided INTEGER NOT NULL CHECK(guided IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('running','stopped','interrupted','failed','completed')),
    checkpoint TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL
);
