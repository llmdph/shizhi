"""离线运行 python -B -m docs.eval_rag。--rerank 只把此文件中的合成示例交给配置的精排服务。"""
import argparse
import asyncio
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from server import config, materials, model, retrieval
from server.db import database, init_db

# 答案标注使用 (资料序号, 原文段号)，独立于数据库主键、模型得分和本轮引用号。
BOOKS = [
    ('缓存', [
        ('Redis 命令', 'Redis 通常在主线程执行命令，避免多线程并发修改共享数据。'),
        ('Redis 网络', 'Redis 的多线程 I/O 可以并行读取和写回网络数据，从而减少主线程的网络开销。'),
        ('缓存击穿', '热点键过期后，大量并发请求访问数据库，可以加互斥锁让一个请求重建缓存。'),
        ('缓存穿透', '反复查询根本不存在的键，可用布隆过滤器或短时缓存空结果。'),
        ('缓存雪崩', '许多键在同一时刻失效，可以给过期时间加随机偏移。'),
        ('过期策略', 'Redis 结合定期删除和惰性删除回收已经过期的键。'),
        ('持久化', 'RDB 按时间点保存快照，AOF 追加记录写操作，恢复时可以重放。'),
    ]),
    ('数据库与并发', [
        ('事务隔离', '脏读指事务读到了另一个事务尚未提交的修改。'),
        ('事务隔离', '不可重复读指同一事务两次读取同一行得到不同的值。'),
        ('事务隔离', '幻读指两次按同一条件查询，匹配的行集合发生变化。'),
        ('并发', '互斥锁只允许一个线程进入临界区。读写锁允许多个读者同时访问。'),
        ('并发', '死锁的必要条件是互斥、持有并等待、不可剥夺和循环等待。统一加锁顺序可以破坏循环等待。'),
        ('数据库日志', '预写日志要求修改数据页落盘前先持久化对应的日志记录。'),
        ('索引', '联合索引通常遵循最左前缀原则，跳过最左列可能影响查询效率。'),
    ]),
    ('模型训练', [
        ('深度学习', '机器学习包含深度学习。多层神经网络逐层提取特征。'),
        ('训练', '反向传播通过链式法则计算损失对参数的梯度。'),
        ('训练', '过拟合时训练误差很小，验证误差较大。可以尝试正则化或提前停止训练。'),
        ('训练', '学习率控制每次参数更新的步长，过大会导致损失震荡。'),
        ('检索', '向量余弦相似度计算两个向量夹角的余弦，数值越大表示方向越接近。'),
        ('检索', '倒数排名融合根据每路结果的名次累加分数，重排模型再逐对评估问题与候选原文。'),
    ]),
]
CASES = [
    ('Redis 为什么要引入多线程 I/O？', {(1, 2)}),
    ('Redis 是怎样回收过期键的？', {(1, 6)}),
    ('缓存穿透和击穿如何分别处理？', {(1, 3), (1, 4)}),
    ('大量缓存一起过期怎么避免？', {(1, 5)}),
    ('不存在的键一直被查询怎么办？', {(1, 4)}),
    ('RDB 和 AOF 的差异是什么？', {(1, 7)}),
    ('幻读和不可重复读有什么区别？', {(2, 2), (2, 3)}),
    ('怎样避免线程互相等待无法继续？', {(2, 5)}),
    ('读到了未提交的数据叫什么？', {(2, 1)}),
    ('可以同时让多个读者访问的锁是什么？', {(2, 4)}),
    ('如何用锁解决热点数据过期后的重建问题，锁本身有什么作用？', {(1, 3), (2, 4)}),
    ('机器学习和深度学习有什么关系？', {(3, 1)}),
    ('参数梯度为什么可以用链式法则计算？', {(3, 2)}),
    ('训练结果很好，验证效果差应该怎么办？', {(3, 3)}),
    ('更新步长太大有什么风险？', {(3, 4)}),
    ('检索里余弦相似度和融合排序分别依据什么？', {(3, 5), (3, 6)}),
]


def score(ranked, expected, k):
    top = ranked[:k]
    first = next((i for i, item in enumerate(top, 1) if item in expected), None)
    return (int(first is not None), len(expected.intersection(top)) / len(expected), 1 / first if first else 0.)


def report(name, rows, k):
    hit, recall, mrr = (statistics.mean(column) for column in zip(*rows))
    print(f'{name}   n={len(rows)}   Hit@{k}={hit:.1%}   Recall@{k}={recall:.1%}   MRR@{k}={mrr:.3f}')


async def evaluate(rerank=False, k=3):
    if rerank and not (config.RERANK_MODEL and config.RERANK_KEY and config.RERANK_URL):
        raise SystemExit('请先配置精排模型、地址和密钥。')
    with tempfile.TemporaryDirectory() as folder, patch.multiple(
            config, DB_PATH=Path(folder) / 'benchmark.db', SEED_EXAMPLES=False,
            MODEL='', MODEL_ID='', EMBED_MODEL='', EMBED_ID=''):
        init_db()
        books = {}
        for i, (title, sections) in enumerate(BOOKS, 1):
            markdown = '\n\n'.join(f'## {label}\n{body}' for label, body in sections)
            book = await materials.prepare(title, markdown)
            assert [p.body for p in book.chunks] == [body for _, body in sections]
            with database(write=True) as db:
                books[materials.save(db, book)] = i

        baseline, paired, refined, blended, elapsed = [], [], [], [], []
        failed = 0
        for query, expected in CASES:
            pool = retrieval.rank_sources(list(books), {}, query, [])
            ids = [(books[p.key], p.number) for p in pool]
            before = score(ids, expected, k)
            baseline.append(before)
            line = f'{query}  标注 {sorted(expected)}  RRF {ids[:k]}'
            if rerank:
                start = time.perf_counter()
                try:
                    order = (await model.rerank(query, [p.text for p in pool], min(k, len(pool)))
                             if len(pool) > 1 else list(range(len(pool))))
                except model.ModelError:
                    failed += 1
                    line += '  精排失败，跳过配对'
                else:
                    after = [ids[j] for j in order]
                    combined = [ids[j] for j in retrieval.blend_order(order, len(pool), k)]
                    line += f'  精排 {after}  混合 {combined}'
                    paired.append(before)
                    refined.append(score(after, expected, k))
                    blended.append(score(combined, expected, k))
                    elapsed.append(time.perf_counter() - start)
            print(line)
        report('全部 RRF', baseline, k)
        if rerank:
            print(f'精排失败 {failed}/{len(CASES)}')
            if not paired:
                raise SystemExit('没有成功配对的样本。')
            report('配对 RRF', paired, k)
            report('配对精排', refined, k)
            report('配对混合', blended, k)
            print(f'精排平均用时 {statistics.mean(elapsed):.2f} 秒')
        return baseline, refined


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerank', action='store_true', help='联网评测，可能产生费用')
    parser.add_argument('-k', type=int, choices=range(1, retrieval.POOL_LIMIT + 1), default=3)
    args = parser.parse_args()
    asyncio.run(evaluate(args.rerank, args.k))
