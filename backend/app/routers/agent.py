"""Agent 路由（N46–N50，契约 74 → 79）。

P0 先做**非流式**：一次请求把"回答 + 轨迹 + 用量"一起返回（SSE 留到 P1）。
这样前端能先把界面做出来，后端也能独立验收。

⚠️ 密钥只写不读：`GET /config` 永远不含明文。
"""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agent import config_store, registry, runtime
from ..deps import get_current_user, get_db
from ..models import User

router = APIRouter(prefix="/api/agent", tags=["agent"])


class ConfigIn(BaseModel):
    base_url: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=128)
    tier: str = Field(default="standard", max_length=16)
    # 不传 = 不动原密钥（PUT 的常见误用是"不传就清空"）
    api_key: str | None = Field(default=None, max_length=512)
    # 每板块单独指定模型：{"write_compose": "deepseek-reasoner"}；空/不传 = 跟随全局
    scene_models: dict[str, str] | None = Field(default=None)


class AttachmentIn(BaseModel):
    """问答附件（仅图片）：前端传 base64（可带 data URL 前缀），由后端转成多模态内容。"""

    name: str = Field(default="图片", max_length=255)
    mime: str = Field(min_length=3, max_length=64)
    data: str = Field(min_length=4, max_length=8_000_000)


class ChatIn(BaseModel):
    scene: str = Field(default="read_ask", max_length=64)
    question: str = Field(min_length=1, max_length=2000)
    # 页面带来的上下文，只收白名单字段（不许塞任意对象）
    scope: dict[str, Any] = Field(default_factory=dict)
    # 可选：本次请求临时用某个 key（**不落库**，给"不想存密钥"的人）
    override: dict[str, str] | None = None
    # 可选：图片附件（最多 4 张，单张 ≤5MB；需要所选模型支持视觉输入）
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=4)


_ALLOWED_IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
_ALLOWED_TEXT_MIMES = {"text/plain"}


def _prepare_attachments(items: list[AttachmentIn]) -> list[dict[str, str]]:
    """校验附件并统一成裸 base64；图片交给多模态模型，文本附件拼进问题上下文。"""
    import base64

    out: list[dict[str, str]] = []
    for item in items or []:
        mime = (item.mime or "").strip().lower()
        if mime not in _ALLOWED_IMAGE_MIMES and mime not in _ALLOWED_TEXT_MIMES:
            raise HTTPException(status_code=400, detail="暂只支持 PNG / JPEG / WebP / GIF 图片或文本文件")
        raw = (item.data or "").strip()
        if raw.startswith("data:") and "," in raw:
            raw = raw.split(",", 1)[1]
        try:
            data = base64.b64decode(raw, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="附件不是有效的数据") from None
        if not data:
            raise HTTPException(status_code=400, detail="附件内容为空")
        limit = 5 * 1024 * 1024 if mime in _ALLOWED_IMAGE_MIMES else 2 * 1024 * 1024
        if len(data) > limit:
            raise HTTPException(status_code=400, detail="图片不能超过 5MB，文本附件不能超过 2MB")
        out.append({
            "name": (item.name or "附件").strip()[:255],
            "mime": mime,
            "data": base64.b64encode(data).decode("ascii"),
        })
    return out


_SCOPE_KEYS = {"task_id", "draft_id", "selection", "page"}
# W4.7 P0：Agent 链路结构化诊断投影（只追加；旧字段不变）
_AGENT_DIAG_KEYS = (
    "answer_status",
    "refusal_reason",
    "claims",
    "claims_available",
    "valid_claim_ids",
    "citation_check",
    "json_status",
    "request_count",
    "qa_trace_id",
    "evidence_level",
    "inference_only",
    "supporting_excerpt",
    "unresolved_parts",
    "question_parts",
    "unresolved",
    "context_roles",
    "context_role_summary",
    "supplementary_recall",
)


@router.get("/scenes")
def list_scenes() -> dict:
    """可用场景（前端据此渲染；加场景不用改前端）。"""
    return {
        "items": [
            {
                "id": scene.id,
                "title": scene.title,
                "status": scene.status,
                "default_tier": scene.default_tier,
                "packs": list(scene.packs),
                # ⭐ 工具清单：能力边界是可核对的事实（用户问"它到底能干什么"）
                "tools": [spec.name for spec in registry.tools_of(scene)],
            }
            for scene in registry.scenes().values()
        ]
    }


