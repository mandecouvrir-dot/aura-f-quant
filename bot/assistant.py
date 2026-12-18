"""Real-time BTC/USD 5-minute Assistant Analyzer (Advisory Only — No Auto-Trading).

Pulls live BTC/USDT spot candles & order book depth from Binance public API
(with Coinbase BTC-USD fallback), computes short-term momentum, RSI, VWAP,
order-book imbalance, and compares with Polymarket 5m odds to produce clear
Vietnamese commentary so the user can make their own decision.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

import requests

from bot.bots_council import evaluate_council, record_and_grade_bots
from bot.local_ml import get_adaptive_bot_weights, get_hourly_stats, predictor
from bot.market_intel import refresh_market_intel

_SESSION = requests.Session()
_POOL = ThreadPoolExecutor(max_workers=4)

BINANCE_ENDPOINTS = [
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api.binance.us",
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


def _fetch_binance_data() -> Optional[dict[str, Any]]:
    for base in BINANCE_ENDPOINTS:
        try:
            f1 = _POOL.submit(
                _SESSION.get,
                f"{base}/api/v3/klines",
                params={"symbol": "BTCUSDT", "interval": "1m", "limit": 30},
                timeout=2.5,
            )
            f5 = _POOL.submit(
                _SESSION.get,
                f"{base}/api/v3/klines",
                params={"symbol": "BTCUSDT", "interval": "5m", "limit": 30},
                timeout=2.5,
            )
            fd = _POOL.submit(
                _SESSION.get,
                f"{base}/api/v3/depth",
                params={"symbol": "BTCUSDT", "limit": 20},
                timeout=2.5,
            )
            ft = _POOL.submit(
                _SESSION.get,
                f"{base}/api/v3/aggTrades",
                params={"symbol": "BTCUSDT", "limit": 100},
                timeout=2.5,
            )
            r1, r5, rd, rt = f1.result(), f5.result(), fd.result(), ft.result()
            if r1.status_code == 200 and r5.status_code == 200 and rd.status_code == 200:
                k1 = r1.json()
                k5 = r5.json()
                depth = rd.json()
                taker_buy_pct: Optional[float] = None
                if rt.status_code == 200:
                    trades = rt.json()
                    buy_v = 0.0
                    sell_v = 0.0
                    for tr in trades:
                        qty = float(tr.get("q", 0.0))
                        # m == True means buyer is maker -> taker is SELLER
                        if tr.get("m"):
                            sell_v += qty
                        else:
                            buy_v += qty
                    if buy_v + sell_v > 0:
                        taker_buy_pct = (buy_v / (buy_v + sell_v)) * 100.0
                return {
                    "source": "Binance BTC/USDT",
                    "k1": k1,
                    "k5": k5,
                    "bids": [(float(p), float(q)) for p, q in depth.get("bids", [])],
                    "asks": [(float(p), float(q)) for p, q in depth.get("asks", [])],
                    "taker_buy_pct": taker_buy_pct,
                }
        except Exception:
            continue
    return None


def _fetch_coinbase_fallback() -> Optional[dict[str, Any]]:
    try:
        r = requests.get(
            "https://api.exchange.coinbase.com/products/BTC-USD/candles",
            params={"granularity": 60},
            timeout=4,
        )
        if r.status_code != 200:
            return None
        rows = r.json()[:30]
        rows.reverse()  # oldest -> newest: [time, low, high, open, close, volume]
        k1 = [
            [row[0] * 1000, row[3], row[2], row[1], row[4], row[5]]
            for row in rows
        ]
        # Approximate current 5m open from the latest 5m boundary candle
        now = int(time.time())
        win_start_ms = (now - (now % 300)) * 1000
        win_candles = [c for c in k1 if c[0] >= win_start_ms]
        open_5m = float(win_candles[0][1]) if win_candles else float(k1[-1][1])
        high_5m = max(float(c[2]) for c in win_candles) if win_candles else float(k1[-1][2])
        low_5m = min(float(c[3]) for c in win_candles) if win_candles else float(k1[-1][3])
        close_5m = float(k1[-1][4])
        k5 = [[win_start_ms, open_5m, high_5m, low_5m, close_5m, 0.0]]
        return {
            "source": "Coinbase BTC-USD",
            "k1": k1,
            "k5": k5,
            "bids": [],
            "asks": [],
        }
    except Exception:
        return None


def _build_profile(
    tf_label: str,
    klines: list,
    price: float,
    open_5m: float,
    delta_usd: float,
    delta_pct: float,
    obi: float,
    has_book: bool,
    book_up: Optional[dict[str, Any]],
    book_down: Optional[dict[str, Any]],
    t_remaining: Optional[float],
) -> dict[str, Any]:
    """Compute indicators, score, and Vietnamese commentary for a given timeframe ('1m' or '5m')."""
    closes = [float(c[4]) for c in klines]
    highs = [float(c[2]) for c in klines]
    lows = [float(c[3]) for c in klines]
    vols = [float(c[5]) for c in klines]

    ema5 = _ema(closes[-20:], 5)
    ema13 = _ema(closes[-28:], 13)
    ema_diff_pct = ((ema5 - ema13) / price) * 100.0 if price > 0 else 0.0
    rsi14 = _rsi(closes, 14)

    vwap_win = 15 if tf_label == "1m" else 12  # 15m for 1m chart, 1h for 5m chart
    vwap_lbl = "15 phút" if tf_label == "1m" else "1 giờ"
    tp_vol = sum(
        ((h + l + c) / 3.0) * v
        for h, l, c, v in zip(highs[-vwap_win:], lows[-vwap_win:], closes[-vwap_win:], vols[-vwap_win:])
    )
    sum_vol = sum(vols[-vwap_win:])
    vwap = tp_vol / sum_vol if sum_vol > 0 else price
    vwap_diff_pct = ((price - vwap) / vwap) * 100.0 if vwap > 0 else 0.0

    trs = [h - l for h, l in zip(highs[-10:], lows[-10:])]
    atr_usd = sum(trs) / len(trs) if trs else 0.0
    atr_pct = (atr_usd / price) * 100.0 if price > 0 else 0.0
    last3_up = sum(1 for c in klines[-3:] if float(c[4]) >= float(c[1]))

    score = 0.0
    factors: list[dict[str, Any]] = []

    # 1. Current 5m window delta (weight: up to 35 pts for 1m, 30 pts for 5m)
    w_delta = 35.0 if tf_label == "1m" else 30.0
    s_delta = max(-w_delta, min(w_delta, delta_pct * 220.0))
    score += s_delta
    factors.append({
        "label": "Biến động nến 5m hiện tại",
        "value": f"{delta_usd:+.1f}$ ({delta_pct:+.3f}%)",
        "bias": "UP" if delta_pct > 0.02 else "DOWN" if delta_pct < -0.02 else "NEUTRAL",
        "detail": (
            f"Giá đang trên mức mở cửa 5m (${open_5m:,.1f})"
            if delta_usd >= 0
            else f"Giá đang dưới mức mở cửa 5m (${open_5m:,.1f})"
        ),
    })

    # 2. EMA5 vs EMA13 momentum (weight: 25 pts for 1m, 30 pts for 5m)
    w_ema = 25.0 if tf_label == "1m" else 30.0
    ema_mult = 300.0 if tf_label == "1m" else 160.0
    s_ema = max(-w_ema, min(w_ema, ema_diff_pct * ema_mult))
    score += s_ema
    factors.append({
        "label": f"Động lượng EMA(5/13) khung {tf_label.upper()}",
        "value": f"{ema_diff_pct:+.3f}%",
        "bias": "UP" if ema_diff_pct > 0.01 else "DOWN" if ema_diff_pct < -0.01 else "NEUTRAL",
        "detail": f"EMA5 trên EMA13 ({tf_label}) — đà tăng" if ema5 > ema13 else f"EMA5 dưới EMA13 ({tf_label}) — đà giảm",
    })

    # 3. VWAP position (weight: up to 15 pts)
    s_vwap = max(-15.0, min(15.0, vwap_diff_pct * (180.0 if tf_label == "1m" else 110.0)))
    score += s_vwap
    factors.append({
        "label": f"So với VWAP {vwap_lbl}",
        "value": f"{vwap_diff_pct:+.3f}%",
        "bias": "UP" if vwap_diff_pct > 0.015 else "DOWN" if vwap_diff_pct < -0.015 else "NEUTRAL",
        "detail": f"VWAP ≈ ${vwap:,.1f} — phe mua kiểm soát" if price >= vwap else f"VWAP ≈ ${vwap:,.1f} — phe bán kiểm soát",
    })

    # 4. Order Book Imbalance (weight: up to 15 pts)
    if has_book:
        s_obi = max(-15.0, min(15.0, obi * 0.25))
        score += s_obi
        factors.append({
            "label": "Áp lực Sổ lệnh (OBI Top 20)",
            "value": f"{obi:+.1f}%",
            "bias": "UP" if obi > 12 else "DOWN" if obi < -12 else "NEUTRAL",
            "detail": (
                "Khối lượng đặt mua áp đảo"
                if obi > 12
                else "Khối lượng đặt bán áp đảo"
                if obi < -12
                else "Lực mua/bán trên sổ lệnh cân bằng"
            ),
        })

    # 5. RSI(14)
    if rsi14 >= 72:
        s_rsi = -6.0
        rsi_bias = "NEUTRAL"
        rsi_detail = f"Quá mua trên khung {tf_label} (dễ giật hồi)"
    elif rsi14 <= 28:
        s_rsi = 6.0
        rsi_bias = "NEUTRAL"
        rsi_detail = f"Quá bán trên khung {tf_label} (dễ bật hồi)"
    elif rsi14 > 54:
        s_rsi = 10.0
        rsi_bias = "UP"
        rsi_detail = f"Sức mạnh khung {tf_label} nghiêng về phe mua"
    elif rsi14 < 46:
        s_rsi = -10.0
        rsi_bias = "DOWN"
        rsi_detail = f"Sức mạnh khung {tf_label} nghiêng về phe bán"
    else:
        s_rsi = 0.0
        rsi_bias = "NEUTRAL"
        rsi_detail = f"Vùng trung tính trên khung {tf_label}"
    score += s_rsi
    factors.append({
        "label": f"Chỉ số RSI(14) khung {tf_label.upper()}",
        "value": f"{rsi14:.1f}",
        "bias": rsi_bias,
        "detail": rsi_detail,
    })

    # Extra factor for 5m: recent 3-candle structure
    if tf_label == "5m":
        factors.append({
            "label": "Cấu trúc 3 nến 5M gần nhất",
            "value": f"{last3_up}/3 nến xanh",
            "bias": "UP" if last3_up >= 2 else "DOWN" if last3_up <= 1 else "NEUTRAL",
            "detail": "Đà 15 phút gần nhất nghiêng tăng" if last3_up >= 2 else "Đà 15 phút gần nhất nghiêng giảm",
        })

    score = max(-100.0, min(100.0, score))
    est_up_prob = max(0.05, min(0.95, 0.50 + (score / 100.0) * 0.42))
    est_down_prob = 1.0 - est_up_prob

    if score >= 18:
        direction = "UP"
        signal = f"GỢI Ý ({tf_label.upper()}): TĂNG (UP)"
        confidence = int(min(92, 52 + abs(score) * 0.45))
    elif score <= -18:
        direction = "DOWN"
        signal = f"GỢI Ý ({tf_label.upper()}): GIẢM (DOWN)"
        confidence = int(min(92, 52 + abs(score) * 0.45))
    else:
        direction = "NEUTRAL"
        signal = f"QUAN SÁT ({tf_label.upper()}): CHƯA RÕ"
        confidence = int(max(35, 55 - abs(score)))

    poly_up_ask = book_up.get("best_ask") if book_up else None
    poly_down_ask = book_down.get("best_ask") if book_down else None
    odds_note = ""
    if direction == "UP" and poly_up_ask is not None:
        edge = est_up_prob - poly_up_ask
        factors.append({
            "label": "Giá kèo Polymarket UP",
            "value": f"${poly_up_ask:.2f} (ước tính {est_up_prob*100:.0f}%)",
            "bias": "UP" if edge > 0.04 else "NEUTRAL",
            "detail": (
                f"Giá kèo còn hợp lý (chênh lệch kỳ vọng +{edge*100:.1f}%)"
                if edge > 0.04
                else "Giá kèo đã phản ánh gần hết hoặc khá đắt — cân nhắc tỷ lệ lời/lỗ"
            ),
        })
        if poly_up_ask >= 0.85:
            odds_note = f" Lưu ý: kèo UP trên Polymarket đang đắt (${poly_up_ask:.2f}), ăn mỏng nhưng thua mất cả."
    elif direction == "DOWN" and poly_down_ask is not None:
        edge = est_down_prob - poly_down_ask
        factors.append({
            "label": "Giá kèo Polymarket DOWN",
            "value": f"${poly_down_ask:.2f} (ước tính {est_down_prob*100:.0f}%)",
            "bias": "DOWN" if edge > 0.04 else "NEUTRAL",
            "detail": (
                f"Giá kèo còn hợp lý (chênh lệch kỳ vọng +{edge*100:.1f}%)"
                if edge > 0.04
                else "Giá kèo đã phản ánh gần hết hoặc khá đắt — cân nhắc tỷ lệ lời/lỗ"
            ),
        })
        if poly_down_ask >= 0.85:
            odds_note = f" Lưu ý: kèo DOWN trên Polymarket đang đắt (${poly_down_ask:.2f}), ăn mỏng nhưng thua mất cả."

    tf_desc = "khung 1 phút (nhịp nhanh)" if tf_label == "1m" else "khung 5 phút (xu hướng chính)"
    if direction == "UP":
        summary_vi = (
            f"[{tf_label.upper()}] Phân tích {tf_desc} nghiêng về TĂNG (tin cậy ~{confidence}%). "
            f"BTC ở ${price:,.1f} ({delta_usd:+.1f}$ so với mở nến 5m), "
            f"{'EMA5 trên EMA13' if ema5 > ema13 else 'EMA đi ngang'}, "
            f"RSI(14) {tf_label} = {rsi14:.1f}, sổ lệnh OBI {obi:+.1f}%."
        )
    elif direction == "DOWN":
        summary_vi = (
            f"[{tf_label.upper()}] Phân tích {tf_desc} nghiêng về GIẢM (tin cậy ~{confidence}%). "
            f"BTC ở ${price:,.1f} ({delta_usd:+.1f}$ so với mở nến 5m), "
            f"{'EMA5 dưới EMA13' if ema5 < ema13 else 'EMA đi ngang'}, "
            f"RSI(14) {tf_label} = {rsi14:.1f}, sổ lệnh OBI {obi:+.1f}%."
        )
    else:
        summary_vi = (
            f"[{tf_label.upper()}] Thị trường {tf_desc} đang đi ngang quanh ${price:,.1f} ({delta_usd:+.1f}$ so với mở nến 5m). "
            f"Chỉ báo chưa đồng thuận (RSI {rsi14:.1f}, OBI {obi:+.1f}%) — nên quan sát thêm."
        )

    cautions: list[str] = []
    if abs(delta_pct) < 0.025:
        cautions.append("Biên độ nến 5m còn rất hẹp, dễ đảo chiều bất ngờ ở giây cuối.")
    if rsi14 >= 72:
        cautions.append(f"RSI({tf_label}) đang vùng quá mua, cẩn thận cú rũ ngắn hạn.")
    elif rsi14 <= 28:
        cautions.append(f"RSI({tf_label}) đang vùng quá bán, cẩn thận cú bật hồi.")
    if t_remaining is not None and t_remaining < 25:
        cautions.append(f"Chỉ còn {t_remaining:.0f}s hết nến 5m — trượt giá và biến động rất nhanh.")
    if odds_note:
        cautions.append(odds_note.strip())
    if not cautions:
        cautions.append("Chế độ Trợ lý chỉ phân tích tham khảo, KHÔNG tự động đặt lệnh. Bạn tự quyết định điểm vào.")

    return {
        "timeframe": tf_label,
        "ema5": ema5,
        "ema13": ema13,
        "rsi14": rsi14,
        "vwap": vwap,
        "vwap_label": vwap_lbl,
        "atr_usd": atr_usd,
        "atr_pct": atr_pct,
        "last3_up": last3_up,
        "est_up_prob": est_up_prob,
        "est_down_prob": est_down_prob,
        "direction": direction,
        "signal": signal,
        "confidence": confidence,
        "score": round(score, 1),
        "summary_vi": summary_vi,
        "caution_vi": " ".join(cautions),
        "factors": factors,
    }


def analyze_btc_5m(
    book_up: Optional[dict[str, Any]] = None,
    book_down: Optional[dict[str, Any]] = None,
    t_remaining: Optional[float] = None,
) -> dict[str, Any]:
    """Fetch live BTC data and generate structured assistant advice for both 1m and 5m."""
    now = time.time()
    raw = _fetch_binance_data() or _fetch_coinbase_fallback()
    if not raw or not raw["k1"] or not raw["k5"]:
        return {
            "ts": now,
            "ok": False,
            "source": "N/A",
            "error": "Không kết nối được nguồn giá BTC (Binance/Coinbase).",
            "direction": "NEUTRAL",
            "signal": "CHỜ DỮ LIỆU",
            "confidence": 0,
            "score": 0,
            "summary_vi": "Đang chờ kết nối lại nguồn dữ liệu giá BTC...",
            "caution_vi": "Chưa có đủ dữ liệu để đưa ra nhận xét.",
            "factors": [],
            "profiles": {},
        }

    k1 = raw["k1"]
    k5 = raw["k5"]
    price = float(k1[-1][4])
    cur_5m = k5[-1]
    open_5m = float(cur_5m[1])
    high_5m = float(cur_5m[2])
    low_5m = float(cur_5m[3])

    delta_usd = price - open_5m
    delta_pct = (delta_usd / open_5m) * 100.0 if open_5m > 0 else 0.0

    bid_vol = sum(q for _, q in raw["bids"])
    ask_vol = sum(q for _, q in raw["asks"])
    has_book = (bid_vol + ask_vol) > 0
    obi = ((bid_vol - ask_vol) / (bid_vol + ask_vol)) * 100.0 if has_book else 0.0

    p1m = _build_profile("1m", k1, price, open_5m, delta_usd, delta_pct, obi, has_book, book_up, book_down, t_remaining)
    p5m = _build_profile("5m", k5, price, open_5m, delta_usd, delta_pct, obi, has_book, book_up, book_down, t_remaining)

    # Local ML (LightGBM) prediction on 5m candles + live Win-Rate tracking
    ml_pred = predictor.predict_from_klines(k5)
    if ml_pred.get("ready"):
        ml_dir = ml_pred["direction"]
        p5m["factors"].insert(
            0,
            {
                "label": f"AI Local ML ({ml_pred.get('model_name', 'ML')})",
                "value": ml_pred.get("label", "N/A"),
                "bias": ml_dir,
                "detail": f"Train trên {ml_pred.get('train_samples', 0)} nến 5m · Độ chuẩn kiểm thử: {ml_pred.get('val_accuracy', '?')}%",
            },
        )
    winrate = predictor.record_and_grade(
        k5=k5,
        pred_direction=p5m["direction"],
        ml_prob_up=float(ml_pred.get("prob_up", 0.5)),
        combined_score=float(p5m["score"]),
        confidence=int(p5m["confidence"]),
    )

    # 5-Bot Consensus Council (independent strategies + Futures intel + self-learning weights)
    taker_buy_pct = raw.get("taker_buy_pct")
    intel = refresh_market_intel()
    bot_weights = get_adaptive_bot_weights()
    hourly_stats = get_hourly_stats()

    if intel.get("ok"):
        p5m["factors"].append({
            "label": "Dữ liệu Futures & 15M (Aura Intel)",
            "value": f"15M {intel.get('btc_15m_trend')} · Fut {intel.get('futures_taker_ratio') or '—'}",
            "bias": intel.get("derivatives_bias", "NEUTRAL"),
            "detail": intel.get("derivatives_note", ""),
        })

    council_1m = evaluate_council(
        tf_label="1m",
        klines=k1,
        price=price,
        open_5m=open_5m,
        delta_pct=delta_pct,
        vwap=p1m["vwap"],
        obi=obi,
        taker_buy_pct=taker_buy_pct,
        ml_pred=ml_pred,
        book_up=book_up,
        book_down=book_down,
        intel=intel,
        bot_weights=bot_weights,
    )
    council_5m = evaluate_council(
        tf_label="5m",
        klines=k5,
        price=price,
        open_5m=open_5m,
        delta_pct=delta_pct,
        vwap=p5m["vwap"],
        obi=obi,
        taker_buy_pct=taker_buy_pct,
        ml_pred=ml_pred,
        book_up=book_up,
        book_down=book_down,
        intel=intel,
        bot_weights=bot_weights,
    )
    bot_winrates = record_and_grade_bots(k5, council_5m["bots"])
    for c_obj in (council_1m, council_5m):
        for b in c_obj["bots"]:
            b["winrate"] = bot_winrates.get(
                b["id"], {"wins": 0, "losses": 0, "pending": 0, "win_rate_pct": None}
            )
    p1m["council"] = council_1m
    p5m["council"] = council_5m

    sec_in_5m = now % 300
    local_t_remaining = 300.0 - sec_in_5m

    def _fmt_candles(klines: list) -> list[dict[str, float]]:
        return [
            {
                "t": float(c[0]) / 1000.0,
                "o": float(c[1]),
                "h": float(c[2]),
                "l": float(c[3]),
                "c": float(c[4]),
                "v": float(c[5]),
            }
            for c in klines
        ]

    # Top-level defaults to 5m profile; UI can switch seamlessly between profiles['1m'] and profiles['5m']
    return {
        "ts": now,
        "ok": True,
        "source": raw["source"],
        "price": price,
        "open_5m": open_5m,
        "high_5m": high_5m,
        "low_5m": low_5m,
        "delta_usd": delta_usd,
        "delta_pct": delta_pct,
        "obi": obi,
        "local_t_remaining": local_t_remaining,
        "candles_1m": _fmt_candles(k1),
        "candles_5m": _fmt_candles(k5),
        "ml": ml_pred,
        "winrate": winrate,
        "intel": intel,
        "hourly": hourly_stats,
        **p5m,
        "profiles": {
            "1m": p1m,
            "5m": p5m,
        },
    }
