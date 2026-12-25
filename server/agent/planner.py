"""复杂问题先选 1–4 个实际可执行的查阅步骤，再允许根据结果追加查询。"""
import json
from pydantic import Field

from .. import model
from .tools import Arguments, Registry
from .research import query_key


class Step(Arguments):
    name: str = Field(min_length=1, max_length=60)
    arguments: dict


class Plan(Arguments):
    steps: list[Step] = Field(max_length=4)


INSTRUCTION = """把最新 request 拆成最少的查阅步骤，最多四步。仅从 available 选择可用操作。
无需查阅就能回答时允许返回空步骤。每个步骤的 name 对应函数名，arguments 是符合 parameters 的对象。无需参数时用空对象。
按目标选择操作，比较薄弱处、到期复习或尚未测过的内容时优先查学习情况，解释资料时检索原文。
request 若包含 original 和 supplements，按顺序合并，以最后的补充为准，重新选择步骤。
previous 列出可直接复用的查阅。需要复用时沿用相同的名称和参数，不再需要的直接省略。
只在需要个性化线索时查 recall_learning。闲聊、通用知识和改写不查个人数据。
检索原文前根据最近对话补全追问里的指代，用独立查询保留专名、否定与限制条件。
不同检索步骤应覆盖不同的子问题。已选资料成绩用 get_progress，其他学习记录用 browse_study。
询问我的课程时用 list_courses，学习统计用 get_study_overview，其他资料原文用 search_workspace，历史对话用 search_study_history。
只查用户需要的信息，不要复制个人信息到查询。
不重复相同操作，不含写入动作、答案或思考过程。上下文不足时用最相关的关键词查找。"""


async def make_plan(context: dict, history: list[dict], registry: Registry):
    allowed = {book['id'] for book in context['materials']}

    def check(plan: Plan):
        seen = set()
        for step in plan.steps:
            tool = registry.tools.get(step.name)
            if not tool:
                raise ValueError('请选择 available 中的操作。')
            step.arguments = tool.inputs.model_validate(step.arguments).model_dump()
            if step.name == 'get_progress' and step.arguments['material_id'] not in allowed:
                raise ValueError('资料编号必须来自 materials。')
            key = (step.name, query_key(step.arguments['query']) if step.name == 'search_material'
                   else json.dumps(step.arguments, sort_keys=True))
            if not key[1] or key in seen:
                raise ValueError('请合并重复的步骤。')
            seen.add(key)

    return await model.structured(INSTRUCTION, {**context, 'available': registry.definitions()},
                                  Plan, history=history[-4:], check=check)


async def prepare(run, registry: Registry, context, history, restore, session, initial=None, *, reuse=False):
    """首轮执行计划。恢复时重建已读证据和编号，只继续剩余步骤。"""
    # 只有沿用的查阅时，说明插话后还未完成重新规划。普通的停止、继续不重复规划。
    if all(s['origin'] == 'previous' for s in run.steps):
        if run.guided and registry.tools:
            run.stage('正在调整学习步骤' if run.supplements else '正在安排学习步骤')
            completed = run.steps
            previous = [{'name': s['name'], 'arguments': s['arguments']} for s in completed]
            plan = await make_plan({**context, 'previous': previous}, history, registry)
            # 按新计划顺序重建，只复用仍有用的结果，避免上一方向的证据强迫本轮引用。
            run.steps = []
            for action in plan.steps:
                match = next((s for s in completed if s['name'] == action.name
                              and s['arguments'] == action.arguments), None)
                if match:
                    run.steps.append({**match, 'origin': 'plan'})
                else:
                    run.add(registry.tools[action.name], action.arguments, 'plan')
        elif reuse:
            # 只改变回答形式时，已完成的补查仍是同一轮证据，也要继续占用补查名额。
            run.steps = [s for s in run.steps if s['name'] == 'search_material']
            for i, step in enumerate(run.steps):
                step['origin'] = 'followup' if i else 'initial'
        elif initial and initial.mode != 'skip':
            ready = next((s for s in run.steps if s['name'] == 'search_material'
                          and query_key(s['arguments']['query']) == query_key(initial.query)), None)
            run.steps = []
            if ready:
                run.steps.append({**ready, 'origin': 'initial'})
            else:
                step = run.add(registry.tools['search_material'], {'query': initial.query}, 'initial')
                step['overview'] = initial.mode == 'overview'
        else:
            run.steps = []
        run.save()

    observations = []
    for step in run.steps:
        tool = registry.tools.get(step['name'])
        if not tool:
            raise model.ModelError('可用内容已变化，请重新发送。')
        args = tool.inputs.model_validate(step['arguments']).model_dump()
        if step['done'] and not step.get('ok', True):
            result = {'error': '上次查阅没有得到结果。'}
        elif step['done'] and step['name'] == 'search_material':
            session.accept(args['query'], extra=step['origin'] in ('followup', 'model'))
            result = {'sources': restore(step['refs'])}
        elif step['done'] and step['name'] == 'search_workspace':
            result = {'sources': restore(step['refs'], whole_space=True)}
        elif step['done']:
            # 练习情况可能在别处变化，重读当前记录，不将旧分数写入检查点。
            result = await tool.handler(**args)
        else:
            result = await run.perform(tool, args, step)
        if step['origin'] == 'initial':
            context['sources'] = result['sources']
        else:
            observations.append({'name': step['name'], 'arguments': args, 'result': result})
    if observations:
        context['observations'] = observations
    return sum(s['origin'] == 'model' for s in run.steps)
