"""Objective Multi-Source Market Intelligence Collector for Aura.

Gathers real-time derivatives & cross-market data (no API key needed):
  - Binance USDT-M Futures Funding Rate & Mark Price (premiumIndex)
  - Open Interest 5m Delta (openInterestHist)
  - Futures Taker Buy/Sell Volume Ratio (takerlongshortRatio)
  - Global Long/Short Account Ratio (globalLongShortAccountRatio)
  - BTC 15-minute higher-timeframe trend (klines 15m)
  - ETH/USDT 5-minute cross-asset momentum (klines 5m)
  - Crypto Fear & Greed Index (alternative.me, cached 30 min)
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

_SESSION = requests.Session()
_POOL = ThreadPoolExecutor(max_workers=6)
_LOCK = threading.Lock()

_cache: dict[str, Any] = {
    "ts": 0.0,
    "fng_ts": 0.0,
    "data": {
        "ok": False,
        "funding_rate_pct": None,
        "oi_delta_pct": None,
        "futures_taker_ratio": None,
        "ls_ratio": None,
        "btc_15m_trend": "NEUTRAL",
        "btc_15m_delta_pct": None,
        "eth_5m_delta_pct": None,
        "fear_greed_val": None,
        "fear_greed_label": None,
        "derivatives_bias": "NEUTRAL",
        "derivatives_note": "Đang thu thập dữ liệu Futures...",
    },
}


def _safe_get(url: str, params: dict[str, Any] | None = None, timeout: float = 3.0) -> Any:
    try:
        r = _SESSION.get(url, params=params, timeout=timeout)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def refresh_market_intel(force: bool = False) -> dict[str, Any]:
    """Fetch derivatives, 15m trend, ETH beta, and Fear & Greed (cached 15s)."""
    now = time.time()
    with _LOCK:
        if not force and (now - _cache["ts"]) < 15.0 and _cache["data"].get("ok"):
            return dict(_cache["data"])
        need_fng = (now - _cache["fng_ts"]) > 1800.0 or _cache["data"].get("fear_greed_val") is None

    f_prem = _POOL.submit(_safe_get, "https://fapi.binance.com/fapi/v1/premiumIndex", {"symbol": "BTCUSDT"})
    f_oi = _POOL.submit(
        _safe_get,
        "https://fapi.binance.com/futures/data/openInterestHist",
        {"symbol": "BTCUSDT", "period": "5m", "limit": 3},
    )
    f_taker = _POOL.submit(
        _safe_get,
        "https://fapi.binance.com/futures/data/takerlongshortRatio",
        {"symbol": "BTCUSDT", "period": "5m", "limit": 2},
    )
    f_ls = _POOL.submit(
        _safe_get,
        "https://fapi.binance.com/futures/data/globalLongShortAccountRatio",
        {"symbol": "BTCUSDT", "period": "5m", "limit": 2},
    )
    f_15m = _POOL.submit(
        _safe_get,
        "https://api.binance.com/api/v3/klines",
        {"symbol": "BTCUSDT", "interval": "15m", "limit": 6},
    )
    f_eth = _POOL.submit(
        _safe_get,
        "https://api.binance.com/api/v3/klines",
        {"symbol": "ETHUSDT", "interval": "5m", "limit": 2},
    )
    f_fng = (
        _POOL.submit(_safe_get, "https://api.alternative.me/fng/", {"limit": 1}, 4.0)
        if need_fng
        else None
    )

    prem = f_prem.result()
    oi_hist = f_oi.result()
    taker_hist = f_taker.result()
    ls_hist = f_ls.result()
    k15 = f_15m.result()
    k_eth = f_eth.result()
    fng = f_fng.result() if f_fng else None

    with _LOCK:
        out = dict(_cache["data"])

    # 1. Funding rate (%)
    if isinstance(prem, dict) and prem.get("lastFundingRate") is not None:
        out["funding_rate_pct"] = round(float(prem["lastFundingRate"]) * 100.0, 4)

    # 2. Open Interest 5m delta (%)
    if isinstance(oi_hist, list) and len(oi_hist) >= 2:
        prev_oi = float(oi_hist[-2].get("sumOpenInterestValue") or oi_hist[-2].get("sumOpenInterest") or 0)
        curr_oi = float(oi_hist[-1].get("sumOpenInterestValue") or oi_hist[-1].get("sumOpenInterest") or 0)
        if prev_oi > 0:
            out["oi_delta_pct"] = round(((curr_oi - prev_oi) / prev_oi) * 100.0, 3)

    # 3. Futures Taker Buy/Sell Ratio (>1.05 bullish, <0.95 bearish)
    if isinstance(taker_hist, list) and taker_hist:
        val = taker_hist[-1].get("buySellRatio")
        if val is not None:
            out["futures_taker_ratio"] = round(float(val), 3)

    # 4. Global Long/Short Ratio
    if isinstance(ls_hist, list) and ls_hist:
        val = ls_hist[-1].get("longShortRatio")
        if val is not None:
            out["ls_ratio"] = round(float(val), 2)

    # 5. BTC 15m higher-timeframe trend
    if isinstance(k15, list) and len(k15) >= 3:
        cur15 = k15[-1]
        o15, c15 = float(cur15[1]), float(cur15[4])
        d15 = ((c15 - o15) / o15) * 100.0 if o15 > 0 else 0.0
        green_15m = sum(1 for row in k15[-3:] if float(row[4]) >= float(row[1]))
        out["btc_15m_delta_pct"] = round(d15, 3)
        if d15 > 0.04 and green_15m >= 2:
            out["btc_15m_trend"] = "UP"
        elif d15 < -0.04 and green_15m <= 1:
            out["btc_15m_trend"] = "DOWN"
        else:
            out["btc_15m_trend"] = "NEUTRAL"

    # 6. ETH 5m cross-asset confirmation
    if isinstance(k_eth, list) and k_eth:
        oe, ce = float(k_eth[-1][1]), float(k_eth[-1][4])
        if oe > 0:
            out["eth_5m_delta_pct"] = round(((ce - oe) / oe) * 100.0, 3)

    # 7. Fear & Greed Index
    if isinstance(fng, dict) and fng.get("data"):
        item = fng["data"][0]
        try:
            out["fear_greed_val"] = int(item.get("value"))
            out["fear_greed_label"] = str(item.get("value_classification") or "")
            with _LOCK:
                _cache["fng_ts"] = now
        except Exception:
            pass

    # Composite Derivatives & Macro Bias
    d_score = 0
    notes: list[str] = []
    tr = out.get("futures_taker_ratio")
    if tr is not None:
        if tr >= 1.08:
            d_score += 2
            notes.append(f"Futures mua mạnh ({tr:.2f})")
        elif tr <= 0.92:
            d_score -= 2
            notes.append(f"Futures bán mạnh ({tr:.2f})")
    if out.get("btc_15m_trend") == "UP":
        d_score += 2
        notes.append("Nến 15M tăng")
    elif out.get("btc_15m_trend") == "DOWN":
        d_score -= 2
        notes.append("Nến 15M giảm")
    eth_d = out.get("eth_5m_delta_pct")
    if eth_d is not None:
        if eth_d > 0.06:
            d_score += 1
            notes.append(f"ETH đồng thuận ({eth_d:+.2f}%)")
        elif eth_d < -0.06:
            d_score -= 1
            notes.append(f"ETH đồng thuận ({eth_d:+.2f}%)")
    fr = out.get("funding_rate_pct")
    if fr is not None:
        if fr > 0.03:
            d_score -= 1
            notes.append(f"Funding cao ({fr:+.3f}%, dễ quét Long)")
        elif fr < -0.02:
            d_score += 1
            notes.append(f"Funding âm ({fr:+.3f}%, dễ ép Short)")

    out["derivatives_bias"] = "UP" if d_score >= 2 else "DOWN" if d_score <= -2 else "NEUTRAL"
    out["derivatives_note"] = " · ".join(notes) if notes else "Dòng tiền Futures & 15M trung tính"
    out["ok"] = True
    out["ts"] = now

    with _LOCK:
        _cache["ts"] = now
        _cache["data"] = out
    return dict(out)
