"""Model-assisted editing in a small declarative workflow language. Nothing is evaluated."""
import copy
import difflib
import json
import re

from .blueprints import PRESETS, PRESET_LIMITS, apply_node_overrides
from .common import dumps
from .engine import inspect_workflow
from .providers import complete

SYSTEM = """你是 Star Chat 架构设计助手。仅返回一个 JSON 对象。不要执行任何代码。
支持以下可选字段，只返回需要改变的部分：
workflow: {preset, width, layers, rounds, reviewers, chain_roles, node_overrides}，浅合并。
roles: {已有角色名: {system, prompt, provider, model}}，按角色合并。
runtime: {concurrency, timeout, retries, history_turns, context_mode, failure_policy}，浅合并。
如果用户要求自由连接，指定 workflow.preset 为 custom，并提供完整 nodes 和 outputs。
每个 node 必须有唯一英文 id、已有 role、stage、depends(节点 ID 数组)，可指定 system、prompt、provider、model、own_from（直接依赖）。
使用 workflow.node_overrides 按实际 id 改写节点的 role、stage、system、prompt、provider、model。自定义架构也支持这种局部修改。
只修改最终提示词时，直接改写 outputs 中指定的节点。只修改某个节点时不要改写该角色的默认值。
模板只允许 $question $previous $own $peers $stage $node $role $round，美元字面量用 $$。
整合节点提示词应引用 $previous，修订应引用 $own 和 $peers。用户问题会自动附带。
严禁返回密钥、连接地址、脚本、命令或解释。"""


def local_patch(text):
    """Small explicitly labelled offline shortcuts, not a pretend LLM."""
    result = {}
    settings = {}
    node = re.search(r"节点\s*([A-Za-z0-9_-]+)\s*的?\s*(系统|任务)?提示词\s*"
                     r"(?:修改为|改为|设为|换成|[：:])\s*[：:]?\s*(.+)", text, re.S)
    prompt = re.search(r"(?:总结|汇总|最终)(?:节点)?(?:的)?(?:任务)?提示词\s*(?:修改为|改为|设为)?\s*[：:]?\s*(.+)", text, re.S)
    if node and (not prompt or node.start() < prompt.start()):
        field = "system" if node[2] == "系统" else "prompt"
        if not node[3].strip():
            raise ValueError("新的提示词不能为空。")
        settings["node_overrides"] = {node[1]: {field: node[3].strip()}}
        text = text[:node.start()]
    elif prompt:
        content = prompt[1].strip()
        if content:
            if "$previous" not in content and "${previous}" not in content:
                content += "\n$previous"
            result["roles"] = {"synthesizer": {"prompt": content}}
        text = text[:prompt.start()]
    for key, pattern in [
        ("n1", "N-1|并行回答"), ("team", "团队|互评"), ("debate", "辩论"),
        ("layers", "多层|层集成|N的N次方|N\\^N"), ("refine", "迭代"), ("tree", "树状"),
        ("plan", "拆解"), ("branches", "分支"), ("review", "审稿"), ("direct", "单模型"),
    ]:
        if re.search(pattern, text, re.I):
            settings["preset"] = key
            break
    digits = str.maketrans("一二三四五六七八九两零", "12345678920")
    text_num = re.sub(r"(\d?)十(\d?)", lambda m: (m[1] or "1")+(m[2] or "0"),
                      text.translate(digits))
    for k, pattern in [("width", r"(\d+)\s*(?:人|位|个模型|个成员|路)"),
                       ("rounds", r"(\d+)\s*轮"), ("layers", r"(\d+)\s*层"),
                       ("reviewers", r"(\d+)\s*名审稿")]:
        match = re.search(pattern, text_num)
        if match:
            settings[k] = int(match[1])
            if k == "layers":
                settings["preset"] = "layers"
    parallel = re.search(r"并发(?:数)?(?:为|改为|设为)?\s*(\d+)", text_num)
    if parallel:
        result["runtime"] = {"concurrency": int(parallel[1])}
    if settings:
        result["workflow"] = settings
    if not result:
        raise ValueError("本地规则暂不理解这条指令。试试“改成 3 人团队，讨论 2 轮”，或选择真实模型。")
    return result


