"""FastAPI Router for Aura F Paper & Live USD-M Futures endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends

from bot.env_utils import write_env_keys
from bot.futures_live import futures_live
from bot.futures_sim import futures_sim
from server.auth import require_api_token

router = APIRouter(tags=["futures"])


@router.post("/api/futures_sim/config", dependencies=[Depends(require_api_token)])
def api_futures_sim_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    cfg = futures_sim.update_config(payload)
    return {"ok": True, "config": cfg, "state": futures_sim.get_state()}


@router.post("/api/futures_sim/toggle", dependencies=[Depends(require_api_token)])
def api_futures_sim_toggle(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return futures_sim.toggle_running(bool(payload.get("running", False)))


@router.post("/api/futures_sim/reset", dependencies=[Depends(require_api_token)])
def api_futures_sim_reset(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    init_bal = float(payload.get("initial_balance", 100.0))
    target_eq = payload.get("target_equity_usd")
    max_loss = payload.get("max_loss_pct")
    state = futures_sim.reset_account(
        initial_balance=init_bal,
        target_equity_usd=float(target_eq) if target_eq is not None else None,
        max_loss_pct=float(max_loss) if max_loss is not None else None,
    )
    return {"ok": True, "state": state}


@router.post("/api/futures_sim/close", dependencies=[Depends(require_api_token)])
def api_futures_sim_close(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    tid = payload.get("trade_id")
    return futures_sim.close_trade_now(int(tid) if tid is not None else None, reason="Manual close")


@router.post("/api/futures_live/config", dependencies=[Depends(require_api_token)])
def api_futures_live_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    cfg = futures_live.update_config(payload)
    return {"ok": True, "config": cfg, "state": futures_live.get_state()}


@router.post("/api/futures_live/sync", dependencies=[Depends(require_api_token)])
def api_futures_live_sync() -> dict[str, Any]:
    return {"ok": True, "state": futures_live.sync_account()}


@router.post("/api/futures_live/toggle", dependencies=[Depends(require_api_token)])
def api_futures_live_toggle(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return futures_live.toggle_auto(bool(payload.get("enabled", False)))


@router.post("/api/futures_live/close", dependencies=[Depends(require_api_token)])
def api_futures_live_close(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    sym = payload.get("symbol")
    return futures_live.close_position_now(str(sym) if sym else None, reason="Manual close")


@router.post("/api/futures_live/emergency_stop", dependencies=[Depends(require_api_token)])
def api_futures_live_emergency_stop() -> dict[str, Any]:
    return futures_live.emergency_stop()


@router.post("/api/binance/keys", dependencies=[Depends(require_api_token)])
def api_save_binance_keys(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    api_key = str(payload.get("api_key", "")).strip()
    api_secret = str(payload.get("api_secret", "")).strip()
    if not api_key or not api_secret:
        return {"ok": False, "error": "Both api_key and api_secret are required."}
    write_env_keys({"BINANCE_API_KEY": api_key, "BINANCE_API_SECRET": api_secret})
    futures_live.sync_account()
    return {"ok": True, "state": futures_live.get_state()}
