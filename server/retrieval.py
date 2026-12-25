"""在指定资料与附件内融合检索。原文段号从 1 开始，精排接口的索引从 0 开始。"""
import asyncio
import logging
import math
import re
import unicodedata
from array import array
from collections import Counter
from dataclasses import dataclass
from itertools import zip_longest

from . import config, model
from .db import database
from .knowledge import normalized_name, read_graph

CHANNEL_LIMIT = 24
POOL_LIMIT = 30
RRF_K = 20
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Passage:
    kind: str
    key: int
    number: int
    heading: str
    body: str

    @property
    def text(self) -> str:
        return self.heading + '\n' + self.body if self.heading else self.body

    def chunk(self) -> dict:
        return {'number': self.number, 'heading': self.heading, 'body': self.body}


def terms(text: str) -> list[str]:
    tokens = []
    for word in re.findall(r'[a-z0-9]+|[\u3400-\u9fff]+', text.casefold()):
        if word.isascii():
            tokens.append(word)
        else:
            tokens.extend(word[i:i + 2] for i in range(len(word) - 1))
            tokens.extend(c for c in word if c not in '的了是在和与有什么如何为是呢吗我你个这哪')
    return tokens


def cosine(a, b) -> float:
    if len(a) != len(b):
        return 0
    norm = math.sqrt(sum(x*x for x in a) * sum(y*y for y in b))
    return sum(x*y for x, y in zip(a, b)) / norm if norm else 0


def graph_scores(db, material_id, graph, query, query_vector):
    """Rank concepts, expand one hop, and send only the cited original passages to the examiner."""
    concepts = {c['id']: c for c in graph['concepts']}
    if not concepts:
        return {}
    text = normalized_name(query)
    seeds = {}
    for key, concept in concepts.items():
        name = normalized_name(concept['name'])
        if name and (name == text or (len(name) > 1 and name in text)):
            seeds[key] = 1.0 + len(name) / 100
    if query_vector:
        import numpy as np
        q = np.asarray(query_vector, dtype=np.float64)
        norm = np.linalg.norm(q)
        if norm:
            q /= norm
            vectors = db.execute("""SELECT id,embedding FROM graph_nodes WHERE material_id=?
                AND embedding_model=? AND embedding_dim=? AND embedding IS NOT NULL""",
                (material_id, config.EMBED_ID, len(q)))
            for key, blob in vectors:
                if key not in concepts or len(blob) != q.size * 4:
                    continue
                v = np.frombuffer(blob, dtype=np.float32).astype(np.float64)
                size = np.linalg.norm(v)
                if size:
                    similarity = float(v @ q / size)
                    if similarity > 0.45 and key not in seeds:
                        seeds[key] = min(similarity, 1.0) * 0.8
    best = sorted(seeds, key=seeds.get, reverse=True)[:4]
    scores = Counter()

    def credit(sources, weight):
        for number in {s['number'] for s in sources}:
            scores[number] = max(scores[number], weight)

    for key in best:
        credit(concepts[key]['sources'], seeds[key])
    for edge in graph['relations']:
        a, b = edge['source'], edge['target']
        if a in best or b in best:
            weight = max(seeds.get(a, 0), seeds.get(b, 0))
            credit(edge['sources'], weight * 0.95)
            credit(concepts[b if a in best else a]['sources'], weight * 0.72)
    return scores


# 代码、公式保留大小写、缩进和运算符。正文比较不使用分段标题。
CODE = re.compile(r'[{}<>＝=~^\\]|`|(?:^|\n)\s*(?:def |class |import |function |SELECT )')
FACTS = re.compile(r'[a-zA-Z0-9_.%+-]+|[零〇一二三四五六七八九十百千万亿两]+|[不没无非未否禁勿别]|[≥≤≠±×÷]')


