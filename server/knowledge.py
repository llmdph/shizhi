"""Only current, cited concepts and relationships may be read or used for retrieval."""
import hashlib
import re
import unicodedata
from collections import defaultdict

from . import config

INDEXER_VERSION = 1
RELATIONS = {
    'part_of': '属于', 'prerequisite_of': '是其前提', 'causes': '导致', 'explains': '解释',
    'contrasts_with': '对比', 'example_of': '是其例子', 'often_confused_with': '容易混淆',
    'depends_on': '依赖', 'has_property': '具有特征', 'used_for': '用于', 'other': '相关',
}


def content_hash(heading: str, body: str) -> str:
    return hashlib.sha256((heading + '\n' + body).encode('utf-8')).hexdigest()


def normalized_name(value: str) -> str:
    value = unicodedata.normalize('NFKC', value).casefold()
    return re.sub(r'[^\w\u3400-\u9fff]+', '', value)


def graph_progress(db, material_id: int | None = None) -> dict:
    """Count valid passages, including ones that yielded no facts, independently of job history."""
    db.create_function('passage_hash', 2, content_hash, deterministic=True)
    params = {'version': INDEXER_VERSION, 'extractor': config.MODEL_ID, 'embedding': config.EMBED_ID}
    if material_id is not None:
        params['mid'] = material_id
    rows = db.execute(f"""
        WITH current_chunks AS MATERIALIZED (
            SELECT i.material_id,i.chunk_number,i.content_hash
            FROM graph_chunk_index i JOIN chunks c
              ON c.material_id=i.material_id AND c.number=i.chunk_number
            WHERE i.status='complete' AND i.indexer_version=:version AND i.extractor_model=:extractor
              AND i.embedding_model=:embedding
              {'AND i.material_id=:mid' if material_id is not None else ''}
              AND i.content_hash=passage_hash(c.heading,c.body)
        ), counts AS (
            SELECT material_id,COUNT(DISTINCT chunk_number) AS indexed_chunks,
                   COUNT(DISTINCT node_id) AS concept_count,COUNT(DISTINCT edge_id) AS relation_count
            FROM current_chunks LEFT JOIN graph_evidence USING(material_id,chunk_number,content_hash)
            GROUP BY material_id
        )
        SELECT m.id AS material_id, COALESCE(j.status,'not_started') AS status, j.error,
               (SELECT COUNT(*) FROM chunks WHERE material_id=m.id) AS total_chunks,
               (SELECT COUNT(*) FROM graph_chunk_index
                WHERE material_id=m.id AND status='failed') AS failed_chunks,
               COALESCE(c.indexed_chunks,0) AS indexed_chunks,
               COALESCE(c.concept_count,0) AS concept_count, COALESCE(c.relation_count,0) AS relation_count
        FROM materials m LEFT JOIN graph_index_jobs j ON j.material_id=m.id
        LEFT JOIN counts c ON c.material_id=m.id
        {'WHERE m.id=:mid' if material_id is not None else ''}
    """, params)
    progress = {}
    for row in rows:
        item = dict(row)
        if item['status'] == 'complete' and item['indexed_chunks'] < item['total_chunks']:
            item['status'] = 'outdated'
        progress[item.pop('material_id')] = item
    return progress


def read_graph(db, material_id, chunks):
    """Use the same evidence for the reader and search. Never return vectors or model settings."""
    hashes = {c['number']: content_hash(c['heading'], c['body']) for c in chunks}
    evidence = db.execute("""
        SELECT e.node_id, e.edge_id, e.chunk_number, e.quote, e.content_hash
        FROM graph_evidence e JOIN graph_chunk_index i USING(material_id, chunk_number)
        WHERE e.material_id=? AND i.status='complete' AND i.content_hash=e.content_hash
          AND i.indexer_version=? AND i.extractor_model=? AND i.embedding_model=?
        ORDER BY e.chunk_number,e.id
    """, (material_id, INDEXER_VERSION, config.MODEL_ID, config.EMBED_ID))
    nodes, edges = defaultdict(list), defaultdict(list)
    for row in evidence:
        number = row['chunk_number']
        if hashes.get(number) != row['content_hash']:
            continue
        quotes = (nodes[row['node_id']] if row['node_id'] is not None else edges[row['edge_id']])
        quotes.append({'number': number, 'quote': row['quote']})
    concepts = [
        {**row, 'sources': nodes[row['id']]}
        for row in db.execute('SELECT id,name,description FROM graph_nodes WHERE material_id=? ORDER BY id',
                              (material_id,))
        if row['id'] in nodes
    ]
    concepts.sort(key=lambda c: c['sources'][0]['number'])
    relations = []
    for row in db.execute("""SELECT id,source_node_id AS source,target_node_id AS target,
                             description,relation_type FROM graph_edges WHERE material_id=? ORDER BY id""",
                          (material_id,)):
        if row['id'] in edges and row['source'] in nodes and row['target'] in nodes:
            relations.append({'id': row['id'], 'source': row['source'], 'target': row['target'],
                              'label': RELATIONS.get(row['relation_type'], '相关'),
                              'description': row['description'], 'sources': edges[row['id']]})
    return {'concepts': concepts, 'relations': relations}
