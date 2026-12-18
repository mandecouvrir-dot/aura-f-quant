"""Aura Local Machine Learning Engine (3,000+ 5m candles, 20 features, Self-Learning).

Upgraded for 24-hour continuous self-training:
  - Fetches 3,000 historical 5m BTC/USDT candles (~10.5 days) via paginated Binance REST
  - Extracts 20 research-backed features (returns, candle anatomy, EMA, RSI, exact
    historical Taker Buy Ratio from Binance kline[9], Parkinson realized volatility,
    rolling VWAP deviation, Bollinger %B, hour-of-day sin/cos seasonality)
  - Uses Walk-Forward Validation (no look-ahead bias)
  - Reads Aura's own live `trades.db` records (`sim_trades`, `assistant_predictions`,
    `bot_votes`) to compute:
      1) Hourly Win-Rate Analytics (Top High-Win & Low-Win local hours 00h-23h)
      2) Adaptive Bot Weights for the 5-Bot Council
      3) Learning History Log (`aura_learning_log`)
"""
from __future__ import annotations

import math
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"

BINANCE_ENDPOINTS = [
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api.binance.us",
]

FEATURE_NAMES = [
    "ret_1",
    "ret_2",
    "ret_3",
    "ret_6",
    "body_ratio",
    "upper_wick",
    "lower_wick",
    "range_pct",
    "ema5_diff",
    "ema13_diff",
    "ema_cross",
    "rsi14",
    "vol_ratio",
    "atr_pct",
    "taker_buy_ratio",
    "parkinson_vol",
    "vwap_dev",
    "bb_pct_b",
    "hour_sin",
    "hour_cos",
]


