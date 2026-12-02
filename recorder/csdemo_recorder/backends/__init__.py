from __future__ import annotations

from ..config import RecorderSettings
from ..procs import ProcessRegistry
from .base import Backend


def make_backend(cfg: RecorderSettings, registry: ProcessRegistry) -> Backend:
    if cfg.backend == "fake":
        from .fake import FakeBackend

        return FakeBackend(cfg, registry)
    from .hlae import HlaeBackend

    return HlaeBackend(cfg, registry)
