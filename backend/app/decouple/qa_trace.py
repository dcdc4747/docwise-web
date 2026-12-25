"""W4.6 逐题 QA Trace（契约 §19.5）：构造、脱敏、可选落盘。

- 默认不落盘（`docwise_qa_trace_enabled=False`）；开启时按天写 JSONL 到
  `DOCWISE_QA_TRACE_DIR`（默认 `data/logs/qa_trace/`）；
- trace 只由受控字段组成，不包含 API Key / 请求头 / 环境变量；
- `AskRequest.debug=True` 时由 ask.py 内联返回 `qa_trace`。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_WRITE_LOCK = threading.Lock()


def new_trace_id() -> str:
    return uuid.uuid4().hex


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def trace_dir() -> Path:
    raw = os.environ.get("DOCWISE_QA_TRACE_DIR", "").strip()
    if raw:
        return Path(raw)
    try:
        from .. import storage

        return Path(storage.DATA_DIR) / "logs" / "qa_trace"
    except Exception:  # noqa: BLE001 - 兜底到当前目录下 logs/qa_trace
        return Path("logs") / "qa_trace"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def build_trace(
    *,
    trace_id: str | None = None,
    task_id: int,
    question: str,
    mode: str,
    query_analysis: dict[str, Any],
    retrieval: dict[str, Any] | None,
    context_pack: dict[str, Any],
    context_text: str,
    source_ids: list[str],
    model_meta: dict[str, Any] | None,
    answer: str,
    answer_status: str,
    claims: list[dict[str, Any]],
    citation_check: dict[str, Any] | None,
    latency_ms: int,
    error_code: str | None = None,
    memory_hint_chars: int = 0,
    evidence_level: str | None = None,
    inference_only: bool = False,
    supporting_excerpt: str = "",
    unresolved_parts: list[Any] | None = None,
    question_parts: list[Any] | None = None,
    supplementary_recall: dict[str, Any] | None = None,
    refusal_reason: str | None = None,
    valid_claim_ids: list[str] | None = None,
    unresolved: list[Any] | None = None,
    context_roles: list[Any] | None = None,
) -> dict[str, Any]:
    """构造契约 §19.5 形状的 trace（确定性键集合，可 JSON 序列化）。"""
    context_sha = hashlib.sha256((context_text or "").encode("utf-8")).hexdigest()
    model = dict(model_meta or {})
    trace = {
        "trace_id": trace_id or new_trace_id(),
        "timestamp": _iso_now(),
        "task_id": int(task_id),
        "question": str(question or ""),
        "mode": str(mode or ""),
        "query_analysis": _json_safe(query_analysis or {}),
        "retrieval": _json_safe(retrieval),
        "context_pack": {
            "stats": _json_safe((context_pack or {}).get("stats") or {}),
            "blocks": _json_safe(
                [
                    {
                        "source_id": block.get("source_id"),
                        "role": block.get("role"),
                        "chars": block.get("chars"),
                        "truncated": block.get("truncated"),
                        "relation": block.get("relation"),
                        "reasons": list(block.get("reasons") or []),
                    }
                    for block in ((context_pack or {}).get("blocks") or [])
                    if isinstance(block, dict)
                ]
            ),
            "excluded": _json_safe((context_pack or {}).get("excluded") or []),
            "context_sha256": context_sha,
            "context_text": str(context_text or ""),
        },
        "source_ids": [str(item) for item in (source_ids or [])],
        "model": {
            "answer_model": model.get("answer_model"),
            "json_mode": bool(model.get("json_mode", False)),
            "repair_attempts": int(model.get("repair_attempts", 0) or 0),
            "request_count": int(model.get("request_count", 0) or 0),
            "http_posts": int(
                model.get("http_posts", model.get("request_count", 0)) or 0
            ),
            "tokens": _json_safe(
                model.get("tokens")
                or {
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "total_tokens": None,
                    "available": False,
                }
            ),
            "json_status": model.get("json_status"),
            "raw_output": model.get("raw_output") or "",
            "provider_error": model.get("provider_error"),
        },
        "answer": {
            "text": str(answer or ""),
            "status": str(answer_status or ""),
            "refusal_reason": refusal_reason,
            "claims": _json_safe(claims or []),
            "valid_claim_ids": list(valid_claim_ids or []),
            "evidence_level": evidence_level,
            "inference_only": bool(inference_only),
            "supporting_excerpt": str(supporting_excerpt or ""),
            "unresolved_parts": _json_safe(list(unresolved_parts or [])),
            "question_parts": _json_safe(list(question_parts or [])),
            "unresolved": _json_safe(list(unresolved or [])),
        },
        "context_roles": _json_safe(context_roles),
        "supplementary_recall": _json_safe(supplementary_recall),
        "citation_check": _json_safe(citation_check),
        "latency_ms": int(latency_ms),
        "error_code": error_code,
        "memory_hint_chars": int(memory_hint_chars or 0),
    }
    return trace


def record_trace(trace: dict[str, Any]) -> str | None:
    """按开关写 JSONL（失败不影响问答，返回 None）。"""
    try:
        from ..config import settings

        if not bool(getattr(settings, "docwise_qa_trace_enabled", False)):
            return None
        target_dir = trace_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        path = target_dir / f"{day}.jsonl"
        line = json.dumps(_json_safe(trace), ensure_ascii=False)
        with _WRITE_LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return str(path)
    except Exception:  # noqa: BLE001 - trace 落盘失败不影响问答
        return None


def trace_response_fields(trace: dict[str, Any], *, debug: bool) -> dict[str, Any]:
    fields: dict[str, Any] = {"qa_trace_id": trace.get("trace_id")}
    if debug:
        fields["qa_trace"] = trace
    return fields
