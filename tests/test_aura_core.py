"""Public Unit & Integration Test Suite for Aura F v7.2.1.

Verifies core quantitative & execution invariants:
  1. 3-Tier Adaptive Drawdown Brake & Fog Radar transitions (T0 -> T1 -> T2)
  2. Strict shift(1) closed-candle anti-repainting invariance
  3. Exchange precision & step/tick rounding utilities
  4. Core indicator stability (EMA, RSI, ADX)
  5. Pure-20 asset universe & risk constant sanity
  6. FastAPI dashboard route registration smoke test
"""
from __future__ import annotations

import math
from unittest.mock import patch

import pytest

from bot.futures_sim import (
    ASSETS,
    DEFAULT_ON_V72,
    DIR_PAUSE_SECONDS_V72,
    SYMBOL_COOLDOWN_SECONDS_V72,
    _adx14,
    _ema,
    _fetch_asset_snapshot,
    _rsi,
    compute_v72_autopilot_tier,
)
from bot.futures_live import _floor_step, _fmt_num, _round_tick


# ---------------------------------------------------------------------------
# 1. 3-Tier Adaptive Drawdown Brake & Fog Radar
# ---------------------------------------------------------------------------

def test_drawdown_brake_tier0_normal():
    res = compute_v72_autopilot_tier(equity=1000.0, peak_equity=1050.0)
    assert res["tier"] == 0
    assert res["margin_pct"] == 10.0
    assert res["max_open_trades"] == 5
    assert res["max_same_dir"] == 3
    assert res["min_body_ratio"] == 0.0
    assert res["fog_radar_active"] is False
    assert res["dynamic_margin_usd"] == 100.0


def test_drawdown_brake_tier1_fog_brake():
    # 18% drawdown -> Tier 1
    res = compute_v72_autopilot_tier(equity=820.0, peak_equity=1000.0)
    assert res["tier"] == 1
    assert res["drawdown_pct"] == pytest.approx(18.0, abs=0.01)
    assert res["margin_pct"] == 6.5
    assert res["max_open_trades"] == 3
    assert res["max_same_dir"] == 2
    assert res["min_body_ratio"] == 0.45
    assert res["fog_radar_active"] is True


def test_drawdown_brake_tier2_storm_survival():
    # 27% drawdown -> Tier 2
    res = compute_v72_autopilot_tier(equity=730.0, peak_equity=1000.0)
    assert res["tier"] == 2
    assert res["drawdown_pct"] == pytest.approx(27.0, abs=0.01)
    assert res["margin_pct"] == 4.5
    assert res["max_open_trades"] == 2
    assert res["max_same_dir"] == 1
    assert res["min_body_ratio"] == 0.50
    assert res["fog_radar_active"] is True


def test_peak_equity_never_below_current_equity():
    res = compute_v72_autopilot_tier(equity=1500.0, peak_equity=1000.0)
    assert res["peak_equity_usd"] == 1500.0
    assert res["drawdown_pct"] == 0.0
    assert res["tier"] == 0


# ---------------------------------------------------------------------------
# 2. Strict shift(1) Closed-Candle Anti-Repainting Test
# ---------------------------------------------------------------------------

def _make_synthetic_klines(n: int = 80, base: float = 100.0, step: float = 0.8):
    """Build synthetic Binance kline arrays [open_time, o, h, l, c, v, close_time, qv, tr, tbv, tbqv, ig]."""
    out = []
    t0 = 1_700_000_000_000
    for i in range(n):
        o = base + i * step
        c = o + step * 0.9
        h = c + 0.3
        l = o - 0.2
        v = 1000.0
        tb = 650.0  # 65% taker buy
        out.append([t0 + i * 14400_000, str(o), str(h), str(l), str(c), str(v), 0, "0", 100, str(tb), "0", "0"])
    return out


def test_strict_shift1_forming_candle_cannot_repaint_signal():
    """Mutating the last (unclosed/forming) 4H and 1D candles MUST NOT change any signal indicator."""
    k4h_a = _make_synthetic_klines(80, base=100.0, step=1.0)
    k1d_a = _make_synthetic_klines(40, base=100.0, step=2.0)

    k4h_b = [row[:] for row in k4h_a]
    k1d_b = [row[:] for row in k1d_a]
    # Inject a massive +50% / -50% shock ONLY into the unclosed forming candles [-1]
    k4h_b[-1][2] = "9999.0"
    k4h_b[-1][3] = "1.0"
    k4h_b[-1][4] = "1.5"
    k4h_b[-1][9] = "1.0"
    k1d_b[-1][4] = "1.0"

    def mock_fetch_a(sym, interval, limit):
        return k1d_a if interval == "1d" else k4h_a

    def mock_fetch_b(sym, interval, limit):
        return k1d_b if interval == "1d" else k4h_b

    with patch("bot.futures_sim._fetch_fapi_klines", side_effect=mock_fetch_a):
        snap_a = _fetch_asset_snapshot("SOLUSDT", "4h")
    with patch("bot.futures_sim._fetch_fapi_klines", side_effect=mock_fetch_b):
        snap_b = _fetch_asset_snapshot("SOLUSDT", "4h")

    assert snap_a["ok"] is True and snap_b["ok"] is True
    # Live price reflects the forming candle, but ALL signal indicators must be 100% identical!
    assert snap_a["price"] != snap_b["price"]
    for key in ("signal_bar_ts", "signal_close_price", "delta_pct", "ema5", "ema13", "htf_dir", "rsi14", "adx14", "taker_buy_pct", "trend_dir", "rev_dir", "cvd_dir", "body_ratio"):
        assert snap_a[key] == snap_b[key], f"Look-ahead leak detected in field: {key}"


# ---------------------------------------------------------------------------
# 3. Exchange Precision Rounding & Indicator Math
# ---------------------------------------------------------------------------

def test_exchange_rounding_helpers():
    assert _floor_step(1.239, 0.01) == pytest.approx(1.23)
    assert _floor_step(15.9, 1.0) == pytest.approx(15.0)
    assert _round_tick(100.126, 0.01) == pytest.approx(100.13)
    assert _fmt_num(_floor_step(1.239, 0.01), 0.01) == "1.23"
    assert _fmt_num(_floor_step(50.7, 1.0), 1.0) == "50"


def test_core_indicators_bounds():
    uptrend = [100.0 + i * 1.5 for i in range(50)]
    highs = [x + 1.0 for x in uptrend]
    lows = [x - 0.5 for x in uptrend]
    assert _ema(uptrend, 9) > _ema(uptrend, 21)
    rsi = _rsi(uptrend, 14)
    assert 0.0 <= rsi <= 100.0
    assert rsi > 70.0
    adx = _adx14(highs, lows, uptrend)
    assert 0.0 <= adx <= 100.0
    assert not math.isnan(adx)


# ---------------------------------------------------------------------------
# 4. Configuration & Architecture Invariants
# ---------------------------------------------------------------------------

def test_pure20_and_cooldown_invariants():
    assert len(ASSETS) == 21
    assert len(DEFAULT_ON_V72) == 20
    assert "BTCUSDT" not in DEFAULT_ON_V72
    assert DIR_PAUSE_SECONDS_V72 == 8 * 3600
    assert SYMBOL_COOLDOWN_SECONDS_V72 == 4 * 3600


def test_fastapi_app_routes_registered():
    from server.dashboard import app

    paths = set(app.openapi().get("paths", {}).keys())
    assert "/api/health" in paths
    assert "/api/state" in paths
    assert "/api/futures_sim/config" in paths
    assert "/api/futures_live/config" in paths
    assert "/api/telegram/status" in paths