def _init_db() -> None:
    with sqlite3.connect(DB_PATH) as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_predictions (
                window_ts INTEGER PRIMARY KEY,
                created_ts REAL NOT NULL,
                open_price REAL NOT NULL,
                pred_direction TEXT NOT NULL,
                ml_prob_up REAL,
                combined_score REAL,
                confidence INTEGER,
                actual_direction TEXT,
                close_price REAL,
                is_win INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS aura_learning_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                model_name TEXT NOT NULL,
                samples INTEGER NOT NULL,
                val_accuracy REAL NOT NULL,
                live_trades_seen INTEGER NOT NULL DEFAULT 0
            )
            """
        )


def _ema_arr(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.empty_like(arr, dtype=np.float64)
    k = 2.0 / (period + 1.0)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = arr[i] * k + out[i - 1] * (1.0 - k)
    return out


def _rsi_arr(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    out = np.full(n, 50.0, dtype=np.float64)
    if n <= period:
        return out
    diffs = np.diff(closes)
    gains = np.where(diffs > 0, diffs, 0.0)
    losses = np.where(diffs < 0, -diffs, 0.0)
    avg_g = np.mean(gains[:period])
    avg_l = np.mean(losses[:period])
    for i in range(period, n - 1):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        if avg_l == 0:
            out[i + 1] = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            out[i + 1] = 100.0 - (100.0 / (1.0 + rs))
    return out


def _extract_features(klines: list) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build 20-feature matrix X, binary target y (1 if next candle closes UP),
    and boolean mask `non_doji` (True when next candle moves >= 0.03% to filter 50/50 noise)."""
    times = np.array([float(c[0]) / 1000.0 for c in klines], dtype=np.float64)
    opens = np.array([float(c[1]) for c in klines], dtype=np.float64)
    highs = np.array([float(c[2]) for c in klines], dtype=np.float64)
    lows = np.array([float(c[3]) for c in klines], dtype=np.float64)
    closes = np.array([float(c[4]) for c in klines], dtype=np.float64)
    vols = np.array([float(c[5]) for c in klines], dtype=np.float64)
    # Binance kline index 9 = taker buy base asset volume (exact 5m order flow!)
    taker_buy = np.array(
        [float(c[9]) if len(c) > 9 else float(c[5]) * 0.5 for c in klines],
        dtype=np.float64,
    )

    n = len(closes)
    ema5 = _ema_arr(closes, 5)
    ema13 = _ema_arr(closes, 13)
    rsi14 = _rsi_arr(closes, 14)

    X = np.zeros((n, len(FEATURE_NAMES)), dtype=np.float64)
    for i in range(20, n):
        c = closes[i]
        o = opens[i]
        h = highs[i]
        l = lows[i]
        rng = max(h - l, 1e-9)
        vol_avg = max(float(np.mean(vols[i - 10 : i])), 1e-9)
        atr = float(np.mean(highs[i - 10 : i] - lows[i - 10 : i]))

        # Taker buy ratio in [-1, +1] centered at 0
        tbr = (taker_buy[i] / vols[i] - 0.5) * 2.0 if vols[i] > 0 else 0.0

        # Parkinson volatility proxy
        hl_ratio = math.log(max(h, 1e-9) / max(l, 1e-9)) if h > 0 and l > 0 else 0.0
        parkinson = (hl_ratio * hl_ratio) / (4.0 * math.log(2.0))

        # Rolling 12-bar (1 hour) VWAP deviation
        tp = (highs[i - 11 : i + 1] + lows[i - 11 : i + 1] + closes[i - 11 : i + 1]) / 3.0
        v_slice = vols[i - 11 : i + 1]
        v_sum = float(np.sum(v_slice))
        vwap = float(np.sum(tp * v_slice) / v_sum) if v_sum > 0 else c
        vwap_dev = (c - vwap) / max(vwap, 1e-9)

        # Bollinger Band %B (20-bar)
        bb_win = closes[i - 19 : i + 1]
        bb_mid = float(np.mean(bb_win))
        bb_sd = float(np.std(bb_win))
        bb_pct_b = (c - (bb_mid - 2.0 * bb_sd)) / max(4.0 * bb_sd, 1e-9) if bb_sd > 0 else 0.5

        # Local hour seasonality (sin/cos)
        hr = datetime.fromtimestamp(times[i]).hour + datetime.fromtimestamp(times[i]).minute / 60.0
        h_sin = math.sin(2.0 * math.pi * hr / 24.0)
        h_cos = math.cos(2.0 * math.pi * hr / 24.0)

        X[i, 0] = (c - closes[i - 1]) / max(closes[i - 1], 1e-9)
        X[i, 1] = (c - closes[i - 2]) / max(closes[i - 2], 1e-9)
        X[i, 2] = (c - closes[i - 3]) / max(closes[i - 3], 1e-9)
        X[i, 3] = (c - closes[i - 6]) / max(closes[i - 6], 1e-9)
        X[i, 4] = (c - o) / rng
        X[i, 5] = (h - max(o, c)) / rng
        X[i, 6] = (min(o, c) - l) / rng
        X[i, 7] = rng / max(c, 1e-9)
        X[i, 8] = (c - ema5[i]) / max(c, 1e-9)
        X[i, 9] = (c - ema13[i]) / max(c, 1e-9)
        X[i, 10] = (ema5[i] - ema13[i]) / max(c, 1e-9)
        X[i, 11] = (rsi14[i] - 50.0) / 50.0
        X[i, 12] = vols[i] / vol_avg
        X[i, 13] = atr / max(c, 1e-9)
        X[i, 14] = tbr
        X[i, 15] = parkinson * 1e4
        X[i, 16] = vwap_dev
        X[i, 17] = max(-0.5, min(1.5, bb_pct_b))
        X[i, 18] = h_sin
        X[i, 19] = h_cos

    y = np.zeros(n, dtype=np.int32)
    non_doji = np.zeros(n, dtype=bool)
    for i in range(n - 1):
        o_next = opens[i + 1]
        c_next = closes[i + 1]
        y[i] = 1 if c_next >= o_next else 0
        move_pct = abs(c_next - o_next) / max(o_next, 1e-9) * 100.0
        non_doji[i] = move_pct >= 0.03
    return X, y, non_doji


def _fetch_history_5m(batches: int = 3) -> Optional[list]:
    """Fetch up to 3,000 5m candles (~10.5 days) via paginated Binance klines."""
    for base in BINANCE_ENDPOINTS:
        try:
            all_rows: list = []
            end_time: Optional[int] = None
            for _ in range(batches):
                params: dict[str, Any] = {"symbol": "BTCUSDT", "interval": "5m", "limit": 1000}
                if end_time is not None:
                    params["endTime"] = end_time
                r = requests.get(f"{base}/api/v3/klines", params=params, timeout=6)
                if r.status_code != 200:
                    break
                chunk = r.json()
                if not isinstance(chunk, list) or not chunk:
                    break
                all_rows = chunk + all_rows
                end_time = int(chunk[0][0]) - 1
            if len(all_rows) >= 200:
                return all_rows
        except Exception:
            continue
    return None


