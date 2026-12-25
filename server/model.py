"""兼容接口的薄客户端。模型网络边界可在离线重放时替换。"""
import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx
from pydantic import BaseModel

from . import config
from .agent.runtime import ModelError, prompt, run_loop
from .agent.stream import assemble
from .agent.tools import Registry


async def request(url: str, key: str, payload: dict) -> dict:
    headers = {'Authorization': f'Bearer {key}'} if key else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(100, connect=10)) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise ModelError(f'模型服务返回 {status}，请检查模型名称、权限和服务额度。') from exc
    except (httpx.RequestError, ValueError) as exc:
        raise ModelError('暂时无法连接模型服务，请检查网络和服务地址。') from exc


async def chat(messages: list[dict], tools: list[dict]) -> dict:
    if not config.MODEL:
        raise ModelError('这次练习需要 AI 评分，请先连接模型服务。')
    payload = {'model': config.MODEL, 'messages': messages, 'stream': False}
    if tools:
        payload['tools'] = tools
    data = await request(f'{config.BASE_URL}/chat/completions', config.API_KEY, payload)
    try:
        message = data['choices'][0]['message']
        if not isinstance(message, dict) or message.get('role') != 'assistant':
            raise ValueError
        return message
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ModelError('模型没有返回可用的回答，请重新尝试。') from exc


async def embed(texts: list[str]) -> list[list[float]]:
    if not config.EMBED_MODEL:
        return []
    vectors = []
    dimension = None
    for offset in range(0, len(texts), 16):
        batch = texts[offset:offset + 16]
        data = await request(f'{config.EMBED_URL}/embeddings', config.EMBED_KEY,
                             {'model': config.EMBED_MODEL, 'input': batch})
        try:
            rows = sorted(data['data'], key=lambda r: r['index'])
            if [r['index'] for r in rows] != list(range(len(batch))):
                raise ValueError
            for row in rows:
                vector = [float(x) for x in row['embedding']]
                if not vector or not all(math.isfinite(x) and abs(x) < 1e20 for x in vector):
                    raise ValueError
                if dimension is not None and len(vector) != dimension:
                    raise ValueError
                dimension = len(vector)
                vectors.append(vector)
        except (TypeError, KeyError, ValueError, OverflowError) as exc:
            raise ModelError('向量服务返回的数据不完整，请检查所选模型。') from exc
    return vectors


async def embed_query(query: str) -> list[float]:
    """Embed a search query using the instruction format supported by Qwen3-Embedding."""
    text = f'Instruct: {config.EMBED_QUERY_INSTRUCTION}\nQuery: {query}'
    return (await embed([text]))[0]


RERANK_TIMEOUT = 8.0


async def rerank(query: str, documents: list[str], top_n: int) -> list[int]:
    """仅接受本次请求内的索引。忽略供应商回传的正文，引用始终指向本地原文。"""
    payload = {'model': config.RERANK_MODEL, 'query': query, 'documents': documents, 'top_n': top_n}
    try:
        async with asyncio.timeout(RERANK_TIMEOUT):
            data = await request(f'{config.RERANK_URL}/rerank', config.RERANK_KEY, payload)
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, OSError, RecursionError) as exc:
        raise ModelError('暂时无法连接排序服务。') from exc

    try:
        rows = data['results']
        if not isinstance(rows, list) or len(rows) != top_n:
            raise ValueError
        scores = {}
        for row in rows:
            index, score = row['index'], row['relevance_score']
            if type(index) is not int or not 0 <= index < len(documents) or index in scores:
                raise ValueError
            if type(score) not in (int, float) or not math.isfinite(score):
                raise ValueError
            scores[index] = score
        return sorted(scores, key=lambda i: (-scores[i], i))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ModelError('排序服务返回的数据不完整。') from exc


async def stream_chat(messages: list[dict], tools: list[dict], preview) -> dict:
    headers = {'Authorization': f'Bearer {config.API_KEY}'} if config.API_KEY else {}
    payload = {'model': config.MODEL, 'messages': messages, 'stream': True}
    if tools:
        payload['tools'] = tools
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(100, connect=10)) as client:
            async with client.stream('POST', f'{config.BASE_URL}/chat/completions',
                                     headers=headers, json=payload) as response:
                response.raise_for_status()
                # 有的兼容网关忽略 stream，直接返回完整对象。避免重发请求和重复计费。
                if 'application/json' in response.headers.get('content-type', ''):
                    data = json.loads(await response.aread())
                    message = data['choices'][0]['message']
                    if not isinstance(message, dict) or message.get('role') != 'assistant':
                        raise ValueError
                    return message
                return await assemble(response.aiter_lines(), preview)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            raise ModelError('对话服务正忙，请稍后继续。') from exc
        raise ModelError('对话服务暂时不可用，请稍后再试。') from exc
    except (httpx.RequestError, KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise ModelError('暂时无法读取回答，请稍后继续。') from exc


T = TypeVar('T', bound=BaseModel)
Search = Callable[[str], Awaitable[list[dict]]]


async def structured(instruction: str, context: dict, schema: type[T], *,
                     search: Search | None = None, registry: Registry | None = None,
                     history: list[dict] | None = None, check: Callable[[T], None] | None = None,
                     run=None, calls_used=0) -> T:
    registry = registry or Registry()
    if search:
        registry.allow_search(search)
    messages = prompt(instruction, context, schema, history)

    async def stream(messages, tools):
        return await stream_chat(messages, tools, run.preview)

    return await run_loop(messages, schema, complete=stream if run else chat, registry=registry,
                          check=check, run=run, calls_used=calls_used)
