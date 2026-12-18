"""Aura F v7.3 — Clean FastAPI Trading Terminal Backend.

Serves:
  - Modular Futures & Telegram REST API routers (`server/routes_futures.py`, `server/routes_telegram.py`)
  - Background polling loop for Paper & Live USD-M Futures engines
  - Pre-built 5-language React terminal (`ui/dist/`)
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from bot.futures_live import futures_live
from bot.futures_sim import futures_sim
from bot.telegram_notify import tg_notifier
from server.routes_futures import router as futures_router
from server.routes_telegram import router as telegram_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("aura.dashboard")

ROOT = Path(__file__).resolve().parent.parent
UI_DIST = ROOT / "ui" / "dist"

_STOP_EVENT = threading.Event()
_BG_THREAD: threading.Thread | None = None


def _background_loop() -> None:
    logger.info("Aura F v7.3 background engine started.")
    try:
        futures_live.sync_account()
    except Exception as exc:
        logger.warning("Initial Binance Futures sync failed: %s", exc)

    while not _STOP_EVENT.is_set():
        try:
            futures_sim.step()
        except Exception as exc:
            logger.warning("futures_sim.step() error: %s", exc)
        try:
            futures_live.step()
        except Exception as exc:
            logger.warning("futures_live.step() error: %s", exc)
        try:
            tg_notifier.maybe_send_hourly(futures_sim.get_state(), futures_live.get_state())
        except Exception as exc:
            logger.warning("telegram hourly check error: %s", exc)
        _STOP_EVENT.wait(3.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _BG_THREAD
    _STOP_EVENT.clear()
    _BG_THREAD = threading.Thread(target=_background_loop, name="aura-engine", daemon=True)
    _BG_THREAD.start()
    yield
    _STOP_EVENT.set()
    if _BG_THREAD and _BG_THREAD.is_alive():
        _BG_THREAD.join(timeout=2.0)


app = FastAPI(title="Aura F v7.3 Futures Terminal", version="7.3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8787",
        "http://localhost:8787",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(futures_router)
app.include_router(telegram_router)


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"ok": True, "version": "7.3.0", "now": time.time()}


@app.get("/api/state")
def api_state() -> dict[str, Any]:
    fs = futures_sim.get_state()
    fl = futures_live.get_state()
    btc = next((a for a in fs.get("assets", []) if a.get("symbol") == "BTCUSDT"), None)
    return {
        "now": time.time(),
        "version": "7.3.0",
        "bot_running": bool(fl.get("auto_enabled") or fs.get("running")),
        "bot_mode": "live" if fl.get("auto_enabled") else ("paper" if fs.get("running") else "standby"),
        "btc_price": btc.get("price") if btc else None,
        "btc_delta_pct": btc.get("delta_pct") if btc else None,
        "futures_sim": fs,
        "futures_live": fl,
        "telegram": tg_notifier.get_status(),
    }


if UI_DIST.exists():
    assets_dir = UI_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    def serve_index():
        return FileResponse(str(UI_DIST / "index.html"))

    @app.get("/aura-logo.jpg")
    def serve_logo():
        p = UI_DIST / "aura-logo.jpg"
        return FileResponse(str(p)) if p.exists() else {"error": "logo not found"}