@router.get("/config")
def get_config(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    return config_store.public_view(db, user.id)


@router.put("/config")
def put_config(
    payload: ConfigIn,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    if payload.tier not in {"fast", "standard", "strong"}:
        raise HTTPException(
            status_code=400, detail="tier 只能是 fast / standard / strong"
        )
    try:
        config_store.save(
            db,
            user.id,
            base_url=payload.base_url,
            model=payload.model,
            tier=payload.tier,
            api_key=payload.api_key,
            scene_models=payload.scene_models,
        )
    except RuntimeError as exc:
        # 没有 DOCWISE_SECRET：拒绝落库并说清楚（不偷偷用写死的常量）
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return config_store.public_view(db, user.id)


@router.delete("/config")
def delete_config(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    config_store.clear(db, user.id)
    return config_store.public_view(db, user.id)


def _cfg_with_scene_model(db: Session, user_id: int, scene_id: str, cfg):
    """把「按板块指定的模型」套到已解析的配置上。

    优先级：**请求里显式给的 model > 板块指定 > 全局已存 > 服务端默认**。
    第一项由 `resolve()` 已经处理（它会把 override 填进 cfg），这里只补中间一层。
    """
    override = config_store.scene_model(db, user_id, scene_id)
    if not override:
        return cfg
    return type(cfg)(
        base_url=cfg.base_url,
        model=override,
        api_key=cfg.api_key,
        tier=cfg.tier,
        source=f"{cfg.source}+scene",
    )


@router.post("/chat")
async def chat(
    payload: ChatIn,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """跑一次场景。**先把能报的错报干净**，别让用户打完字才 500。"""
    try:
        scene = registry.scene_or_404(payload.scene)
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail=f"没有这个场景：{payload.scene}"
        ) from exc
    if scene.status != "ready":
        raise HTTPException(
            status_code=400,
            detail=f"场景「{scene.title}」还没开放（status={scene.status}）",
        )

    scope = {k: v for k, v in (payload.scope or {}).items() if k in _SCOPE_KEYS}
    cfg = config_store.resolve(db, user.id, payload.override)
    # 没在请求里指定 model 时，才让板块覆盖生效（请求显式给的最优先）
    if not (payload.override or {}).get("model"):
        cfg = _cfg_with_scene_model(db, user.id, scene.id, cfg)
    if not cfg.api_key:
        raise HTTPException(
            status_code=400,
            detail=(
                "还没配模型：去 ⚙️ 填一个"
                "（或让管理员在 .env 里配 DEEPSEEK_API_KEY）"
            ),
        )

    attachments = _prepare_attachments(payload.attachments)
    result = await runtime.run_scene(
        scene,
        payload.question.strip(),
        user_id=user.id,
        scope=scope,
        cfg=runtime.LLMConfig(
            base_url=cfg.base_url, api_key=cfg.api_key, model=cfg.model
        ),
        attachments=attachments,
    )
    # 台账：记"用了哪家模型、调了几次工具"，**不记 prompt 全文、不记 key**
    try:
        from ..ledger import record_ask

        record_ask(
            user_id=user.id,
            task_id=scope.get("task_id"),
            question=payload.question.strip(),
            answer=result["answer"],
            source_ids=result["sources"],
            mode=f"agent:{scene.id}",
        )
    except Exception:  # noqa: BLE001 —— 台账失败不影响回答
        pass
    response = {
        "answer": result["answer"],
        "sources": result["sources"],
        "dropped_sources": result["dropped_sources"],
        # 与 /chat/stream 的 final 对齐：前端要据此判断"是否真写了稿"
        "revisions": result.get("revisions") or [],
        "ops": result.get("ops") or [],
        "claim_without_write": bool(result.get("claim_without_write")),
        "draft_changed": bool(result.get("draft_changed")),
        "steps": result["steps"],
        "usage": result["usage"],
        "scene": scene.id,
        "model": cfg.model,
        "config_source": cfg.source,
    }
    # 解耦期只追加可选字段（retrieval/evidence/chunks）；旧字段与缺省行为不变
    for key in ("retrieval", "evidence", "chunks"):
        if result.get(key) is not None:
            response[key] = result[key]
    # W4.7 P0：Agent 链路结构化诊断字段（只追加，旧字段不变）
    for key in _AGENT_DIAG_KEYS:
        if key in result:
            response[key] = result[key]
    return response


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatIn,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> StreamingResponse:
    """流式版（SSE）：边跑边吐 `tool_call` / `tool_result` / `delta` / `final`。

    为什么要它：非流式要等模型全部跑完（实测 8.7 秒）才有第一个字，
    用户会以为卡住了；流式能让"它正在查什么"**实时**亮起来。
    """
    try:
        scene = registry.scene_or_404(payload.scene)
    except KeyError as exc:
        raise HTTPException(
            status_code=404, detail=f"没有这个场景：{payload.scene}"
        ) from exc
    if scene.status != "ready":
        raise HTTPException(
            status_code=400,
            detail=f"场景「{scene.title}」还没开放（status={scene.status}）",
        )

    scope = {k: v for k, v in (payload.scope or {}).items() if k in _SCOPE_KEYS}
    cfg = config_store.resolve(db, user.id, payload.override)
    if not cfg.api_key:
        raise HTTPException(
            status_code=400,
            detail=(
                "还没配模型：去 ⚙️ 填一个"
                "（或让管理员在 .env 里配 DEEPSEEK_API_KEY）"
            ),
        )

    # 与 /chat 同一口径：请求显式给的 model 最优先，其次板块覆盖
    if not (payload.override or {}).get("model"):
        cfg = _cfg_with_scene_model(db, user.id, scene.id, cfg)

    llm = runtime.LLMConfig(
        base_url=cfg.base_url, api_key=cfg.api_key, model=cfg.model
    )
    attachments = _prepare_attachments(payload.attachments)

    async def _events():
        # ⚠️ 每个事件一行 `data: {...}`（SSE 规范），`ensure_ascii=False` 保中文
        async for event in runtime.stream_scene(
            scene,
            payload.question.strip(),
            user_id=user.id,
            scope=scope,
            cfg=llm,
            attachments=attachments,
        ):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