def content_key(body: str) -> str:
    text = unicodedata.normalize('NFC', body).replace('\r\n', '\n').strip('\n')
    if CODE.search(text):
        return text
    text = unicodedata.normalize('NFKC', text)
    text = ' '.join(text.split())
    return re.sub(r'(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])', '', text)


def similar(grams, other) -> bool:
    # 即使较小的集合全部命中也达不到阈值时，可以跳过交集计算。
    if min(len(grams), len(other)) < 0.90 * max(len(grams), len(other)):
        return False
    overlap = len(grams & other)
    return overlap >= 0.90 * (len(grams) + len(other) - overlap)


def distinct(passages: list[Passage], limit: int) -> list[Passage]:
    """按融合名次保留首个出处。短句和代码只做精确去重。"""
    kept, seen, fingerprints = [], set(), {}
    for passage in passages:
        if len(kept) >= limit:
            break
        text = content_key(passage.body)
        if not text.strip() or text in seen:
            continue
        seen.add(text)
        if len(text) >= 80 and not CODE.search(text):
            matches = fingerprints.setdefault(tuple(FACTS.findall(text)), [])
            grams = {text[i:i + 4] for i in range(len(text) - 3)}
            if any(min(len(text), size) >= 0.90 * max(len(text), size) and similar(grams, other)
                   for size, other in matches):
                continue
            matches.append((len(text), grams))
        kept.append(passage)
    return kept


def lexical_similarity(words: list[str], text: str) -> float:
    counts = Counter(terms(text))
    norm = math.sqrt(len(words) * sum(freq**2 for freq in counts.values()))
    return sum(counts[w] for w in words) / norm if norm else 0


def fuse(channels) -> list[Passage]:
    """同一路内副本共享名次。仅同一出处累加多路分数，最后保留得分最高的出处。"""
    scores, keys = Counter(), {}
    for channel in channels:
        positions, voted = {}, set()
        for passage, weight in channel:
            if passage in voted:
                continue
            voted.add(passage)
            if passage not in keys:
                keys[passage] = content_key(passage.body)
            key = keys[passage]
            if not key.strip() or (key not in positions and len(positions) >= CHANNEL_LIMIT):
                continue
            pos = positions.setdefault(key, len(positions) + 1)
            scores[passage] += weight / (RRF_K + pos)
    return distinct([item for item, _ in scores.most_common()], POOL_LIMIT)


def rank_sources(material_ids: list[int], files: dict[int, list[str]], query: str,
                 query_vector: list[float], *, sample: bool = False) -> list[Passage]:
    words = list(dict.fromkeys(terms(query)))[:80]
    fulltext, dense, lexical, related = [], {}, {}, {}
    chunks = []
    groups = []
    if material_ids:
        indexed = {}
        with database() as db:
            db.execute('BEGIN')
            for mid in dict.fromkeys(material_ids):
                rows = db.execute('SELECT * FROM chunks WHERE material_id=? ORDER BY number',
                                  (mid,)).fetchall()
                graph = graph_scores(db, mid, read_graph(db, mid, rows), query, query_vector)
                group = []
                for row in rows:
                    number = row['number']
                    item = Passage('material', mid, number, row['heading'], row['body'])
                    indexed[row['id']] = item
                    group.append(item)
                    if number in graph:
                        related[item] = graph[number]
                    chunks.append((item, row['embedding_model'], row['embedding']))
                groups.append(group)
            if words:
                # 在已选范围内统一按 FTS5 相关度排名，内容去重后才限制每路名额。
                marks = ','.join('?' for _ in material_ids)
                match = ' OR '.join(f'"{word}"' for word in words)
                hits = db.execute(f'''SELECT c.id FROM fulltext JOIN chunks c ON c.id=fulltext.rowid
                    WHERE fulltext MATCH ? AND c.material_id IN ({marks})
                    ORDER BY rank, c.material_id, c.number''', (match, *material_ids))
                fulltext = [(indexed[row['id']], 1.0) for row in hits]

    for item, embedding_model, embedding in chunks:
        if (query_vector and embedding_model == config.EMBED_ID and embedding
                and len(embedding) == len(query_vector) * 4):
            dense[item] = cosine(query_vector, array('f', embedding))
        else:
            lexical[item] = lexical_similarity(words, item.text)
    for fid, parts in files.items():
        group = [Passage('file', fid, i, '', part) for i, part in enumerate(parts, 1)]
        groups.append(group)
        for item in group:
            lexical[item] = lexical_similarity(words, item.body)

    # 语义余弦和词频余弦的尺度不同，分开排位后再累加倒数名次。
    def channel(values, graph=False):
        for item in sorted(values, key=values.get, reverse=True):
            if values[item] > 0:
                yield item, 1.5 * values[item] if graph else 1.0

    # TODO(agent-learning): 在带标注的问答集上对比 RRF 与模型精排的前几名命中率。
    ranked = fuse([fulltext, channel(dense), channel(lexical), channel(related, graph=True)])
    if sample and len(ranked) < POOL_LIMIT:
        # 概览问题有时只命中部分资料。其他来源轮流取样，排在真实命中之后。
        covered = {(p.kind, p.key) for p in ranked}
        samples = []
        for group in groups:
            if not group or (group[0].kind, group[0].key) in covered:
                continue
            count = min(6, len(group))
            samples.append([group[round(i * (len(group) - 1) / max(count - 1, 1))] for i in range(count)])
        if samples:
            ranked.extend(p for row in zip_longest(*samples) for p in row if p is not None)
            return distinct(ranked, POOL_LIMIT)
    return ranked


