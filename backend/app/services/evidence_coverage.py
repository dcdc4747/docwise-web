"""task_blocks 证据覆盖诊断与文字层回填（阶段 1 · B1）。

契约见 ``docs/stage1/stage1_contract.md`` §1.3 / §1.4 / §2：

- 只补**源 PDF 文字层真实存在、但 task_blocks 缺失**的块（典型：表格正文、
  表体数值行、图注）；
- **不修改**已有块的 ``block_id`` / 文本 / 译文 / 状态 / layout；
- 回填块 ``translated`` 一律为 ``None``（不现场翻译、不调付费模型）；
- 新块编号固定为 ``p{page_index}_b{9000 + seq}``（``page_index`` 从 0 起，
  ``seq`` 从 1 起、按页内阅读顺序递增），并在 ``layout.source`` 标记
  ``"text-layer-backfill"``；
- 扫描件（``tasks.text_source == "ocr"``）不回填；
- 源 PDF 不存在 / 抽取器不可用时**诚实报告**（``reason`` + ``error``），
  不抛未捕获异常拖垮 worker 或问答。

抽取口径复用 ``backend/scripts/extract_blocks.py::_page_blocks``（只读 import）：
每页块顺序 = PyMuPDF ``page.get_text("dict")`` 的 blocks 顺序。后端 venv 没有
PyMuPDF 时，通过子进程调用引擎 Python（``settings.docwise_engine_python`` 或
``<repo>/engine/.venv``）做只读抽取；仍不可用则明确失败。

覆盖判定（宁可少补不可错配）：
1. 规范化文本比较（NFKC、大小写折叠、空白折叠；比较时再去掉连字符/破折号/
   下划线）后，源块被同页已有块（``text`` 或 ``translated``）包含；
2. 同页已有块是源块的子串且覆盖源块 ≥80% 长度（切段略不同但内容已在）；
3. 与同页已有块高相似（≥0.88）**且数字 token 完全一致**（避免 Table E.5 /
   E.6 这种只差编号/数值的表题被误判为已覆盖）；
4. 源块被同页已有块的拼接文本包含；
5. 源块的词元（英文词/数字/CJK 二元组）≥90% 已出现在同页已有块里
   （容忍引擎切段碎片化与少量符号丢失，同时不会把表体数值行判成已覆盖）。

页眉/页脚过滤规则（只作用于页面上下边缘区：``y1 <= 10% page_h`` 或
``y0 >= 88% page_h``）：
- 纯页码（``12`` / ``Page 3 of 17`` / ``- 3 -`` / 罗马数字 / ``Article number,
  page 22 of 24``）直接过滤；
- 常见运行页眉/页脚戳记（manuscript no. / A&A proofs / Astronomy &
  Astrophysics / preprint / ISSN / Publication date / Vol. x, No. y）过滤；
- 同一「数字归一化后的模式」（如 ``8•Xu et al.`` → ``#•xu et al.``）在 ≥2 个
  页面的边缘区重复出现 → 视为跨页页眉/页脚过滤；
- ``arXiv:xxxx.xxxxx`` 水印戳记不论位置都过滤（它不是正文内容）；
- 没有任何字母/数字/CJK 的块（纯符号、私用区乱码、图片占位）过滤。

以上规则只过滤边缘区的重复/页码类文本；正文里的表格/图注/数值行（即使重复
出现、含纯数字）不会被过滤。
"""

from __future__ import annotations

import difflib
import importlib.util
import json
import logging
import os
import re
import subprocess
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..engine import BlockState, TaskState
from ..models import Task, TaskBlock

logger = logging.getLogger(__name__)

# 回填块标识与编号保留段（契约 §1.3）
BACKFILL_SOURCE = "text-layer-backfill"
BACKFILL_BLOCK_BASE = 9000
MISSING_REASON = "text-layer-block-not-persisted"
REPORT_REASON_MISSING = "text-layer-blocks-not-persisted"
REPORT_REASON_COVERED = "text-layer-covered"
REPORT_REASON_NO_TEXT = "no-text-layer"
REPORT_REASON_OCR = "ocr-source-not-backfilled"
REPORT_REASON_NO_PDF = "source-pdf-missing"
REPORT_REASON_EXTRACTOR = "extractor-unavailable"
REPORT_REASON_FAILED = "extraction-failed"
REPORT_REASON_NO_TASK = "task-not-found"
REPORT_REASON_NOT_COMPLETED = "task-not-completed"

# 覆盖判定阈值
SIMILARITY_THRESHOLD = 0.88
CONTAINED_RATIO = 0.80
TOKEN_COVERAGE_THRESHOLD = 0.90
MIN_CONTAINMENT_LEN = 12
MIN_TOKEN_COUNT = 4

