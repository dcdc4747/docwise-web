"""受控视觉补读服务（阶段1 / C2，契约 §4）。

- 接口：`read_region(db, *, user_id, task_id, req: VisionRequest) -> VisionResult`；
- 仅按需触发（表格/图/公式/用户明确提问由调用方决定）；默认关闭
  （`DOCWISE_STAGE1_VISION_READ`，由 `app.config.settings` 预置）；
- 状态枚举：`ok | disabled | unavailable | invalid_request | no_region |
  budget_exceeded | invalid_response | rate_limited | timeout`；
- 失败时 `status != ok`、`text=""`、`error` 为中文可读原因，**不伪造视觉证据**、
  不把文本证据标成视觉核验；视觉结果默认 `evidence_status="visual_only"`，只有
  数字/实体能在文本层原文命中且无表格结构冲突时才升 `verified_cross_modal`；
- 缓存键 `(task_id, page, bbox, model)`（命中不重复调用；失败不缓存为成功）；
- 每任务/每日图片预算常量在模块内，超限返回 `budget_exceeded`；
- Key 只读环境变量/配置 `ZHIPU_API_KEY`，不打印、不落日志。
"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..engine.paths import engine_python
from ..models import Task, TaskBlock

# 预算常量（图片张数；按任务 / 按自然日）
MAX_IMAGES_PER_TASK = 3
MAX_IMAGES_PER_DAY = 30
DEFAULT_DPI = 150
TIMEOUT_SECONDS = 60.0
MAX_RETRIES = 2
MAX_IMAGE_BYTES = 3_000_000
MAX_TOKENS = 1024
DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"

_RETRYABLE_STATUS = (429, 500, 502, 503, 504)
_ANSWER_STATUSES = (
    "verified_text",
    "verified_cross_modal",
    "visual_only",
    "ocr_unverified",
    "conflict",
    "unverified",
)

_NUM_RE = re.compile(r"(?<![A-Za-z0-9.])[-−]?\d[\d,]*(?:\.\d+)?\s*(?:%|％)?")
_QUOTED_RE = re.compile(r"[\"“”'‘’《》]([^\"“”'‘’《》]{2,60})[\"“”'‘’《》]")
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "has", "have", "not", "but", "its", "they", "their", "there", "which",
    "using", "used", "show", "shows", "figure", "table", "answer", "image",
    "value", "values", "based", "only", "cannot", "confirm", "unreadable",
}

_CACHE: dict[tuple, dict] = {}
_TASK_COUNTS: dict[int, int] = {}
_DAY_COUNTS: dict[str, int] = {}
_LOCK = threading.Lock()
_SLEEP = time.sleep


class VisionRequest(BaseModel):
    page: int = Field(ge=1)
    block_ids: list[str] = Field(default_factory=list, max_length=20)
    bbox: list[float] | None = None
    question: str = Field(min_length=1, max_length=1000)
    reason: str | None = Field(default=None, max_length=32)


# ---------------------------------------------------------------------------
# 配置（只读 settings / 环境变量）
# ---------------------------------------------------------------------------


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off", ""):
        return False
    return default


def switch_enabled() -> bool:
    default = bool(getattr(settings, "docwise_stage1_vision_read", False))
    return _env_bool("DOCWISE_STAGE1_VISION_READ", default)


def _model() -> str:
    raw = os.environ.get("DOCWISE_STAGE1_VISION_MODEL")
    if raw is None:
        raw = getattr(settings, "docwise_stage1_vision_model", "glm-4v-flash")
    return (raw or "glm-4v-flash").strip()


def _api_key() -> str | None:
    key = os.environ.get("ZHIPU_API_KEY") or getattr(
        settings, "zhipu_api_key", None
    )
    return (key or "").strip() or None


def _base_url() -> str:
    raw = os.environ.get("ZHIPU_BASE_URL") or getattr(
        settings, "zhipu_base_url", None
    )
    return (raw or DEFAULT_BASE_URL).strip().rstrip("/")


def _reset_runtime_state() -> None:
    """测试辅助：清空进程内缓存与预算计数。"""
    with _LOCK:
        _CACHE.clear()
        _TASK_COUNTS.clear()
        _DAY_COUNTS.clear()


# ---------------------------------------------------------------------------
# 渲染（通过 engine venv 的 PyMuPDF 子进程，不在后端加依赖）
# ---------------------------------------------------------------------------

_RENDER_SCRIPT = r'''
import argparse, json
from pathlib import Path

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--page", type=int, required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--bbox", default="")
    ap.add_argument("--dpi", type=int, default=150)
    a = ap.parse_args()
    try:
        import fitz
        with fitz.open(a.input) as doc:
            if a.page < 1 or a.page > doc.page_count:
                raise ValueError("页码超出范围")
            page = doc.load_page(a.page - 1)
            clip = None
            if a.bbox:
                parts = [float(x) for x in a.bbox.split(",")]
                if len(parts) != 4:
                    raise ValueError("bbox 需要 4 个坐标")
                clip = fitz.Rect(*parts) & page.rect
                if clip.is_empty:
                    raise ValueError("bbox 与页面无交集")
            pix = page.get_pixmap(dpi=a.dpi, clip=clip, alpha=False)
            Path(a.output).write_bytes(pix.tobytes("png"))
        print(json.dumps({"ok": True}))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''


class _RenderError(RuntimeError):
    def __init__(self, message: str, kind: str = "unavailable") -> None:
        super().__init__(message)
        self.kind = kind


def _render_python() -> str | None:
    env_python = os.environ.get("DOCWISE_STAGE1_VISION_PYTHON") or os.environ.get(
        "DOCWISE_ENGINE_PYTHON"
    )
    if env_python:
        return env_python
    return engine_python()


def _render_pdf_region(
    pdf_path: str, page: int, bbox: list[float] | None, dpi: int
) -> bytes:
    python = _render_python()
    if not python:
        raise _RenderError("未找到 PyMuPDF 渲染环境（engine/.venv 未安装）")
    with tempfile.TemporaryDirectory(prefix="docwise_vision_") as tmp:
        script = Path(tmp) / "render.py"
        out = Path(tmp) / "region.png"
        script.write_text(_RENDER_SCRIPT, encoding="utf-8")
        cmd = [
            python,
            str(script),
            "--input",
            pdf_path,
            "--page",
            str(page),
            "--output",
            str(out),
            "--dpi",
            str(dpi),
        ]
        if bbox:
            cmd.extend(["--bbox", ",".join(str(v) for v in bbox)])
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise _RenderError(f"渲染失败：{exc}") from exc
        output = (proc.stdout or b"").decode("utf-8", errors="replace")
        if proc.returncode != 0 or not out.exists():
            kind = (
                "no_region"
                if ("页码超出范围" in output or "bbox" in output)
                else "unavailable"
            )
            raise _RenderError(f"渲染失败：{output[-200:].strip()}", kind)
        return out.read_bytes()


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    return None


# ---------------------------------------------------------------------------
# 模型调用
# ---------------------------------------------------------------------------


class _VisionCallError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: str = "unavailable",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def _build_prompt(
    question: str,
    page: int,
    reason: str | None,
    width_px: int | None,
    height_px: int | None,
) -> str:
    size_line = (
        f"图像像素尺寸：宽 {width_px} px，高 {height_px} px。"
        if width_px and height_px
        else ""
    )
    return (
        "你是文档问答的视觉补读器。只依据本轮提供的这一张图像作答，"
        "不使用外部知识，不猜测、不编造。\n"
        f"用途：{reason or '补充读取'}；页码：第 {page} 页（1 起）。{size_line}\n"
        f"问题：{question}\n\n"
        "请只输出一个 JSON 对象（不要 Markdown 代码块、不要额外文字），字段固定：\n"
        '{"answer": "简洁答案；保持原文的大小写、上下标、括号和单位", '
        '"evidence_quote": "支撑答案的图像内短原文或图形标签（≤60 字）", '
        '"numbers": ["答案中出现的所有数值，原样字符串"], '
        '"entities": ["答案中的关键实体/术语"], '
        '"table": {"rows": [["..."]]} 或 null, '
        '"unreadable": false, "confidence": "high|medium|low"}\n'
        "若图像中有表格，请在 table.rows 里按行输出单元格文本（保持行列结构，"
        "不要合并或省略列）；若图像中找不到作答所需信息或无法辨认，"
        'answer 填 "无法从图像确认"，unreadable 填 true，不要编造。'
    )


def _http_chat(payload: dict, api_key: str, base_url: str) -> dict:
    req = urllib.request.Request(
        base_url + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise _VisionCallError(
                "视觉接口限流（429），已跳过视觉补读",
                status="rate_limited",
                retryable=True,
            ) from exc
        raise _VisionCallError(
            f"视觉接口暂不可用（HTTP {exc.code}）",
            status="unavailable",
            retryable=exc.code in _RETRYABLE_STATUS,
        ) from exc
    except TimeoutError as exc:
        raise _VisionCallError(
            "视觉接口超时，已跳过视觉补读", status="timeout", retryable=True
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _VisionCallError(
                "视觉接口超时，已跳过视觉补读",
                status="timeout",
                retryable=True,
            ) from exc
        raise _VisionCallError(
            "视觉接口网络错误，已跳过视觉补读",
            status="unavailable",
            retryable=True,
        ) from exc
    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise _VisionCallError(
            "视觉接口响应格式异常", status="unavailable"
        ) from exc
    return {"content": content, "usage": data.get("usage") or {}}


def _call_model(
    image_bytes: bytes,
    prompt: str,
    *,
    api_key: str,
    base_url: str,
    model: str,
) -> dict:
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise _VisionCallError(
            "图像过大，已跳过视觉补读", status="unavailable"
        )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64,"
                            + base64.b64encode(image_bytes).decode("ascii")
                        },
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": MAX_TOKENS,
    }
    last: _VisionCallError | None = None
    for attempt in range(1, MAX_RETRIES + 2):
        try:
            result = _http_chat(payload, api_key, base_url)
            result["attempts"] = attempt
            return result
        except _VisionCallError as exc:
            last = exc
            if not exc.retryable or attempt > MAX_RETRIES:
                raise
            _SLEEP(min(10.0, float(2 ** attempt)))
    raise last or _VisionCallError("视觉调用失败", status="unavailable")


# ---------------------------------------------------------------------------
# 解析与交叉核验
# ---------------------------------------------------------------------------


def _parse_json_object(content: str) -> tuple[dict | None, str | None]:
    if not isinstance(content, str):
        return None, "content_not_str"
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    if start < 0:
        return None, "no_json_object"
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
    except ValueError as exc:
        return None, f"json_decode_error:{type(exc).__name__}"
    if isinstance(obj, dict):
        return obj, None
    return None, "json_not_object"


def _normalize_number(raw: str) -> str | None:
    text = str(raw or "").strip().replace("−", "-").replace("％", "%")
    text = text.replace(" ", "")
    percent = text.endswith("%")
    if percent:
        text = text[:-1]
    text = text.replace(",", "")
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    normalized = format(value.normalize(), "f")
    if normalized in ("-0", "0"):
        normalized = "0"
    return normalized + ("%" if percent else "")


def _extract_numbers(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for match in _NUM_RE.finditer(text or ""):
        norm = _normalize_number(match.group(0))
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (text or "").lower())


def _extract_entities(parsed: dict) -> list[str]:
    raw = parsed.get("entities")
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(raw, list) and raw:
        candidates = [str(item).strip() for item in raw if str(item).strip()]
    else:
        candidates = []
        quote = str(parsed.get("evidence_quote") or "")
        candidates.extend(m.group(1).strip() for m in _QUOTED_RE.finditer(quote))
    for term in candidates:
        key = _normalize_text(term)
        if key and key not in seen:
            seen.add(key)
            out.append(term)
    return out[:20]


def _table_issues(rows) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return []
    grid = [
        [
            "" if c is None else str(c).strip()
            for c in (r if isinstance(r, list) else [r])
        ]
        for r in rows
    ]
    n_cols = max((len(r) for r in grid), default=0)
    issues: list[str] = []
    if n_cols == 0 or all(not c for r in grid for c in r):
        return []
    if n_cols == 1 and len(grid) >= 3:
        issues.append("single_column")
    for idx, row in enumerate(grid):
        if len(row) != n_cols:
            if "ragged_rows" not in issues:
                issues.append("ragged_rows")
            issues.append(
                "header_missing_cells" if idx == 0 else f"missing_cells_row:{idx}"
            )
    if len(grid) >= 2 and n_cols >= 2:
        header = [c for c in grid[0] if c]
        if len(header) != len(set(header)):
            issues.append("duplicate_header")
    return issues


def _cross_check(
    parsed: dict,
    text_layer_text: str,
    *,
    text_layer_available: bool,
) -> dict:
    numbers = []
    seen: set[str] = set()
    raw_numbers = parsed.get("numbers")
    if isinstance(raw_numbers, list):
        for item in raw_numbers:
            norm = _normalize_number(item)
            if norm and norm not in seen:
                seen.add(norm)
                numbers.append(norm)
    for field in ("answer", "evidence_quote"):
        value = parsed.get(field)
        if isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, list):
            value = " ".join(str(v) for v in value)
        for norm in _extract_numbers(str(value or "")):
            if norm not in seen:
                seen.add(norm)
                numbers.append(norm)
    text_numbers = set(_extract_numbers(text_layer_text))
    text_norm = _normalize_text(text_layer_text)
    number_checks = []
    for norm in numbers:
        if not text_layer_available:
            in_text = None
        else:
            in_text = norm in text_numbers
        number_checks.append(
            {
                "claim": norm,
                "in_text_layer": in_text,
                "status": (
                    "verified_cross_modal"
                    if in_text
                    else "visual_only"
                ),
            }
        )
    entity_checks = []
    for entity in _extract_entities(parsed):
        key = _normalize_text(entity)
        if not text_layer_available:
            in_text = None
        else:
            in_text = key in text_norm
        entity_checks.append(
            {
                "claim": entity,
                "in_text_layer": in_text,
                "status": (
                    "verified_cross_modal" if in_text else "visual_only"
                ),
            }
        )
    conflicts: list[str] = []
    table = parsed.get("table")
    table_report = None
    if isinstance(table, dict):
        rows = table.get("rows")
        has_cells = isinstance(rows, list) and any(
            isinstance(row, list) and any(str(c).strip() for c in row)
            for row in rows
        )
        if has_cells:
            issues = _table_issues(rows)
            if issues:
                conflicts.extend("table_issues:" + i for i in issues)
            table_report = {
                "n_rows": len(rows),
                "n_cols": max((len(r) for r in rows if isinstance(r, list)), default=0),
                "issues": issues,
                "trust": "suspect" if issues else "visual_only",
            }
    cross_verified = (
        text_layer_available
        and bool(number_checks)
        and all(c["in_text_layer"] for c in number_checks)
        and not conflicts
    )
    if conflicts:
        evidence_status = "conflict"
    elif cross_verified:
        evidence_status = "verified_cross_modal"
    else:
        evidence_status = "visual_only"
    evidence = [
        {
            "claim": c["claim"],
            "status": c["status"],
            "in_text_layer": c["in_text_layer"],
        }
        for c in number_checks + entity_checks
    ]
    return {
        "text_layer_available": text_layer_available,
        "numbers": number_checks,
        "entities": entity_checks,
        "table": table_report,
        "conflicts": conflicts,
        "cross_verified": cross_verified,
        "evidence_status": evidence_status,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def _base_result(
    *,
    page: int,
    bbox: list[float] | None,
    model: str,
    status: str,
    text: str = "",
    structured=None,
    evidence_status: str = "unverified",
    cached: bool = False,
    error: str | None = None,
    checks: dict | None = None,
) -> dict:
    result = {
        "status": status,
        "page": page,
        "bbox": bbox,
        "text": text,
        "structured": structured,
        "source": "vision",
        "evidence_status": evidence_status,
        "model": model,
        "cached": cached,
        "error": error,
    }
    if status != "ok":
        result["failure_state"] = "visual_unavailable"
    if checks is not None:
        result["checks"] = checks
    return result


def _resolve_bbox(
    db: Session, task_id: int, req: VisionRequest
) -> tuple[list[float] | None, str | None]:
    if req.bbox is not None:
        if len(req.bbox) != 4:
            return None, "bbox 需要 4 个坐标"
        try:
            x0, y0, x1, y1 = (float(v) for v in req.bbox)
        except (TypeError, ValueError):
            return None, "bbox 坐标必须是数字"
        if x1 <= x0 or y1 <= y0:
            return None, "bbox 范围无效"
        return [x0, y0, x1, y1], None
    if not req.block_ids:
        return None, "未提供 bbox，也没有可反推区域的 block_ids"
    rows = db.scalars(
        select(TaskBlock).where(
            TaskBlock.task_id == task_id,
            TaskBlock.block_id.in_(req.block_ids),
        )
    ).all()
    boxes = []
    for row in rows:
        layout = row.layout or {}
        if all(k in layout for k in ("x0", "y0", "x1", "y1")):
            try:
                boxes.append(
                    [
                        float(layout["x0"]),
                        float(layout["y0"]),
                        float(layout["x1"]),
                        float(layout["y1"]),
                    ]
                )
            except (TypeError, ValueError):
                continue
    if not boxes:
        return None, "无法从 block_ids 反推区域（块不存在或缺少坐标）"
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ], None


def _page_text_layer(db: Session, task: Task, task_id: int, page: int) -> str:
    """取该页文本层原文（OCR 任务不参与交叉核验，避免把 OCR 当原文）。"""
    if task.text_source == "ocr":
        return ""
    prefix = f"p{page - 1}_"
    rows = db.scalars(
        select(TaskBlock)
        .where(TaskBlock.task_id == task_id)
        .order_by(TaskBlock.id)
    ).all()
    texts = [
        (row.text or "")
        for row in rows
        if (row.block_id or "").startswith(prefix) and (row.text or "").strip()
    ]
    return "\n".join(texts)


def _budget_exceeded(owner_key) -> bool:
    """预算检查；`owner_key` 为任务 id（旧链路）或 `doc:{document_id}`（解耦链路）。"""
    day_key = date.today().isoformat()
    with _LOCK:
        if _TASK_COUNTS.get(owner_key, 0) >= MAX_IMAGES_PER_TASK:
            return True
        if _DAY_COUNTS.get(day_key, 0) >= MAX_IMAGES_PER_DAY:
            return True
    return False


def _consume_budget(owner_key) -> None:
    day_key = date.today().isoformat()
    with _LOCK:
        _TASK_COUNTS[owner_key] = _TASK_COUNTS.get(owner_key, 0) + 1
        _DAY_COUNTS[day_key] = _DAY_COUNTS.get(day_key, 0) + 1


def _validate_bbox(bbox) -> tuple[list[float] | None, str | None]:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None, "bbox 需要 4 个坐标"
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None, "bbox 坐标必须是数字"
    if x1 <= x0 or y1 <= y0:
        return None, "bbox 范围无效"
    return [x0, y0, x1, y1], None


def _read_region_core(
    *,
    owner_key,
    page: int,
    bbox: list[float],
    question: str,
    reason: str | None,
    source_path: str | None,
    text_layer_provider,
    model: str,
) -> dict:
    """视觉补读核心链路（开关/缓存/预算/渲染/模型/交叉核验/守卫/写缓存）。

    `owner_key` 决定缓存与每 owner 预算：旧链路用 `task_id`（保持原行为与缓存键），
    解耦链路用 `doc:{document_id}`（不依赖 Task/TaskBlock）。
    """
    if not switch_enabled():
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="disabled",
            error="视觉补读未开启",
        )
    cache_key = (owner_key, page, tuple(bbox) if bbox else None, model)
    with _LOCK:
        cached = _CACHE.get(cache_key)
    if cached is not None:
        hit = json.loads(json.dumps(cached, ensure_ascii=False))
        hit["cached"] = True
        return hit
    if not source_path or not Path(source_path).exists():
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="unavailable",
            error="任务原文件不可用，无法渲染",
        )
    api_key = _api_key()
    if not api_key:
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="unavailable",
            error="未配置视觉模型密钥",
        )
    if _budget_exceeded(owner_key):
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="budget_exceeded",
            error="视觉补读已达到图片预算上限",
        )
    try:
        image_bytes = _render_pdf_region(source_path, page, bbox, DEFAULT_DPI)
    except _RenderError as exc:
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status=exc.kind,
            error=str(exc),
        )
    size = _png_size(image_bytes)
    prompt = _build_prompt(
        question, page, reason, size[0] if size else None, size[1] if size else None
    )
    _consume_budget(owner_key)
    try:
        raw = _call_model(
            image_bytes,
            prompt,
            api_key=api_key,
            base_url=_base_url(),
            model=model,
        )
    except _VisionCallError as exc:
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status=exc.status,
            error=str(exc),
        )
    except Exception:  # noqa: BLE001 - 视觉失败绝不阻塞文本链路
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="unavailable",
            error="视觉补读调用失败，已跳过",
        )
    parsed, parse_error = _parse_json_object(raw.get("content") or "")
    if parsed is None:
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="invalid_response",
            error=f"视觉模型输出不是合法 JSON（{parse_error}）",
        )
    raw_answer = parsed.get("answer")
    if isinstance(raw_answer, str):
        answer = raw_answer.strip().strip("\u200b").strip()
    elif raw_answer is not None:
        answer = json.dumps(raw_answer, ensure_ascii=False)
    else:
        answer = ""
    if not answer:
        return _base_result(
            page=page,
            bbox=bbox,
            model=model,
            status="invalid_response",
            error="视觉模型未给出有效答案",
        )
    text_layer = text_layer_provider() or ""
    checks = _cross_check(
        parsed,
        text_layer,
        text_layer_available=bool(text_layer.strip()),
    )
    raw_table = parsed.get("table")
    structured = None
    if isinstance(raw_table, dict) and isinstance(raw_table.get("rows"), list):
        rows = raw_table["rows"]
        if any(
            isinstance(row, list) and any(str(c).strip() for c in row)
            for row in rows
        ):
            structured = raw_table
    result = _base_result(
        page=page,
        bbox=bbox,
        model=model,
        status="ok",
        text=answer,
        structured=structured,
        evidence_status=checks["evidence_status"],
        cached=False,
        error=None,
        checks=checks,
    )
    # 守卫：未通过交叉核验的绝不标 verified_*
    if result["evidence_status"] == "verified_cross_modal" and not checks[
        "cross_verified"
    ]:
        result["evidence_status"] = "visual_only"
    if result["evidence_status"] not in _ANSWER_STATUSES:
        result["evidence_status"] = "unverified"
    with _LOCK:
        _CACHE[cache_key] = json.loads(json.dumps(result, ensure_ascii=False))
    return result


def read_region(
    db: Session, *, user_id: int, task_id: int, req: VisionRequest
) -> dict:
    """读取任务某页/某区域的视觉补充证据；失败一律返回失败态，不抛异常。"""
    model = _model()
    page = int(req.page)
    question = (req.question or "").strip()
    if not question:
        return _base_result(
            page=page,
            bbox=req.bbox,
            model=model,
            status="invalid_request",
            error="问题不能为空",
        )
    task = db.get(Task, task_id)
    if task is None or task.user_id != user_id:
        return _base_result(
            page=page,
            bbox=req.bbox,
            model=model,
            status="invalid_request",
            error="任务不存在或无权访问",
        )
    if not switch_enabled():
        return _base_result(
            page=page,
            bbox=req.bbox,
            model=model,
            status="disabled",
            error="视觉补读未开启",
        )
    bbox, bbox_error = _resolve_bbox(db, task_id, req)
    if bbox_error:
        status = "no_region" if req.bbox is None else "invalid_request"
        return _base_result(
            page=page,
            bbox=req.bbox,
            model=model,
            status=status,
            error=bbox_error,
        )
    return _read_region_core(
        owner_key=task_id,
        page=page,
        bbox=bbox,
        question=question,
        reason=req.reason,
        source_path=task.original_path,
        text_layer_provider=lambda: _page_text_layer(db, task, task_id, page),
        model=model,
    )


def read_region_for_document(
    *,
    document_id: int,
    source_path: str | None,
    page: int,
    bbox: list[float] | None,
    question: str,
    reason: str | None = None,
    text_layer: str = "",
) -> dict:
    """解耦链路：按文档 id + 源文件做单区域视觉补读（不读/不写 Task/TaskBlock）。

    与 `read_region` 共用同一开关（`DOCWISE_STAGE1_VISION_READ`）、同一渲染/模型/
    交叉核验/守卫与结果形状；缓存键按 `doc:{document_id}` 隔离，预算按文档
    （每文档 `MAX_IMAGES_PER_TASK` 张、每日 `MAX_IMAGES_PER_DAY` 张共享计数）。
    `text_layer` 由调用方从 ParseArtifact 文字层提供（OCR 产物应传空串，避免把
    OCR 当原文升级为 cross_modal）。
    """
    model = _model()
    try:
        page_no = int(page)
    except (TypeError, ValueError):
        page_no = 0
    if page_no < 1:
        return _base_result(
            page=page_no or 1,
            bbox=bbox,
            model=model,
            status="invalid_request",
            error="页码必须从 1 起",
        )
    question = (question or "").strip()
    if not question:
        return _base_result(
            page=page_no,
            bbox=bbox,
            model=model,
            status="invalid_request",
            error="问题不能为空",
        )
    if bbox is None:
        return _base_result(
            page=page_no,
            bbox=None,
            model=model,
            status="no_region",
            error="未提供区域 bbox",
        )
    resolved, bbox_error = _validate_bbox(bbox)
    if bbox_error:
        return _base_result(
            page=page_no,
            bbox=bbox,
            model=model,
            status="invalid_request",
            error=bbox_error,
        )
    owner_key = f"doc:{int(document_id)}"
    return _read_region_core(
        owner_key=owner_key,
        page=page_no,
        bbox=resolved,
        question=question,
        reason=reason,
        source_path=source_path,
        text_layer_provider=lambda: text_layer or "",
        model=model,
    )
