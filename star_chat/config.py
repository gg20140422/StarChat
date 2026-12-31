import copy
import re
from pathlib import Path

from .blueprints import materialize_workflow
from .common import check_template, read_json, require_int, valid_url
from .prompts import (CRITIC, DEBATE_CRITIC, DEBATE_REPLY, FINAL, INITIAL,
                      MEMORY_SYSTEM, MERGE, REVISE, SYSTEM)


class SkillStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.cache = {}

    def names(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(
            path.stem
            for path in self.root.glob("*.md")
            if re.fullmatch(r"[A-Za-z0-9_-]+", path.stem)
        )

    def load(self, name: str) -> str:
        if name in self.cache:
            return self.cache[name]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(f"非法 Skill 名称：{name}")

        path = (self.root / f"{name}.md").resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Skill 不能位于 skills 目录之外。")
        if not path.is_file():
            raise ValueError(f"Skill 不存在：{name}")
        if path.stat().st_size > 64 * 1024:
            raise ValueError(f"Skill 超过 64 KiB：{name}")

        self.cache[name] = path.read_text(encoding="utf-8-sig")
        return self.cache[name]


DEFAULT_RUNTIME = {
    "concurrency": 4, "timeout": 120, "retries": 1,
    "history_turns": 6, "context_mode": "memory",
    "failure_policy": "abort", "show_intermediate": False,
}


def default_config() -> dict:
    prompts = {
        "member": INITIAL, "reviewer": CRITIC, "integrator": MERGE,
        "reviser": REVISE, "debate_critic": DEBATE_CRITIC,
        "debate_replier": DEBATE_REPLY, "synthesizer": FINAL,
        "memory": "$question",
    }
    config = {
        "version": 1,
        "skills_dir": "skills",
        "runtime": DEFAULT_RUNTIME.copy(),
        "providers": {"demo": {"kind": "demo", "label": "本地演示", "models": ["Star Demo"]}},
        "roles": {
            name: dict(provider="demo", model="Star Demo", prompt=prompt,
                       system=MEMORY_SYSTEM if name == "memory" else SYSTEM, params={}, skills=[])
            for name, prompt in prompts.items()
        },
        "memory_role": "memory",
        "workflow": {
            "preset": "n1", "width": 3, "layers": 3, "rounds": 2, "reviewers": 3,
            "chain_roles": ["member", "reviewer", "synthesizer"], "node_overrides": {},
        },
    }
    return materialize_workflow(config)


def validate_provider(name, provider):
    if not isinstance(provider, dict) or not re.fullmatch(r"[\w.-]{1,80}", name) or name in {"__proto__", "constructor", "prototype"}:
        raise ValueError(f"连接标识无效：{name}")
    if set(provider) - {"kind", "label", "url", "allow_http", "key_env", "models", "stream", "timeout", "retries", "concurrency"}:
        raise ValueError(f"连接 {name} 有未知字段，密钥请通过独立输入框或环境变量配置。")
    kind = provider.get("kind", "openai")
    if kind not in {"demo", "openai", "responses", "anthropic", "ollama"}:
        raise ValueError("不支持的连接协议")
    if kind != "demo":
        url = provider.get("url")
        if not isinstance(url, str) or not valid_url(url) or "\\" in url:
            raise ValueError(f"连接 {name} 请填有效的 API 基础地址，不含 /chat/completions。")
        if url.rstrip("/").endswith("/responses") and kind != "responses":
            raise ValueError(f"连接 {name} 请将接口协议切换为 OpenAI Responses。")
        if url.lower().startswith("http://") and provider.get("allow_http") is not True:
            raise ValueError(f"{name} 使用明文 HTTP，请先确认允许。")
    if not isinstance(provider.get("key_env", ""), str) or not re.fullmatch(r"(?:[a-zA-Z_]\w*)?", provider.get("key_env", "")):
        raise ValueError("key_env 必须是环境变量名。")
    for k in ("stream", "allow_http"):
        if k in provider and type(provider[k]) is not bool:
            raise ValueError(f"{k} 必须是布尔值。")
    models = provider.get("models", [])
    if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
        raise ValueError("models 必须是模型名称数组。")
    if not isinstance(provider.get("label", ""), str):
        raise ValueError("连接名称无效")
    for k, lo, hi in (("timeout", 1, 3600), ("concurrency", 1, 32), ("retries", 0, 5)):
        if k in provider:
            require_int(provider[k], k, lo, hi)


class Workflow:
    def __init__(self, path: Path, data=None, *, managed=True):
        self.path = path.resolve()
        loaded = read_json(self.path) if data is None else copy.deepcopy(data)

        if not isinstance(loaded, dict):
            raise ValueError("配置根对象必须是 JSON 对象。")

        self.data = materialize_workflow(loaded)

        self.runtime = {**DEFAULT_RUNTIME, "retries": 0}
        runtime = self.data.get("runtime", {})
        if not isinstance(runtime, dict):
            raise ValueError("runtime 必须是 JSON 对象。")
        self.runtime.update(runtime)
        self.data["runtime"] = self.runtime
        self.data["workflow"].setdefault("preset", "n1")

        skills_dir = self.data.get("skills_dir", "skills")
        if not isinstance(skills_dir, str):
            raise ValueError("skills_dir 必须是字符串。")
        self.skills = SkillStore(self.path.parent / skills_dir)
        if managed and (self.skills.root != self.path.parent / "skills" or self.path.is_symlink()):
            raise ValueError("账号的 Skill 只能来自本账号的 skills 目录。")

        self.nodes: dict[str, dict] = {}
        self.validate()

    def resolve_role(self, node: dict) -> dict:
        role_name = node["role"]
        roles = self.data["roles"]
        if role_name not in roles:
            raise ValueError(f"不存在的角色：{role_name}")

        role = copy.deepcopy(roles[role_name])
        params = dict(role.get("params", {}))
        params.update(node.get("params", {}))

        for key in ("provider", "model", "system", "prompt", "skills"):
            if key in node:
                role[key] = copy.deepcopy(node[key])

        role["params"] = params
        if "response_options" in node:
            if not isinstance(node["response_options"], dict):
                raise ValueError("节点的 Responses 设置必须是对象。")
            role["response_options"] = {**role.get("response_options", {}), **node["response_options"]}
        return role

    def validate_role(self, role: dict) -> None:
        if role.get("provider") not in self.data["providers"]:
            raise ValueError("角色引用的 provider 不存在。")
        if not isinstance(role.get("model"), str) or not role["model"].strip():
            raise ValueError("模型 ID 不能为空。")

        check_template(role.get("system", SYSTEM))
        check_template(role.get("prompt", INITIAL))

        skills = role.get("skills", [])
        if not isinstance(skills, list) or not all(
            isinstance(name, str) for name in skills
        ):
            raise ValueError("skills 必须是字符串数组。")
        for name in skills:
            self.skills.load(name)

        params = role.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("params 必须是 JSON 对象。")
        if {"model", "messages", "stream", "system", "api_key", "key"} & params.keys():
            raise ValueError("params 不可覆盖模型、消息、流式设置或密钥。")
        options = role.get("response_options", {})
        if not isinstance(options, dict) or set(options) - {"effort", "max_output_tokens"}:
            raise ValueError("Responses 设置只支持 effort 和 max_output_tokens。")
        if "max_output_tokens" in options:
            limit = options["max_output_tokens"]
            if type(limit) is not int or limit < 1:
                raise ValueError("Responses 输出上限必须为正整数。")
        if "effort" in options and options["effort"] not in ("none", "minimal", "low", "medium", "high", "xhigh"):
            raise ValueError("请选择有效的 Responses 推理强度。")
        if self.data["providers"][role["provider"]].get("kind") == "responses":
            reserved = {"input", "instructions", "store", "previous_response_id", "conversation",
                        "background", "prompt"} & params.keys()
            if reserved:
                raise ValueError("Responses 的会话与输入由工作台管理，请移除参数 " + "、".join(sorted(reserved)) + "。")
            if len({"max_tokens", "max_completion_tokens", "max_output_tokens"} & params.keys()) > 1:
                raise ValueError("Responses 只需设置一个输出上限，建议使用 max_output_tokens。")
            if "reasoning" in params and not isinstance(params["reasoning"], dict):
                raise ValueError("Responses 的 reasoning 参数必须是 JSON 对象。")

    def validate(self) -> None:
        data = self.data
        if data.get("version") != 1:
            raise ValueError("仅支持 version=1。")

        providers = data.get("providers")
        roles = data.get("roles")
        nodes = data.get("nodes")

        if not isinstance(providers, dict) or not providers:
            raise ValueError("providers 必须是非空对象。")
        if not isinstance(roles, dict) or not roles:
            raise ValueError("roles 必须是非空对象。")
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= 1000:
            raise ValueError("nodes 数量必须为 1～1000。")

        for name, provider in providers.items():
            validate_provider(name, provider)

        positions = data.get("positions", {})
        if not isinstance(positions, dict) or not all(
            isinstance(pos, dict) and all(type(pos.get(k)) in (int, float) and abs(pos[k]) <= 1e7 for k in ("x", "y"))
            for pos in positions.values()
        ):
            raise ValueError("画布坐标无效，positions 应为节点 ID 到 x、y 数字坐标的映射。")
        for key, role in roles.items():
            if key in {"__proto__", "constructor", "prototype"} or not key.strip():
                raise ValueError("角色标识无效")
            if not isinstance(role, dict):
                raise ValueError("每个 role 必须是 JSON 对象。")
            role.setdefault("system", SYSTEM)
            role.setdefault("prompt", INITIAL)
            self.validate_role(role)

        for node in nodes:
            if not isinstance(node, dict):
                raise ValueError("节点必须是 JSON 对象。")

            node_id = node.get("id", "")
            if not isinstance(node_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]+", node_id
            ):
                raise ValueError(f"节点 ID 无效：{node_id}")
            if node_id in self.nodes:
                raise ValueError(f"节点 ID 重复：{node_id}")
            if "role" not in node:
                raise ValueError(f"{node_id} 缺少 role。")
            if node_id in {"__proto__", "constructor", "prototype"} or not isinstance(node.get("stage",""), str):
                raise ValueError("节点标识或阶段无效")
            if not isinstance(node.get("params", {}), dict):
                raise ValueError(f"{node_id} 的 params 必须是对象")

            depends = node.get("depends", [])
            if (
                not isinstance(depends, list)
                or not all(isinstance(item, str) for item in depends)
                or len(depends) != len(set(depends))
            ):
                raise ValueError(f"{node_id} 的 depends 必须是去重字符串数组。")

            self.nodes[node_id] = node
            self.validate_role(self.resolve_role(node))

        for node_id, node in self.nodes.items():
            for dependency in node.get("depends", []):
                if dependency not in self.nodes or dependency == node_id:
                    raise ValueError(f"{node_id} 的依赖无效：{dependency}")

            own_from = node.get("own_from")
            if own_from is not None and own_from not in node.get("depends", []):
                raise ValueError(f"{node_id} 的 own_from 必须是直接依赖。")

        # 拓扑检查，检测循环依赖。
        remaining = set(self.nodes)
        completed = set()
        while remaining:
            ready = {
                node_id
                for node_id in remaining
                if set(self.nodes[node_id].get("depends", [])) <= completed
            }
            if not ready:
                raise ValueError("工作流存在循环依赖。")
            completed.update(ready)
            remaining.difference_update(ready)

        outputs = data.get("outputs")
        if (
            not isinstance(outputs, list)
            or not outputs
            or not all(isinstance(item, str) for item in outputs)
            or len(outputs) != len(set(outputs))
            or any(item not in self.nodes for item in outputs)
        ):
            raise ValueError("outputs 必须引用存在且不重复的节点。")

        require_int(self.runtime["concurrency"], "concurrency", 1, 32)
        require_int(self.runtime["timeout"], "timeout", 5, 3600)
        require_int(self.runtime["retries"], "retries", 0, 5)
        require_int(self.runtime["history_turns"], "history_turns", 0, 100)

        if self.runtime["context_mode"] not in {"off", "recent", "memory"}:
            raise ValueError("context_mode 必须是 off/recent/memory。")
        if self.runtime["failure_policy"] not in {"abort", "continue"}:
            raise ValueError("failure_policy 必须是 abort/continue。")

        memory_role = data.get("memory_role", "memory")
        if memory_role not in roles:
            raise ValueError("memory_role 引用的角色不存在。")
