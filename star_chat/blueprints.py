"""内置架构编译器。预设只构造 DAG，不访问网络和会话。"""
import copy

from .common import require_int
from .prompts import DEBATE_CRITIC, DEBATE_REPLY, MERGE, REVISE, SYSTEM

PRESETS = {
    "n1": "N-1：多个独立回答，最后总结",
    "direct": "单模型：直接对话，适合快速问答",
    "layers": "多层集成：每层多个节点，逐层整合",
    "team": "多轮团队：成员互相参考并修订，最后总结",
    "plan": "拆解协作：先规划、并行完成子任务、再整合",
    "tree": "树状汇总：两两合并，逐级归纳",
    "refine": "迭代优化：作者与审稿人轮流打磨",
    "debate": "多轮辩论：提出观点、交叉质询、回应、裁决",
    "review": "审稿流程：起草、多人并行审查、作者修订",
    "branches": "分支审查：起草、多人并行专项审查、汇总",
    "chain": "串行工作流：多个角色依次处理",
    "custom": "自定义 DAG：使用配置中的 nodes 和 outputs",
}

PRESET_LIMITS = {
    "width": (1, 20),
    "layers": (1, 10),
    "rounds": (1, 20),
    "reviewers": (1, 20),
}


def make_node(
    node_id: str,
    role: str,
    stage: str,
    depends: list[str] | None = None,
    **extra,
) -> dict:
    node = {
        "id": node_id,
        "role": role,
        "stage": stage,
    }
    if depends:
        node["depends"] = list(depends)
    node.update(extra)
    return node


