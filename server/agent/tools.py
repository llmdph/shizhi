"""每轮单独注册可读能力。声明、参数检查和真正执行使用同一份定义。"""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field


class Arguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class SearchInput(Arguments):
    query: str = Field(min_length=1, max_length=160)


class ProgressInput(Arguments):
    material_id: int = Field(gt=0)
    offset: int = Field(default=0, ge=0, le=80000)


@dataclass(frozen=True)
class ReadTool:
    name: str
    label: str
    description: str
    inputs: type[Arguments]
    handler: Callable[..., Awaitable[dict]]

    def definition(self):
        return {'type': 'function', 'function': {
            'name': self.name, 'description': self.description,
            'parameters': self.inputs.model_json_schema()}}


class Registry:
    """仅持有本轮的函数引用。模型无法自行指定模块、数据库或用户。"""

    def __init__(self):
        self.tools: dict[str, ReadTool] = {}

    def add(self, tool: ReadTool):
        if tool.name in self.tools:
            raise ValueError('工具名重复')
        self.tools[tool.name] = tool

    def definitions(self):
        return [tool.definition() for tool in self.tools.values()]

    def allow_search(self, search):
        async def lookup(query):
            return {'sources': await search(query)}

        self.add(ReadTool('search_material', '查找相关原文', '在当前资料和附件中检索原文，返回引用编号。',
                          SearchInput, lookup))