# 页眉/页脚判定：页面上下边缘区（相对页高）
TOP_MARGIN_RATIO = 0.10
BOTTOM_MARGIN_RATIO = 0.88

_BLOCK_ID_RE = re.compile(r"^p(\d+)_b\d+$")
_WS_RE = re.compile(r"\s+")
_FLAT_STRIP_CHARS = ("-", "–", "—", "−", "_")
_NUM_RE = re.compile(r"\d+\.\d+|\d+")
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_PAGE_NUM_RE = re.compile(
    r"^(?:"
    r"page\s+\d+(?:\s*(?:/|of)\s*\d+)?"
    r"|article\s+number,\s*page\s+\d+\s+of\s+\d+"
    r"|第\s*\d+\s*页"
    r"|[-–—]\s*\d+\s*[-–—]"
    r"|\d{1,4}"
    r"|[ivxlcdm]{1,7}"
    r")$",
    re.IGNORECASE,
)
_STAMP_RE = re.compile(
    r"(?:manuscript\s+no\.|a&a\s+proofs|astronomy\s*&\s*astrophysics"
    r"|preprint|issn|publication\s+date|vol\.\s*\d+\s*,\s*no\.)",
    re.IGNORECASE,
)
_ARXIV_STAMP_RE = re.compile(r"^arxiv:\d{4}\.\d{4,5}v\d+", re.IGNORECASE)
# 表题（Table E.5 / Tab. 2 / 表 1）与表格数字（排除 3.3/6.2 这类比值里的数字）
_TABLE_CAPTION_RE = re.compile(
    r"^\s*(?:table|tab\.?|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)(?![A-Za-z0-9.])",
    re.IGNORECASE,
)
_TABLE_NUMERIC_RE = re.compile(r"(?<![\d./])\d+(?:\.\d+)?(?![\d./])")
_TABLE_LAYOUT_KEYS = (
    "table_id",
    "table_label",
    "table_caption",
    "table_caption_block_id",
    "table_header",
)

# 抽取器契约：传入源 PDF 路径，返回 ``[{"page_index", "text", "layout"}]``
Extractor = Callable[[Path], list[dict[str, Any]]]

# 子进程只读抽取脚本：后端 venv 没有 PyMuPDF 时用引擎 Python 跑
_SUBPROCESS_SCRIPT = """
import json
import sys

sys.path.insert(0, sys.argv[1])
import fitz
from extract_blocks import _page_blocks

pdf_path = sys.argv[2]
blocks = []
with fitz.open(pdf_path) as doc:
    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        for item in _page_blocks(page, page_index):
            blocks.append({
                "page_index": page_index,
                "text": item["text"],
                "layout": dict(item.get("layout") or {}),
            })
sys.stdout.write(json.dumps(blocks, ensure_ascii=False))
"""


