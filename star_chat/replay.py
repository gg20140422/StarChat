"""Plan a branch from a stored turn. Never accept cached answers from a client."""
import copy
import hashlib
import json
import time
from dataclasses import dataclass

from .attachments import recipients
from .config import Workflow
from .engine import request_limit
from .workspace import Conflict


def usable(result):
    return (result.get("status") == "ok" and isinstance(result.get("answer"), str)
            and bool(result["answer"].strip()))


def carried(result):
    # A copied node incurs no time or attempts in the new run. Keep the
    # actual provider/model that generated the text, even after a model edit.
    return {k: v for k, v in result.items() if k not in ("started_at", "finished_at", "usage", "file_count")} | {
        "attempts": 0, "reused": True}


def adopt(db, owner, cid, turn, node):
    source = db.turn(owner, cid, turn)
    trace = source["trace"]
    nodes = trace.get("nodes", {})
    if node not in nodes or not usable(nodes[node]):
        raise ValueError("只能采纳已完成且有正文的节点。")
    now = time.time()
    adopted = dict(question=source["question"], answer=nodes[node]["answer"],
                   preset=trace["preset"], outputs=[node], started_at=now, finished_at=now,
                   workflow_outputs=trace.get("workflow_outputs", trace["outputs"]),
                   action={"kind": "adopt", "node": node},
                   nodes={i: carried(n) for i, n in nodes.items()})
    if trace.get("attachments"):
        adopted.update(attachments=trace["attachments"], file_scope=trace.get("file_scope", "all"))
    return db.branch_before(owner, cid, turn, source["question"], kind="adopt", node=node,
                            adopted=adopted)


@dataclass
class Rerun:
    workflow: Workflow
    question: str
    action: dict
    reused: dict
    report: dict
    file_ids: list[str]
    file_scope: str


def prepare(workflow, source, node="", provider="", model="", instruction=""):
    """Invalidate every descendant of a new or incomplete result, even in unordered DAGs."""
    trace = source["trace"]
    old = trace.get("nodes")
    if not old:
        raise ValueError("本轮没有节点轨迹，无法局部重跑。请在新对话中重新生成。")
    if node and node not in old:
        raise ValueError("本轮没有节点 " + node + "。")
    if (old.keys() != workflow.nodes.keys()
            or trace.get("workflow_outputs", trace.get("outputs")) != workflow.data["outputs"]
            or any(old[i].get("depends", []) != n.get("depends", [])
                   or old[i].get("role") != n["role"]
                   or ("own_from" in old[i] and old[i]["own_from"] != n.get("own_from"))
                   for i, n in workflow.nodes.items())):
        raise Conflict("当前架构与原轮的节点、角色、连线或输出不一致。请恢复原架构，或在新对话中重新生成。")

    instruction = instruction.strip()
    if not node and (provider or model or instruction):
        raise ValueError("请先指定要调整的节点。")
    if len(instruction) > 6000:
        raise ValueError("补充要求不能超过 6000 字符。")
    if provider or model:
        if provider not in workflow.data["providers"] or not model.strip():
            raise ValueError("请指定有效的连接和模型。")
        # Keep the live workflow and the saved configuration untouched.
        workflow = copy.deepcopy(workflow)
        workflow.nodes[node].update(provider=provider, model=model)
        workflow.validate_role(workflow.resolve_role(workflow.nodes[node]))

    children = {i: [] for i in workflow.nodes}
    for i, n in workflow.nodes.items():
        for dep in n.get("depends", []):
            children[dep].append(i)
    reasons = {i: "unfinished" for i, result in old.items() if not usable(result)}
    if node:
        reasons[node] = "selected"
    if not reasons:
        raise ValueError("本轮已全部完成，请选择要重跑的节点。")
    pending = list(reasons)
    while pending:
        for child in children[pending.pop()]:
            if child not in reasons:
                reasons[child] = "downstream"
                pending.append(child)

    reused = {}
    run = []
    requests = maximum = 0
    for i, n in workflow.nodes.items():
        if i not in reasons:
            reused[i] = carried(old[i])
            continue
        role = workflow.resolve_role(n)
        p = workflow.data["providers"][role["provider"]]
        limit = request_limit(workflow, p)
        requests += int(limit > 0)
        maximum += limit
        run.append(dict(node=i, provider=role["provider"], model=role["model"],
                        reason=reasons[i], max_requests=limit))

    action = dict(kind="rerun" if node else "retry", node=node)
    if instruction:
        action["instruction"] = instruction
    # Bind the local preview to this exact operation, including hot-edited
    # skill text. The user's optional plain text can be typed after preview.
    metadata = trace.get("attachments", [])
    file_ids = [item["id"] for item in metadata]
    scope = trace.get("file_scope", "all")
    targets = recipients(workflow, metadata, scope, reused)
    snapshot = [source["chat"], source["id"], node, provider, model,
                workflow.data, workflow.skills.cache, file_ids, scope]
    tag = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    report = dict(run=run, reuse=list(reused), requests=requests, max_requests=maximum, tag=tag)
    if file_ids:
        report["file_targets"] = targets
    return Rerun(workflow, source["question"], action, reused, report, file_ids, scope)


def start_branch(db, owner, cid, turn, plan, tag):
    if plan.report["tag"] != tag:
        raise Conflict("配置、技能或重跑范围已变化，请刷新预览后再确认。")
    return db.branch_before(owner, cid, turn, plan.question,
                            kind=plan.action["kind"], node=plan.action["node"])