def _make_classifier():
    try:
        from lightgbm import LGBMClassifier  # type: ignore

        return (
            "Aura LightGBM (20F)",
            LGBMClassifier(
                n_estimators=180,
                max_depth=4,
                learning_rate=0.04,
                num_leaves=15,
                min_child_samples=25,
                subsample=0.8,
                colsample_bytree=0.8,
                reg_alpha=0.2,
                reg_lambda=0.5,
                n_jobs=2,
                random_state=42,
                verbose=-1,
            ),
        )
    except Exception:
        from sklearn.ensemble import HistGradientBoostingClassifier

        return (
            "Aura HistGB (20F)",
            HistGradientBoostingClassifier(
                max_iter=160,
                max_depth=4,
                learning_rate=0.04,
                random_state=42,
            ),
        )


_hourly_cache: dict[str, Any] = {"ts": 0.0, "data": None}
_weights_cache: dict[str, Any] = {"ts": 0.0, "data": None}


def get_hourly_stats() -> dict[str, Any]:
    """Aggregate win-rate by local hour (00h-23h) from live sim_trades & assistant_predictions (cached 15s)."""
    now = time.time()
    if _hourly_cache["data"] is not None and (now - _hourly_cache["ts"]) < 15.0:
        return _hourly_cache["data"]
    _init_db()
    by_hour: dict[int, dict[str, Any]] = {}

    def _add(ts_val: float, is_win: int, pnl: float = 0.0) -> None:
        h = datetime.fromtimestamp(ts_val).hour
        slot = by_hour.setdefault(h, {"hour": h, "label": f"{h:02d}:00", "wins": 0, "losses": 0, "pnl": 0.0})
        if is_win == 1:
            slot["wins"] += 1
        else:
            slot["losses"] += 1
        slot["pnl"] = round(slot["pnl"] + pnl, 2)

    with sqlite3.connect(DB_PATH) as c:
        c.row_factory = sqlite3.Row
        # Prefer actual settled sim_trades first (most realistic), supplement with assistant_predictions if sparse
        try:
            sim_rows = c.execute(
                "SELECT created_ts, status, pnl FROM sim_trades WHERE status IN ('WIN', 'LOSS')"
            ).fetchall()
        except sqlite3.OperationalError:
            sim_rows = []

        if len(sim_rows) >= 5:
            source_label = f"{len(sim_rows)} lệnh thực chiến"
            for r in sim_rows:
                _add(float(r["created_ts"]), 1 if r["status"] == "WIN" else 0, float(r["pnl"] or 0.0))
        else:
            pred_rows = c.execute(
                "SELECT window_ts, is_win FROM assistant_predictions WHERE is_win IS NOT NULL"
            ).fetchall()
            source_label = f"{len(pred_rows)} nến đã chấm"
            for r in pred_rows:
                _add(float(r["window_ts"]), int(r["is_win"]), 0.0)

    hours_list = []
    for h, d in sorted(by_hour.items()):
        tot = d["wins"] + d["losses"]
        wr = round((d["wins"] / tot) * 100.0, 1) if tot > 0 else 0.0
        hours_list.append({**d, "total": tot, "win_rate_pct": wr})

    # Rank best & worst hours (require >= 2 samples when enough data exists)
    eligible = [x for x in hours_list if x["total"] >= 2] or hours_list
    best_hours = sorted(eligible, key=lambda x: (-x["win_rate_pct"], -x["total"]))[:3]
    worst_hours = sorted(eligible, key=lambda x: (x["win_rate_pct"], -x["total"]))[:3]
    # Avoid overlap if very few hours exist
    best_set = {x["hour"] for x in best_hours}
    worst_hours = [x for x in worst_hours if x["hour"] not in best_set]

    cur_hour = datetime.now().hour
    cur_slot = next((x for x in hours_list if x["hour"] == cur_hour), None)

    result = {
        "source": source_label,
        "current_hour": cur_hour,
        "current_hour_wr": cur_slot["win_rate_pct"] if cur_slot else None,
        "best_hours": best_hours,
        "worst_hours": worst_hours,
        "all_hours": hours_list,
    }
    _hourly_cache["ts"] = now
    _hourly_cache["data"] = result
    return result