class ExtractionError(RuntimeError):
    """文字层抽取失败：带机器可读的 code 与中文可读说明（不含敏感路径）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class BackfillBlock:
    """一条待回填的块（契约 §2.2）。"""

    block_id: str
    text: str
    page: int
    layout: dict[str, Any]
    reason: str = MISSING_REASON

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CoverageReport:
    """覆盖诊断报告（契约 §2.2 的 JSON 形状 + 可选的诊断明细）。"""

    task_id: int
    page_count: int
    existing_blocks: int
    source_text_blocks: int
    missing_blocks: int
    per_page: list[dict[str, int]] = field(default_factory=list)
    reason: str = REPORT_REASON_COVERED
    error: str | None = None
    filtered_blocks: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "page_count": self.page_count,
            "existing_blocks": self.existing_blocks,
            "source_text_blocks": self.source_text_blocks,
            "missing_blocks": self.missing_blocks,
            "per_page": [dict(item) for item in self.per_page],
            "reason": self.reason,
            "error": self.error,
            "filtered_blocks": self.filtered_blocks,
        }


@dataclass
class BackfillPlan:
    """一次诊断/回填计划的内部结果。"""

    report: CoverageReport
    blocks: list[BackfillBlock] = field(default_factory=list)
    skipped: int = 0
    base_missing: int = 0


@dataclass
class _PageContext:
    flat_texts: list[str] = field(default_factory=list)
    numeric: set[str] = field(default_factory=set)
    tokens: set[str] = field(default_factory=set)
    concat: str = ""


# ── 文本规范化 ────────────────────────────────────────────────────────────────


def normalize_text(text: str | None) -> str:
    """NFKC + 小写 + 空白折叠（含零宽/软连字符清理）。"""
    value = unicodedata.normalize("NFKC", text or "").lower()
    value = value.replace("\u00ad", "").replace("\u200b", "")
    return _WS_RE.sub(" ", value).strip()


def flatten_text(text: str | None) -> str:
    """比较用扁平串：去全部空白、连字符/破折号/下划线。"""
    value = normalize_text(text).replace(" ", "")
    for char in _FLAT_STRIP_CHARS:
        value = value.replace(char, "")
    return value


def _numeric_tokens(text: str | None) -> set[str]:
    return set(_NUM_RE.findall(unicodedata.normalize("NFKC", text or "")))


def _word_tokens(text: str | None) -> set[str]:
    """词元集合：英文/数字串 + CJK 二元组（单个汉字保留单字）。"""
    value = unicodedata.normalize("NFKC", text or "").lower()
    tokens: set[str] = set()
    for run in _TOKEN_RE.findall(value):
        if "\u4e00" <= run[0] <= "\u9fff":
            if len(run) == 1:
                tokens.add(run)
            else:
                tokens.update(run[i : i + 2] for i in range(len(run) - 1))
        else:
            tokens.add(run)
    return tokens


def _has_content_chars(text: str | None) -> bool:
    return any(char.isalnum() for char in unicodedata.normalize("NFKC", text or ""))


def _in_margin(layout: dict[str, Any] | None) -> bool:
    if not isinstance(layout, dict):
        return False
    try:
        y0 = float(layout.get("y0"))
        y1 = float(layout.get("y1"))
        page_h = float(layout.get("page_h") or 0)
    except (TypeError, ValueError):
        return False
    if page_h <= 0:
        return False
    return y1 <= TOP_MARGIN_RATIO * page_h or y0 >= BOTTOM_MARGIN_RATIO * page_h


# ── 文字层抽取（可注入 / 可降级） ────────────────────────────────────────────


def _scripts_dir() -> Path:
    # app/services/evidence_coverage.py → parents: [services, app, backend, repo]
    return Path(__file__).resolve().parents[2] / "scripts"


def _load_extract_blocks_module():
    path = _scripts_dir() / "extract_blocks.py"
    spec = importlib.util.spec_from_file_location("_docwise_extract_blocks", path)
    if spec is None or spec.loader is None:
        raise ExtractionError(REPORT_REASON_EXTRACTOR, "找不到文字层抽取脚本")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _engine_python() -> str | None:
    configured = (settings.docwise_engine_python or "").strip()
    if configured and Path(configured).exists():
        return configured
    try:
        from ..engine.paths import engine_python

        found = engine_python()
    except Exception:  # noqa: BLE001 - 路径解析失败按不可用处理
        found = None
    if found and Path(found).exists():
        return found
    return None


def _extract_with_fitz(pdf_path: Path) -> list[dict[str, Any]]:
    import fitz

    module = _load_extract_blocks_module()
    blocks: list[dict[str, Any]] = []
    with fitz.open(str(pdf_path)) as doc:
        for page_index in range(doc.page_count):
            page = doc.load_page(page_index)
            for item in module._page_blocks(page, page_index):
                blocks.append(
                    {
                        "page_index": page_index,
                        "text": item["text"],
                        "layout": dict(item.get("layout") or {}),
                    }
                )
    return blocks


def _extract_with_subprocess(pdf_path: Path) -> list[dict[str, Any]]:
    python = _engine_python()
    if not python:
        raise ExtractionError(
            REPORT_REASON_EXTRACTOR,
            "当前环境缺少 PyMuPDF，且未找到引擎 Python 解释器",
        )
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [
        python,
        "-c",
        _SUBPROCESS_SCRIPT,
        str(_scripts_dir()),
        str(pdf_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExtractionError(
            REPORT_REASON_FAILED, f"文字层抽取子进程失败：{type(exc).__name__}"
        ) from exc
    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        tail = _sanitize_error_text(lines[-1]) if lines else ""
        raise ExtractionError(
            REPORT_REASON_FAILED,
            f"文字层抽取子进程退出码 {proc.returncode}"
            + (f"：{tail}" if tail else ""),
        )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ExtractionError(
            REPORT_REASON_FAILED, "文字层抽取输出不是合法 JSON"
        ) from exc
    if not isinstance(data, list):
        raise ExtractionError(REPORT_REASON_FAILED, "文字层抽取输出结构不符")
    return [item for item in data if isinstance(item, dict)]


_PATH_RE = re.compile(r"[A-Za-z]:\\[^'\"\s]+|/[^\s'\"]+")


def _sanitize_error_text(text: str, limit: int = 160) -> str:
    """错误摘要脱敏：抹掉本地绝对路径（不把敏感路径写进报告/日志）。"""
    return _PATH_RE.sub("<path>", text or "")[:limit]


def default_extract(pdf_path: Path) -> list[dict[str, Any]]:
    """默认抽取器：本进程有 PyMuPDF 就直接用；没有则调引擎 Python 子进程。"""
    try:
        import fitz  # noqa: F401
    except ImportError:
        return _extract_with_subprocess(pdf_path)
    return _extract_with_fitz(pdf_path)


def extract_source_blocks(
    pdf_path: Path, *, extractor: Extractor | None = None
) -> list[dict[str, Any]]:
    """读取源 PDF 文字层块；失败抛 ``ExtractionError``（不编造内容）。"""
    if not pdf_path.is_file():
        raise ExtractionError(REPORT_REASON_NO_PDF, "源 PDF 不存在或不可读")
    func = extractor or default_extract
    try:
        raw = func(pdf_path)
    except ExtractionError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方库异常一律转为可报告的失败
        logger.warning("文字层抽取失败：%s", type(exc).__name__)
        raise ExtractionError(
            REPORT_REASON_FAILED, f"文字层抽取失败：{type(exc).__name__}"
        ) from exc
    blocks: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        page_index = item.get("page_index")
        if not isinstance(page_index, int) or page_index < 0:
            continue
        layout = item.get("layout")
        blocks.append(
            {
                "page_index": page_index,
                "text": str(item.get("text") or ""),
                "layout": dict(layout) if isinstance(layout, dict) else {},
            }
        )
    return blocks


# ── 页眉/页脚过滤 ─────────────────────────────────────────────────────────────


def filter_source_blocks(
    source_blocks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """过滤页眉/页脚/纯页码/无内容碎片；返回 ``(保留块, 过滤数)``。"""
    margin_patterns: dict[str, set[int]] = {}
    for item in source_blocks:
        layout = item["layout"]
        if not _in_margin(layout):
            continue
        norm = normalize_text(item["text"])
        if not norm:
            continue
        if _PAGE_NUM_RE.match(norm) or _STAMP_RE.search(norm):
            continue
        pattern = re.sub(r"\d+", "#", norm)
        margin_patterns.setdefault(pattern, set()).add(item["page_index"])

    kept: list[dict[str, Any]] = []
    filtered = 0
    for item in source_blocks:
        text = item["text"]
        layout = item["layout"]
        if not text.strip() or not _has_content_chars(text):
            filtered += 1
            continue
        norm = normalize_text(text)
        if _ARXIV_STAMP_RE.match(norm):
            filtered += 1
            continue
        if _in_margin(layout):
            if _PAGE_NUM_RE.match(norm) or _STAMP_RE.search(norm):
                filtered += 1
                continue
            pattern = re.sub(r"\d+", "#", norm)
            if len(margin_patterns.get(pattern, ())) >= 2:
                filtered += 1
                continue
        kept.append(item)
    return kept, filtered


# ── 已有块索引与覆盖判定 ─────────────────────────────────────────────────────


def is_backfill_block(block: TaskBlock) -> bool:
    layout = block.layout
    return isinstance(layout, dict) and layout.get("source") == BACKFILL_SOURCE


def _page_of_block(block: TaskBlock) -> int | None:
    match = _BLOCK_ID_RE.match(block.block_id or "")
    if match:
        return int(match.group(1))
    layout = block.layout
    if isinstance(layout, dict):
        page = layout.get("page")
        if isinstance(page, int) and page >= 1:
            return page - 1
    return None


def _build_page_contexts(
    blocks: list[TaskBlock],
) -> dict[int, _PageContext]:
    contexts: dict[int, _PageContext] = {}
    for block in blocks:
        page_index = _page_of_block(block)
        if page_index is None:
            continue
        ctx = contexts.setdefault(page_index, _PageContext())
        for value in (block.text, block.translated):
            flat = flatten_text(value)
            if flat:
                ctx.flat_texts.append(flat)
            ctx.numeric |= _numeric_tokens(value)
            ctx.tokens |= _word_tokens(value)
    for ctx in contexts.values():
        ctx.concat = "".join(ctx.flat_texts)
    return contexts


def is_covered(text: str, ctx: _PageContext | None) -> bool:
    """源块文本是否已被同页已有块覆盖（宁可少补不可错配）。"""
    if ctx is None:
        return False
    flat = flatten_text(text)
    if not flat:
        return True
    numeric = _numeric_tokens(text)
    for existing_flat in ctx.flat_texts:
        if not existing_flat:
            continue
        if flat in existing_flat:
            return True
        if (
            len(existing_flat) >= MIN_CONTAINMENT_LEN
            and existing_flat in flat
            and len(existing_flat) / max(len(flat), 1) >= CONTAINED_RATIO
        ):
            return True
        if (
            len(flat) >= MIN_CONTAINMENT_LEN
            and difflib.SequenceMatcher(None, flat, existing_flat).ratio()
            >= SIMILARITY_THRESHOLD
            and numeric <= ctx.numeric
        ):
            return True
    if len(flat) >= MIN_CONTAINMENT_LEN and flat in ctx.concat:
        return True
    tokens = _word_tokens(text)
    if (
        len(tokens) >= MIN_TOKEN_COUNT
        and numeric <= ctx.numeric
        and len(tokens & ctx.tokens) / len(tokens) >= TOKEN_COVERAGE_THRESHOLD
    ):
        return True
    return False


# ── 表格绑定（表题/表号/表头 → 表体块） ─────────────────────────────────────


def normalize_table_id(value: str | None) -> str:
    """表号归一化：`Table E.5` / `表 e.5` → `E.5`；`Table 2` → `2`。"""
    return re.sub(r"\s+", "", str(value or "")).upper()


def parse_table_caption(text: str | None) -> tuple[str, str] | None:
    """识别表题行，返回 `(table_id, 原文表题)`；不是表题返回 None。"""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw or len(raw) > 320:
        return None
    match = _TABLE_CAPTION_RE.match(raw)
    if not match:
        return None
    table_id = normalize_table_id(match.group(1))
    if not table_id:
        return None
    return table_id, raw


def looks_like_table_body(text: str | None) -> bool:
    """含 ≥3 个独立数字的表体块（排除比值里的 3.3/6.2）。"""
    return len(_TABLE_NUMERIC_RE.findall(text or "")) >= 3


_ROW_LABEL_RE = re.compile(
    r"\b(?:small|medium|large|standard|high|low)\b", re.IGNORECASE
)


def table_header_of(text: str | None) -> str:
    """表体表头：取第一个独立数字/行标签（small/low 等）之前的文本。"""
    raw = (text or "").strip()
    cut = len(raw)
    for pattern in (_TABLE_NUMERIC_RE, _ROW_LABEL_RE):
        match = pattern.search(raw)
        if match and match.start() >= 8:
            cut = min(cut, match.start())
    if cut < len(raw):
        return raw[:cut].strip()[:300]
    return raw[:160].strip()


def compute_page_table_bindings(
    items: list[dict[str, Any]],
    existing_caption_blocks: list[tuple[str, str]] | None = None,
) -> dict[int, dict[str, Any]]:
    """把同页表体块绑定到最近的表题（优先上方表题，其次下方表题）。

    返回 `{item_index: {table_id, table_label, table_caption,
    table_caption_block_id, table_header}}`；只绑定“看起来像表体”的块
    （≥3 个独立数字），普通正文不绑定，避免误伤。
    """
    caption_map: dict[str, str] = {}
    for block_id, text in existing_caption_blocks or []:
        parsed = parse_table_caption(text)
        if parsed and parsed[0] not in caption_map:
            caption_map[parsed[0]] = block_id

    captions: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        parsed = parse_table_caption(item.get("text"))
        if not parsed:
            continue
        layout = item.get("layout") or {}
        try:
            y0 = float(layout.get("y0"))
            y1 = float(layout.get("y1"))
        except (TypeError, ValueError):
            continue
        captions.append(
            {
                "idx": idx,
                "table_id": parsed[0],
                "text": parsed[1],
                "y0": y0,
                "y1": y1,
            }
        )
    if not captions:
        return {}
    captions.sort(key=lambda item: (item["y0"], item["y1"]))

    bindings: dict[int, dict[str, Any]] = {}
    for idx, item in enumerate(items):
        if parse_table_caption(item.get("text")):
            continue
        text = item.get("text") or ""
        if not looks_like_table_body(text):
            continue
        layout = item.get("layout") or {}
        try:
            y0 = float(layout.get("y0"))
            y1 = float(layout.get("y1"))
        except (TypeError, ValueError):
            continue
        above = [cap for cap in captions if cap["y1"] <= y0 + 6]
        chosen = None
        if above:
            chosen = max(above, key=lambda cap: cap["y1"])
            if y0 - chosen["y1"] > 750:
                chosen = None
        if chosen is None:
            below = [cap for cap in captions if cap["y0"] >= y1 - 6]
            if below:
                candidate = min(below, key=lambda cap: cap["y0"])
                if candidate["y0"] - y1 <= 750:
                    chosen = candidate
        if chosen is None:
            continue
        table_id = chosen["table_id"]
        bindings[idx] = {
            "table_id": table_id,
            "table_label": f"Table {table_id}",
            "table_caption": chosen["text"][:300],
            "table_caption_block_id": caption_map.get(table_id),
            "table_header": table_header_of(text),
        }
    return bindings


# ── 计划 / 诊断 / 回填 ───────────────────────────────────────────────────────


def _backfill_layout(
    original: dict[str, Any],
    page_index: int,
    binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    layout = dict(original or {})
    layout["source"] = BACKFILL_SOURCE
    layout["page"] = page_index + 1
    coords = [layout.get(key) for key in ("x0", "y0", "x1", "y1")]
    if all(isinstance(value, int | float) for value in coords):
        layout["bbox"] = [float(value) for value in coords]
    if binding:
        for key in _TABLE_LAYOUT_KEYS:
            value = binding.get(key)
            if value not in (None, ""):
                layout[key] = value
    return layout


def _build_plan(
    task_id: int,
    *,
    db: Session,
    extractor: Extractor | None = None,
) -> BackfillPlan:
    task = db.get(Task, task_id)
    if task is None:
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=0,
            source_text_blocks=0,
            missing_blocks=0,
            reason=REPORT_REASON_NO_TASK,
            error="任务不存在",
        )
        return BackfillPlan(report=report)

    existing = list(
        db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == task_id)
            .order_by(TaskBlock.id)
        ).all()
    )
    existing_count = len(existing)

    if task.text_source == "ocr":
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=existing_count,
            source_text_blocks=0,
            missing_blocks=0,
            reason=REPORT_REASON_OCR,
        )
        return BackfillPlan(report=report)

    if task.status != TaskState.COMPLETED.value:
        # 失败/取消/未完成的任务不补块：不把没跑完的任务伪装成有内容
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=existing_count,
            source_text_blocks=0,
            missing_blocks=0,
            reason=REPORT_REASON_NOT_COMPLETED,
        )
        return BackfillPlan(report=report)

    original_path = (task.original_path or "").strip()
    if not original_path:
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=existing_count,
            source_text_blocks=0,
            missing_blocks=0,
            reason=REPORT_REASON_NO_PDF,
            error="任务缺少原始 PDF 路径",
        )
        return BackfillPlan(report=report)

    pdf_path = Path(original_path)
    if not pdf_path.is_file():
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=existing_count,
            source_text_blocks=0,
            missing_blocks=0,
            reason=REPORT_REASON_NO_PDF,
            error="源 PDF 不存在或不可读",
        )
        return BackfillPlan(report=report)

    try:
        source_blocks = extract_source_blocks(pdf_path, extractor=extractor)
    except ExtractionError as exc:
        report = CoverageReport(
            task_id=task_id,
            page_count=0,
            existing_blocks=existing_count,
            source_text_blocks=0,
            missing_blocks=0,
            reason=exc.code,
            error=exc.message,
        )
        return BackfillPlan(report=report)

    page_count = (
        max((item["page_index"] for item in source_blocks), default=-1) + 1
    )
    kept, filtered = filter_source_blocks(source_blocks)

    non_backfill = [block for block in existing if not is_backfill_block(block)]
    non_backfill_ctx = _build_page_contexts(non_backfill)
    all_ctx = _build_page_contexts(existing)
    existing_ids = {block.block_id for block in existing}

    by_page: dict[int, list[dict[str, Any]]] = {}
    for item in kept:
        by_page.setdefault(item["page_index"], []).append(item)

    existing_pages: dict[int, int] = {}
    for block in existing:
        page_index = _page_of_block(block)
        if page_index is not None:
            existing_pages[page_index] = existing_pages.get(page_index, 0) + 1

    existing_by_page: dict[int, list[TaskBlock]] = {}
    for block in non_backfill:
        page_index = _page_of_block(block)
        if page_index is not None:
            existing_by_page.setdefault(page_index, []).append(block)

    pages = sorted(set(by_page) | set(existing_pages))
    per_page: list[dict[str, int]] = []
    blocks_to_insert: list[BackfillBlock] = []
    skipped = 0
    base_missing_total = 0

    for page_index in pages:
        items = by_page.get(page_index, [])
        base_ctx = non_backfill_ctx.get(page_index)
        full_ctx = all_ctx.get(page_index)
        bindings = compute_page_table_bindings(
            items,
            [
                (block.block_id, block.text or "")
                for block in existing_by_page.get(page_index, [])
            ],
        )
        seq = 0
        page_missing = 0
        for idx, item in enumerate(items):
            text = item["text"]
            if is_covered(text, base_ctx):
                continue
            base_missing_total += 1
            seq += 1
            block_id = f"p{page_index}_b{BACKFILL_BLOCK_BASE + seq}"
            if block_id in existing_ids or is_covered(text, full_ctx):
                skipped += 1
                continue
            page_missing += 1
            blocks_to_insert.append(
                BackfillBlock(
                    block_id=block_id,
                    text=text,
                    page=page_index + 1,
                    layout=_backfill_layout(
                        item["layout"], page_index, binding=bindings.get(idx)
                    ),
                    reason=MISSING_REASON,
                )
            )
        per_page.append(
            {
                "page": page_index + 1,
                "existing": existing_pages.get(page_index, 0),
                "source": len(items),
                "missing": page_missing,
            }
        )

    missing_total = len(blocks_to_insert)
    if missing_total > 0:
        reason = REPORT_REASON_MISSING
    elif len(kept) == 0:
        reason = REPORT_REASON_NO_TEXT
    else:
        reason = REPORT_REASON_COVERED
    report = CoverageReport(
        task_id=task_id,
        page_count=page_count,
        existing_blocks=existing_count,
        source_text_blocks=len(kept),
        missing_blocks=missing_total,
        per_page=per_page,
        reason=reason,
        filtered_blocks=filtered,
    )
    return BackfillPlan(
        report=report,
        blocks=blocks_to_insert,
        skipped=skipped,
        base_missing=base_missing_total,
    )


def plan_backfill(
    task_id: int, *, db: Session, extractor: Extractor | None = None
) -> BackfillPlan:
    """一次抽取 + 诊断 + 回填计划（脚本/worker 共用，避免重复抽取）。"""
    return _build_plan(task_id, db=db, extractor=extractor)


def diagnose_coverage(
    task_id: int, *, db: Session, extractor: Extractor | None = None
) -> CoverageReport:
    """诊断任务 task_blocks 相对源 PDF 文字层的覆盖情况（只读）。"""
    return _build_plan(task_id, db=db, extractor=extractor).report


def build_backfill_blocks(
    task_id: int, *, db: Session, extractor: Extractor | None = None
) -> list[BackfillBlock]:
    """返回该任务**尚需插入**的回填块（幂等：已存在/已回填的不会重复返回）。"""
    return _build_plan(task_id, db=db, extractor=extractor).blocks


def apply_backfill_blocks(
    task_id: int,
    *,
    db: Session,
    extractor: Extractor | None = None,
    plan: BackfillPlan | None = None,
) -> dict[str, Any]:
    """把缺失块写入 task_blocks（只追加；不改已有块；FTS 由触发器自动索引）。"""
    plan = plan if plan is not None else _build_plan(
        task_id, db=db, extractor=extractor
    )
    report = plan.report
    if not plan.blocks:
        return {
            "task_id": task_id,
            "inserted": 0,
            "skipped": plan.skipped,
            "missing": report.missing_blocks,
            "reason": report.reason,
            "error": report.error,
        }
    existing_ids = set(
        db.scalars(
            select(TaskBlock.block_id).where(TaskBlock.task_id == task_id)
        ).all()
    )
    inserted = 0
    skipped = plan.skipped
    for item in plan.blocks:
        if item.block_id in existing_ids:
            skipped += 1
            continue
        db.add(
            TaskBlock(
                task_id=task_id,
                block_id=item.block_id,
                text=item.text,
                status=BlockState.SUCCESS,
                translated=None,
                error=None,
                layout=item.layout,
            )
        )
        existing_ids.add(item.block_id)
        inserted += 1
    db.commit()
    return {
        "task_id": task_id,
        "inserted": inserted,
        "skipped": skipped,
        "missing": report.missing_blocks,
        "reason": report.reason,
        "error": report.error,
    }


def bind_existing_backfill_blocks(
    task_id: int,
    *,
    db: Session,
    extractor: Extractor | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """给存量回填块补写表题/表号/表头绑定（幂等；只改 layout 的 table_* 键）。"""
    task = db.get(Task, task_id)
    if task is None:
        return {"task_id": task_id, "scanned": 0, "bound": 0, "unchanged": 0,
                "no_binding": 0, "reason": REPORT_REASON_NO_TASK}
    if task.text_source == "ocr":
        return {"task_id": task_id, "scanned": 0, "bound": 0, "unchanged": 0,
                "no_binding": 0, "reason": REPORT_REASON_OCR}
    if task.status != TaskState.COMPLETED.value:
        return {"task_id": task_id, "scanned": 0, "bound": 0, "unchanged": 0,
                "no_binding": 0, "reason": REPORT_REASON_NOT_COMPLETED}
    original_path = (task.original_path or "").strip()
    pdf_path = Path(original_path) if original_path else None
    if not pdf_path or not pdf_path.is_file():
        return {"task_id": task_id, "scanned": 0, "bound": 0, "unchanged": 0,
                "no_binding": 0, "reason": REPORT_REASON_NO_PDF}
    try:
        source_blocks = extract_source_blocks(pdf_path, extractor=extractor)
    except ExtractionError as exc:
        return {"task_id": task_id, "scanned": 0, "bound": 0, "unchanged": 0,
                "no_binding": 0, "reason": exc.code, "error": exc.message}

    existing = list(
        db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == task_id)
            .order_by(TaskBlock.id)
        ).all()
    )
    backfill = [b for b in existing if is_backfill_block(b)]
    non_backfill = [b for b in existing if not is_backfill_block(b)]
    existing_by_page: dict[int, list[TaskBlock]] = {}
    for block in non_backfill:
        page_index = _page_of_block(block)
        if page_index is not None:
            existing_by_page.setdefault(page_index, []).append(block)

    kept, _ = filter_source_blocks(source_blocks)
    by_page: dict[int, list[dict[str, Any]]] = {}
    for item in kept:
        by_page.setdefault(item["page_index"], []).append(item)

    scanned = bound = unchanged = no_binding = 0
    for page_index in sorted({_page_of_block(b) for b in backfill} - {None}):
        items = by_page.get(page_index, [])
        bindings = compute_page_table_bindings(
            items,
            [
                (block.block_id, block.text or "")
                for block in existing_by_page.get(page_index, [])
            ],
        )
        by_text: dict[str, list[int]] = {}
        for idx, item in enumerate(items):
            by_text.setdefault(normalize_text(item.get("text")), []).append(idx)
        page_blocks = [
            b for b in backfill if _page_of_block(b) == page_index
        ]
        used: set[int] = set()
        for block in page_blocks:
            scanned += 1
            idx: int | None = None
            for candidate_idx in by_text.get(normalize_text(block.text), []):
                if candidate_idx not in used:
                    idx = candidate_idx
                    break
            if idx is None:
                # 文本不匹配时退回 bbox 坐标匹配
                b_layout = block.layout or {}
                for candidate_idx, item in enumerate(items):
                    if candidate_idx in used:
                        continue
                    i_layout = item.get("layout") or {}
                    if all(
                        b_layout.get(k) is not None
                        and i_layout.get(k) is not None
                        and abs(float(b_layout[k]) - float(i_layout[k])) <= 0.5
                        for k in ("x0", "y0", "x1", "y1")
                    ):
                        idx = candidate_idx
                        break
            if idx is None or idx not in bindings:
                no_binding += 1
                continue
            used.add(idx)
            binding = bindings[idx]
            new_layout = dict(block.layout or {})
            before = {k: new_layout.get(k) for k in _TABLE_LAYOUT_KEYS}
            for key in _TABLE_LAYOUT_KEYS:
                value = binding.get(key)
                if value not in (None, ""):
                    new_layout[key] = value
            if before == {k: new_layout.get(k) for k in _TABLE_LAYOUT_KEYS}:
                unchanged += 1
            else:
                block.layout = new_layout
                bound += 1
    if commit:
        db.commit()
    else:
        db.flush()
    return {
        "task_id": task_id,
        "scanned": scanned,
        "bound": bound,
        "unchanged": unchanged,
        "no_binding": no_binding,
        "reason": "bound" if bound or unchanged else "no-table-bindings",
    }


def unbind_backfill_tables(db: Session, *, task_id: int | None = None) -> int:
    """回滚：只移除回填块 layout 里的 table_* 键（不动其他字段/其他块）。"""
    stmt = select(TaskBlock)
    if task_id is not None:
        stmt = stmt.where(TaskBlock.task_id == task_id)
    changed = 0
    for block in db.scalars(stmt).all():
        if not is_backfill_block(block):
            continue
        layout = dict(block.layout or {})
        if not any(key in layout for key in _TABLE_LAYOUT_KEYS):
            continue
        for key in _TABLE_LAYOUT_KEYS:
            layout.pop(key, None)
        block.layout = layout
        changed += 1
    if changed:
        db.commit()
    return changed


def rollback_backfill_blocks(db: Session, *, task_id: int | None = None) -> int:
    """只删除 ``layout.source == "text-layer-backfill"`` 的块；返回删除条数。"""
    stmt = select(TaskBlock)
    if task_id is not None:
        stmt = stmt.where(TaskBlock.task_id == task_id)
    rows = list(db.scalars(stmt).all())
    ids = [row.id for row in rows if is_backfill_block(row)]
    if not ids:
        return 0
    db.execute(delete(TaskBlock).where(TaskBlock.id.in_(ids)))
    db.commit()
    return len(ids)
