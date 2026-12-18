"""Multi-Bot Consensus Council (5 independent bots + per-bot live Win-Rate tracker).

Runs 5 distinct strategy bots in parallel on live BTC data:
  1. trend      — EMA(5/13/21) + MACD Histogram + candle momentum
  2. reversion  — RSI(14) + Bollinger Bands(20, 2) mean-reversion / exhaustion
  3. orderflow  — Binance Top-20 OBI + Taker Buy/Sell Volume (aggTrades) + VWAP
  4. local_ml   — Local LightGBM classifier trained on 1,000 5m candles
  5. crowd      — Polymarket 5m CLOB implied odds + 5m candle delta

Records each bot's directional vote per 5m window in SQLite (`trades.db`) and
auto-grades win/loss when the 5m candle closes so the user can see which bot
is performing best right now.
"""
from __future__ import annotations

import math
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_council_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_votes (
                window_ts INTEGER NOT NULL,
                bot_id TEXT NOT NULL,
                created_ts REAL NOT NULL,
                vote TEXT NOT NULL,
                confidence INTEGER NOT NULL,
                actual TEXT,
                is_win INTEGER,
                PRIMARY KEY (window_ts, bot_id)
            )
            """
        )


def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - period, len(closes)):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains += d
        else:
            losses += -d
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / period) / (losses / period)
    return 100.0 - (100.0 / (1.0 + rs))


def _bollinger(closes: list[float], period: int = 20, mult: float = 2.0) -> tuple[float, float, float, float]:
    win = closes[-period:] if len(closes) >= period else closes
    mid = sum(win) / len(win)
    var = sum((x - mid) ** 2 for x in win) / len(win)
    sd = math.sqrt(var)
    upper = mid + mult * sd
    lower = mid - mult * sd
    pct_b = (closes[-1] - lower) / (upper - lower) if upper > lower else 0.5
    return lower, mid, upper, pct_b


def _adx(klines: list, period: int = 14) -> float:
    """Compute Wilder ADX(14) to distinguish TRENDING (>=25) vs RANGING (<18) regimes."""
    if len(klines) < period + 2:
        return 20.0
    highs = [float(c[2]) for c in klines]
    lows = [float(c[3]) for c in klines]
    closes = [float(c[4]) for c in klines]

    trs: list[float] = []
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    for i in range(1, len(klines)):
        up_move = highs[i] - highs[i - 1]
        dn_move = lows[i - 1] - lows[i]
        plus_dm.append(up_move if (up_move > dn_move and up_move > 0) else 0.0)
        minus_dm.append(dn_move if (dn_move > up_move and dn_move > 0) else 0.0)
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)

    if len(trs) < period:
        return 20.0

    # Wilder smoothing
    atr = sum(trs[:period])
    pdm = sum(plus_dm[:period])
    mdm = sum(minus_dm[:period])
    dx_list: list[float] = []
    for i in range(period, len(trs)):
        atr = atr - (atr / period) + trs[i]
        pdm = pdm - (pdm / period) + plus_dm[i]
        mdm = mdm - (mdm / period) + minus_dm[i]
        if atr <= 0:
            continue
        pdi = 100.0 * (pdm / atr)
        mdi = 100.0 * (mdm / atr)
        denom = pdi + mdi
        dx = 100.0 * abs(pdi - mdi) / denom if denom > 0 else 0.0
        dx_list.append(dx)

    if not dx_list:
        return 20.0
    return round(sum(dx_list[-period:]) / len(dx_list[-period:]), 1)


def evaluate_council(
    *,
    tf_label: str,
    klines: list,
    price: float,
    open_5m: float,
    delta_pct: float,
    vwap: float,
    obi: float,
    taker_buy_pct: Optional[float],
    ml_pred: Optional[dict[str, Any]],
    book_up: Optional[dict[str, Any]],
    book_down: Optional[dict[str, Any]],
    intel: Optional[dict[str, Any]] = None,
    bot_weights: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Run all 5 independent bots and build a consensus summary."""
    closes = [float(c[4]) for c in klines]
    opens = [float(c[1]) for c in klines]

    # ------------------------------------------------------------------
    # BOT 1: Trend / Momentum (EMA 5/13/21 + MACD Histogram)
    ema5 = _ema_series(closes, 5)[-1]
    ema13 = _ema_series(closes, 13)[-1]
    ema21 = _ema_series(closes, 21)[-1]
    ema12_s = _ema_series(closes, 12)
    ema26_s = _ema_series(closes, 26)
    macd_line = [a - b for a, b in zip(ema12_s, ema26_s)]
    signal_line = _ema_series(macd_line, 9)
    macd_hist = macd_line[-1] - signal_line[-1] if macd_line else 0.0
    last3_up = sum(1 for o, c in zip(opens[-3:], closes[-3:]) if c >= o)

    t_score = 0
    if ema5 > ema13:
        t_score += 2
    elif ema5 < ema13:
        t_score -= 2
    if ema13 > ema21:
        t_score += 1
    elif ema13 < ema21:
        t_score -= 1
    if macd_hist > 0:
        t_score += 2
    elif macd_hist < 0:
        t_score -= 2
    if last3_up >= 2:
        t_score += 1
    else:
        t_score -= 1

    if t_score >= 3:
        b1_dir = "UP"
        b1_conf = min(88, 56 + t_score * 5)
        b1_reason = f"EMA5>EMA13, MACD dương ({macd_hist:+.1f}), {last3_up}/3 nến xanh"
    elif t_score <= -3:
        b1_dir = "DOWN"
        b1_conf = min(88, 56 + abs(t_score) * 5)
        b1_reason = f"EMA5<EMA13, MACD âm ({macd_hist:+.1f}), {3-last3_up}/3 nến đỏ"
    else:
        b1_dir = "NEUTRAL"
        b1_conf = 48
        b1_reason = f"EMA/MACD giằng co ({macd_hist:+.1f}), chưa rõ sóng"

    bot_trend = {
        "id": "trend",
        "name": "Bot Xu Hướng",
        "style": f"EMA + MACD ({tf_label.upper()})",
        "direction": b1_dir,
        "confidence": int(b1_conf),
        "metric": f"MACD {macd_hist:+.1f}",
        "reason": b1_reason,
    }

    # ------------------------------------------------------------------
    # BOT 2: Mean-Reversion / Exhaustion (RSI 14 + Bollinger Bands 20,2)
    rsi14 = _rsi(closes, 14)
    _, _, _, pct_b = _bollinger(closes, 20, 2.0)

    if rsi14 <= 32 or pct_b <= 0.10:
        b2_dir = "UP"
        b2_conf = min(86, int(62 + max(32 - rsi14, 0) * 1.2))
        b2_reason = f"Quá bán mạnh (RSI {rsi14:.1f}, BB {pct_b*100:.0f}%) — dễ bật hồi"
    elif rsi14 >= 68 or pct_b >= 0.90:
        b2_dir = "DOWN"
        b2_conf = min(86, int(62 + max(rsi14 - 68, 0) * 1.2))
        b2_reason = f"Quá mua mạnh (RSI {rsi14:.1f}, BB {pct_b*100:.0f}%) — dễ giật giảm"
    elif rsi14 > 55 and pct_b > 0.55:
        b2_dir = "UP"
        b2_conf = 58
        b2_reason = f"RSI {rsi14:.1f} & nửa trên BB ({pct_b*100:.0f}%), chưa quá mua"
    elif rsi14 < 45 and pct_b < 0.45:
        b2_dir = "DOWN"
        b2_conf = 58
        b2_reason = f"RSI {rsi14:.1f} & nửa dưới BB ({pct_b*100:.0f}%), chưa quá bán"
    else:
        b2_dir = "NEUTRAL"
        b2_conf = 46
        b2_reason = f"RSI {rsi14:.1f} & giữa dải BB ({pct_b*100:.0f}%) — trung tính"

    bot_reversion = {
        "id": "reversion",
        "name": "Bot Đảo Chiều",
        "style": f"RSI + Bollinger ({tf_label.upper()})",
        "direction": b2_dir,
        "confidence": int(b2_conf),
        "metric": f"RSI {rsi14:.0f} · BB {pct_b*100:.0f}%",
        "reason": b2_reason,
    }

    # ------------------------------------------------------------------
    # Market Regime Detection via ADX(14)
    adx14 = _adx(klines, 14)
    if adx14 >= 25.0:
        regime = "TRENDING"
        regime_label = f"CÓ SÓNG MẠNH (ADX {adx14:.0f})"
    elif adx14 < 18.0:
        regime = "RANGING"
        regime_label = f"ĐI NGANG / SIDEWAY (ADX {adx14:.0f})"
    else:
        regime = "MIXED"
        regime_label = f"CHUYỂN PHA (ADX {adx14:.0f})"

    # ------------------------------------------------------------------
    # BOT 3: Real Executed CVD Flow (Spot 3-bar Taker CVD + Live aggTrades + Futures Taker + VWAP)
    # Replaces fakeable passive Top-20 OBI order-book walls!
    cvd_score = 0.0
    # 1) Exact 3-candle Binance executed taker buy ratio (kline index 9 / index 5)
    t_buy_3 = sum(float(c[9]) if len(c) > 9 else float(c[5]) * 0.5 for c in klines[-3:])
    t_vol_3 = sum(float(c[5]) for c in klines[-3:])
    cvd_3_pct = (t_buy_3 / t_vol_3) * 100.0 if t_vol_3 > 0 else 50.0
    cvd_score += max(-40.0, min(40.0, (cvd_3_pct - 50.0) * 3.0))

    # 2) Real-time Spot aggTrades taker buy %
    if taker_buy_pct is not None:
        cvd_score += max(-25.0, min(25.0, (taker_buy_pct - 50.0) * 1.4))

    # 3) Futures Taker Buy/Sell Ratio (institutional perp flow)
    fut_tr = intel.get("futures_taker_ratio") if intel else None
    if fut_tr is not None:
        cvd_score += max(-25.0, min(25.0, (fut_tr - 1.0) * 100.0))

    # 4) VWAP position
    vwap_diff = ((price - vwap) / vwap) * 100.0 if vwap > 0 else 0.0
    cvd_score += max(-10.0, min(10.0, vwap_diff * 120.0))

    fut_txt = f" · Fut {fut_tr:.2f}" if fut_tr is not None else ""
    tick_txt = f" · Tick {taker_buy_pct:.0f}%" if taker_buy_pct is not None else ""
    if cvd_score >= 16:
        b3_dir = "UP"
        b3_conf = int(min(90, 54 + cvd_score * 0.4))
        b3_reason = f"Tiền khớp thật mua áp đảo: CVD {cvd_3_pct:.0f}%{tick_txt}{fut_txt}"
    elif cvd_score <= -16:
        b3_dir = "DOWN"
        b3_conf = int(min(90, 54 + abs(cvd_score) * 0.4))
        b3_reason = f"Tiền khớp thật bán áp đảo: CVD {cvd_3_pct:.0f}%{tick_txt}{fut_txt}"
    else:
        b3_dir = "NEUTRAL"
        b3_conf = 47
        b3_reason = f"Khối lượng khớp thật cân bằng: CVD {cvd_3_pct:.0f}%{tick_txt}{fut_txt}"

    bot_orderflow = {
        "id": "orderflow",
        "name": "Bot Dòng Tiền CVD",
        "style": "Khớp thật Spot + Futures",
        "direction": b3_dir,
        "confidence": int(b3_conf),
        "metric": f"CVD {cvd_3_pct:.0f}%{fut_txt}",
        "reason": b3_reason,
    }

    # ------------------------------------------------------------------
    # BOT 4: Local ML (LightGBM trained on 1,000 5m candles)
    if ml_pred and ml_pred.get("ready"):
        p_up = float(ml_pred.get("prob_up", 0.5))
        b4_dir = ml_pred.get("direction", "NEUTRAL")
        b4_conf = int(round(max(p_up, 1.0 - p_up) * 100))
        b4_metric = f"{p_up*100:.1f}% UP"
        b4_reason = f"{ml_pred.get('model_name')} (test {ml_pred.get('val_accuracy', '?')}%) dự đoán {ml_pred.get('label')}"
    else:
        b4_dir = "NEUTRAL"
        b4_conf = 50
        b4_metric = "Đang train..."
        b4_reason = "Đang huấn luyện mô hình LightGBM trên 1000 nến 5m"

    bot_ml = {
        "id": "local_ml",
        "name": "Bot AI Local ML",
        "style": "LightGBM 1000 nến 5M",
        "direction": b4_dir,
        "confidence": int(b4_conf),
        "metric": b4_metric,
        "reason": b4_reason,
    }

    # ------------------------------------------------------------------
    # BOT 5: Polymarket Crowd & 5m Window Breakout
    up_ask = book_up.get("best_ask") if book_up else None
    down_ask = book_down.get("best_ask") if book_down else None
    if up_ask is not None and down_ask is not None:
        if up_ask >= 0.56:
            b5_dir = "UP"
            b5_conf = int(min(95, round(up_ask * 100)))
            b5_reason = f"Đám đông Polymarket nghiêng TĂNG (UP ${up_ask:.2f} vs DOWN ${down_ask:.2f})"
        elif down_ask >= 0.56:
            b5_dir = "DOWN"
            b5_conf = int(min(95, round(down_ask * 100)))
            b5_reason = f"Đám đông Polymarket nghiêng GIẢM (DOWN ${down_ask:.2f} vs UP ${up_ask:.2f})"
        else:
            b5_dir = "NEUTRAL"
            b5_conf = 50
            b5_reason = f"Kèo Polymarket cân bằng 50/50 (UP ${up_ask:.2f} / DOWN ${down_ask:.2f})"
        b5_metric = f"UP {up_ask*100:.0f}% · DN {down_ask*100:.0f}%"
    else:
        if delta_pct > 0.03:
            b5_dir = "UP"
            b5_conf = min(82, int(55 + delta_pct * 180))
            b5_reason = f"Giá vượt trên mở cửa nến 5m (${open_5m:,.0f}) {delta_pct:+.3f}%"
        elif delta_pct < -0.03:
            b5_dir = "DOWN"
            b5_conf = min(82, int(55 + abs(delta_pct) * 180))
            b5_reason = f"Giá thủng dưới mở cửa nến 5m (${open_5m:,.0f}) {delta_pct:+.3f}%"
        else:
            b5_dir = "NEUTRAL"
            b5_conf = 48
            b5_reason = f"Giá bám sát mở cửa nến 5m (${open_5m:,.0f})"
        b5_metric = f"5M {delta_pct:+.2f}%"

    bot_crowd = {
        "id": "crowd",
        "name": "Bot Đám Đông",
        "style": "Polymarket CLOB + 5M",
        "direction": b5_dir,
        "confidence": int(b5_conf),
        "metric": b5_metric,
        "reason": b5_reason,
    }

    bots = [bot_trend, bot_reversion, bot_orderflow, bot_ml, bot_crowd]
    w_map = bot_weights or {}
    for b in bots:
        b["weight"] = float(w_map.get(b["id"], 1.0))

    up_votes = sum(1 for b in bots if b["direction"] == "UP")
    down_votes = sum(1 for b in bots if b["direction"] == "DOWN")
    neutral_votes = len(bots) - up_votes - down_votes
    up_weight = round(sum(b["weight"] for b in bots if b["direction"] == "UP"), 2)
    down_weight = round(sum(b["weight"] for b in bots if b["direction"] == "DOWN"), 2)

    if up_votes >= 3 and up_votes > down_votes:
        c_dir = "UP"
        c_label = f"{up_votes}/5 BOT CHỌN TĂNG (UP)"
        c_strength = "ĐỒNG THUẬN MẠNH" if up_votes >= 4 else "NGHIÊNG TĂNG"
    elif down_votes >= 3 and down_votes > up_votes:
        c_dir = "DOWN"
        c_label = f"{down_votes}/5 BOT CHỌN GIẢM (DOWN)"
        c_strength = "ĐỒNG THUẬN MẠNH" if down_votes >= 4 else "NGHIÊNG GIẢM"
    else:
        c_dir = "NEUTRAL"
        c_label = f"PHÂN HÓA ({up_votes} TĂNG · {down_votes} GIẢM · {neutral_votes} CHỜ)"
        c_strength = "CHƯA ĐỒNG THUẬN — NÊN QUAN SÁT"

    return {
        "tf": tf_label,
        "adx14": adx14,
        "regime": regime,
        "regime_label": regime_label,
        "consensus_direction": c_dir,
        "consensus_label": c_label,
        "consensus_strength": c_strength,
        "up_votes": up_votes,
        "down_votes": down_votes,
        "neutral_votes": neutral_votes,
        "up_weight": up_weight,
        "down_weight": down_weight,
        "bots": bots,
    }


