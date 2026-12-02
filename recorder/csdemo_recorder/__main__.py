"""python -m csdemo_recorder [run | preflight | plan BATCH.json]"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="csdemo_recorder")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "preflight", "plan"])
    ap.add_argument("batch", nargs="?", help="plan: a batch JSON as returned by /api/internal/recorder/claim")
    ap.add_argument("--log-file", default=None)
    args = ap.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)

    from .config import get_settings

    cfg = get_settings()
    if args.command == "preflight":
        from .runner import Recorder
        from .guard import busy_reason

        rec = Recorder(cfg)
        problems = rec.preflight(force=True)
        busy = busy_reason(cfg, rec.registry)
        print(json.dumps({"backend": cfg.backend, "encoder": rec.encoder, "problems": problems, "busy": busy}, indent=2))
        return 1 if problems else 0
    if args.command == "plan":
        from .backends import make_backend
        from .commands import cs2_cmdline, hlae_argv
        from .encoders import args_for
        from .models import Batch
        from .procs import ProcessRegistry

        batch = Batch.from_api(json.loads(Path(args.batch).read_text()))
        backend = make_backend(cfg, ProcessRegistry(cfg.state_file))
        plan = backend.plan(batch, cfg.work_dir / "plan-preview", args_for(cfg, "h264_nvenc" if cfg.encoder == "auto" else cfg.encoder))
        print("# HLAE argv")
        print(json.dumps(hlae_argv(cfg.hlae_exe, cfg.cs2_exe, cs2_cmdline(Path(cfg.demo_cache_dir) / "demo.dem", batch.width, batch.height, cfg.extra_launch_args)), indent=2))
        for name, body in plan.files.items():
            if body:
                print(f"\n# {name}.cfg\n{body}")
        return 0

    from .worker import run

    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