def get_adaptive_bot_weights() -> dict[str, float]:
    """Read Aura's own `bot_votes` history to weight stronger bots higher (cached 15s)."""
    now = time.time()
    if _weights_cache["data"] is not None and (now - _weights_cache["ts"]) < 15.0:
        return _weights_cache["data"]
    weights = {"trend": 1.0, "reversion": 1.0, "orderflow": 1.0, "local_ml": 1.0, "crowd": 1.0}
    try:
        with sqlite3.connect(DB_PATH) as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(
                """
                SELECT bot_id,
                       SUM(CASE WHEN is_win = 1 THEN 1 ELSE 0 END) AS w,
                       SUM(CASE WHEN is_win = 0 THEN 1 ELSE 0 END) AS l
                FROM bot_votes
                WHERE is_win IS NOT NULL
                GROUP BY bot_id
                """
            ).fetchall()
        for r in rows:
            bid = r["bot_id"]
            if bid not in weights:
                continue
            w, l = int(r["w"] or 0), int(r["l"] or 0)
            tot = w + l
            if tot >= 5:
                wr = w / tot
                # Smoothly map 35%..70% win rate -> 0.65..1.45 weight
                weights[bid] = round(max(0.65, min(1.45, 1.0 + (wr - 0.50) * 2.2)), 2)
    except Exception:
        pass
    _weights_cache["ts"] = now
    _weights_cache["data"] = weights
    return weights


