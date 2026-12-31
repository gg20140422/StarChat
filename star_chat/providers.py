"""Async model adapters. Credentials and attachment bytes stay out of serializable settings."""
import asyncio
import json
import re
import time

import httpx

from .attachments import WireFile, file_body, with_files


class APIError(RuntimeError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def check_status(response, *, attachments=False):
    code = response.status_code
    if 200 <= code < 300:
        return
    reasons = {400: "参数不兼容", 401: "认证失败，请检查密钥", 403: "权限不足",
               404: "找不到接口或模型", 429: "限流或额度不足", 408: "超时",
               413: "上游限制了请求大小，请减少附件或缩短上下文", 415: "上游不支持此输入格式"}
    if attachments:
        reasons[400] = reasons[422] = "请检查模型是否支持这些附件、文件大小和请求参数"
    reason = "请填写实际地址，不跟随重定向" if 300 <= code < 400 else reasons.get(code, "上游请求失败")
    raise APIError(f"HTTP {code} · {reason}", code in (408, 429) or code >= 500)


def request_parts(p, key):
    kind = p.get("kind", "openai")
    if p.get("key_env") and not key:
        raise APIError("环境变量未就绪或未绑定此地址，请检查连接设置。")
    headers = {"Content-Type": "application/json"}
    if kind == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if key:
            headers["x-api-key"] = key
    elif key:
        headers["Authorization"] = "Bearer " + key
    url = p["url"].rstrip("/")
    if kind == "responses":
        url = url.removesuffix("/responses")
    return kind, url, headers


async def discover(provider, key):
    if provider.get("kind") == "demo":
        return ["Star Demo"]
    kind, url, headers = request_parts(provider, key)
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
            res = await client.get(url + ("/api/tags" if kind == "ollama" else "/models"), headers=headers)
            check_status(res)
            if kind == "ollama":
                models = [m["name"] for m in res.json()["models"]]
            else:
                models = [m["id"] for m in res.json()["data"]]
            return sorted(set(m for m in models if isinstance(m, str)))
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        raise APIError("无法拉取列表，请检查网络、地址和协议，或手动填写模型名。") from None


def make_payload(kind, role, messages, stream, files=()):
    params = dict(role.get("params", {}))
    messages = with_files(kind, messages, files)
    if kind == "responses":
        for alias in ("max_tokens", "max_completion_tokens"):
            if alias in params:
                params.setdefault("max_output_tokens", params.pop(alias))
        options = role.get("response_options", {})
        if "max_output_tokens" in options:
            params["max_output_tokens"] = options["max_output_tokens"]
        effort = options.get("effort", params.pop("reasoning_effort", None))
        if effort:
            params["reasoning"] = dict(params.get("reasoning", {}), effort=effort)
        if messages[0]["role"] == "system":
            params["instructions"] = messages[0]["content"]
            messages = messages[1:]
        # Star Chat owns history, including branch boundaries. Never depend on
        # a provider-side conversation or transmit hidden reasoning items.
        return "/responses", dict(params, model=role["model"], input=messages, stream=stream, store=False)
    base = dict(model=role["model"], messages=messages, stream=stream)
    if kind == "anthropic":
        if messages[0]["role"] == "system":
            base["system"] = messages[0]["content"]
            base["messages"] = messages[1:]
        params.setdefault("max_tokens", 4096)
        return "/messages", {**params, **base}
    if kind == "ollama":
        return "/api/chat", {**base, "options": params}
    return "/chat/completions", {**params, **base}


def response_text(obj):
    status = obj.get("status")
    if status == "incomplete":
        reason = (obj.get("incomplete_details") or {}).get("reason")
        hint = {"max_output_tokens": "达到输出上限，可调高 max_output_tokens",
                "content_filter": "内容被上游过滤"}.get(reason, "请检查输出上限或模型设置")
        raise APIError("Responses 未完成 · " + hint + "。")
    if obj.get("error") or status in ("failed", "cancelled"):
        raise APIError("Responses 请求失败或已取消，请检查模型、附件和参数。")
    if status and status != "completed":
        raise APIError("Responses 尚未完成，请关闭后台模式后重试。")
    text = []
    for item in obj.get("output") or []:
        if item.get("type") != "message" or item.get("role", "assistant") != "assistant":
            continue
        for block in item.get("content", []):
            if block.get("type") == "output_text":
                text.append(block.get("text") or "")
            elif block.get("type") == "refusal":
                text.append(block.get("refusal") or "")
    return "".join(text) or obj.get("output_text") or ""


def read_usage(kind, obj, usage):
    """Collect only reported token counts. Ignore malformed fields and unrelated metadata."""
    if usage is None:
        return
    if kind == "responses":
        obj = obj.get("response") or obj
    elif kind == "anthropic" and obj.get("type") == "message_start":
        obj = obj.get("message") or {}
    raw = obj.get("usage")
    if kind == "ollama":
        raw = {"input_tokens": obj.get("prompt_eval_count"), "output_tokens": obj.get("eval_count")}
    if not isinstance(raw, dict):
        return
    for field, alt in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
        value = raw.get(field, raw.get(alt))
        if type(value) is int and value >= 0:
            usage[field] = value
    if "input_tokens" in usage and "output_tokens" in usage:
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]