def combine(data, changes):
    if not isinstance(changes, dict) or set(changes) - {"workflow", "roles", "nodes", "outputs", "runtime"}:
        raise ValueError("提案只能修改架构、提示词和运行参数。")
    out = copy.deepcopy(data)
    wf = out["workflow"]
    patch = changes.get("workflow", {})
    if set(patch) - {"preset", "width", "layers", "rounds", "reviewers", "chain_roles", "node_overrides"}:
        raise ValueError("提案包含未知架构参数。")
    target = patch.get("preset", wf["preset"])
    if target != wf["preset"]:
        wf["node_overrides"] = {}
        if target != "custom":
            out.pop("positions", None)
    for k, v in patch.items():
        if k == "node_overrides":
            if target == "custom":
                continue
            for node_id, fields in v.items():
                wf.setdefault(k, {}).setdefault(node_id, {}).update(fields)
        else:
            wf[k] = v
    for role, fields in changes.get("roles", {}).items():
        if role not in out["roles"] or set(fields) - {"prompt", "system", "provider", "model"}:
            raise ValueError("提案指定了未知角色或角色字段。")
        out["roles"][role].update(fields)
    runtime = changes.get("runtime", {})
    if set(runtime) - {"concurrency", "timeout", "retries", "history_turns", "context_mode", "failure_policy"}:
        raise ValueError("运行参数不支持。")
    out.setdefault("runtime", {}).update(runtime)
    for field in ("nodes", "outputs"):
        if field in changes:
            if wf["preset"] != "custom":
                raise ValueError("仅自定义架构支持直接写入节点。")
            out[field] = changes[field]
    if target == "custom" and "node_overrides" in patch:
        out["nodes"] = apply_node_overrides(out["nodes"], patch)
    return out


async def propose(space, data, request, provider, model):
    wf = space.validate(data)
    data = wf.data
    p = data["providers"].get(provider)
    if not p or not model:
        raise ValueError("请选择可用的设计模型。")
    offline = p.get("kind") == "demo"
    if offline:
        patch = local_patch(request)
        # "最终提示词" is scoped to the new graph's actual outputs, even for
        # a custom DAG or a final node with an existing prompt override.
        if "roles" in patch:
            final = patch.pop("roles")["synthesizer"]
            graph = space.validate(combine(data, patch))
            patch.setdefault("workflow", {})["node_overrides"] = {
                key: final.copy() for key in graph.data["outputs"]
            }
    else:
        payload = {k: data[k] for k in ("workflow", "nodes", "outputs", "roles", "runtime") if k in data}
        payload["models"] = {name: item.get("models", []) for name, item in data["providers"].items()}
        payload.update(presets=PRESETS, limits=PRESET_LIMITS, request=request)
        text = await complete(p, {"model": model}, [
            {"role": "system", "content": SYSTEM}, {"role": "user", "content": dumps(payload)},
        ], wf.runtime["timeout"], key=space.key(provider, p)[0])
        try:
            patch = json.loads(re.sub(r"^" + chr(96)*3 + r"(?:json)?\s*|\s*" + chr(96)*3 + "$",
                                      "", text.strip(), flags=re.I))
        except ValueError:
            raise ValueError("设计模型没有返回合法 JSON，请重试或换一个模型。") from None
    try:
        validated = space.validate(combine(data, patch))
        unknown = set(patch.get("workflow", {}).get("node_overrides", {})) - validated.nodes.keys()
        if unknown:
            raise ValueError("提案引用了不存在的节点：" + "、".join(sorted(unknown)))
        new = validated.data
    except (TypeError, KeyError, AttributeError):
        raise ValueError("模型提案格式错误，未更改配置。") from None
    if new == data:
        raise ValueError("提案与当前配置相同。")
    diff = "\n".join(difflib.unified_diff(dumps(data).splitlines(), dumps(new).splitlines(),
                                          fromfile="当前", tofile="建议", lineterm="", n=2))
    return {"config": new, "diff": diff, "offline": offline, "check": inspect_workflow(validated)}

