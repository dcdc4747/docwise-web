"""解耦重构 v1 只读状态路由（D，W1-D1；新文件，尚未挂载到 main.py）。

只暴露契约版本与开关生效值（不写库、不触发检索/翻译、不暴露任何 Key）。
挂载（``app.include_router(decouple.router)``）由 A 在后续波次决定。
"""

from __future__ import annotations

from fastapi import APIRouter

from ..config import settings
from ..decouple.contracts import CONTRACT_VERSION, SCHEMA_VERSIONS
from ..decouple.retrieval_service import VALID_BACKENDS, configured_backend

router = APIRouter(prefix="/api/decouple", tags=["decouple"])


@router.get("/status")
def decouple_status() -> dict:
    """当前解耦开关与检索后端生效值（只读、无鉴权、无敏感信息）。"""
    configured = str(
        getattr(settings, "docwise_decouple_retrieval_backend", "legacy") or ""
    ).strip().lower()
    if configured not in VALID_BACKENDS:
        configured = "legacy"
    return {
        "contract_version": CONTRACT_VERSION,
        "schema_versions": dict(SCHEMA_VERSIONS),
        "enabled": bool(getattr(settings, "docwise_decouple_enabled", False)),
        "retrieval_backend_configured": configured,
        "retrieval_backend_effective": configured_backend(),
    }
