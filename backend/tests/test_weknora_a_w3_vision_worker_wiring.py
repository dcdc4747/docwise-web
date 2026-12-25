"""A-W3 视觉 worker 生命周期接线测试：默认关闭 / 双开关 / 重复启动防护 / 优雅 stop。"""


from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.worker import VisionWorkerRuntime


def test_default_switches_off_no_start(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", False)
    rt = VisionWorkerRuntime()
    assert rt.start() is False
    assert rt.running is False
    rt.stop()  # 幂等且不报错
    rt.stop()


def test_requires_both_switches(monkeypatch) -> None:
    rt = VisionWorkerRuntime()
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", False)
    assert rt.start() is False
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", True)
    assert rt.start() is False
    assert rt.running is False


def test_start_when_both_enabled_repeat_guard_and_graceful_stop(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", True)
    rt = VisionWorkerRuntime(poll_interval=0.05)
    try:
        assert rt.start() is True
        assert rt.running is True
        first_thread = rt._thread
        assert first_thread is not None and first_thread.is_alive()
        assert first_thread.daemon is True
        assert rt.start() is False  # 重复启动防护
        assert rt._thread is first_thread
    finally:
        rt.stop()
    assert rt.running is False
    rt.stop()  # 幂等


def test_lifespan_does_not_start_when_switches_off(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", False)
    with TestClient(app) as client:
        assert app.state.vision_worker.running is False
        assert client.get("/api/decouple/status").status_code == 200
    assert app.state.vision_worker.running is False
