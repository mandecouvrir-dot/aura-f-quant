"""Real-time ETH/USDT 5-minute Analyzer & Aura v5 Signal Engine (Dual-Asset Direction B).

Uses the exact same proven Aura v4 theory:
  - Live Binance ETHUSDT 1m & 5m candles + executed aggTrades CVD
  - Wilder ADX(14) regime detection (TRENDING / RANGING / MIXED)
  - 4-pillar consensus: Trend + Reversion + Real Executed CVD + BTC Lead-Lag Confirmation
  - Strict 30s opening noise filter (entry window 30s -> 120s into 5m candle)
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

import requests

_SESSION = requests.Session()
_POOL = ThreadPoolExecutor(max_workers=3)

BINANCE_ENDPOINTS = [
    "https://api.binance.com",
    "https://api1.binance.com",
]


def _ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (period + 1)
    ema = values[0]
    for v in values[1:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - period, len(closes)):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses += -diff
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / period) / (losses / period)
    return 100.0 - (100.0 / (1.0 + rs))


def _adx14(highs: list[float], lows: list[float], closes: list[float]) -> float:
    n = len(closes)
    if n < 16:
        return 20.0
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up_m = highs[i] - highs[i - 1]
        dn_m = lows[i - 1] - lows[i]
        trs.append(tr)
        plus_dm.append(up_m if (up_m > dn_m and up_m > 0) else 0.0)
        minus_dm.append(dn_m if (dn_m > up_m and dn_m > 0) else 0.0)
    period = 14
    if len(trs) < period:
        return 20.0
    atr = sum(trs[:period])
    pdm = sum(plus_dm[:period])
    mdm = sum(minus_dm[:period])
    dxs = []
    for i in range(period, len(trs)):
        atr = atr - (atr / period) + trs[i]
        pdm = pdm - (pdm / period) + plus_dm[i]
        mdm = mdm - (mdm / period) + minus_dm[i]
        if atr > 0:
            pdi = 100.0 * pdm / atr
            mdi = 100.0 * mdm / atr
            if pdi + mdi > 0:
                dxs.append(100.0 * abs(pdi - mdi) / (pdi + mdi))
    return round(sum(dxs[-period:]) / len(dxs[-period:]), 1) if dxs else 20.0


def _fetch_eth_binance() -> Optional[dict[str, Any]]:
    for base in BINANCE_ENDPOINTS:
        try:
            f1 = _POOL.submit(_SESSION.get, f"{base}/api/v3/klines", params={"symbol": "ETHUSDT", "interval": "1m", "limit": 30}, timeout=2.5)
            f5 = _POOL.submit(_SESSION.get, f"{base}/api/v3/klines", params={"symbol": "ETHUSDT", "interval": "5m", "limit": 30}, timeout=2.5)
            ft = _POOL.submit(_SESSION.get, f"{base}/api/v3/aggTrades", params={"symbol": "ETHUSDT", "limit": 100}, timeout=2.5)
            r1, r5, rt = f1.result(), f5.result(), ft.result()
            if r1.status_code == 200 and r5.status_code == 200:
                k1, k5 = r1.json(), r5.json()
                taker_buy_pct = 50.0
                if rt.status_code == 200:
                    bv = sv = 0.0
                    for tr in rt.json():
                        q = float(tr.get("q", 0.0))
                        if tr.get("m"):
                            sv += q
                        else:
                            bv += q
                    if bv + sv > 0:
                        taker_buy_pct = (bv / (bv + sv)) * 100.0
                return {"k1": k1, "k5": k5, "taker_buy_pct": taker_buy_pct}
        except Exception:
            continue
    return None


def analyze_eth_5m(btc_direction: Optional[str] = None) -> dict[str, Any]:
    now = time.time()
    raw = _fetch_eth_binance()
    if not raw or not raw.get("k5") or not raw.get("k1"):
        return {"ok": False, "ts": now, "error": "Không tải được dữ liệu ETH/USDT từ Binance."}

    k1, k5 = raw["k1"], raw["k5"]
    taker_buy = float(raw["taker_buy_pct"])

    candles_1m = [
        {"t": int(float(x[0]) / 1000), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        for x in k1
    ]
    candles_5m = [
        {"t": int(float(x[0]) / 1000), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        for x in k5
    ]

    cur5 = candles_5m[-1]
    cur_win_ts = cur5["t"]
    t_rem = max(0.0, float(cur_win_ts + 300) - now)
    open_5m = cur5["o"]
    price = cur5["c"]
    delta_usd = price - open_5m
    delta_pct = (delta_usd / open_5m * 100.0) if open_5m > 0 else 0.0

    closes5 = [c["c"] for c in candles_5m]
    highs5 = [c["h"] for c in candles_5m]
    lows5 = [c["l"] for c in candles_5m]

    ema5 = _ema(closes5, 5)
    ema13 = _ema(closes5, 13)
    rsi14 = _rsi(closes5, 14)
    adx14 = _adx14(highs5, lows5, closes5)
    regime = "TRENDING" if adx14 >= 25.0 else ("RANGING" if adx14 < 18.0 else "MIXED")

    # 4 independent ETH bots matching Aura v4 philosophy
    trend_dir = "UP" if (ema5 > ema13 and delta_pct >= 0.015) else ("DOWN" if (ema5 < ema13 and delta_pct <= -0.015) else "NEUTRAL")
    rev_dir = "UP" if rsi14 <= 36.0 else ("DOWN" if rsi14 >= 64.0 else "NEUTRAL")
    cvd_dir = "UP" if taker_buy >= 56.0 else ("DOWN" if taker_buy <= 44.0 else "NEUTRAL")
    btc_lead_dir = btc_direction if btc_direction in ("UP", "DOWN") else "NEUTRAL"

    # Evaluate Aura v5 ETH entry signal (same strict 30s -> 120s window!)
    signal_side: Optional[str] = None
    signal_reason = ""
    wait_reason = ""

    if t_rem > 270.0:
        wait_reason = f"ETH 5M: Đợi 30s đầu nến mới tránh nhiễu ({int(t_rem - 270)}s)..."
    elif t_rem < 180.0:
        wait_reason = "ETH 5M: Quá 2 phút đầu nến — bỏ qua phiên này"
    else:
        for cand in ("UP", "DOWN"):
            opp = "DOWN" if cand == "UP" else "UP"
            votes = (trend_dir, rev_dir, cvd_dir, btc_lead_dir)
            sup = sum(1 for v in votes if v == cand)
            opp_cnt = sum(1 for v in votes if v == opp)
            # Strong consensus (>= 3/4 pillars agree and CVD not opposing)
            if sup >= 3 and cvd_dir != opp:
                signal_side = cand
                signal_reason = f"[v5 ETH {regime}] Đồng thuận mạnh {sup}/4 (Trend/CVD/BTC-Lead)"
                break
            # Regime-specific high-conviction pair with BTC lead confirmation
            if regime == "TRENDING" and trend_dir == cand and cvd_dir == cand and opp_cnt == 0:
                signal_side = cand
                signal_reason = f"[v5 ETH SÓNG ADX {adx14:.0f}] Trend + CVD khớp thật đồng pha"
                break
            if regime == "RANGING" and rev_dir == cand and cvd_dir == cand and opp_cnt == 0:
                signal_side = cand
                signal_reason = f"[v5 ETH SIDEWAY ADX {adx14:.0f}] Đảo chiều + CVD khớp thật"
                break
            # BTC Lead-Lag + ETH CVD aligned (2/4 with 0 opposers)
            if btc_lead_dir == cand and cvd_dir == cand and opp_cnt == 0 and abs(delta_pct) >= 0.02:
                signal_side = cand
                signal_reason = f"[v5 ETH LEAD-LAG] BTC dẫn sóng + ETH CVD đồng pha"
                break
        if signal_side is None:
            wait_reason = f"ETH 5M [{regime} ADX {adx14:.0f}]: Chờ đồng thuận · Trend={trend_dir}, CVD={cvd_dir}, BTC={btc_lead_dir}"

    direction = signal_side or (trend_dir if trend_dir != "NEUTRAL" else cvd_dir)

    # Build full BotCouncil object so the UI right-column Council Panel displays ETH live!
    votes_list = [trend_dir, rev_dir, cvd_dir, btc_lead_dir]
    up_votes = sum(1 for v in votes_list if v == "UP")
    down_votes = sum(1 for v in votes_list if v == "DOWN")
    neutral_votes = sum(1 for v in votes_list if v == "NEUTRAL")
    if up_votes > down_votes and up_votes >= 2:
        cons_dir = "UP"
        cons_lbl = f"NGHIÊNG TĂNG ({up_votes}/4 BOT ETH)"
    elif down_votes > up_votes and down_votes >= 2:
        cons_dir = "DOWN"
        cons_lbl = f"NGHIÊNG GIẢM ({down_votes}/4 BOT ETH)"
    else:
        cons_dir = "NEUTRAL"
        cons_lbl = "CHƯA ĐỒNG THUẬN (CHỜ)"
    cons_str = "MẠNH" if max(up_votes, down_votes) >= 3 else ("VỪA" if max(up_votes, down_votes) == 2 else "YẾU")
    regime_lbl = (
        f"SÓNG MẠNH (ADX {adx14:.0f})" if regime == "TRENDING"
        else (f"SIDEWAY (ADX {adx14:.0f})" if regime == "RANGING" else f"CHUYỂN PHA (ADX {adx14:.0f})")
    )
    eth_bots = [
        {
            "id": "eth_trend",
            "name": "BOT 1 · XU HƯỚNG ETH",
            "style": "EMA(5/13) + Delta 5m",
            "direction": trend_dir,
            "confidence": 74 if trend_dir != "NEUTRAL" else 50,
            "metric": f"EMA5 {ema5:.2f} / EMA13 {ema13:.2f}",
            "reason": (
                f"EMA5 > EMA13 & nến 5m xanh ({delta_pct:+.3f}%)" if trend_dir == "UP"
                else (f"EMA5 < EMA13 & nến 5m đỏ ({delta_pct:+.3f}%)" if trend_dir == "DOWN"
                      else f"Giá ETH đang lưỡng lự quanh mốc mở ({delta_pct:+.3f}%)")
            ),
            "weight": 1.2 if regime == "TRENDING" else 0.9,
        },
        {
            "id": "eth_reversion",
            "name": "BOT 2 · ĐẢO CHIỀU ETH",
            "style": "RSI(14) 5m",
            "direction": rev_dir,
            "confidence": 72 if rev_dir != "NEUTRAL" else 50,
            "metric": f"RSI(14) = {rsi14:.1f}",
            "reason": (
                f"ETH quá bán (RSI {rsi14:.1f} ≤ 36) -> dễ bật tăng" if rev_dir == "UP"
                else (f"ETH quá mua (RSI {rsi14:.1f} ≥ 64) -> dễ điều chỉnh" if rev_dir == "DOWN"
                      else f"RSI trung tính ({rsi14:.1f}), chưa vào vùng cực trị")
            ),
            "weight": 1.2 if regime == "RANGING" else 0.8,
        },
        {
            "id": "eth_cvd",
            "name": "BOT 3 · DÒNG TIỀN ETH (CVD)",
            "style": "Khớp lệnh chủ động 60s",
            "direction": cvd_dir,
            "confidence": int(min(85, 50 + abs(taker_buy - 50.0) * 1.4)),
            "metric": f"Mua chủ động {taker_buy:.1f}%",
            "reason": (
                f"Phe mua ăn lệnh chủ động mạnh ({taker_buy:.1f}%)" if cvd_dir == "UP"
                else (f"Phe bán xả lệnh chủ động mạnh ({100.0 - taker_buy:.1f}%)" if cvd_dir == "DOWN"
                      else f"Lực mua/bán cân bằng ({taker_buy:.1f}%)")
            ),
            "weight": 1.3,
        },
        {
            "id": "eth_btc_lead",
            "name": "BOT 4 · BTC DẪN SÓNG",
            "style": "Tương quan BTC → ETH",
            "direction": btc_lead_dir,
            "confidence": 70 if btc_lead_dir != "NEUTRAL" else 50,
            "metric": f"BTC: {btc_lead_dir}",
            "reason": (
                "BTC đang dẫn sóng TĂNG -> hỗ trợ ETH đi lên" if btc_lead_dir == "UP"
                else ("BTC đang dẫn sóng GIẢM -> gây áp lực giảm lên ETH" if btc_lead_dir == "DOWN"
                      else "BTC chưa rõ hướng -> ETH tự quyết theo CVD")
            ),
            "weight": 1.0,
        },
    ]
    council = {
        "tf": "5m",
        "adx14": adx14,
        "regime": regime,
        "regime_label": regime_lbl,
        "consensus_direction": cons_dir,
        "consensus_label": cons_lbl,
        "consensus_strength": cons_str,
        "up_votes": up_votes,
        "down_votes": down_votes,
        "neutral_votes": neutral_votes,
        "bots": eth_bots,
    }
    score = int((up_votes - down_votes) * 20 + (taker_buy - 50.0) * 0.8)
    score = max(-100, min(100, score))
    confidence = int(min(92, max(50, 52 + abs(score) * 0.4)))
    est_up_prob = round(min(0.85, max(0.15, 0.5 + score / 220.0)), 3)
    sig_text = (
        f"ETH 5M · {'▲ TĂNG (UP)' if signal_side == 'UP' else '▼ GIẢM (DOWN)'}" if signal_side
        else ("ETH 5M · NGHIÊNG TĂNG" if cons_dir == "UP" else ("ETH 5M · NGHIÊNG GIẢM" if cons_dir == "DOWN" else "ETH 5M · CHỜ TÍN HIỆU"))
    )
    eth_factors = [
        {"label": "Giá vs Mở 5m", "value": f"${price:.2f} ({delta_pct:+.3f}%)", "bias": "UP" if delta_pct > 0 else ("DOWN" if delta_pct < 0 else "NEUTRAL"), "detail": f"Mốc mở 5m: ${open_5m:.2f}"},
        {"label": "EMA(5) / EMA(13)", "value": f"{ema5:.2f} / {ema13:.2f}", "bias": trend_dir, "detail": "Xu hướng ngắn hạn 5 phút"},
        {"label": "RSI(14)", "value": f"{rsi14:.1f}", "bias": rev_dir, "detail": "Quá bán ≤36 · Quá mua ≥64"},
        {"label": "ADX(14) Chế độ", "value": f"{adx14:.1f} ({regime})", "bias": "NEUTRAL", "detail": regime_lbl},
        {"label": "Dòng tiền CVD", "value": f"{taker_buy:.1f}% Mua", "bias": cvd_dir, "detail": "Tỷ lệ khớp lệnh chủ động Binance"},
        {"label": "BTC Dẫn sóng", "value": btc_lead_dir, "bias": btc_lead_dir, "detail": "Đồng pha dẫn dắt từ BTC 5M"},
    ]

    return {
        "ok": True,
        "ts": now,
        "symbol": "ETHUSDT",
        "price": round(price, 2),
        "open_5m": round(open_5m, 2),
        "delta_usd": round(delta_usd, 2),
        "delta_pct": round(delta_pct, 3),
        "ema5": round(ema5, 2),
        "ema13": round(ema13, 2),
        "rsi14": round(rsi14, 1),
        "adx14": adx14,
        "regime": regime,
        "taker_buy_pct": round(taker_buy, 1),
        "direction": direction,
        "signal": sig_text,
        "confidence": confidence,
        "score": score,
        "est_up_prob": est_up_prob,
        "summary_vi": signal_reason or wait_reason or cons_lbl,
        "caution_vi": "Aura v5 ETH áp dụng nguyên tắc an toàn: chờ 30s đầu nến, khiên giá $0.38–$0.62, chốt lời sớm & cứu thua 35s cuối.",
        "council": council,
        "factors": eth_factors,
        "signal_side": signal_side,
        "signal_reason": signal_reason,
        "wait_reason": wait_reason,
        "cur_win_ts": cur_win_ts,
        "t_rem": round(t_rem, 1),
        "candles_1m": candles_1m,
        "candles_5m": candles_5m,
    }