class LocalMLPredictor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.model: Any = None
        self.model_name: str = "Aura ML (chờ train)"
        self.trained_at: float = 0.0
        self.train_samples: int = 0
        self.train_cycles: int = 0
        self.val_accuracy: Optional[float] = None
        self.last_error: Optional[str] = None
        self.is_training: bool = False
        _init_db()

    def train(self) -> dict[str, Any]:
        with self._lock:
            if self.is_training:
                return self.status()
            self.is_training = True
        try:
            klines = _fetch_history_5m(batches=3)
            if not klines:
                self.last_error = "Không tải được 3000 nến 5m từ Binance để train."
                return self.status()

            closed_klines = klines[:-1]
            X_all, y_all, non_doji_all = _extract_features(closed_klines)
            X_raw = X_all[20:-1]
            y_raw = y_all[20:-1]
            mask = non_doji_all[20:-1]

            # Filter out flat Doji noise candles (< 0.03% move) so Aura learns real directional moves
            X = X_raw[mask] if int(np.sum(mask)) >= 300 else X_raw
            y = y_raw[mask] if int(np.sum(mask)) >= 300 else y_raw

            # Walk-Forward 3-fold chronological validation (no look-ahead bias)
            accs = []
            for frac in (0.65, 0.75, 0.85):
                sp = int(len(X) * frac)
                end_sp = min(len(X), sp + int(len(X) * 0.12))
                if end_sp <= sp + 10:
                    continue
                name, clf = _make_classifier()
                clf.fit(X[:sp], y[:sp])
                preds = clf.predict(X[sp:end_sp])
                accs.append(float(np.mean(preds == y[sp:end_sp])) * 100.0)
            val_acc = float(np.mean(accs)) if accs else 50.0

            # Refit on full 3,000-candle history (with slight recency sample weighting!)
            name, live_clf = _make_classifier()
            recency_w = np.linspace(0.6, 1.4, len(X))
            try:
                live_clf.fit(X, y, sample_weight=recency_w)
            except Exception:
                live_clf.fit(X, y)

            # Count how many live trades Aura has observed in trades.db
            live_seen = 0
            try:
                with sqlite3.connect(DB_PATH) as c:
                    live_seen = int(c.execute("SELECT COUNT(*) FROM sim_trades WHERE status IN ('WIN','LOSS')").fetchone()[0])
                    c.execute(
                        "INSERT INTO aura_learning_log (ts, model_name, samples, val_accuracy, live_trades_seen) VALUES (?,?,?,?,?)",
                        (time.time(), name, int(len(X)), round(val_acc, 1), live_seen),
                    )
                    cycles = int(c.execute("SELECT COUNT(*) FROM aura_learning_log").fetchone()[0])
            except Exception:
                cycles = self.train_cycles + 1

            with self._lock:
                self.model = live_clf
                self.model_name = name
                self.trained_at = time.time()
                self.train_samples = int(len(X))
                self.train_cycles = cycles
                self.val_accuracy = round(val_acc, 1)
                self.last_error = None
        except Exception as e:
            with self._lock:
                self.last_error = str(e)
        finally:
            with self._lock:
                self.is_training = False
        return self.status()

    def predict_from_klines(self, k5: list) -> dict[str, Any]:
        with self._lock:
            model = self.model
            st = self.status()

        if model is None or len(k5) < 22:
            return {
                **st,
                "ready": False,
                "prob_up": 0.5,
                "prob_down": 0.5,
                "direction": "NEUTRAL",
                "label": "Aura đang huấn luyện...",
            }

        try:
            X_all, _, _ = _extract_features(k5)
            p_prev = float(model.predict_proba(X_all[-2:-1])[0][1])
            p_curr = float(model.predict_proba(X_all[-1:])[0][1])
            prob_up = max(0.05, min(0.95, 0.65 * p_prev + 0.35 * p_curr))
            prob_down = 1.0 - prob_up

            # Aura v3 balanced conviction (>= 54%) to filter pure 50/50 noise without going silent
            if prob_up >= 0.54:
                direction = "UP"
                label = f"TĂNG ({prob_up*100:.1f}%)"
            elif prob_up <= 0.46:
                direction = "DOWN"
                label = f"GIẢM ({prob_down*100:.1f}%)"
            else:
                direction = "NEUTRAL"
                label = f"TRUNG TÍNH ({prob_up*100:.1f}% UP)"

            return {
                **st,
                "ready": True,
                "prob_up": round(prob_up, 4),
                "prob_down": round(prob_down, 4),
                "direction": direction,
                "label": label,
            }
        except Exception as e:
            return {
                **st,
                "ready": False,
                "error": str(e),
                "prob_up": 0.5,
                "prob_down": 0.5,
                "direction": "NEUTRAL",
                "label": "Lỗi dự đoán ML",
            }

    def record_and_grade(
        self,
        k5: list,
        pred_direction: str,
        ml_prob_up: float,
        combined_score: float,
        confidence: int,
    ) -> dict[str, Any]:
        _init_db()
        if not k5:
            return self.get_winrate_stats()

        cur = k5[-1]
        cur_win_ts = int(float(cur[0]) / 1000.0)
        cur_open = float(cur[1])

        with sqlite3.connect(DB_PATH) as c:
            if pred_direction in ("UP", "DOWN"):
                existing = c.execute(
                    "SELECT window_ts FROM assistant_predictions WHERE window_ts = ?",
                    (cur_win_ts,),
                ).fetchone()
                if existing is None:
                    c.execute(
                        """
                        INSERT INTO assistant_predictions
                        (window_ts, created_ts, open_price, pred_direction, ml_prob_up, combined_score, confidence)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cur_win_ts,
                            time.time(),
                            cur_open,
                            pred_direction,
                            ml_prob_up,
                            combined_score,
                            confidence,
                        ),
                    )

            closed_map = {
                int(float(row[0]) / 1000.0): (float(row[1]), float(row[4]))
                for row in k5[:-1]
            }
            pending_rows = c.execute(
                "SELECT window_ts, pred_direction FROM assistant_predictions WHERE actual_direction IS NULL"
            ).fetchall()
            for win_ts, p_dir in pending_rows:
                if win_ts in closed_map:
                    o_px, c_px = closed_map[win_ts]
                    actual = "UP" if c_px >= o_px else "DOWN"
                    is_win = 1 if actual == p_dir else 0
                    c.execute(
                        """
                        UPDATE assistant_predictions
                        SET actual_direction = ?, close_price = ?, is_win = ?
                        WHERE window_ts = ?
                        """,
                        (actual, c_px, is_win, win_ts),
                    )

        return self.get_winrate_stats()

    def get_winrate_stats(self) -> dict[str, Any]:
        _init_db()
        with sqlite3.connect(DB_PATH) as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(
                "SELECT * FROM assistant_predictions ORDER BY window_ts DESC LIMIT 25"
            ).fetchall()
            agg = c.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN is_win = 1 THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN is_win = 0 THEN 1 ELSE 0 END) AS losses,
                    SUM(CASE WHEN actual_direction IS NULL THEN 1 ELSE 0 END) AS pending
                FROM assistant_predictions
                """
            ).fetchone()

        wins = int(agg["wins"] or 0)
        losses = int(agg["losses"] or 0)
        pending = int(agg["pending"] or 0)
        settled = wins + losses
        win_rate = round((wins / settled) * 100.0, 1) if settled > 0 else None

        return {
            "total": int(agg["total"] or 0),
            "settled": settled,
            "wins": wins,
            "losses": losses,
            "pending": pending,
            "win_rate_pct": win_rate,
            "recent": [dict(r) for r in rows],
        }

    def status(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "trained_at": self.trained_at,
            "train_samples": self.train_samples,
            "train_cycles": self.train_cycles,
            "val_accuracy": self.val_accuracy,
            "is_training": self.is_training,
            "last_error": self.last_error,
        }


predictor = LocalMLPredictor()