def rank_material(material_id: int, query: str, query_vector: list[float], limit: int) -> list[dict]:
    """单份资料的同步 RRF 结果，便于离线对比。"""
    pool = rank_sources([material_id], {}, query, query_vector)
    return [p.chunk() for p in pool[:max(0, limit)]]


def blend_order(order: list[int], size: int, limit: int) -> list[int]:
    """截断时保住 RRF 前半数名额，其余按精排顺序补齐。只有一个名额时用精排。"""
    if size <= limit or limit <= 1:
        return order
    anchors = range((limit + 1) // 2)
    return list(dict.fromkeys([*anchors, *order]))[:limit]


async def select_passages(query: str, pool: list[Passage], limit: int) -> list[Passage]:
    if limit <= 0:
        return []
    if (len(pool) > 1 and query.strip() and config.RERANK_MODEL
            and config.RERANK_URL and config.RERANK_KEY):
        try:
            order = await model.rerank(query, [p.text for p in pool], min(limit, len(pool)))
            return [pool[i] for i in blend_order(order, len(pool), limit)]
        except (model.ModelError, TimeoutError):
            logger.info('重排服务不可用，沿用 RRF 顺序。')
    return pool[:limit]


async def retrieve_sources(material_ids: list[int], files: dict[int, list[str]], query: str,
                           limit: int = 8, *, sample: bool = False, use_embeddings: bool = True) -> list[Passage]:
    if limit <= 0 or not (material_ids or files):
        return []
    vector = []
    if use_embeddings and config.EMBED_MODEL and material_ids:
        try:
            vector = await model.embed_query(query)
        except model.ModelError:
            pass
    pool = await asyncio.to_thread(rank_sources, material_ids, files, query, vector, sample=sample)
    return await select_passages(query, pool, limit)


async def retrieve(material_id: int, query: str, limit: int = 4) -> list[dict]:
    dense = None
    if config.EMBED_MODEL:
        with database() as db:
            dense = db.execute("""SELECT 1 FROM chunks WHERE material_id=? AND embedding_model=?
                                AND embedding IS NOT NULL LIMIT 1""", (material_id, config.EMBED_ID)).fetchone()
    selected = await retrieve_sources([material_id], {}, query, limit, use_embeddings=bool(dense))
    return [p.chunk() for p in selected]
