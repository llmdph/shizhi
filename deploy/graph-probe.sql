-- Minimal retrieval probe. All fixtures and DDL are rolled back, even on disconnect.
BEGIN;
SET LOCAL statement_timeout = '5s';
SET LOCAL ROLE shizhi_migrator;
CREATE TABLE app.probe_topics (
    workspace_id int, kb_id int, id int, name text, embedding vector(3),
    PRIMARY KEY (workspace_id, kb_id, id)
);
CREATE TABLE app.probe_prerequisites (
    workspace_id int, kb_id int, topic_id int, prerequisite_id int, source_chunk int,
    PRIMARY KEY (workspace_id, kb_id, topic_id, prerequisite_id),
    FOREIGN KEY (workspace_id, kb_id, topic_id) REFERENCES app.probe_topics,
    FOREIGN KEY (workspace_id, kb_id, prerequisite_id) REFERENCES app.probe_topics
);

SET LOCAL ROLE shizhi_app;
INSERT INTO app.probe_topics VALUES
    (1,1,1,'deadlock','[0.98,0.02,0]'), (1,1,2,'lock','[0,1,0]'),
    (1,1,3,'critical section','[0,0,1]'),
    (1,2,1,'other knowledge base','[1,0,0]'), (2,1,1,'other workspace','[1,0,0]');
INSERT INTO app.probe_prerequisites VALUES
    (1,1,1,2,101), (1,1,2,3,102), (1,1,2,1,103), (1,2,1,1,104), (2,1,1,1,105);

-- TODO(agent-learning) Compare evidence recall against a vector-only baseline.
WITH RECURSIVE seed AS (
    SELECT workspace_id, kb_id, id, name FROM app.probe_topics
    WHERE workspace_id = 1 AND kb_id = 1
    ORDER BY embedding <=> '[1,0,0]'::vector LIMIT 1
), walk AS (
    SELECT *, ARRAY[id] AS seen, 0 AS hops, NULL::int AS source_chunk FROM seed
    UNION ALL
    SELECT t.workspace_id, t.kb_id, t.id, t.name, w.seen || t.id, w.hops+1, e.source_chunk
    FROM walk w
    JOIN app.probe_prerequisites e USING (workspace_id, kb_id)
    JOIN app.probe_topics t ON (t.workspace_id, t.kb_id, t.id) =
                                (e.workspace_id, e.kb_id, e.prerequisite_id)
    WHERE e.topic_id = w.id AND w.hops < 2 AND NOT t.id = ANY(w.seen)
)
SELECT string_agg(name, ' -> ' ORDER BY hops) AS path,
       array_agg(source_chunk ORDER BY hops) FILTER (WHERE hops > 0) AS evidence
FROM walk;
ROLLBACK;
