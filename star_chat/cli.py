import asyncio
import copy
import difflib
import getpass
import sys
import json
import shlex
from pathlib import Path

from .attachments import read_file, recipients, validate_batch
from .blueprints import PRESETS, PRESET_LIMITS
from .common import check_template, write_json
from .config import Workflow
from .designer import propose
from .engine import Session, run_turn, compact_session, inspect_workflow, preview_messages
from .prompts import INITIAL, SYSTEM
from .replay import adopt, prepare, start_branch
from .storage import Store
from .workspace import Conflict, Workspace


HELP = """
命令：
  /help                 显示帮助
  /status               查看架构、配置和会话状态
  /check                本地检查架构、提示词和模型调用次数
  /new                  开始新对话
  /chats                列出对话
  /use 序号             切换对话
  /history              查看本对话历史
  /attach 文件路径 ...  添加附件，带空格的路径请加双引号
  /files                查看待发文件和接收节点
  /detach 序号或 all    移除一个或全部待发附件
  /reuse [轮号]         再次附加历史文件，默认使用最近一轮
  /scope all 或 roots   原件发给全部节点或仅首层，后续节点仍可能看到摘要
  /usage                查看最近一轮的模型用量
  /branch 轮号          新建分支，仅保留指定轮之前的记录，不立即发送
  /branches [序号]      查看原对话和直接分支，按编号切换
  /diff [节点ID]        按行比较当前分支和原对话的回答，或指定同名节点
  /compare [节点ID ...] 查看最近一轮的多个节点，默认展示前三个
  /adopt [轮号:]节点ID  新建分支并采纳节点回答，不调用模型
  /rerun [轮号:]节点ID [--model] [补充要求]  预览并重跑该节点和下游
  /retry [轮号]         预览并续跑未完成的节点和下游。省略轮号时使用最近一轮
  /mode 预设名          直接切换架构
  /mode                 交互式切换架构预设和节点规模
  /prompts              编辑各节点的系统提示词、任务提示词和角色
  /model                为一个节点或全部节点选择连接和模型
  /preview 节点ID       用示例问题预览节点收到的提示词，不调用模型
  /design 修改要求      选择设计模型，预览架构和提示词改动，确认后应用
  /designs              列出本账号的架构库
  /save-design 名称     将当前架构存入架构库
  /load-design 名称     从架构库恢复方案，保留连接和运行参数
  /versions             列出可恢复的配置版本
  /restore 序号         恢复 /versions 中的配置版本
  /reload               重新读取配置和 Skill
  /skills               查看可用 Skill
  /memory               查看工作记忆
  /compact              压缩旧对话
  /reset                删除当前会话与记忆（需确认）
  /multi                多行输入，单独输入 /end 结束
  /save 文件路径        保存会话
  /load 文件路径        加载会话
  /trace 文件路径       导出上次执行轨迹
  /exit                 退出

可在 config.json 的 workflow 中设置 preset、width、layers、rounds、
reviewers 和 chain_roles。每轮会自动读取文件，也可输入 /reload 检查配置。
真实连接可通过图形界面添加。请用密钥输入框或环境变量配置密钥。
"""


def ask_int(label: str, default: int, low: int, high: int) -> int:
    while True:
        raw = input(f"{label} [{default}]: ").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            print(f"请输入 {low} 到 {high} 之间的整数。")
            continue
        if low <= value <= high:
            return value
        print(f"请输入 {low} 到 {high} 之间的整数。")


