"""Shared Quantitative Signal & Risk Core for Aura F v7.3.

Single source of truth imported by:
  - `bot/futures_sim.py` (Paper Simulator & Live Signal Council)
  - `bot/futures_live.py` (Binance USD-M Futures Live Engine)
  - `benchmarks/run_8y_stress_gauntlet.py` (Reproducible Research Benchmarks)

Keeping indicator math, consensus rules, and 3-Tier Drawdown Brake sizing in one
shared module eliminates Research-Production Drift.
"""
from __future__ import annotations

from typing import Any, Optional


def ema(vals: list[float], period: int) -> float:
    """Standard exponential moving average (final value)."""
    if not vals:
        return 0.0
    k = 2.0 / (period + 1)
    e = float(vals[0])
    for v in vals[1:]:
        e = float(v) * k + e * (1.0 - k)
    return e


def rsi(vals: list[float], period: int = 14) -> float:
    """Wilder's Relative Strength Index (final value)."""
    if len(vals) < period + 1:
        return 50.0
    gains = [max(0.0, vals[i] - vals[i - 1]) for i in range(1, len(vals))]
    losses = [max(0.0, vals[i - 1] - vals[i]) for i in range(1, len(vals))]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0.0:
        return 100.0
    rs = avg_g / avg_l
    return 100.0 - (100.0 / (1.0 + rs))


def adx14(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float:
    """Wilder's Average Directional Index (14-period)."""
    n = len(closes)
    if n < period * 2:
        return 20.0
    trs: list[float] = []
    pdm: list[float] = []
    ndm: list[float] = []
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        pdm.append(up if (up > dn and up > 0.0) else 0.0)
        ndm.append(dn if (dn > up and dn > 0.0) else 0.0)
        trs.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    sm_tr = sum(trs[:period])
    sm_p = sum(pdm[:period])
    sm_n = sum(ndm[:period])
    dxs: list[float] = []
    for i in range(period, len(trs)):
        sm_tr = sm_tr - (sm_tr / period) + trs[i]
        sm_p = sm_p - (sm_p / period) + pdm[i]
        sm_n = sm_n - (sm_n / period) + ndm[i]
        if sm_tr <= 0.0:
            continue
        pdi = 100.0 * sm_p / sm_tr
        ndi = 100.0 * sm_n / sm_tr
        denom = pdi + ndi
        dxs.append(100.0 * abs(pdi - ndi) / denom if denom > 0.0 else 0.0)
    if not dxs:
        return 20.0
    adx = sum(dxs[:period]) / min(period, len(dxs))
    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period
    return round(adx, 1)


def compute_v72_autopilot_tier(equity: float, peak_equity: float) -> dict[str, Any]:
    """Compute 3-Tier Adaptive Drawdown Brake & Fog Radar parameters."""
    pk = max(float(peak_equity or 0.0), float(equity or 0.0))
    dd_pct = ((pk - equity) / pk * 100.0) if pk > 0 else 0.0
    if dd_pct >= 25.0:
        tier = 2
        pct = 0.045
        max_open = 2
        max_same_dir = 1
        min_body_ratio = 0.50
        label = "🔴 T2 · STORM SURVIVAL (4.5% × 2 · Body≥50%)"
    elif dd_pct >= 15.0:
        tier = 1
        pct = 0.065
        max_open = 3
        max_same_dir = 2
        min_body_ratio = 0.45
        label = "🟡 T1 · FOG BRAKE (6.5% × 3 · Body≥45%)"
    else:
        tier = 0
        pct = 0.10
        max_open = 5
        max_same_dir = 3
        min_body_ratio = 0.0
        label = "🟢 T0 · NORMAL (10% × 5 · Cap 3/dir)"
    dyn_margin = max(2.0, min(100_000.0, round(equity * pct, 2)))
    return {
        "version": "7.3.0",
        "tier": tier,
        "tier_label": label,
        "peak_equity_usd": round(pk, 2),
        "drawdown_pct": round(dd_pct, 2),
        "margin_pct": round(pct * 100.0, 1),
        "dynamic_margin_usd": dyn_margin,
        "max_open_trades": max_open,
        "max_same_dir": max_same_dir,
        "min_body_ratio": min_body_ratio,
        "fog_radar_active": min_body_ratio > 0.0,
    }


def evaluate_swing_signal(
    *,
    close_tf: float,
    ema9: float,
    ema21: float,
    delta_pct: float,
    rsi14: float,
    adx: float,
    taker_buy: float,
    htf_dir: str,
    adx_min: float = 20.0,
    dp_min: float = 0.70,
) -> tuple[Optional[str], str, str, str]:
    """Evaluate Aura F strict closed-candle 3/4 consensus.

    Returns:
      (signal_side, trend_dir, rev_dir, cvd_dir)
    """
    trend_dir = (
        "LONG"
        if (close_tf > ema9 > ema21 and delta_pct >= dp_min)
        else ("SHORT" if (close_tf < ema9 < ema21 and delta_pct <= -dp_min) else "NEUTRAL")
    )
    rev_dir = "LONG" if rsi14 <= 28.0 else ("SHORT" if rsi14 >= 72.0 else "NEUTRAL")
    cvd_dir = "LONG" if taker_buy >= 53.5 else ("SHORT" if taker_buy <= 46.5 else "NEUTRAL")

    sig_side: Optional[str] = None
    for cand in ("LONG", "SHORT"):
        opp = "SHORT" if cand == "LONG" else "LONG"
        if adx >= adx_min and trend_dir == cand and htf_dir == cand and cvd_dir == cand and rev_dir != opp:
            sig_side = cand
            break
        if adx < adx_min and rev_dir == cand and cvd_dir == cand and htf_dir != opp:
            sig_side = cand
            break
    return sig_side, trend_dir, rev_dir, cvd_dir


def rank_signal_score(adx: float, body_ratio: float, taker_buy: float, delta_pct: float) -> float:
    """Fog-Aware Trend Clarity Score for ranking candidate coins."""
    return float(adx) * (0.5 + float(body_ratio)) + abs(float(taker_buy) - 50.0) * 1.5 + abs(float(delta_pct)) * 10.0
