"""Unit & Integration Tests for Aura F Live Execution Safety & API Auth.

Mocks all Binance REST calls (zero real network/funds) to test the highest-risk
live trading paths:
  1. `_place_sl_guaranteed()` retry + Algo->Standard fallback + total failure detection
  2. `_fetch_recent_realized_pnl()` exact `/fapi/v1/income` PnL parsing (immune to deposits/withdrawals)
  3. `emergency_stop()` cancels all open/algo orders & closes open positions reduce-only
  4. `require_api_token` VPS authentication guard (401 without token, 200 with Bearer/Header)
"""
from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from bot.futures_live import AuraFLiveEngine
from server.auth import require_api_token


def _make_engine() -> AuraFLiveEngine:
    with patch("bot.futures_live.init_futures_live_db"):
        eng = AuraFLiveEngine()
    eng.symbol_limits["SOLUSDT"] = {
        "status": "TRADING",
        "min_notional": 5.0,
        "step_size": 0.1,
        "min_qty": 0.1,
        "tick_size": 0.01,
    }
    return eng


# ---------------------------------------------------------------------------
# 1. Guaranteed Stop-Loss Retry & Fallback
# ---------------------------------------------------------------------------

def test_place_sl_guaranteed_succeeds_first_try():
    eng = _make_engine()
    calls = []

    def fake_signed(method, path, params):
        calls.append((method, path, params))
        return True, {"algoId": 1001}

    with patch.object(eng, "_fapi_signed", side_effect=fake_signed):
        ok, err = eng._place_sl_guaranteed("SOLUSDT", "SELL", 97.123, 0.01)

    assert ok is True
    assert err == ""
    assert len(calls) == 1
    assert calls[0][1] == "/fapi/v1/algoOrder"
    assert calls[0][2]["type"] == "STOP_MARKET"
    assert calls[0][2]["closePosition"] == "true"


def test_place_sl_guaranteed_falls_back_to_standard_endpoint():
    eng = _make_engine()
    calls = []

    def fake_signed(method, path, params):
        calls.append(path)
        if path == "/fapi/v1/algoOrder":
            return False, "Binance [-4120]: temporary algo error"
        return True, {"orderId": 2002}

    with patch.object(eng, "_fapi_signed", side_effect=fake_signed), patch("bot.futures_live.time.sleep"):
        ok, err = eng._place_sl_guaranteed("SOLUSDT", "SELL", 97.0, 0.01)

    assert ok is True
    assert err == ""
    assert calls == ["/fapi/v1/algoOrder", "/fapi/v1/algoOrder", "/fapi/v1/order"]


def test_place_sl_guaranteed_reports_failure_after_all_3_attempts():
    eng = _make_engine()
    with patch.object(eng, "_fapi_signed", return_value=(False, "Exchange timeout")), patch("bot.futures_live.time.sleep"):
        ok, err = eng._place_sl_guaranteed("SOLUSDT", "BUY", 103.0, 0.01)

    assert ok is False
    assert "Exchange timeout" in err


# ---------------------------------------------------------------------------
# 2. Exact Realized PnL from /fapi/v1/income (Circuit Breaker Integrity)
# ---------------------------------------------------------------------------

def test_fetch_recent_realized_pnl_sums_only_matching_symbol():
    eng = _make_engine()
    now_ms = int(time.time() * 1000)
    mock_income = [
        {"symbol": "SOLUSDT", "incomeType": "REALIZED_PNL", "income": "-1.25", "time": now_ms - 5000},
        {"symbol": "SOLUSDT", "incomeType": "REALIZED_PNL", "income": "-0.35", "time": now_ms - 2000},
        {"symbol": "ETHUSDT", "incomeType": "REALIZED_PNL", "income": "10.00", "time": now_ms - 2000},
    ]
    with patch.object(eng, "_fapi_signed", return_value=(True, mock_income)):
        pnl = eng._fetch_recent_realized_pnl("SOLUSDT", lookback_sec=120)

    assert pnl == pytest.approx(-1.60, abs=1e-6)


# ---------------------------------------------------------------------------
# 3. Emergency Stop Cancels Algo Orders & Closes Positions Reduce-Only
# ---------------------------------------------------------------------------

def test_emergency_stop_disables_auto_and_closes_positions():
    eng = _make_engine()
    eng.auto_enabled = True
    eng.open_positions = [
        {
            "symbol": "SOLUSDT",
            "side": "LONG",
            "qty": 1.5,
            "entry_price": 100.0,
            "leverage": 5,
            "margin_usd": 30.0,
            "notional_usd": 150.0,
            "unrealized_pnl": -2.0,
            "unrealized_pnl_pct": -6.7,
        }
    ]
    api_calls = []

    def fake_signed(method, path, params):
        api_calls.append((method, path, params))
        return True, {"orderId": 999}

    with (
        patch.object(eng, "sync_account", return_value={}),
        patch.object(eng, "_fapi_signed", side_effect=fake_signed),
        patch.object(eng, "_log_order"),
        patch.object(eng, "get_state", return_value={"auto_enabled": False}),
    ):
        res = eng.emergency_stop()

    assert res["ok"] is True
    assert eng.auto_enabled is False
    assert eng.stop_reason is not None
    paths = [(m, p) for m, p, _ in api_calls]
    assert ("DELETE", "/fapi/v1/allOpenOrders") in paths
    assert ("DELETE", "/fapi/v1/algoOpenOrders") in paths
    close_calls = [par for m, p, par in api_calls if m == "POST" and p == "/fapi/v1/order"]
    assert len(close_calls) == 1
    assert close_calls[0]["side"] == "SELL"
    assert close_calls[0]["reduceOnly"] == "true"


# ---------------------------------------------------------------------------
# 4. VPS API Token Authentication Guard
# ---------------------------------------------------------------------------

def test_api_token_guard_enforces_token_when_configured(monkeypatch):
    monkeypatch.setenv("AURA_API_TOKEN", "super-secret-vps-token")

    # Missing token -> 401
    with pytest.raises(HTTPException) as exc:
        require_api_token(authorization=None, x_aura_token=None)
    assert exc.value.status_code == 401

    # Wrong token -> 401
    with pytest.raises(HTTPException) as exc2:
        require_api_token(authorization="Bearer wrong-token", x_aura_token=None)
    assert exc2.value.status_code == 401

    # Valid Bearer token -> passes
    require_api_token(authorization="Bearer super-secret-vps-token", x_aura_token=None)

    # Valid X-Aura-Token header -> passes
    require_api_token(authorization=None, x_aura_token="super-secret-vps-token")


def test_api_token_guard_open_when_unset(monkeypatch):
    monkeypatch.delenv("AURA_API_TOKEN", raising=False)
    with patch("server.auth.ENV_PATH", MagicMock(exists=lambda: False)):
        require_api_token(authorization=None, x_aura_token=None)