def extract(kind, obj, streaming):
    if obj.get("error") or obj.get("type") == "error":
        raise APIError("上游返回错误，请检查模型名称、参数或额度。")
    if kind == "responses":
        if not streaming:
            return response_text(obj)
        event = obj.get("type")
        if event in ("response.output_text.delta", "response.refusal.delta"):
            return obj.get("delta") or ""
        if event in ("response.incomplete", "response.failed", "response.cancelled"):
            response_text(dict(obj.get("response") or {}, status=event.split(".")[-1]))
        return ""
    if kind == "ollama":
        return obj["message"].get("content") or ""
    if kind == "anthropic":
        if streaming:
            return obj.get("delta", {}).get("text", "")
        return "".join(b.get("text", "") for b in obj["content"])
    choices = obj.get("choices")
    if not choices and streaming:
        return ""
    message = choices[0].get("delta" if streaming else "message") or {}
    text = message.get("content")
    if isinstance(text, list):
        return "".join(x.get("text", "") for x in text)
    return text or ""


async def demo(info, emit):
    """Offline preview deliberately does not pretend to infer a real answer."""
    i = info.get("index", 0)
    q = re.sub(r"\s+", " ", info.get("question", "测试"))[:100]
    if info.get("final"):
        answer = ("### 这是一条本地演示回复\n\n"
                  f"已收到问题 **{q or '测试'}**。\n\n"
                  f"本次共编排了 **{info.get('count', 1)}** 个节点，"
                  f"当前输出节点收到了 **{info.get('inputs', 0)}** 份上游结果。\n\n"
                  "| 功能 | 试试这样操作 |\n| --- | --- |\n"
                  "| 对比回答 | 点击执行流程里的任意节点 |\n"
                  "| 改写提示词 | 在架构工作室中选中节点 |\n"
                  "| 真实对话 | 添加模型连接并应用到全部节点 |\n\n"
                  "> 离线演示仅模拟执行过程，没有调用真实模型。")
    else:
        angles = ["梳理目标与限制", "比较不同路径与代价", "检查遗漏并提出验证方法"]
        answer = f"**{info.get('stage', '连接测试')} · 模拟内容**\n\n围绕「{q}」，这个节点将{angles[i % 3]}。"
    if 'reused' in info:
        answer += (f"\n\n本次分支计划重跑 **{info['count']-info['reused']}** 个节点，"
                   f"复用 **{info['reused']}** 份已有结果。")
        if info.get('annotated'):
            answer += "已收到本次补充要求，离线演示不会实际推理。"
    if info.get("file_count") and info.get("final"):
        answer += f"\n\n本轮附有 **{info['file_count']}** 个文件。演示模式仅展示流程，不分析文件内容。"
    await asyncio.sleep(0.32 + (i % 3) * 0.22)
    for j in range(0, len(answer), 6):
        emit(answer[j:j+6])
        await asyncio.sleep(0.034)
    return answer