def generate_preset_nodes(settings: dict) -> tuple[list[dict], list[str]]:
    """根据 workflow 配置生成预设节点和最终输出节点。"""
    preset = settings.get("preset", "n1")
    width = settings.get("width", 3)
    layers = settings.get("layers", 3)
    rounds = settings.get("rounds", 2)
    reviewers = settings.get("reviewers", 3)
    chain_roles = settings.get(
        "chain_roles",
        ["member", "reviewer", "synthesizer"],
    )

    if preset not in PRESETS:
        raise ValueError(f"未知架构预设：{preset}")

    for name, value in (
        ("width", width),
        ("layers", layers),
        ("rounds", rounds),
        ("reviewers", reviewers),
    ):
        low, high = PRESET_LIMITS[name]
        require_int(value, name, low, high)

    if preset == "custom":
        raise ValueError("custom 预设直接使用配置中的 nodes 和 outputs。")

    nodes = []

    if preset == "direct":
        return [make_node("answer", "member", "直接回答")], ["answer"]

    if preset == "plan":
        nodes.append(make_node(
            "plan", "member", "拆解问题",
            prompt=f"请将用户问题拆分成 {width} 个可以并行完成的子任务，编号并说明交付物。"
        ))
        workers = []
        for index in range(1, width + 1):
            workers.append(f"work_{index}")
            nodes.append(make_node(
                workers[-1], "integrator", f"子任务 {index}", ["plan"],
                prompt=f"请独立完成下列计划的第 {index} 项，给出可直接用于总答案的成果。\n$previous"
            ))
        nodes.append(make_node("final", "synthesizer", "整合交付", workers))
        return nodes, ["final"]

    if preset == "tree":
        ids = [f"leaf_{i+1}" for i in range(width)]
        nodes.extend(make_node(i, "member", "独立回答") for i in ids)
        level = 0
        while len(ids) > 1:
            level += 1
            parents = []
            for i in range(0, len(ids), 2):
                pair = ids[i:i+2]
                if len(pair) == 1:
                    parents.extend(pair)
                    continue
                is_final = len(ids) == 2
                parent = "root" if is_final else f"merge_{level}_{i//2+1}"
                nodes.append(make_node(
                    parent, "synthesizer" if is_final else "integrator",
                    f"第 {level} 级归纳", pair, round=level
                ))
                parents.append(parent)
            ids = parents
        return nodes, ids

    if preset == "refine":
        prev = "draft"
        nodes.append(make_node(prev, "member", "起草"))
        for i in range(1, rounds+1):
            critic, revision = f"critic_{i}", f"revise_{i}"
            nodes.append(make_node(critic, "reviewer", f"审稿 {i}", [prev], round=i))
            nodes.append(make_node(revision, "reviser", f"修订 {i}", [prev, critic],
                                   own_from=prev, round=i))
            prev = revision
        return nodes, [prev]

    if preset == "n1":
        answer_ids = []
        for index in range(1, width + 1):
            node_id = f"answer_{index}"
            answer_ids.append(node_id)
            nodes.append(make_node(node_id, "member", "独立回答"))

        nodes.append(
            make_node("final", "synthesizer", "最终总结", answer_ids)
        )
        return nodes, ["final"]

    if preset == "layers":
        prior_ids = []

        for layer in range(1, layers + 1):
            current_ids = []

            for index in range(1, width + 1):
                node_id = f"layer_{layer}_{index}"
                current_ids.append(node_id)

                if layer == 1:
                    nodes.append(
                        make_node(node_id, "member", f"第 {layer} 层")
                    )
                else:
                    nodes.append(
                        make_node(
                            node_id,
                            "integrator",
                            f"第 {layer} 层整合",
                            prior_ids,
                            round=layer,
                        )
                    )

            prior_ids = current_ids

        nodes.append(
            make_node("final", "synthesizer", "最终总结", prior_ids)
        )
        return nodes, ["final"]

    if preset == "team":
        prior_ids = []

        for index in range(1, width + 1):
            node_id = f"round_0_member_{index}"
            prior_ids.append(node_id)
            nodes.append(make_node(node_id, "member", "初始回答"))

        for round_number in range(1, rounds + 1):
            current_ids = []

            for index in range(1, width + 1):
                node_id = f"round_{round_number}_member_{index}"
                own_from = f"round_{round_number - 1}_member_{index}"
                current_ids.append(node_id)
                nodes.append(
                    make_node(
                        node_id,
                        "reviser",
                        f"团队第 {round_number} 轮修订",
                        prior_ids,
                        own_from=own_from,
                        round=round_number,
                    )
                )

            prior_ids = current_ids

        nodes.append(
            make_node("final", "synthesizer", "最终总结", prior_ids)
        )
        return nodes, ["final"]

    if preset == "debate":
        prior_ids = []

        for index in range(1, width + 1):
            node_id = f"position_{index}"
            prior_ids.append(node_id)
            nodes.append(make_node(node_id, "member", "初始立场"))

        for round_number in range(1, rounds + 1):
            critic_ids = []

            for index in range(1, width + 1):
                critic_id = f"challenge_{round_number}_{index}"
                critic_ids.append(critic_id)
                nodes.append(
                    make_node(
                        critic_id,
                        "debate_critic",
                        f"第 {round_number} 轮质询",
                        prior_ids,
                        round=round_number,
                    )
                )

            response_ids = []

            for index in range(1, width + 1):
                response_id = f"response_{round_number}_{index}"
                own_from = (
                    f"position_{index}"
                    if round_number == 1
                    else f"response_{round_number - 1}_{index}"
                )
                response_ids.append(response_id)
                nodes.append(
                    make_node(
                        response_id,
                        "debate_replier",
                        f"第 {round_number} 轮回应",
                        critic_ids + [own_from],
                        own_from=own_from,
                        round=round_number,
                    )
                )

            prior_ids = response_ids

        nodes.append(
            make_node("verdict", "synthesizer", "最终裁决", prior_ids)
        )
        return nodes, ["verdict"]

    if preset == "review":
        nodes.append(make_node("draft", "member", "初稿"))

        reviewer_ids = []
        for index in range(1, reviewers + 1):
            node_id = f"review_{index}"
            reviewer_ids.append(node_id)
            nodes.append(
                make_node(node_id, "reviewer", "并行审稿", ["draft"])
            )

        nodes.append(
            make_node(
                "revision",
                "reviser",
                "作者修订",
                ["draft"] + reviewer_ids,
                own_from="draft",
                round=1,
            )
        )
        nodes.append(
            make_node("final", "synthesizer", "最终交付", ["revision"])
        )
        return nodes, ["final"]

    if preset == "branches":
        nodes.append(make_node("draft", "member", "初稿"))

        reviewer_ids = []
        for index in range(1, reviewers + 1):
            node_id = f"branch_{index}"
            reviewer_ids.append(node_id)
            nodes.append(
                make_node(node_id, "reviewer", "专项审查", ["draft"])
            )

        nodes.append(
            make_node(
                "final",
                "synthesizer",
                "汇总交付",
                ["draft"] + reviewer_ids,
            )
        )
        return nodes, ["final"]

    if preset == "chain":
        if (
            not isinstance(chain_roles, list)
            or not chain_roles
            or len(chain_roles) > 20
            or not all(isinstance(role, str) for role in chain_roles)
        ):
            raise ValueError("chain_roles 必须是 1～20 个角色名称组成的数组。")

        previous_id = None
        for index, role_name in enumerate(chain_roles, 1):
            node_id = f"step_{index}"
            dependencies = [previous_id] if previous_id else None
            nodes.append(
                make_node(
                    node_id,
                    role_name,
                    f"串行步骤 {index}",
                    dependencies,
                )
            )
            previous_id = node_id

        return nodes, [previous_id]

    raise ValueError(f"暂不支持预设：{preset}")


