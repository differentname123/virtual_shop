# -*- coding: utf-8 -*-
"""验证控制台的网页壳：一个输入框，背后就是 ``verify_account()`` 一个函数。

刻意做薄：不缓存任务、不排队、不做状态机——页面只负责收地址、等结果、把结论和证据摊开。
只有一台手机、一个账号目录，所以并发保护就是一把锁（第二次提交直接 409）。

启动::

    python -m tools.verify_console          # http://127.0.0.1:8090
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.requests import Request

from tools.verify_account import find_run_dir, list_verify_runs, verify_account

#: 账号目录候选（只用于输入提示，只是省得手打错）
PROFILES_ROOT = Path(os.environ.get("VERIFY_PROFILES_ROOT") or r"W:\temp\google_checkin_accounts")

_BUSY = threading.Lock()


class VerifyRequest(BaseModel):
    address: str = ""
    click_confirm_choice: bool = False


def _profiles(limit: int = 200) -> list[str]:
    if not PROFILES_ROOT.is_dir():
        return []
    try:
        items = sorted(
            (p for p in PROFILES_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []
    return [str(p) for p in items[:limit]]


def create_app() -> FastAPI:
    app = FastAPI(title="验证控制台", docs_url="/api/docs")
    templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "profiles": _profiles(),
                "profiles_root": str(PROFILES_ROOT),
                "runs": list_verify_runs(20),
                "default_address": os.environ.get("VERIFY_DEFAULT_ADDRESS", ""),
            },
        )

    @app.post("/api/verify")
    def api_verify(payload: VerifyRequest) -> dict[str, Any]:
        if not _BUSY.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="已有任务在跑（只有一台手机），等它结束后再提交")
        try:
            return verify_account(payload.address, click_confirm_choice=payload.click_confirm_choice).as_dict()
        finally:
            _BUSY.release()

    @app.get("/api/runs")
    def api_runs(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
        return {"runs": list_verify_runs(limit)}

    @app.get("/api/runs/{run_id}")
    def api_run(run_id: str) -> dict[str, Any]:
        run_dir = find_run_dir(run_id)
        if run_dir is None:
            raise HTTPException(status_code=404, detail="没有这次记录")
        return json.loads((run_dir / "result.json").read_text(encoding="utf-8"))

    @app.get("/api/runs/{run_id}/file")
    def api_file(run_id: str, path: str) -> FileResponse:
        run_dir = find_run_dir(run_id)
        if run_dir is None:
            raise HTTPException(status_code=404, detail="没有这次记录")
        target = (run_dir / path).resolve()
        if run_dir.resolve() not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        suffix = target.suffix.lower()
        media = {".png": "image/png", ".jpg": "image/jpeg"}.get(suffix, "text/plain; charset=utf-8")
        return FileResponse(target, media_type=media)

    return app


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 启动入口
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="验证控制台")
    parser.add_argument("--host", default=os.environ.get("VERIFY_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("VERIFY_PORT", "8090")))
    args = parser.parse_args(argv)

    print(f"验证控制台：http://{args.host}:{args.port}/")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
    return 0


app = create_app()

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
