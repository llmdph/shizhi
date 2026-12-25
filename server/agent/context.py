"""控制学习对话的输入量。只回看本会话，练习排序只使用已关联考点。"""
import json

from .. import config, retrieval
from ..db import database


def history_budget(context):
    # 保留本轮问题、约定和已查证内容。字数是粗估，超过目标时先让较早的原话退出。
    size = len(json.dumps(context, ensure_ascii=False))
    return max(2000, min(12000, 24000 - size))


def compact_sources(context):
    """同一个段落可能被多步选中，只在首次出现时携带全文，后续保留本轮编号。"""
    seen = set()
    for result in [context, *(step['result'] for step in context.get('observations', []))]:
        for index, source in enumerate(result.get('sources', [])):
            ref = source['ref']
            if ref in seen:
                result['sources'][index] = {'ref': ref}
            seen.add(ref)


def recall(cid: int, query: str):
    """按关键词找回较早的原话。绝不跨对话读取消息或把回答当成原文引用。"""
    words = set(retrieval.terms(query)[:80])
    with database() as db:
        rows = db.execute("""SELECT role,substr(content,1,3000) AS content FROM chat_messages
            WHERE conversation_id=? ORDER BY id DESC LIMIT 180 OFFSET 12""", (cid,)).fetchall()
    hits = []
    for row in rows:
        if row['role'] not in ('user', 'assistant'):
            continue
        text = row['content']
        matched = words.intersection(retrieval.terms(text))
        score = sum(len(word) ** 2 for word in matched)
        if score:
            start = max(0, text.casefold().find(max(matched, key=lambda w: (len(w), w))) - 160)
            hits.append((score, {'role': row['role'], 'content': text[start:start + 600]}))
    hits.sort(key=lambda hit: -hit[0])
    return {'matches': [item for _, item in hits[:4]]}


def priorities(progress, today):
    # TODO(agent-learning): 用复习事件回放比较按到期日和按预估遗忘风险排序。
    def order(item):
        score = item['last_score']
        reviewed = score is not None or item.get('last_pass') is not None
        if score is not None and score < config.PASS_SCORE:
            group = 0
        elif reviewed and item['due'] <= today:
            group = 1
        elif not reviewed:
            group = 2
        else:
            group = 3
        return group, item['due'], item['id']

    rows = [{**t, 'material_id': mid} for mid, topics in progress.items() for t in topics]
    labels = ['最近未达标', '已到复习日', '还没测过', '尚未到期']
    return [{**t, 'reason': labels[order(t)[0]]} for t in sorted(rows, key=order)[:8]]
