# -*- coding: utf-8 -*-
"""
bot_engine.py — خدمة محرك البوتات المستقلة (sultan-engine.service)
═════════════════════════════════════════════════════════════════════════
تعمل محلياً فقط على 127.0.0.1:8766 (غير مكشوفة أبداً للإنترنت أو Nginx) ومحمية بـ X-Internal-Secret.
تملك جميع اتصالات القلاع الحية (BotManager)، البروكسي (proxy_manager)، طابور التشغيل التدريجي
و Auto-Resume، مراقب انتهاء الباقات (60ث)، مخزن السجلات الحلقي، ومحرك التحديث الساخن (core.hot_reload).

بفضل فصل هذه الخدمة عن api_server.py:
  - إعادة تشغيل api_server.py (عند تعديل أي endpoint أو صلاحية أو باقة) تستغرق ~1 ثانية و 0% انقطاع قلاع.
  - تعديل tasks/* أو core/bot_cycle.py أو core/live_memory.py أو core/database.py أو proxy/*
    يتم تطبيقه ساخناً عبر POST /internal/engine/hot-reload بـ 0% انقطاع قلاع أيضاً.

التشغيل:
  python bot_engine.py --host 127.0.0.1 --port 8766
"""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import logging
import os
import secrets as _secrets
import sys
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi import Depends, FastAPI, HTTPException, Request, status
from pydantic import BaseModel
import uvicorn