def apply_node_overrides(nodes: list[dict], settings: dict) -> list[dict]:
    """将配置中的节点覆盖应用到生成结果，保留结构性依赖。"""
    overrides = settings.get("node_overrides", {})
    if not isinstance(overrides, dict):
        raise ValueError("workflow.node_overrides 必须是对象。")

    allowed = {
        "role",
        "provider",
        "model",
        "system",
        "prompt",
        "skills",
        "params",
        "response_options",
        "stage",
    }

    result = []
    for original in nodes:
        node = copy.deepcopy(original)
        override = overrides.get(node["id"], {})

        if not isinstance(override, dict):
            raise ValueError(f"节点 {node['id']} 的覆盖设置必须是对象。")

        unknown = set(override) - allowed
        if unknown:
            raise ValueError(
                f"节点 {node['id']} 的覆盖字段不支持："
                + ", ".join(sorted(unknown))
            )

        node.update(override)
        result.append(node)

    return result


def ensure_default_roles(data: dict) -> None:
    """为新预设补充通用角色，保留用户已有角色设置。"""
    roles = data.setdefault("roles", {})
    if not isinstance(roles, dict):
        raise ValueError("roles 必须是对象。")

    base = roles.get("member", {})
    base_provider = base.get("provider", next(iter(data.get("providers", {})), "openai"))
    base_model = base.get("model", "gpt-4o-mini")

    for role_name, prompt in (
        ("integrator", MERGE),
        ("reviser", REVISE),
        ("debate_critic", DEBATE_CRITIC),
        ("debate_replier", DEBATE_REPLY),
    ):
        if role_name not in roles:
            roles[role_name] = {
                "provider": base_provider,
                "model": base_model,
                "system": SYSTEM,
                "prompt": prompt,
                "params": {},
                "skills": [],
            }


def materialize_workflow(data: dict) -> dict:
    """根据 preset 生成 nodes；custom 模式保留手工 DAG。"""
    workflow_settings = data.get("workflow")

    # 兼容没有 workflow 字段的旧版配置，按自定义 DAG 读取。
    if workflow_settings is None:
        data["workflow"] = {"preset": "custom"}
        return data

    if not isinstance(workflow_settings, dict):
        raise ValueError("workflow 必须是 JSON 对象。")

    preset = workflow_settings.get("preset", "n1")
    if preset not in PRESETS:
        raise ValueError(f"未知架构预设：{preset}")

    if preset == "custom":
        return data

    ensure_default_roles(data)
    nodes, outputs = generate_preset_nodes(workflow_settings)
    data["nodes"] = apply_node_overrides(nodes, workflow_settings)
    data["outputs"] = outputs
    return data
