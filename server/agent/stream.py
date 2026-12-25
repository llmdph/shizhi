"""把兼容接口的增量响应拼回一条 assistant 消息。浏览器只能看见 answer 的草稿。"""
import json
import re
from time import monotonic

from .runtime import MAX_CALLS, ModelError

ANSWER = re.compile(r'^\s*(?:```(?:json)?\s*)?\{\s*"answer"\s*:\s*"((?:[^"\\]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)')


def preview_answer(content: str):
    # 只识别对象的首字段。字段乱序、嵌套对象、推理和工具参数全部等待最终校验。
    match = ANSWER.match(content)
    if not match:
        return ''
    try:
        value = json.loads('"' + match[1] + '"')
        return value.encode('utf-8', 'ignore').decode('utf-8')[:12000]
    except ValueError:
        return ''


async def assemble(lines, preview):
    content = ''
    reasoning = ''
    calls = {}
    finished = False
    next_preview = 0
    size = 0
    async for line in lines:
        if not line.startswith('data:'):
            continue
        data = line[5:].strip()
        if data == '[DONE]':
            finished = True
            break
        if not data:
            continue
        size += len(data)
        if size > 12_000_000:
            raise ModelError('回答过长，请把问题拆成几部分。')
        event = json.loads(data)
        if 'error' in event:
            raise ModelError('回答中途断开，请稍后继续。')
        if not event.get('choices'):
            continue
        choice = event['choices'][0]
        if choice.get('finish_reason'):
            if choice['finish_reason'] not in ('stop', 'tool_calls'):
                raise ModelError('这次回答未完成，请缩短问题再试。')
            finished = True
        delta = choice.get('delta') or {}
        reasoning += delta.get('reasoning_content') or ''
        content += delta.get('content') or ''
        for part in delta.get('tool_calls') or []:
            index = part['index']
            if type(index) is not int or not 0 <= index < MAX_CALLS:
                raise ModelError('收到无法识别的操作，请重试。')
            call = calls.setdefault(index, {'type': 'function', 'id': '',
                                            'function': {'name': '', 'arguments': ''}})
            if part.get('type'):
                call['type'] = part['type']
            if part.get('extra_content'):
                call['extra_content'] = part['extra_content']
            call['id'] += part.get('id') or ''
            for key in ('name', 'arguments'):
                call['function'][key] += (part.get('function') or {}).get(key) or ''
        if len(content) + len(reasoning) > 160_000:
            raise ModelError('回答过长，请把问题拆成几部分。')
        if delta.get('content') and not calls and monotonic() >= next_preview:
            preview(preview_answer(content))
            next_preview = monotonic() + 0.08
    if not finished:
        raise ModelError('回答中途断开，请稍后继续。')
    message = {'role': 'assistant', 'content': content or None}
    if calls:
        message['tool_calls'] = [calls[key] for key in sorted(calls)]
        if reasoning:
            message['reasoning_content'] = reasoning
    elif content:
        preview(preview_answer(content))
    return message
