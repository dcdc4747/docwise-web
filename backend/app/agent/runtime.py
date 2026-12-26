"""runtime：**唯一 import pydantic_ai 的文件**（换引擎只改这里）。

职责只有四件：
1. Scene → Agent（模型、提示词、工具、上限）；
2. ToolSpec → 它的 Tool（我们的 JSON Schema 翻成 pydantic 模型，**不碰私有 API**）；
3. run 一次，把结果整理成 `{answer, sources, steps, usage}`；
4. 出网环境护栏（它的 httpx2 会在 NO_PROXY 里读到 `[::1]` 直接崩，见 netenv）。

⚠️ 本文件**不许写业务查询**（那是 services 的事），也**不许被 packs/scenes import**。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, create_model

from ..config import settings
from ..db import SessionLocal
from ..decouple.adapters import agent_adapter, api_adapter
from ..netenv import sanitize_proxy_env
from .contracts import Scene, ToolContext, ToolSpec
from .registry import tools_of

logger = logging.getLogger(__name__)

_PY_TYPES = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}

# 块号：`p0_b3` / `p12_b40`（跨任务会重名，所以只在"工具真返回过"的集合里认）
_BLOCK_ID_RE = re.compile(r"\bp\d+_b\d+\b")

# 单轮预算。⚠️ 2026-10-18 按用户要求**大幅放宽**：
# 目前不对外开放、只有本人在用，卡太紧会把正常问题打断
# （"这篇结论有多可靠"实测要查 20 次工具）。
# 但仍保留**硬上限**：没有上限时模型可能在一轮里无限查下去（真的会发生），
# 所以这是"防失控"，不是"防成本"。撞到上限会给人话（见 `_human_error`）。

# 会**直接改库里草稿**的工具（改版式）。调过它们，`final` 里要带 `draft_changed`，
# 前端据此重新拉一次草稿——不然"AI 说改了、界面还是旧的"。
_DRAFT_MUTATING_TOOLS = frozenset(
    {
        # 当前实现（format 包）
        "apply_style",
        # 兼容早期命名（改版式工具曾经是这三个名字）
        "set_paragraph_style",
        "set_document_style",
        "apply_template_style",
    }
)

_REQUEST_LIMIT = 40
_TOOL_CALL_LIMIT = 60


def _persist_ops_to_draft(ctx, ops: list[dict]) -> tuple[list[dict], bool]:
    """把直接写正文的 ops 先落库；返回 (剩下的 ops, 是否写入)。

    为什么服务端也要写：前端对话组件在“素材/对话”切换时会卸载，final 到达时
    如果组件不在，ops 会丢。写库后再让页面重拉草稿，内容就不会“AI 说写了但页面空”。
    """
    draft_id = (ctx.scope or {}).get("draft_id")
    if not draft_id or not ops:
        return ops, False
    from ..models import Draft

    with SessionLocal() as session:
        draft = session.get(Draft, int(draft_id))
        if draft is None or draft.user_id != ctx.user_id:
            return ops, False
        body = (draft.body_md or "").replace("\r\n", "\n").replace("\r", "\n")
        applied = 0
        for op in ops:
            mode = str(op.get("mode") or "")
            text = str(op.get("text") or "")
            anchor = str(op.get("anchor") or "").strip()
            if not text.strip():
                continue
            if mode == "append":
                body = body.rstrip() + "\n\n" + text.rstrip() + "\n"
                applied += 1
            elif mode == "prepend":
                body = text.rstrip() + "\n\n" + body.lstrip()
                applied += 1
            elif mode in {"replace", "insert_after"} and anchor and anchor in body:
                at = body.index(anchor)
                if mode == "replace":
                    body = body[:at] + text + body[at + len(anchor):]
                else:
                    cut = at + len(anchor)
                    body = body[:cut] + "\n\n" + text + body[cut:]
                applied += 1
        if not applied:
            return ops, False
        draft.body_md = body
        draft.body_html = None
        session.commit()
    return [], True


@dataclass
class LLMConfig:
    """一次对话用哪家模型。密钥**只在内存里出现**，不写日志。"""

    base_url: str
    api_key: str
    model: str


def _args_model(name: str, schema: dict) -> type[BaseModel]:
    """我们的 JSON Schema → pydantic 模型（类型有限，映射可控）。"""
    fields: dict[str, Any] = {}
    required = set(schema.get("required") or [])
    for key, prop in (schema.get("properties") or {}).items():
        py = _PY_TYPES.get(prop.get("type", "string"), str)
        fields[key] = (py, ... if key in required else None)
    return create_model(f"{name}_args", **fields)


def _to_tool(spec: ToolSpec):
    """ToolSpec → pydantic-ai Tool。**同步 handler 会被框架丢进线程池**，
    所以这里在工具内部新建 Session（请求级 Session 不能跨线程）。"""
    from pydantic_ai import ModelRetry, Tool

    Args = _args_model(spec.name, spec.parameters)

    def _run_body(ctx, args: Args):  # noqa: ANN001 —— 真正的执行体（被 exec 出来的壳调用）
        payload = args.model_dump()
        try:
            with SessionLocal() as db:
                result = spec.handler(
                    ToolContext(
                        db=db,
                        user_id=ctx.deps.user_id,
                        scene_id=ctx.deps.scene_id,
                        scope=dict(ctx.deps.scope or {}),
                    ),
                    payload,
                )
        except Exception as exc:  # noqa: BLE001 —— 任何工具异常都不许炸整轮
            logger.warning("工具 %s 失败：%s", spec.name, exc)
            raise ModelRetry(f"{spec.name} 执行失败：{exc}") from exc
        data = result.data
        text = str(data)
        if len(text) > spec.max_result_chars:
            return text[: spec.max_result_chars] + "……（结果已截断）"
        return data

    # ⚠️ 为什么要 exec：本模块有 `from __future__ import annotations`，
    # 手写的 `def _call(ctx, args: Args)` 里 `Args` 会变成**字符串注解**，
    # pydantic-ai 在运行期解析类型时找不到它（实测 NameError）。
    # 用 exec 在命名空间里定义，注解就是**真的类对象**，框架能直接生成 schema。
    namespace = {"Args": Args, "_body": _run_body}
    exec(  # noqa: S102 —— 生成的源码是我们自己的常量，不含外部输入
        "def _call(ctx, args: Args):\n    return _body(ctx, args)\n",
        namespace,
    )
    _call = namespace["_call"]

    return Tool(
        function=_call,
        takes_ctx=True,
        name=spec.name,
        description=spec.description,
        timeout=spec.timeout_ms / 1000,
    )


def build_agent(scene: Scene, cfg: LLMConfig, model: Any = None):
    """Scene → Agent。`model` 参数给测试注入（FunctionModel），生产不传。"""
    from pydantic_ai import Agent
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # ⚠️ 必须在**构造模型之前**洗环境：httpx2 建 URLPattern 时会被 `[::1]` 弄崩
    sanitize_proxy_env()

    if model is None:
        model = OpenAIChatModel(
            cfg.model,
            provider=OpenAIProvider(base_url=cfg.base_url, api_key=cfg.api_key),
        )

    return Agent(
        model,
        output_type=scene.output_type,
        deps_type=ToolContext,
        system_prompt=scene.system_prompt,
        tools=[_to_tool(spec) for spec in tools_of(scene)],
        retries=2,
        tool_timeout=20,
    )


#: 工具结果给前端的摘要长度上限。原为 300/400，矩阵这类结构化结果会被切掉一半。
_EXCERPT_MAX = 1200


def _verified_block_ids(messages) -> set[str]:
    """工具**真返回过**的块号集合（用完整内容，不用截断的 excerpt）。

    ⚠️ 为什么不用流里的事件：`FunctionToolResultEvent.content` 可能为 None
    （实测 SSE 的 excerpt 全是 "None"）；消息历史里的 `ToolReturnPart` 才是完整结果。
    """
    from pydantic_ai.messages import RetryPromptPart, ToolReturnPart

    ids: set[str] = set()
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                ids.update(_BLOCK_ID_RE.findall(str(part.content)))
            elif isinstance(part, RetryPromptPart):
                continue  # 失败重试不算"返回过"
    return ids


def _steps_of(messages) -> list[dict]:
    """从历史里还原"人话轨迹"（前端「它查了什么」用它）。"""
    from pydantic_ai.messages import RetryPromptPart, ToolCallPart, ToolReturnPart

    steps: list[dict] = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolCallPart):
                steps.append(
                    {
                        "kind": "tool_call",
                        "name": part.tool_name,
                        "args": part.args,
                    }
                )
            elif isinstance(part, ToolReturnPart):
                body = str(part.content)
                steps.append(
                    {
                        "kind": "tool_result",
                        "name": part.tool_name,
                        "ok": True,
                        "excerpt": body[:_EXCERPT_MAX],
                    }
                )
            elif isinstance(part, RetryPromptPart):
                steps.append(
                    {
                        "kind": "tool_result",
                        "name": getattr(part, "tool_name", "") or "",
                        "ok": False,
                        "excerpt": str(part.content)[:_EXCERPT_MAX],
                    }
                )
    return steps


# ============================================================ 谎报执行结果的护栏
# 实测：模型只调了 read_draft，却在 answer 里写"已把标题改为…"，而 ops 为空、
# 草稿一个字没动。用户会以为改好了。规矩：**没有成功的写类工具结果、也没有 ops，
# 就不许出现"已改/已完成"的说法**；命中就给答案加一条纠正，并打标记供前端展示。
_WRITE_TOOLS = {
    "apply_style",
    "create_material",
    "create_collection",
    "memory_write",
    "assign_task",
}
_CLAIM_RE = re.compile(
    r"已(?:经)?[^。；\n]{0,14}(?:改|更新|写入|保存|创建|删除|设为|改成|调整为|插入|应用)"
)
_UNBACKED_NOTE = (
    "⚠️ 这一回合只读取了内容，**没有执行任何写入**。"
    "下面若出现“已改好 / 已完成”之类的说法，请以草稿实际内容为准。\n\n"
)


def _unbacked_claim(
    answer: str, steps: list[dict], ops: list[dict], wrote: bool = False
) -> bool:
    """答案自称做了写入，但既没有 ops、也没落库、也没有成功的写类工具结果。"""
    if not answer or ops or wrote:
        return False
    if not _CLAIM_RE.search(answer):
        return False
    for step in steps or []:
        if (
            step.get("kind") == "tool_result"
            and step.get("ok")
            and step.get("name") in _WRITE_TOOLS
        ):
            return False
    return True


def _decouple_payload(collected: dict[str, Any] | None) -> dict[str, Any]:
    """解耦开启时把本轮真实检索/块视图映射成可选追加字段（默认关闭返回空）。"""
    if not bool(getattr(settings, "docwise_decouple_enabled", False)):
        return {}
    if not collected:
        return {}
    return api_adapter.agent_decouple_payload(
        list(collected.get("results") or []),
        list(collected.get("chunks") or []),
    )


def _prompt_with_attachments(
    question: str,
    context_note: str,
    attachments: list[dict[str, str]] | None,
) -> Any:
    """纯文本问题保持原字符串；带图片时返回 pydantic-ai 的多模态内容列表。"""
    text = question if not context_note else f"{context_note}\n\n问题：{question}"
    if not attachments:
        return text
    import base64

    from pydantic_ai.messages import BinaryContent

    parts: list[Any] = [text]
    for item in attachments:
        try:
            raw = base64.b64decode(item.get("data") or "")
        except Exception:
            continue
        if not raw:
            continue
        mime = item.get("mime") or "image/png"
        if mime == "text/plain":
            try:
                body = raw.decode("utf-8", errors="replace")
            except Exception:
                continue
            parts[0] = f"{parts[0]}\n\n[附件：{item.get('name') or '文本'}]\n{body}"
            continue
        parts.append(
            BinaryContent(
                data=raw,
                media_type=mime,
                identifier=item.get("name") or None,
            )
        )
    return parts if len(parts) > 1 else parts[0]


async def run_scene(
    scene: Scene,
    question: str,
    *,
    user_id: int,
    scope: dict | None = None,
    cfg: LLMConfig,
    model: Any = None,
    attachments: list[dict[str, str]] | None = None,
) -> dict:
    """跑一次场景，返回 `{answer, sources, steps, usage, requests}`。"""
    from pydantic_ai.usage import UsageLimits

    scope = dict(scope or {})
    ctx = ToolContext(db=None, user_id=user_id, scene_id=scene.id, scope=scope)
    context_note = ""
    if scene.build_context is not None:
        try:
            context_note = scene.build_context(ctx) or ""
        except Exception as exc:  # noqa: BLE001 —— 上下文构造失败不该拖垮对话
            logger.warning("场景 %s 构造上下文失败：%s", scene.id, exc)

    prompt = _prompt_with_attachments(question, context_note, attachments)
    agent = build_agent(scene, cfg, model=model)
    with agent_adapter.collect_retrieval_results() as collected:
        result = await agent.run(
            prompt,
            deps=ctx,
            usage_limits=UsageLimits(
                request_limit=_REQUEST_LIMIT, tool_calls_limit=_TOOL_CALL_LIMIT
            ),
        )

    output, verify_notes = _run_verify(scene, ctx, result.output)
    answer = getattr(output, "answer", "") or ""
    sources = list(getattr(output, "source_block_ids", []) or [])
    # 写作侧的两条通道（与 stream_scene 保持一致，非流式也要给）
    revisions = [
        {
            "original": getattr(item, "original", ""),
            "revised": getattr(item, "revised", ""),
            "reason": getattr(item, "reason", ""),
        }
        for item in (getattr(output, "revisions", []) or [])
    ]
    ops = [
        {
            "mode": getattr(item, "mode", ""),
            "text": getattr(item, "text", ""),
            "anchor": getattr(item, "anchor", ""),
            "reason": getattr(item, "reason", ""),
        }
        for item in (getattr(output, "ops", []) or [])
    ]

    # 非流式以前只把 ops 返回给前端、**从不落库**：模型说"已改"，草稿却没动。
    # 与流式对齐，服务端先写；写成功就不再是"谎报"。
    ops, ops_persisted = _persist_ops_to_draft(ctx, ops)
    steps = _steps_of(result.all_messages())
    claim_unbacked = _unbacked_claim(answer, steps, ops, ops_persisted)
    if claim_unbacked:
        answer = _UNBACKED_NOTE + answer
    # 出处校验：只留**工具真的返回过**的块号（模型编的一律剔掉）
    # 块号形状是 `p<页>_b<块>`（如 p0_b3）；工具结果可能是 dict 的 repr，用正则取。
    seen: set[str] = set()
    for step in steps:
        if step["kind"] == "tool_result" and step.get("ok"):
            seen.update(_BLOCK_ID_RE.findall(str(step.get("excerpt", ""))))
    verified = [sid for sid in sources if sid in seen]

    usage = result.usage
    from ..decouple.answer_validation import build_agent_diagnostics

    diagnostics = build_agent_diagnostics(
        answer=answer,
        sources=verified,
        dropped_sources=[sid for sid in sources if sid not in verified],
        question=question,
        usage={"requests": getattr(usage, "requests", None)},
        collected=collected,
    )
    return {
        "answer": answer,
        "claim_without_write": claim_unbacked,
        "draft_changed": ops_persisted,
        "sources": verified,
        "dropped_sources": [sid for sid in sources if sid not in verified],
        "revisions": revisions,
        "ops": ops,
        "notes": verify_notes,
        "steps": steps,
        "usage": {
            "requests": getattr(usage, "requests", None),
            "tool_calls": getattr(usage, "tool_calls", None),
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
        },
        "history_json": result.all_messages_json().decode("utf-8"),
        **_decouple_payload(collected),
        **diagnostics,
    }



# ============================================================ 流式 JSON → 文本
# JSON 字符串转义 → 真实字符（`\uXXXX` 单独处理）
_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _partial_json_string(raw: str, key: str) -> str:
    """从**可能还没写完**的 JSON 文本里，抽出 `key` 对应字符串的已收到部分。

    为什么要写这个：结构化输出时答案是 JSON 参数流（`{"answer": "……"`），
    直接等整条 JSON 收完再显示 = 用户看到"憋一大坨"。这里按字符扫，
    遇到不完整的转义（例如 `\\` 后面还没来字符、`\\u12` 还差两位）就停住，
    等下一批数据再继续——**只返回已经能确定的那部分**。

    ⚠️ 不处理 `key` 出现在别处（嵌套）的情况：我们只认第一个 `"answer"`，
    因为 `WriteAnswer` / `AskAnswer` 的 answer 都是顶层字段。
    """
    marker = f'"{key}"'
    at = raw.find(marker)
    if at < 0:
        return ""
    i = at + len(marker)
    # 跳过空白与冒号
    while i < len(raw) and raw[i] in " \t\r\n:":
        i += 1
    if i >= len(raw) or raw[i] != '"':
        return ""
    i += 1
    out: list[str] = []
    while i < len(raw):
        ch = raw[i]
        if ch == '"':
            break  # 字符串收尾
        if ch == "\\":
            if i + 1 >= len(raw):
                break  # 转义还没写完
            nxt = raw[i + 1]
            if nxt == "u":
                hex_part = raw[i + 2 : i + 6]
                if len(hex_part) < 4 or any(
                    c not in "0123456789abcdefABCDEF" for c in hex_part
                ):
                    break
                out.append(chr(int(hex_part, 16)))
                i += 6
                continue
            if nxt not in _ESCAPES:
                break
            out.append(_ESCAPES[nxt])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _run_verify(scene: Scene, ctx: ToolContext, output):
    """跑场景的收尾校验（没挂钩子就原样返回）。返回 (output, notes)。"""
    hook = getattr(scene, "verify", None)
    if hook is None:
        return output, []
    try:
        return hook(ctx, output)
    except Exception as exc:  # noqa: BLE001 —— 校验不该把整轮弄挂
        logger.warning("场景 %s 收尾校验失败：%s", scene.id, exc)
        return output, ["收尾校验没跑成，建议未核对"]


async def stream_scene(
    scene: Scene,
    question: str,
    *,
    user_id: int,
    scope: dict | None = None,
    cfg: LLMConfig,
    model: Any = None,
    attachments: list[dict[str, str]] | None = None,
):
    """流式跑一次场景，逐步 `yield` 事件（见模块 docstring 的形状）。

    ⚠️ 事件的**类型名**是我们自己的（`tool_call`/`tool_result`/`delta`/`final`），
    前端不依赖 pydantic-ai 的类型——换引擎时前端不用改。
    """
    from pydantic_ai import AgentRunResultEvent
    from pydantic_ai.messages import (
        FunctionToolCallEvent,
        FunctionToolResultEvent,
        PartDeltaEvent,
        RetryPromptPart,
        TextPartDelta,
        ThinkingPartDelta,
        ToolCallPartDelta,
    )
    from pydantic_ai.usage import UsageLimits

    scope = dict(scope or {})
    ctx = ToolContext(db=None, user_id=user_id, scene_id=scene.id, scope=scope)
    context_note = ""
    if scene.build_context is not None:
        try:
            context_note = scene.build_context(ctx) or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("场景 %s 构造上下文失败：%s", scene.id, exc)
    prompt = _prompt_with_attachments(question, context_note, attachments)

    agent = build_agent(scene, cfg, model=model)
    yield {"type": "start", "scene": scene.id, "model": cfg.model}

    # 这一轮有没有动过库里的稿子（改版式）
    draft_touched = False
    # `final_result` 的 args 流累加器（按 tool_call_id 隔离，避免多轮串味）
    final_args: dict[str, str] = {}
    final_sent: dict[str, str] = {}

    try:
        with agent_adapter.collect_retrieval_results() as collected:
            async with agent.run_stream_events(
                prompt,
                deps=ctx,
                usage_limits=UsageLimits(
                    request_limit=_REQUEST_LIMIT, tool_calls_limit=_TOOL_CALL_LIMIT
                ),
            ) as stream:
                async for event in stream:
                    if isinstance(event, FunctionToolCallEvent):
                        part = event.part
                        if str(part.tool_name) in _DRAFT_MUTATING_TOOLS:
                            draft_touched = True
                        if str(part.tool_name).endswith("final_result"):
                            # 收尾不是"查"；正文另走 args 流（见下面的 Delta 分支）
                            continue
                        yield {
                            "type": "tool_call",
                            "name": part.tool_name,
                            "args": part.args,
                        }
                    elif isinstance(event, FunctionToolResultEvent):
                        name = getattr(event.part, "tool_name", "") or ""
                        if str(name).endswith("final_result"):
                            continue
                        failed = isinstance(event.part, RetryPromptPart)
                        # 优先用工具自己给的摘要（关键数字别被 400 字截断吃掉）
                        summary = str(getattr(event.part, "summary", "") or "")
                        full_text = summary or str(event.content)
                        yield {
                            "type": "tool_result",
                            "name": name,
                            "ok": not failed,
                            "excerpt": full_text[:_EXCERPT_MAX],
                        }
                    elif isinstance(event, PartDeltaEvent):
                        delta = event.delta
                        # 思考片段（reasoner 类模型）：只在"过程"里显示
                        if isinstance(delta, ThinkingPartDelta) and delta.content_delta:
                            yield {"type": "thinking", "text": delta.content_delta}
                        elif isinstance(delta, TextPartDelta) and delta.content_delta:
                            yield {"type": "delta", "text": delta.content_delta}
                        elif isinstance(delta, ToolCallPartDelta):
                            # ⭐ 结构化输出：答案是 `final_result` 的 **JSON 参数流**。
                            # 这里边收边剥 `answer`，把"新增的那几个字"当 delta 发出去，
                            # 前端才会像 ChatGPT / DeepSeek 那样逐字长出来。
                            args_delta = getattr(delta, "args_delta", None)
                            if args_delta:
                                key = getattr(delta, "tool_call_id", "") or "final"
                                acc = final_args.get(key, "") + str(args_delta)
                                final_args[key] = acc
                                if '"answer"' in acc:
                                    now = _partial_json_string(acc, "answer")
                                    sent = final_sent.get(key, "")
                                    if len(now) > len(sent) and now.startswith(sent):
                                        delta_text = now[len(sent) :]
                                        yield {"type": "delta", "text": delta_text}
                                        final_sent[key] = now
                    elif isinstance(event, AgentRunResultEvent):
                        result = event.result
                        output, verify_notes = _run_verify(scene, ctx, result.output)
                        sources = list(getattr(output, "source_block_ids", []) or [])
                        revisions = [
                            {
                                "original": getattr(item, "original", ""),
                                "revised": getattr(item, "revised", ""),
                                "reason": getattr(item, "reason", ""),
                            }
                            for item in (getattr(output, "revisions", []) or [])
                        ]
                        # 直接写进正文的操作（用户已取消"不代写"红线）
                        ops = [
                            {
                                "mode": getattr(item, "mode", ""),
                                "text": getattr(item, "text", ""),
                                "anchor": getattr(item, "anchor", ""),
                                "reason": getattr(item, "reason", ""),
                            }
                            for item in (getattr(output, "ops", []) or [])
                        ]
                        ops, ops_persisted = _persist_ops_to_draft(ctx, ops)
                        draft_touched = draft_touched or ops_persisted
                        steps = _steps_of(result.all_messages())
                        # 从消息历史里取**完整**工具结果来校验出处
                        seen = _verified_block_ids(result.all_messages())
                        usage = result.usage
                        answer_now = getattr(output, "answer", "") or ""
                        claim_unbacked = _unbacked_claim(
                            answer_now, steps, ops, draft_touched
                        )
                        if claim_unbacked:
                            answer_now = _UNBACKED_NOTE + answer_now
                        verified_now = [sid for sid in sources if sid in seen]
                        dropped_now = [sid for sid in sources if sid not in seen]
                        from ..decouple.answer_validation import (
                            build_agent_diagnostics,
                        )

                        diagnostics_now = build_agent_diagnostics(
                            answer=answer_now,
                            sources=verified_now,
                            dropped_sources=dropped_now,
                            question=question,
                            usage={"requests": getattr(usage, "requests", None)},
                            collected=collected,
                        )
                        yield {
                            "type": "final",
                            "model": cfg.model,
                            "revisions": revisions,
                            "ops": ops,
                            "notes": verify_notes,
                            "answer": answer_now,
                            "claim_without_write": claim_unbacked,
                            "sources": verified_now,
                            "dropped_sources": dropped_now,
                            "steps": steps,
                            # 改过版式就让前端重拉草稿（撤销走版本历史）
                            "draft_changed": draft_touched,
                            "usage": {
                                "requests": getattr(usage, "requests", None),
                                "tool_calls": getattr(usage, "tool_calls", None),
                            },
                            **_decouple_payload(collected),
                            **diagnostics_now,
                        }
    except Exception as exc:  # noqa: BLE001 —— 流式失败要**说人话**，不是静默断流
        logger.warning("流式跑场景 %s 失败：%s", scene.id, exc)
        yield {"type": "error", "message": _human_error(exc)}


def _human_error(exc: Exception) -> str:
    """把底层异常翻成用户能懂的一句话（不暴露库名与英文术语）。

    为什么单独一个函数：页面上直接印 `UsageLimitExceeded` + 文档链接，
    既看不懂又像崩溃；而"查得太多"其实是正常的预算保护。
    """
    from ..providers.errors import ProviderError

    if isinstance(exc, ProviderError):
        return exc.user_message
    name = type(exc).__name__
    text = str(exc)
    if "UsageLimit" in name or "request_limit" in text or "tool_calls_limit" in text:
        return (
            "这次查得有点多，超出单轮预算了。"
            "可以把问题问得更具体一点（比如只问某一节），或者再试一次。"
        )
    if "RateLimit" in name or "429" in text:
        return "模型服务限流了，等一会再试。"
    if "Timeout" in name or "timeout" in text.lower():
        return "模型响应超时了，等一下再试。"
    if "Authentication" in name or "401" in text or "API key" in text:
        return "模型密钥不对或已失效：点输入框右边的模型名重新填一下。"
    if "Connection" in name or "Connect" in text:
        return "连不上模型服务：检查网络或接口地址。"
    low = text.lower()
    if (
        "invalid image" in low
        or "image_url" in low
        or "content[1]" in low
        or "multimodal" in low
        or "vision" in low
        or "unsupported content" in low
    ):
        return "当前模型不支持图片输入，请切换到支持视觉的模型（如 gpt-4o 等）后再试。"
    return f"这轮没跑完（{text[:120]}）。可以再试一次。"
