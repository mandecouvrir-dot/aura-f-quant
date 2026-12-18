"""FastAPI Router for Aura F Telegram Bot status & configuration."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends

from bot.telegram_notify import tg_notifier
from server.auth import require_api_token

router = APIRouter(tags=["telegram"])


@router.get("/api/telegram/status")
def api_telegram_status() -> dict[str, Any]:
    return tg_notifier.get_status()


@router.post("/api/telegram/config", dependencies=[Depends(require_api_token)])
def api_telegram_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tok = str(payload.get("bot_token", "")).strip()
    cid = str(payload.get("chat_id", "")).strip()
    res = tg_notifier.save_config(tok, cid)
    if "hourly_enabled" in payload:
        tg_notifier.set_hourly_enabled(bool(payload.get("hourly_enabled")))
    if "admin_pin" in payload and str(payload.get("admin_pin", "")).strip():
        tg_notifier.set_admin_pin(str(payload.get("admin_pin", "")).strip())
    return res


@router.post("/api/telegram/test", dependencies=[Depends(require_api_token)])
def api_telegram_test() -> dict[str, Any]:
    return tg_notifier.send_test()