def record_and_grade_bots(k5: list, bots_5m: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Record each bot's 5m vote once per window and auto-grade when 5m candles close."""
    init_council_db()
    if not k5:
        return get_per_bot_winrates()

    cur_win_ts = int(float(k5[-1][0]) / 1000.0)
    now = time.time()

    with _conn() as c:
        for b in bots_5m:
            if b["direction"] in ("UP", "DOWN"):
                c.execute(
                    """
                    INSERT OR IGNORE INTO bot_votes (window_ts, bot_id, created_ts, vote, confidence)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cur_win_ts, b["id"], now, b["direction"], int(b["confidence"])),
                )

        closed_map = {
            int(float(row[0]) / 1000.0): ("UP" if float(row[4]) >= float(row[1]) else "DOWN")
            for row in k5[:-1]
        }
        pending = c.execute(
            "SELECT window_ts, bot_id, vote FROM bot_votes WHERE actual IS NULL"
        ).fetchall()
        for r in pending:
            w = r["window_ts"]
            if w in closed_map:
                act = closed_map[w]
                win = 1 if act == r["vote"] else 0
                c.execute(
                    "UPDATE bot_votes SET actual = ?, is_win = ? WHERE window_ts = ? AND bot_id = ?",
                    (act, win, w, r["bot_id"]),
                )

    return get_per_bot_winrates()


def get_per_bot_winrates() -> dict[str, dict[str, Any]]:
    init_council_db()
    with _conn() as c:
        rows = c.execute(
            """
            SELECT
                bot_id,
                SUM(CASE WHEN is_win = 1 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN is_win = 0 THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN actual IS NULL THEN 1 ELSE 0 END) AS pending
            FROM bot_votes
            GROUP BY bot_id
            """
        ).fetchall()

    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        w = int(r["wins"] or 0)
        l = int(r["losses"] or 0)
        p = int(r["pending"] or 0)
        settled = w + l
        out[r["bot_id"]] = {
            "wins": w,
            "losses": l,
            "pending": p,
            "win_rate_pct": round((w / settled) * 100.0, 1) if settled > 0 else None,
        }
    return out
