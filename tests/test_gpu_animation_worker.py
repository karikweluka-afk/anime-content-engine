import sys
from types import SimpleNamespace

import pytest


def test_gpu_renderer_refuses_cpu_only_runtime(monkeypatch):
    fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    from app.animation.gpu_2d import GPU2DRenderer
    with pytest.raises(RuntimeError, match="CUDA device unavailable"):
        GPU2DRenderer()
