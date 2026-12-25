import re
from array import array
from dataclasses import dataclass
from typing import Annotated

from markdown_it import MarkdownIt
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import config, model
from .db import initialize_states
from .retrieval import terms


class Output(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


Short = Annotated[str, StringConstraints(min_length=1, max_length=100)]
Sentence = Annotated[str, StringConstraints(min_length=1, max_length=1200)]


class Point(Output):
    section: Short
    title: Short
    source: int = Field(ge=1)
    question: Sentence
    reference: Sentence


class Digest(Output):
    summary: Sentence
    topics: list[Point] = Field(min_length=1, max_length=24)


@dataclass
class Chunk:
    number: int
    heading: str
    body: str


@dataclass
class Material:
    title: str
    markdown: str
    chunks: list[Chunk]
    digest: Digest
    vectors: list[list[float]]


def split_markdown(markdown: str) -> tuple[str, list[Chunk]]:
    tokens = MarkdownIt().parse(markdown)
    headings = {}
    title = ''
    chunks = []
    parts = []

    def flush():
        body = '\n'.join(parts).strip()
        heading = ' / '.join(headings.values())[-240:] or '正文'
        while body:
            cut = len(body)
            if cut > 1100:
                cut = max(body.rfind(c, 400, 1100) for c in '。！？\n. ') + 1 or 1100
            chunks.append(Chunk(len(chunks) + 1, heading, body[:cut].strip()))
            body = body[cut:].strip()
        parts.clear()

    for i, token in enumerate(tokens):
        if token.type == 'heading_open':
            flush()
            level = int(token.tag[1])
            label = tokens[i + 1].content.strip()
            if level == 1 and not title:
                title = label[:100]
            headings = {k: v for k, v in headings.items() if k < level}
            if label:
                headings[level] = label
        elif token.type == 'inline' and tokens[i-1].type != 'heading_open':
            parts.append(''.join(c.content for c in token.children or []
                                 if c.type in ('text', 'code_inline', 'softbreak', 'hardbreak')))
        elif token.type in ('code_block', 'fence'):
            parts.append(token.content)
    flush()
    if not chunks:
        raise ValueError('资料中没有可学习的正文，请补充内容后再导入。')
    return title, chunks


def cloze(chunk: Chunk) -> tuple[str, str]:
    """离线题保留原句，挖去一个关键词。答案只存服务端。"""
    label = chunk.heading.split(' / ')[-1]
    sentence = next((s for s in re.split(r'[。！？\n]', chunk.body) if len(s) >= 8), chunk.body)
    sentence = sentence.strip()[:180]
    candidates = re.findall(r'[\u3400-\u9fff]{2,8}|[a-zA-Z0-9_]{2,}', sentence)
    word = label if label in sentence and len(label) < 18 else next(iter(candidates), sentence[:4])
    if not word or len(word) >= len(sentence):
        return '请回忆这段原文并写出开头的内容。', sentence[:4]
    return f'请补全原文中缺少的词语。\n{sentence.replace(word, "____")}', word


def local_digest(chunks: list[Chunk]) -> Digest:
    topics = []
    for c in chunks:
        labels = c.heading.split(' / ')
        question, blank = cloze(c)
        topics.append(Point(section=labels[-2][:100] if len(labels) > 1 else '学习要点',
                            title=labels[-1][:92], source=c.number,
                            question=question, reference=blank))
    summary = '。'.join(c.body.split('。')[0][:90] for c in chunks[:4])[:320].strip()
    return Digest.model_construct(summary=summary, topics=topics)


async def extract(chunks: list[Chunk]) -> Digest:
    # 分批覆盖整篇文档。每批给出局部摘要和带出处的考点，避免默默截断长文。
    summaries = []
    topics = []
    for start in range(0, len(chunks), 12):
        batch = chunks[start:start + 12]
        ids = {c.number for c in batch}

        def check(digest: Digest):
            if any(t.source not in ids for t in digest.topics):
                raise ValueError('每个 source 必须来自给出的原文编号。')

        digest = await model.structured(
            '你是中文学习教练。提炼本批资料的简明摘要，按主题组织关键考点。section 是章节，'
            'title 是具体考点名，source 为原文编号。为每个考点设计一个需要理解才能回答的短题，'
            'question 不泄露答案，reference 给出严谨的参考答案。仅依据原文。',
            {'chunks': [vars(c) for c in batch]}, Digest, check=check)
        summaries.append(digest.summary)
        topics.extend(digest.topics)
    return Digest.model_construct(summary='\n'.join(summaries), topics=topics)


async def prepare(title: str, markdown: str, *, example: bool = False) -> Material:
    heading, chunks = split_markdown(markdown)
    if len(chunks) > 120:
        raise ValueError('章节过多，请分成几份资料导入，每份最多 120 个片段。')
    digest = await extract(chunks) if config.MODEL and not example else local_digest(chunks)
    vectors = [] if example else await model.embed([c.heading + '\n' + c.body for c in chunks])
    return Material(title.strip() or heading or '未命名资料', markdown, chunks, digest, vectors)


def save(db, item: Material, *, example: bool = False, course_id: int | None = None) -> int:
    stamp = config.now().isoformat()
    mid = db.execute('''INSERT INTO materials(title,markdown,summary,example,created,opened,course_id)
                     VALUES(?,?,?,?,?,?,?)''', (item.title, item.markdown, item.digest.summary,
                                                example, stamp, stamp, course_id)).lastrowid
    save_sections(db, mid, item, stamp, 0)
    return mid


def append_section(db, mid: int, item: Material):
    """仅追加已经预览的章节。旧段落、考点编号与复习历史保持不变。"""
    row = db.execute('''SELECT length(markdown) AS size, (SELECT MAX(number) FROM chunks
                        WHERE material_id=m.id) AS offset FROM materials m WHERE id=?''', (mid,)).fetchone()
    if not row:
        raise ValueError('资料已经删除，请选择其他资料。')
    if row['size'] + len(item.markdown) + 2 > 80000 or row['offset'] + len(item.chunks) > 120:
        raise ValueError('补充后资料过长，请另存为新资料。')
    stamp = config.now().isoformat()
    db.execute('''UPDATE materials SET markdown=markdown || ?, summary=summary || ?, opened=?,
                  example=0 WHERE id=?''', ('\n\n' + item.markdown, '\n' + item.digest.summary, stamp, mid))
    save_sections(db, mid, item, stamp, row['offset'])


def save_sections(db, mid: int, item: Material, stamp: str, offset: int):
    for i, c in enumerate(item.chunks):
        vector = array('f', item.vectors[i]).tobytes() if item.vectors else None
        row = db.execute('''INSERT INTO chunks(material_id,number,heading,body,embedding_model,embedding)
            VALUES(?,?,?,?,?,?)''', (mid, offset + c.number, c.heading, c.body,
                                     config.EMBED_ID if vector else None, vector)).lastrowid
        db.execute('INSERT INTO fulltext(rowid,terms) VALUES(?,?)',
                   (row, ' '.join(terms(c.heading + ' ' + c.body))))
    for point in item.digest.topics:
        _, blank = cloze(item.chunks[point.source - 1])
        db.execute('''INSERT INTO topics(material_id,section,title,source,question,reference,blank,due)
            VALUES(?,?,?,?,?,?,?,?)''', (mid, point.section, point.title, offset + point.source,
             point.question, point.reference, blank, stamp[:10]))
    initialize_states(db, stamp, mid)