def ask_text(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(label + suffix + ": ").strip()
    return value or default


def multiline_input() -> str:
    print("输入多行内容，单独输入 /end 结束：")
    lines = []
    while True:
        line = input()
        if line == "/end":
            return "\n".join(lines)
        lines.append(line)


def show_presets() -> None:
    print("\n可用架构预设：")
    for index, (key, description) in enumerate(PRESETS.items(), 1):
        print(f"  {index}. {key:<8} {description}")


def choose_model(wf):
    providers = wf.data["providers"]
    names = list(providers)
    for i, name in enumerate(names, 1):
        print(f"  {i}. {providers[name].get('label') or name} · {name}")
    name = names[ask_int("选择连接", 1, 1, len(names))-1]
    models = list(dict.fromkeys([
        *providers[name].get("models", []),
        *(role["model"] for role in wf.data["roles"].values() if role["provider"] == name),
        *(role["model"] for role in map(wf.resolve_role, wf.nodes.values()) if role["provider"] == name),
    ]))
    if models:
        print("已有模型：" + "、".join(models))
    model = ask_text("模型 ID", models[0] if models else "")
    if not model:
        raise ValueError("模型 ID 不能为空。")
    return name, model


def edit_model(space, wf):
    data = copy.deepcopy(wf.data)
    print("  0. 全部角色与节点（清除单独选型）")
    for i, (key, node) in enumerate(wf.nodes.items(), 1):
        role = wf.resolve_role(node)
        print(f"  {i}. {key} · {role['provider']} / {role['model']}")
    index = ask_int("选择节点编号", 1, 0, len(wf.nodes))
    name, model = choose_model(wf)
    settings = data["workflow"]
    if index:
        node = data["nodes"][index-1]
        target = node if settings["preset"] == "custom" else settings.setdefault(
            "node_overrides", {}).setdefault(node["id"], {})
        target.update(provider=name, model=model)
    else:
        if input("确定统一所有模型？[y/N] ").strip().lower() not in {"y", "yes"}:
            return
        for role in data["roles"].values():
            role.update(provider=name, model=model)
        for node in [*data["nodes"], *settings.get("node_overrides", {}).values()]:
            node.pop("model", None)
            node.pop("provider", None)
    space.save(data, space.revision)
    print("模型选择已保存。")


async def design_interactively(space, wf, request):
    request = request or ask_text("描述想修改的架构或提示词")
    if not request:
        return
    name, model = choose_model(wf)
    if wf.data["providers"][name].get("kind") != "demo":
        print("将把架构、角色提示词、模型名和修改要求发送给所选模型，可能产生费用。")
        if input("继续生成提案？[y/N] ").strip().lower() not in {"y", "yes"}:
            return
    revision = space.revision
    suggestion = await propose(space, wf.data, request, name, model)
    print("本地规则预览" if suggestion["offline"] else "AI 提案预览")
    print(suggestion["diff"])
    show_check(suggestion["check"])
    if input("保存并应用？[y/N] ").strip().lower() in {"y", "yes"}:
        space.save(suggestion["config"], revision)
        print("已应用，下轮生效。")
    else:
        print("已取消，配置未修改。")


def update_mode_interactively(space, workflow: Workflow, preset="") -> Workflow:
    data = copy.deepcopy(workflow.data)
    settings = data.setdefault("workflow", {"preset": "custom"})

    interactive = not preset
    if interactive:
        show_presets()
        preset = ask_text("输入预设名称", settings.get("preset", "custom"))

    if preset not in PRESETS:
        print("未知预设，未修改配置。")
        return workflow

    if preset != settings.get("preset"):
        settings["node_overrides"] = {}
    settings["preset"] = preset

    if preset == "custom":
        print("已选择 custom。请编辑 nodes 和 outputs 定义自定义 DAG。")
    elif interactive:
        if preset in {"n1", "layers", "team", "debate", "plan", "tree"}:
            settings["width"] = ask_int(
                "每层或团队成员数量",
                settings.get("width", 3),
                *PRESET_LIMITS["width"],
            )

        if preset == "layers":
            settings["layers"] = ask_int(
                "总层数，包含初始层",
                settings.get("layers", 3),
                *PRESET_LIMITS["layers"],
            )

        if preset in {"team", "debate", "refine"}:
            settings["rounds"] = ask_int(
                "修订或辩论轮数",
                settings.get("rounds", 2),
                *PRESET_LIMITS["rounds"],
            )

        if preset in {"review", "branches"}:
            settings["reviewers"] = ask_int(
                "审稿 / 分支节点数量",
                settings.get("reviewers", 3),
                *PRESET_LIMITS["reviewers"],
            )

        if preset == "chain":
            roles = data.get("roles", {})
            available = ", ".join(roles)
            print("可用角色：" + available)
            default_roles = settings.get(
                "chain_roles",
                ["member", "reviewer", "synthesizer"],
            )
            raw = ask_text(
                "按顺序输入角色名称，以逗号分隔",
                ",".join(default_roles),
            )
            settings["chain_roles"] = [
                item.strip() for item in raw.split(",") if item.strip()
            ]

    try:
        updated = space.save(data, space.revision)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("模式未保存：" + str(exc))
        return workflow

    print(
        f"已切换到 {preset}，生成 {len(updated.nodes)} 个节点，"
        f"最终输出：{', '.join(updated.data['outputs'])}"
    )
    return updated


def edit_node_prompts(space, workflow: Workflow) -> Workflow:
    data = copy.deepcopy(workflow.data)
    settings = data.setdefault("workflow", {"preset": "custom"})
    preset = settings.get("preset", "custom")

    print("\n当前节点：")
    node_ids = list(workflow.nodes)
    for index, node_id in enumerate(node_ids, 1):
        node = workflow.nodes[node_id]
        print(f"  {index}. {node_id} | 角色：{node['role']}")

    selection = ask_int("选择节点", 1, 1, len(node_ids))
    node_id = node_ids[selection - 1]
    node = workflow.nodes[node_id]
    role = workflow.resolve_role(node)

    print("\n编辑范围：")
    print("  1. 只覆盖这个节点")
    print("  2. 修改该角色的默认提示词")
    scope = ask_int("选择范围", 1, 1, 2)
    if scope == 2:
        role = data["roles"][node["role"]]

    system = role.get("system", SYSTEM)
    prompt = role.get("prompt", INITIAL)

    print("\n当前系统提示词：\n" + system)
    if input("修改系统提示词？(y/N): ").strip().lower() in {"y", "yes"}:
        candidate = multiline_input()
        if candidate.strip():
            system = candidate

    print("\n当前任务提示词：\n" + prompt)
    if input("修改任务提示词？(y/N): ").strip().lower() in {"y", "yes"}:
        candidate = multiline_input()
        if candidate.strip():
            prompt = candidate

    try:
        check_template(system)
        check_template(prompt)
    except ValueError as exc:
        print("提示词未保存：" + str(exc))
        return workflow

    if scope == 2:
        role_name = node["role"]
        data["roles"][role_name]["system"] = system
        data["roles"][role_name]["prompt"] = prompt
    elif preset == "custom":
        node_config = next(item for item in data["nodes"] if item["id"] == node_id)
        node_config["system"] = system
        node_config["prompt"] = prompt
    else:
        overrides = settings.setdefault("node_overrides", {})
        current = overrides.setdefault(node_id, {})
        current["system"] = system
        current["prompt"] = prompt

    try:
        updated = space.save(data, space.revision)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("保存失败：" + str(exc))
        return workflow

    print("提示词已保存。")
    return updated


def show_status(workflow: Workflow, session: Session) -> None:
    settings = workflow.data.get("workflow", {})
    preset = settings.get("preset", "custom")

    print("\n配置文件：" + str(workflow.path))
    print(f"架构：{preset} | {PRESETS.get(preset, '未知架构')}")
    print("节点数：" + str(len(workflow.nodes)))
    print("最终输出：" + ", ".join(workflow.data["outputs"]))
    print(
        f"并发：{workflow.runtime['concurrency']} | "
        f"超时：{workflow.runtime['timeout']} 秒 | "
        f"重试：{workflow.runtime['retries']}"
    )
    print(
        f"上下文：{workflow.runtime['context_mode']} | "
        f"最近历史轮数：{workflow.runtime['history_turns']}"
    )
    print("会话历史轮数：" + str(len(session.history)))
    print("工作记忆：" + ("已设置" if session.memory else "为空"))

    for node_id, node in workflow.nodes.items():
        role = workflow.resolve_role(node)
        print(
            f"  {node_id} → {node['role']} → "
            f"{role['provider']} / {role['model']} | "
            f"依赖：{', '.join(node.get('depends', []))}"
        )


def parse_command(line: str) -> list[str]:
    try:
        return [item.strip('"') for item in shlex.split(line, posix=False)]
    except ValueError as exc:
        raise ValueError("命令格式错误：" + str(exc)) from None


def progress(event):
    if event["type"] == "node":
        patch = event["patch"]
        status = {"running": "开始", "ok": "完成", "error": "失败",
                  "retrying": "重试", "cancelled": "取消"}
        print(f"  [{status[patch['status']]}] {event['node']} {patch.get('error','')}", flush=True)


def compare_nodes(trace, ids):
    nodes = trace.get("nodes") if trace else None
    if not nodes:
        raise ValueError("该轮没有节点轨迹，请先完成一次对话。")
    selected = list(dict.fromkeys(ids)) if ids else list(nodes)[:3]
    missing = [key for key in selected if key not in nodes]
    if missing:
        raise ValueError("该轮没有节点 " + "、".join(missing) + "。可选：" + "、".join(nodes))
    print("本轮问题：" + trace.get("question", ""))
    for key in selected:
        node = nodes[key]
        state = "已复用" if node.get("reused") and node["status"] == "ok" else node["status"]
        print(f"\n[{key}] {node['stage']} · {node['provider']} / {node['model']} · {state}")
        if node.get("error"):
            print(node["error"])
        print(node.get("answer") or "（没有输出）")
    if len(selected) < len(nodes):
        print("\n本轮全部节点：" + "、".join(nodes))


def branch_options(rows, cid):
    here = next((c for c in rows if c["id"] == cid), {})
    origin = here.get("origin", {})
    options = []
    for c in rows:
        if c["id"] == origin.get("parent"):
            options.insert(0, (c, "原对话", origin))
        elif cid and c.get("origin", {}).get("parent") == cid:
            options.append((c, "分支", c["origin"]))
    return options


def show_diff(pair, node):
    if not pair['child']:
        raise ValueError("分支还没有对应的回答。")
    def text(turn):
        if not node:
            return turn['answer'] or turn['trace'].get('error') or turn['status']
        n = turn['trace'].get('nodes', {}).get(node)
        if not n:
            raise ValueError("请指定两个版本都存在的节点。")
        return n.get('answer') or n.get('error') or n['status']
    a, b = text(pair['parent']), text(pair['child'])
    print('分支对照 · ' + (node or '本轮回答'))
    if a == b:
        print('两份正文相同。')
        return
    for line in difflib.unified_diff(a.split('\n'), b.split('\n'), fromfile='原对话',
                                     tofile='当前分支', lineterm=''):
        print(line)


def replay_args(turns, command, arg):
    if not turns:
        raise ValueError("当前对话没有可用的历史轮次。")
    node = extra = ""
    if command == "/retry":
        number = arg or str(len(turns))
    else:
        parts = arg.split(maxsplit=1)
        if not parts:
            raise ValueError("请指定节点 ID，例如 " + command + " 2:answer_1。")
        number, separator, node = parts[0].rpartition(":")
        if not separator:
            number = str(len(turns))
        extra = parts[1] if len(parts) > 1 else ""
        if not node or (command == "/adopt" and extra):
            raise ValueError("节点参数有误，请输入 /help 查看用法。")
    if not number.isdecimal() or not 1 <= int(number) <= len(turns):
        raise ValueError("轮号无效，请先 /history 查看轮号。")
    return turns[int(number)-1], node, extra


def confirm_replay(space, wf, source, node, extra):
    if space.warning:
        raise Conflict("请先修复配置再重跑。")
    provider = model = ""
    if extra.split(maxsplit=1)[:1] == ["--model"]:
        provider, model = choose_model(wf)
        extra = extra[len("--model"):].strip()
    plan = prepare(wf, source, node, provider, model, extra)
    report = plan.report
    print("原问题：" + source["question"])
    if plan.file_ids:
        print("本轮附件：" + "、".join(f["name"] for f in source["trace"]["attachments"]))
        print("接收原件的节点：" + ("、".join(report["file_targets"]) or "无"))
    print("复用：" + ("、".join(report["reuse"]) or "无"))
    for r in report["run"]:
        print(f"  重跑 {r['node']} · {r['provider']} / {r['model']}")
    if extra:
        print(f"仅给 {node} 的补充要求：{extra}")
    print(f"使用当前配置，预计 {report['requests']} 次模型请求，计入重试最多 {report['max_requests']} 次。")
    if input("创建分支并执行？[y/N] ").strip().lower() not in {"y", "yes"}:
        print("已取消，未创建分支。")
        return None
    fresh = space.reload()
    if space.warning:
        raise Conflict("配置已失效，未创建分支。")
    return prepare(fresh, source, node, provider, model, extra), report["tag"]


def show_check(report):
    print(f"每轮 {report['nodes']} 个节点，正常发出 {report['requests']} 次模型请求，"
          f"计入重试最多 {report['max_requests']} 次。")
    for item in report["groups"]:
        kind = "离线演示" if item["demo"] else f"最多 {item['max_requests']} 次请求"
        print(f"  {item['provider']} / {item['model']} · {item['nodes']} 个节点 · {kind}")
    for warning in report["warnings"]:
        print(f"  提醒 · {warning['node']} · {warning['message']}")


def add_files(files, paths):
    updated = list(files)
    for path in paths:
        updated.append(read_file(path))
        validate_batch(updated)
    return updated


def show_files(wf, files, scope):
    if not files:
        print("没有待发送的附件。")
        return
    for i, item in enumerate(files, 1):
        print(f"  {i}. {item.name} · {len(item.data):,} 字节")
    targets = recipients(wf, [f.metadata() for f in files], scope)
    print("原件发送范围：" + ("仅首层" if scope == "roots" else "全部节点"))
    for key in targets:
        role = wf.resolve_role(wf.nodes[key])
        print(f"  {key} → {role['provider']} / {role['model']}")
    if not targets:
        print("没有节点向模型发送原件。")


def show_usage(trace):
    total = 0
    for name, node in (trace or {}).get("nodes", {}).items():
        u = node.get("usage", {})
        if not node.get("reused") and "total_tokens" in u:
            print(f"  {name} · 输入 {u['input_tokens']:,} · 输出 {u['output_tokens']:,}")
            total += u["total_tokens"]
    print(f"已报告用量合计 {total:,} tokens（仅成功请求）" if total else "本轮没有可统计的用量。")


async def chat_loop(root, config=None, account=None, ask=None, paths=(), file_scope="all"):
    db = Store(root)
    try:
        owner = db.verify(db.account(account), getpass.getpass("密码：")) if account else "guest"
        space = Workspace(db.profile(owner), config)
        cid, trace = None, None
        drafts = {None: add_files([], paths)}
        if paths and ask is None:
            show_files(space.current, drafts[None], file_scope)
        if paths and ask is not None and not ask.strip():
            ask = "请阅读附件，概括主要内容并列出重点。"
        listing = db.chats(owner)
        versions = []
        relatives = []
        relatives_of = None
        print(f"Star Chat · {db.user(owner)['name']} · {space.path}\n/help 查看命令，/chats 切换历史。")
        while True:
            try:
                line = ask if ask is not None else input("\n你> ").strip()
                if not line:
                    if ask is not None:
                        raise ValueError("问题不能为空。")
                    continue
                wf = space.reload()
                if space.warning:
                    print(space.warning, file=sys.stderr)
                try:
                    session = db.session(owner, cid) if cid else Session()
                except LookupError:
                    cid, trace = None, None
                    session = Session()
                    print("当前对话已在其他窗口删除。已切换到新对话，请重新确认后输入。")
                    if not line.startswith("/"):
                        continue
                replay = None
                keys = None
                files = drafts.get(cid, [])
                if ask is None and line.split(maxsplit=1)[0] in ("/rerun", "/retry", "/adopt"):
                    cmd = line.split(maxsplit=1)[0]
                    turns = db.turns(owner, cid) if cid else []
                    source, node, extra = replay_args(turns, cmd, line[len(cmd):].strip())
                    if cmd == "/adopt":
                        cid = adopt(db, owner, cid, source["id"], node)
                        trace = db.turns(owner, cid)[-1]["trace"]
                        print(f"已在新分支采纳 {node}，未调用模型。\n助手>\n" + trace["answer"])
                        continue
                    confirmed = confirm_replay(space, wf, source, node, extra)
                    if not confirmed:
                        continue
                    replay, tag = confirmed
                    wf = replay.workflow
                    keys = space.keys(wf)
                    files = db.files(owner, replay.file_ids)
                    cid = start_branch(db, owner, cid, source["id"], replay, tag)
                    session = db.session(owner, cid)
                    print("已创建分支，开始执行。")
                elif ask is None and line.startswith("/") and line != "/multi":
                    cmd = line.split(maxsplit=1)[0]
                    arg = (line[len(cmd):].strip() if cmd == "/design" else
                           " ".join(parse_command(line)[1:]))
                    if cmd == "/exit":
                        return
                    if cmd == "/help":
                        print(HELP)
                    elif cmd == "/usage":
                        show_usage(trace)
                    elif cmd in ("/attach", "/detach", "/files", "/scope", "/reuse"):
                        if cmd == "/attach":
                            if not arg:
                                raise ValueError('用法：/attach "文件路径"，可一次添加多个文件。')
                            files = add_files(files, parse_command(line)[1:])
                        elif cmd == "/detach":
                            if arg == "all":
                                files = []
                            elif arg.isdecimal() and 1 <= int(arg) <= len(files):
                                files = [f for i, f in enumerate(files, 1) if i != int(arg)]
                            else:
                                raise ValueError("请指定附件序号或 all。")
                        elif cmd == "/reuse":
                            turns = db.turns(owner, cid) if cid else []
                            number = arg or str(len(turns))
                            if not number.isdecimal() or not 1 <= int(number) <= len(turns):
                                raise ValueError("请先用 /history 查看轮号。")
                            meta = turns[int(number)-1]["trace"].get("attachments", [])
                            if not meta:
                                raise ValueError("这轮对话没有附件。")
                            files = [*files, *db.files(owner, [f["id"] for f in meta])]
                            validate_batch(files)
                        elif cmd == "/scope":
                            if arg not in ("roots", "all"):
                                raise ValueError("请指定 all（全部节点）或 roots（仅首层）。")
                            file_scope = arg
                        drafts[cid] = files
                        show_files(wf, files, file_scope)
                    elif cmd == "/status":
                        show_status(wf, session)
                    elif cmd == "/check":
                        show_check(inspect_workflow(wf))
                    elif cmd == "/mode":
                        update_mode_interactively(space, wf, arg)
                    elif cmd == "/prompts":
                        edit_node_prompts(space, wf)
                    elif cmd == "/model":
                        edit_model(space, wf)
                    elif cmd == "/preview" and arg:
                        sample = ask_text("示例问题", "如何选择适合小团队的项目管理工具？")
                        result = preview_messages(wf, arg, sample)
                        print(f"本地预览 · {result['provider']} / {result['model']} · 上游结果为示例")
                        if result["warning"]:
                            print(result["warning"])
                        for message in result["messages"]:
                            print(f"\n[{message['role']}]\n{message['content']}")
                    elif cmd == "/design":
                        await design_interactively(space, wf, arg)
                    elif cmd == "/designs":
                        print("\n".join(space.library_names()) or "架构库为空。")
                    elif cmd == "/save-design" and arg:
                        exists = space.design_path(arg).exists()
                        if exists and input("覆盖已有架构？[y/N] ").strip().lower() != "y":
                            continue
                        space.store_design(arg, wf.data, exists)
                        print("已存入架构库：" + arg)
                    elif cmd == "/load-design" and arg:
                        data = space.load_design(arg, wf.data)
                        print(f"{data['workflow']['preset']} · {len(data['nodes'])} 个节点")
                        if input("应用此架构？[y/N] ").strip().lower() == "y":
                            space.save(data, space.revision)
                            print("架构已载入。")
                    elif cmd == "/versions":
                        versions = space.history()
                        if not versions:
                            print("还没有历史版本。")
                        for i, stamp in enumerate(versions, 1):
                            data = space.read_version(stamp)
                            print(f"  {i}. {stamp} · {data['workflow']['preset']} · {len(data['nodes'])} 个节点")
                    elif cmd == "/restore":
                        if not arg.isdecimal() or not 1 <= int(arg) <= len(versions):
                            raise ValueError("请先 /versions，再输入 /restore 序号。")
                        data = space.read_version(versions[int(arg)-1])
                        if input("恢复此配置？密钥与对话不会随版本恢复。[y/N] ").strip().lower() == "y":
                            space.save(data, space.revision)
                            print("配置已恢复。")
                    elif cmd == "/reload":
                        if not space.warning:
                            print("配置已更新。")
                    elif cmd == "/skills":
                        print("\n".join(wf.skills.names()) or "尚无 Skill。")
                    elif cmd == "/memory":
                        print(session.memory or "工作记忆为空。")
                    elif cmd == "/compact":
                        n = await compact_session(wf, session, space.keys(wf))
                        db.remember(owner, cid, session.memory, n)
                        print(f"已压缩 {n} 轮。")
                    elif cmd == "/chats":
                        listing = db.chats(owner)
                        for index, chat in enumerate(listing, 1):
                            print(index, "*" if chat["id"] == cid else " ", chat["title"])
                        if not listing:
                            print("暂无历史对话。")
                    elif cmd == "/history":
                        if cid:
                            for index, t in enumerate(db.turns(owner, cid), 1):
                                print(f"[{index}] 你> " + t["question"])
                                if t["trace"].get("attachments"):
                                    print("附件：" + "、".join(f["name"] for f in t["trace"]["attachments"]))
                                print("助手> " + (t["answer"] or t["status"]))
                    elif cmd == "/diff":
                        if not cid:
                            raise ValueError("请先进入一个分支。")
                        show_diff(db.fork_pair(owner, cid), arg)
                    elif cmd == "/branches":
                        if not arg:
                            relatives = branch_options(db.chats(owner), cid)
                            relatives_of = cid
                            if not relatives:
                                print("当前对话没有关联分支。")
                            for index, (item, label, link) in enumerate(relatives, 1):
                                print(f"  {index}. {label} · 第 {link['position']} 轮 · {item['title']}")
                        elif relatives_of == cid and arg.isdecimal() and 1 <= int(arg) <= len(relatives):
                            item = relatives[int(arg)-1][0]
                            turns = db.turns(owner, item["id"])
                            cid = item["id"]
                            trace = turns[-1]["trace"] if turns else None
                            print("已切换：" + item["title"])
                        else:
                            raise ValueError("请先 /branches，再输入 /branches 序号。")
                    elif cmd == "/branch":
                        turns = db.turns(owner, cid) if cid else []
                        if not arg.isdecimal() or not 1 <= int(arg) <= len(turns):
                            raise ValueError("请先 /history 查看轮号，再输入 /branch 轮号。")
                        index = int(arg)-1
                        original = turns[index]
                        cid = db.branch_before(owner, cid, original["id"], original["question"])
                        trace = turns[index-1]["trace"] if index else None
                        print(f"已创建分支，保留前 {index} 轮。可重新输入问题，原问题为：")
                        print(original["question"])
                    elif cmd == "/compare":
                        compare_nodes(trace, arg.split())
                    elif cmd == "/use":
                        if not arg.isdecimal() or not 1 <= int(arg) <= len(listing):
                            raise ValueError("请先 /chats，再输入 /use 序号。")
                        current = listing[int(arg)-1]
                        turns = db.turns(owner, current["id"])
                        cid = current["id"]
                        trace = turns[-1]["trace"] if turns else None
                        print("已切换：" + current["title"])
                    elif cmd in ("/new", "/reset"):
                        if cmd == "/reset" and cid and input("确认删除此对话？[y/N] ").lower() != "y":
                            continue
                        if cmd == "/reset" and cid:
                            db.delete(owner, cid)
                            drafts.pop(cid, None)
                        cid, trace = None, None
                        print("已开始新对话。")
                    elif cmd in ("/load", "/save", "/trace") and arg:
                        path = Path(arg).expanduser()
                        if cmd == "/load":
                            cid = db.new_chat(owner, path.stem, Session.load(path))
                            trace = None
                            print("已导入为新对话。")
                        else:
                            if cmd == "/trace" and not trace:
                                raise ValueError("暂无执行轨迹。")
                            if cmd == "/trace":
                                write_json(path, trace)
                            else:
                                full = db.session(owner, cid, full=True) if cid else session
                                write_json(path, full.export())
                            print("已导出。")
                    else:
                        print("命令或参数不正确，/help 查看帮助。")
                    continue
                question = replay.question if replay else line
                if not replay and line == "/multi" and ask is None:
                    question = multiline_input().strip()
                if not question:
                    continue
                if not replay and files:
                    if space.warning:
                        raise Conflict("请先修复配置，核对接收附件的模型。")
                    show_files(wf, files, file_scope)
                    drafts.pop(cid, None)
                if not cid:
                    cid = db.new_chat(owner, question[:36])
                trace = {}
                try:
                    answer, trace = await run_turn(wf, session, question, keys=keys if keys is not None else space.keys(wf),
                                                   trace=trace, notify=progress, replay=replay,
                                                   files=files, file_scope=file_scope)
                except asyncio.CancelledError:
                    trace["error"] = "已停止生成。"
                    db.record(owner, cid, question, "", "cancelled", trace, files)
                    raise
                except RuntimeError as exc:
                    trace["error"] = str(exc)
                    db.record(owner, cid, question, "", "error", trace, files)
                    raise
                db.record(owner, cid, question, answer, "ok", trace, files)
                if wf.runtime["show_intermediate"]:
                    for name, node in trace["nodes"].items():
                        if name not in trace["outputs"]:
                            print(f"\n{name}> {node['answer']}")
                print("\n助手>\n" + answer)
                if ask is not None:
                    return
            except EOFError:
                return
            except (ValueError, RuntimeError, LookupError, OSError) as exc:
                if ask is not None:
                    raise
                print(str(exc), file=sys.stderr)
    finally:
        db.close()