from core.engine_client import EngineRuntime, execute_proxy_action, resolve_internal_secret

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s][%(levelname)s][%(name)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("bot_engine")

INTERNAL_API_SECRET = resolve_internal_secret()
runtime = EngineRuntime()


def verify_engine_access(request: Request) -> None:
    """السماح بالوصول المحلي فقط (Loopback 127.0.0.1 / ::1) مع التحقق من X-Internal-Secret."""
    client_host = (request.client.host if request.client else "") or ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Engine IPC accepts loopback only")
    if request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Proxied access forbidden")
    header_secret = (request.headers.get("x-internal-secret") or "").strip()
    if not header_secret or not _secrets.compare_digest(header_secret, INTERNAL_API_SECRET):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid internal engine secret")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await runtime.start_background_workers()
    log.info("🚀 [sultan-engine] محرك البوتات المستقل جاهز على Loopback.")
    yield
    await runtime.shutdown()


app = FastAPI(
    title="Intqam-Sultan Bot Engine (Internal Loopback Only)",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


# ── نماذج الطلبات الداخلية ────────────────────────────────────────

class StartBotBody(BaseModel):
    email: str
    config: Optional[Dict[str, Any]] = None
    password: str = ""
    castle_id: str = ""
    user_id: str = ""
    loop_interval: Optional[int] = None


class LaunchCastleBody(BaseModel):
    castle: Dict[str, Any]


class EmailBody(BaseModel):
    email: str


class ResetCredsBody(BaseModel):
    email: str
    password: str


class SendCmdBody(BaseModel):
    email: str
    cmd: str
    subcmd: str
    data: Optional[Dict[str, Any]] = None


class LogsBody(BaseModel):
    castle_id: str
    email: Optional[str] = None
    after_seq: int = 0
    limit: int = 50


class ClearLogsBody(BaseModel):
    castle_id: str
    email: Optional[str] = None


class CancelQueueBody(BaseModel):
    reset_db: bool = True


class HotReloadBody(BaseModel):
    modules: Optional[List[str]] = None
    tasks_only: bool = False


# ── نقاط الصحة واللقطة الشاملة ────────────────────────────────────

@app.get("/internal/engine/health", dependencies=[Depends(verify_engine_access)])
def engine_health():
    from core.hot_reload import get_hot_reload_history

    return {
        "status": "ok",
        "service": "sultan-engine",
        "active_bots_count": len(runtime.bot_manager.bots),
        "deploy_mode": runtime.deploy_mode,
        "gradual_running": runtime.gradual_running,
        "hot_reload_count": len(get_hot_reload_history()),
    }


@app.get("/internal/engine/snapshot", dependencies=[Depends(verify_engine_access)])
def engine_snapshot():
    return runtime.get_snapshot()


# ── إدارة البوتات الفردية والسجلات ────────────────────────────────

@app.post("/internal/engine/bots/start", dependencies=[Depends(verify_engine_access)])
async def engine_start_bot(body: StartBotBody):
    started = await runtime.start_bot(
        body.email,
        config=body.config,
        password=body.password,
        castle_id=body.castle_id,
        user_id=body.user_id,
        loop_interval=body.loop_interval,
    )
    return {"started": started}


@app.post("/internal/engine/bots/launch", dependencies=[Depends(verify_engine_access)])
async def engine_launch_castle(body: LaunchCastleBody):
    started = await runtime.launch_castle(body.castle)
    return {"started": started}


@app.post("/internal/engine/bots/stop", dependencies=[Depends(verify_engine_access)])
async def engine_stop_bot(body: EmailBody):
    stopped = await runtime.stop_bot(body.email)
    return {"stopped": stopped}


@app.post("/internal/engine/bots/stop-all", dependencies=[Depends(verify_engine_access)])
async def engine_stop_all():
    await runtime.stop_all()
    return {"status": "stopped"}


@app.post("/internal/engine/bots/reload-config", dependencies=[Depends(verify_engine_access)])
def engine_reload_bot_config(body: EmailBody):
    reloaded = runtime.reload_bot_config(body.email)
    return {"reloaded": reloaded}


@app.post("/internal/engine/bots/reset-credentials", dependencies=[Depends(verify_engine_access)])
def engine_reset_credentials(body: ResetCredsBody):
    updated = runtime.reset_bot_credentials(body.email, body.password)
    return {"updated": updated}


@app.post("/internal/engine/bots/cmd-send", dependencies=[Depends(verify_engine_access)])
async def engine_send_cmd(body: SendCmdBody):
    try:
        return await runtime.send_game_command(body.email, body.cmd, body.subcmd, body.data)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/internal/engine/logs", dependencies=[Depends(verify_engine_access)])
def engine_get_logs(body: LogsBody):
    return runtime.get_logs(
        castle_id=body.castle_id,
        email=body.email,
        after_seq=body.after_seq,
        limit=body.limit,
    )


@app.post("/internal/engine/logs/clear", dependencies=[Depends(verify_engine_access)])
def engine_clear_logs(body: ClearLogsBody):
    runtime.clear_logs(castle_id=body.castle_id, email=body.email)
    return {"status": "cleared"}


# ── عمليات النشر والتشغيل التدريجي والتحديث الساخن ────────────────

@app.post("/internal/engine/deploy/lock", dependencies=[Depends(verify_engine_access)])
def engine_deploy_lock():
    return runtime.deploy_lock()


@app.post("/internal/engine/deploy/unlock", dependencies=[Depends(verify_engine_access)])
def engine_deploy_unlock():
    return runtime.deploy_unlock()


@app.post("/internal/engine/deploy/save-running-state", dependencies=[Depends(verify_engine_access)])
async def engine_save_running_state():
    return await runtime.save_running_state()


@app.post("/internal/engine/deploy/gradual-start", dependencies=[Depends(verify_engine_access)])
async def engine_gradual_start():
    return await runtime.gradual_start()


@app.post("/internal/engine/deploy/gradual-start-idle", dependencies=[Depends(verify_engine_access)])
async def engine_gradual_start_idle():
    return await runtime.gradual_start_idle()


@app.post("/internal/engine/deploy/stop-all", dependencies=[Depends(verify_engine_access)])
async def engine_deploy_stop_all():
    return await runtime.internal_stop_all()


@app.post("/internal/engine/deploy/cancel-queue", dependencies=[Depends(verify_engine_access)])
async def engine_cancel_queue(body: Optional[CancelQueueBody] = None):
    reset_db = body.reset_db if body is not None else True
    return await runtime.cancel_start_queue(reset_db=reset_db)


@app.post("/internal/engine/deploy/restart-all", dependencies=[Depends(verify_engine_access)])
async def engine_restart_all():
    return await runtime.restart_all()


@app.post("/internal/engine/hot-reload", dependencies=[Depends(verify_engine_access)])
def engine_hot_reload(body: Optional[HotReloadBody] = None):
    modules = body.modules if body is not None else None
    tasks_only = body.tasks_only if body is not None else False
    return runtime.hot_reload(modules=modules, tasks_only=tasks_only)


# ── جسر البروكسي المركزي (Single Source of Truth) ─────────────────

@app.post("/internal/engine/proxy/{action}", dependencies=[Depends(verify_engine_access)])
async def engine_proxy_action(action: str, payload: Optional[Dict[str, Any]] = None):
    try:
        res = await execute_proxy_action(action, payload or {})
        return {"status": "ok", "result": res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


def main() -> None:
    parser = argparse.ArgumentParser(description="Intqam-Sultan Standalone Bot Engine (Loopback Only)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (forced loopback recommended)")
    default_port = int(os.environ.get("ENGINE_PORT", "8766"))
    parser.add_argument("--port", type=int, default=default_port, help=f"Bind port (default: {default_port})")
    args = parser.parse_args()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