async def complete(provider, role, messages, timeout, *, key="", emit=lambda _: None,
                   info=None, client=None, files=(), usage=None):
    if provider.get("kind") == "demo":
        return await demo(info or {}, emit)
    kind, url, headers = request_parts(provider, key)
    stream = provider.get("stream", True)
    wire = [f if f.kind == 'text' else WireFile(f) for f in files]
    path, body = make_payload(kind, role, messages, stream, wire)
    request = file_body(body, wire) if files else {"json": body}
    if "length" in request:
        headers["Content-Length"] = str(request.pop("length"))
    parts = []

    def push(piece):
        if not isinstance(piece, str):
            raise APIError("模型返回了无法识别的文本。")
        if piece:
            parts.append(piece)
            emit(piece)

    owns_client = client is None
    client = client or httpx.AsyncClient(follow_redirects=False)
    try:
        async with asyncio.timeout(provider.get("timeout", timeout)):
            async with client.stream("POST", url + path, headers=headers, **request,
                                     follow_redirects=False, timeout=None) as res:
                check_status(res, attachments=bool(files))
                ctype = res.headers.get("content-type", "").lower()
                if not stream or "application/json" in ctype:
                    obj = json.loads(await res.aread())
                    read_usage(kind, obj, usage)
                    push(extract(kind, obj, False))
                else:
                    done = False
                    event = ""
                    # Some compatible servers send only *.done or the final
                    # snapshot. Keep these as fallbacks, never echo deltas twice.
                    final_blocks = []
                    async for line in res.aiter_lines():
                        if not line.strip():
                            event = ""
                            continue
                        if kind != "ollama":
                            if line.startswith("event:"):
                                event = line[6:].strip()
                                continue
                            if not line.startswith("data:"):
                                continue
                            line = line[5:].strip()
                            if not line:
                                continue
                            if line == "[DONE]":
                                done = True
                                break
                        obj = json.loads(line)
                        if kind == "responses" and event:
                            obj.setdefault("type", event)
                        read_usage(kind, obj, usage)
                        push(extract(kind, obj, True))
                        if kind == "responses":
                            if obj.get("type") in ("response.output_text.done", "response.refusal.done"):
                                final_blocks.append(obj.get("text") or obj.get("refusal") or "")
                            if obj.get("type") == "response.completed":
                                snapshot = response_text(obj.get("response") or obj)
                                if not parts:
                                    push(snapshot)
                                done = True
                                break
                            continue
                        if obj.get("done") or obj.get("type") == "message_stop":
                            done = True
                            break
                        if obj.get("choices") and obj["choices"][0].get("finish_reason"):
                            done = True
                    if not parts and final_blocks:
                        push("".join(final_blocks))
                    if not done and (parts or kind == "responses"):
                        raise APIError("流式响应提前中断，未收到结束标识。", True)
    except (httpx.HTTPError, OSError, TimeoutError):
        raise APIError("连接失败或超时，请检查地址、代理与 TLS 设置。", True) from None
    except (ValueError, KeyError, IndexError, AttributeError, TypeError):
        raise APIError("无法解析模型响应，请核对接口协议和流式设置。") from None
    finally:
        if owns_client:
            await client.aclose()
    answer = "".join(parts)
    if not answer.strip():
        raise APIError("模型未返回有效文本，请尝试关闭流式传输。")
    return answer


async def probe(p, key, model=""):
    start = time.monotonic()
    if model:
        await complete(p, {"model": model}, [{"role": "user", "content": "Reply OK."}], 20, key=key)
        models = []
    else:
        models = await discover(p, key)
    return {"models": models, "ms": round((time.monotonic() - start) * 1000)}

