"""Aura v6 Futures Paper Simulator (100% Virtual / No Real API Execution).

Supports 3 assets: BTCUSDT, ETHUSDT, BNBUSDT.
Uses real Binance Spot/Futures market data (5m klines + real aggTrades CVD + ADX14 + EMA5/13 + RSI14)
with realistic 0.04% taker fee per side, hard Stop-Loss, automatic Breakeven + Trailing Stop,
and strict auto-stop guardrails:
  - Auto-stop when equity >= target_equity_usd (e.g. $12 -> $120 KPI)
  - Auto-stop when equity <= initial_balance * (1 - max_loss_pct / 100) (e.g. 50% loss -> $6)
"""
from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import requests

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"
BINANCE_SPOT = "https://api.binance.com"

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "Aura-v6-Futures-Sim/1.0"})
_LOCK = threading.Lock()
_FEE_RATE = 0.0004  # 0.04% taker fee per side (standard Binance USDT-M Futures)

ASSETS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT",
    "NEARUSDT", "SUIUSDT", "LINKUSDT", "AVAXUSDT", "UNIUSDT",
)


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def init_futures_sim_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_sim_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                running INTEGER NOT NULL DEFAULT 0,
                initial_balance REAL NOT NULL DEFAULT 12.0,
                balance REAL NOT NULL DEFAULT 12.0,
                target_equity_usd REAL NOT NULL DEFAULT 120.0,
                max_loss_pct REAL NOT NULL DEFAULT 50.0,
                margin_per_trade REAL NOT NULL DEFAULT 3.0,
                leverage INTEGER NOT NULL DEFAULT 5,
                timeframe TEXT NOT NULL DEFAULT '1h',
                sl_pct REAL NOT NULL DEFAULT 1.50,
                tp_pct REAL NOT NULL DEFAULT 4.00,
                trail_activate_pct REAL NOT NULL DEFAULT 1.20,
                trail_callback_pct REAL NOT NULL DEFAULT 0.60,
                btc_enabled INTEGER NOT NULL DEFAULT 1,
                eth_enabled INTEGER NOT NULL DEFAULT 1,
                bnb_enabled INTEGER NOT NULL DEFAULT 1,
                sol_enabled INTEGER NOT NULL DEFAULT 1,
                xrp_enabled INTEGER NOT NULL DEFAULT 1,
                doge_enabled INTEGER NOT NULL DEFAULT 0,
                ada_enabled INTEGER NOT NULL DEFAULT 0,
                stop_reason TEXT,
                updated_ts REAL NOT NULL
            )
            """
        )
        # Migrations for existing DBs
        existing_cols = {r[1] for r in c.execute("PRAGMA table_info(futures_sim_config)").fetchall()}
        for col, ddl in (
            ("timeframe", "TEXT NOT NULL DEFAULT '1h'"),
            ("sol_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("xrp_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("doge_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("ada_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("near_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("sui_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("link_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("avax_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("uni_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("autopilot_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in existing_cols:
                c.execute(f"ALTER TABLE futures_sim_config ADD COLUMN {col} {ddl}")
        # Auto-upgrade old 5m micro-scalp SL/TP (0.35 / 0.90) to proper 1H/2H/3H Swing defaults once
        if "timeframe" not in existing_cols:
            c.execute(
                """
                UPDATE futures_sim_config
                SET timeframe='1h', sl_pct=1.50, tp_pct=4.00, trail_activate_pct=1.20, trail_callback_pct=0.60
                WHERE id=1 AND sl_pct <= 0.5
                """
            )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_sim_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                margin_usd REAL NOT NULL,
                leverage INTEGER NOT NULL,
                notional_usd REAL NOT NULL,
                qty REAL NOT NULL,
                entry_price REAL NOT NULL,
                sl_price REAL NOT NULL,
                tp_price REAL NOT NULL,
                best_price REAL NOT NULL,
                trailing_active INTEGER NOT NULL DEFAULT 0,
                opened_ts REAL NOT NULL,
                closed_ts REAL,
                exit_price REAL,
                fee_usd REAL NOT NULL DEFAULT 0.0,
                pnl_usd REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'OPEN',
                reason TEXT,
                close_reason TEXT
            )
            """
        )
        row = c.execute("SELECT id FROM futures_sim_config WHERE id = 1").fetchone()
        if row is None:
            c.execute(
                """
                INSERT INTO futures_sim_config
                    (id, running, initial_balance, balance, target_equity_usd, max_loss_pct,
                     margin_per_trade, leverage, sl_pct, tp_pct, trail_activate_pct, trail_callback_pct,
                     btc_enabled, eth_enabled, bnb_enabled, stop_reason, updated_ts)
                VALUES (1, 0, 12.0, 12.0, 120.0, 50.0, 3.0, 5, 0.35, 0.90, 0.30, 0.18, 1, 1, 1, NULL, ?)
                """,
                (time.time(),),
            )


def _ema(vals: list[float], period: int) -> float:
    if not vals:
        return 0.0
    k = 2.0 / (period + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1.0 - k)
    return e


def _rsi(vals: list[float], period: int = 14) -> float:
    if len(vals) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(vals)):
        d = vals[i] - vals[i - 1]
        gains.append(max(0.0, d))
        losses.append(max(0.0, -d))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al <= 1e-12:
        return 100.0
    rs = ag / al
    return 100.0 - (100.0 / (1.0 + rs))


def _adx14(highs: list[float], lows: list[float], closes: list[float]) -> float:
    n = len(closes)
    if n < 16:
        return 20.0
    trs, pdm, ndm = [], [], []
    for i in range(1, n):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up_m = highs[i] - highs[i - 1]
        dn_m = lows[i - 1] - lows[i]
        trs.append(tr)
        pdm.append(up_m if (up_m > dn_m and up_m > 0) else 0.0)
        ndm.append(dn_m if (dn_m > up_m and dn_m > 0) else 0.0)
    p = 14
    sm_tr = sum(trs[:p])
    sm_p = sum(pdm[:p])
    sm_n = sum(ndm[:p])
    dxs = []
    for i in range(p, len(trs)):
        sm_tr = sm_tr - (sm_tr / p) + trs[i]
        sm_p = sm_p - (sm_p / p) + pdm[i]
        sm_n = sm_n - (sm_n / p) + ndm[i]
        if sm_tr <= 1e-12:
            continue
        pdi = 100.0 * (sm_p / sm_tr)
        ndi = 100.0 * (sm_n / sm_tr)
        if pdi + ndi > 1e-9:
            dxs.append(100.0 * abs(pdi - ndi) / (pdi + ndi))
    return round(sum(dxs[-p:]) / len(dxs[-p:]), 1) if dxs else 20.0


def _aggregate_3h_klines(k1h: list[list[Any]]) -> list[list[Any]]:
    """Aggregate 1H Binance klines cleanly into true 3H OHLCV + taker_buy_vol candles."""
    out: list[list[Any]] = []
    bucket: list[list[Any]] = []
    cur_slot: Optional[int] = None
    for row in k1h:
        slot = int(row[0]) // (3 * 3600 * 1000)
        if cur_slot is None:
            cur_slot = slot
        if slot != cur_slot and bucket:
            out.append([
                bucket[0][0],
                float(bucket[0][1]),
                max(float(x[2]) for x in bucket),
                min(float(x[3]) for x in bucket),
                float(bucket[-1][4]),
                sum(float(x[5]) for x in bucket),
                0, 0, 0,
                sum(float(x[9]) for x in bucket),
            ])
            bucket = []
            cur_slot = slot
        bucket.append(row)
    if bucket:
        out.append([
            bucket[0][0],
            float(bucket[0][1]),
            max(float(x[2]) for x in bucket),
            min(float(x[3]) for x in bucket),
            float(bucket[-1][4]),
            sum(float(x[5]) for x in bucket),
            0, 0, 0,
            sum(float(x[9]) for x in bucket),
        ])
    return out


def _fetch_asset_snapshot(symbol: str, timeframe: str = "1h") -> dict[str, Any]:
    """Fetch live 1H / 2H / 3H / 4H klines + HTF trend (4H for 1H-3H, 1D for 4H v7.0) + real candle Taker Buy/Sell Volume."""
    tf = timeframe if timeframe in ("1h", "2h", "3h", "4h") else "1h"
    htf_tf = "1d" if tf == "4h" else "4h"
    adx_min = 20.0 if tf == "4h" else 22.0
    dp_min = 0.70 if tf == "4h" else 0.35
    try:
        if tf == "3h":
            rk = _SESSION.get(
                f"{BINANCE_SPOT}/api/v3/klines",
                params={"symbol": symbol, "interval": "1h", "limit": 120},
                timeout=5,
            )
        else:
            rk = _SESSION.get(
                f"{BINANCE_SPOT}/api/v3/klines",
                params={"symbol": symbol, "interval": tf, "limit": 50},
                timeout=5,
            )
        r4h = _SESSION.get(
            f"{BINANCE_SPOT}/api/v3/klines",
            params={"symbol": symbol, "interval": htf_tf, "limit": 55},
            timeout=5,
        )
        if rk.status_code != 200:
            return {"ok": False, "symbol": symbol, "error": f"HTTP {rk.status_code}"}
        raw_k = rk.json()
        if not isinstance(raw_k, list) or len(raw_k) < 22:
            return {"ok": False, "symbol": symbol, "error": "Insufficient klines"}
        kl = _aggregate_3h_klines(raw_k) if tf == "3h" else raw_k
        if len(kl) < 22:
            return {"ok": False, "symbol": symbol, "error": "Insufficient aggregated klines"}

        # Real candle Taker Buy/Sell Volume over last 3 candles (smooth swing flow, zero 10s tick noise!)
        last3 = kl[-3:]
        tot_v = sum(float(x[5]) for x in last3)
        buy_v = sum(float(x[9]) for x in last3)
        taker_buy = (buy_v / tot_v * 100.0) if tot_v > 0 else 50.0

        # Higher-Timeframe trend filter — STRICT shift(1) (ONLY CLOSED HTF candles, drop unclosed k4[-1] to prevent repainting!)
        htf_dir = "NEUTRAL"
        ema21_4h = ema50_4h = 0.0
        if r4h.status_code == 200:
            k4 = r4h.json()
            if isinstance(k4, list) and len(k4) >= 26:
                c4 = [float(x[4]) for x in k4[:-1]]
                ema21_4h = _ema(c4, 9)
                ema50_4h = _ema(c4, 21)
                if ema21_4h > ema50_4h * 1.001:
                    htf_dir = "LONG"
                elif ema21_4h < ema50_4h * 0.999:
                    htf_dir = "SHORT"

        closes = [float(x[4]) for x in kl]
        highs = [float(x[2]) for x in kl]
        lows = [float(x[3]) for x in kl]
        open_tf = float(kl[-1][1])
        price = closes[-1]
        delta_pct = ((price - open_tf) / open_tf * 100.0) if open_tf > 0 else 0.0

        ema9 = _ema(closes, 9)
        ema21 = _ema(closes, 21)
        rsi14 = _rsi(closes, 14)
        adx14 = _adx14(highs, lows, closes)
        regime = "TRENDING" if adx14 >= adx_min else ("RANGING" if adx14 < (adx_min - 4.0) else "MIXED")

        # Strict Swing rules (v7.0: 4H uses >=0.70% body + 1D HTF; 1H-3H uses >=0.35% body + 4H HTF)
        trend_dir = (
            "LONG" if (price > ema9 > ema21 and delta_pct >= dp_min)
            else ("SHORT" if (price < ema9 < ema21 and delta_pct <= -dp_min) else "NEUTRAL")
        )
        rev_dir = "LONG" if rsi14 <= 28.0 else ("SHORT" if rsi14 >= 72.0 else "NEUTRAL")
        cvd_dir = "LONG" if taker_buy >= 53.5 else ("SHORT" if taker_buy <= 46.5 else "NEUTRAL")

        return {
            "ok": True,
            "symbol": symbol,
            "timeframe": tf,
            "price": price,
            "open_5m": open_tf,
            "delta_pct": round(delta_pct, 3),
            "ema5": ema9,
            "ema13": ema21,
            "ema21_4h": ema21_4h,
            "ema50_4h": ema50_4h,
            "htf_dir": htf_dir,
            "rsi14": round(rsi14, 1),
            "adx14": adx14,
            "regime": regime,
            "taker_buy_pct": round(taker_buy, 1),
            "trend_dir": trend_dir,
            "rev_dir": rev_dir,
            "cvd_dir": cvd_dir,
        }
    except Exception as e:
        return {"ok": False, "symbol": symbol, "error": str(e)}


class FuturesPaperEngine:
    def __init__(self) -> None:
        init_futures_sim_db()
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.last_trade_ts: dict[str, float] = {}
        self.last_poll_ts: float = 0.0
        self.dir_loss_streak: dict[str, int] = {"LONG": 0, "SHORT": 0}
        self.dir_pause_until: dict[str, float] = {"LONG": 0.0, "SHORT": 0.0}

    def get_config(self) -> dict[str, Any]:
        init_futures_sim_db()
        with _conn() as c:
            row = c.execute("SELECT * FROM futures_sim_config WHERE id = 1").fetchone()
            return dict(row) if row else {}

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        init_futures_sim_db()
        cur = self.get_config()
        target_eq = max(1.0, float(payload.get("target_equity_usd", cur["target_equity_usd"])))
        max_loss_pct = max(5.0, min(95.0, float(payload.get("max_loss_pct", cur["max_loss_pct"]))))
        margin = max(1.0, float(payload.get("margin_per_trade", cur["margin_per_trade"])))
        lev = max(1, min(20, int(payload.get("leverage", cur["leverage"]))))
        tf = str(payload.get("timeframe", cur.get("timeframe", "1h"))).lower()
        if tf not in ("1h", "2h", "3h", "4h"):
            tf = "1h"
        sl_pct = max(0.20, min(10.0, float(payload.get("sl_pct", cur["sl_pct"]))))
        tp_pct = max(0.40, min(25.0, float(payload.get("tp_pct", cur["tp_pct"]))))
        trail_act = max(0.20, min(10.0, float(payload.get("trail_activate_pct", cur["trail_activate_pct"]))))
        trail_cb = max(0.10, min(5.0, float(payload.get("trail_callback_pct", cur["trail_callback_pct"]))))
        btc_en = 1 if bool(payload.get("btc_enabled", cur.get("btc_enabled", 1))) else 0
        eth_en = 1 if bool(payload.get("eth_enabled", cur.get("eth_enabled", 1))) else 0
        bnb_en = 1 if bool(payload.get("bnb_enabled", cur.get("bnb_enabled", 1))) else 0
        sol_en = 1 if bool(payload.get("sol_enabled", cur.get("sol_enabled", 1))) else 0
        xrp_en = 1 if bool(payload.get("xrp_enabled", cur.get("xrp_enabled", 1))) else 0
        doge_en = 1 if bool(payload.get("doge_enabled", cur.get("doge_enabled", 0))) else 0
        ada_en = 1 if bool(payload.get("ada_enabled", cur.get("ada_enabled", 0))) else 0
        near_en = 1 if bool(payload.get("near_enabled", cur.get("near_enabled", 1))) else 0
        sui_en = 1 if bool(payload.get("sui_enabled", cur.get("sui_enabled", 1))) else 0
        link_en = 1 if bool(payload.get("link_enabled", cur.get("link_enabled", 1))) else 0
        avax_en = 1 if bool(payload.get("avax_enabled", cur.get("avax_enabled", 1))) else 0
        uni_en = 1 if bool(payload.get("uni_enabled", cur.get("uni_enabled", 1))) else 0
        ap_en = 1 if bool(payload.get("autopilot_enabled", cur.get("autopilot_enabled", 0))) else 0

        with _LOCK, _conn() as c:
            c.execute(
                """
                UPDATE futures_sim_config
                SET target_equity_usd=?, max_loss_pct=?, margin_per_trade=?, leverage=?, timeframe=?,
                    sl_pct=?, tp_pct=?, trail_activate_pct=?, trail_callback_pct=?,
                    btc_enabled=?, eth_enabled=?, bnb_enabled=?,
                    sol_enabled=?, xrp_enabled=?, doge_enabled=?, ada_enabled=?,
                    near_enabled=?, sui_enabled=?, link_enabled=?, avax_enabled=?, uni_enabled=?,
                    autopilot_enabled=?, updated_ts=?
                WHERE id = 1
                """,
                (target_eq, max_loss_pct, margin, lev, tf, sl_pct, tp_pct, trail_act, trail_cb, btc_en, eth_en, bnb_en, sol_en, xrp_en, doge_en, ada_en, near_en, sui_en, link_en, avax_en, uni_en, ap_en, time.time()),
            )
        return {"ok": True, "state": self.get_state()}

    def reset_account(
        self,
        initial_balance: float = 12.0,
        target_equity_usd: Optional[float] = None,
        max_loss_pct: Optional[float] = None,
    ) -> dict[str, Any]:
        init_futures_sim_db()
        cur = self.get_config()
        init_bal = max(1.0, float(initial_balance))
        tgt = max(init_bal * 1.1, float(target_equity_usd)) if target_equity_usd is not None else max(init_bal * 2.0, float(cur["target_equity_usd"]))
        mlp = float(max_loss_pct) if max_loss_pct is not None else float(cur["max_loss_pct"])
        with _LOCK, _conn() as c:
            c.execute("DELETE FROM futures_sim_trades")
            c.execute(
                """
                UPDATE futures_sim_config
                SET running=0, initial_balance=?, balance=?, target_equity_usd=?, max_loss_pct=?,
                    stop_reason=NULL, updated_ts=?
                WHERE id = 1
                """,
                (init_bal, init_bal, tgt, mlp, time.time()),
            )
        self.last_trade_ts.clear()
        return {"ok": True, "state": self.get_state()}

    def toggle_running(self, want: bool) -> dict[str, Any]:
        init_futures_sim_db()
        with _LOCK, _conn() as c:
            if want:
                cfg = dict(c.execute("SELECT * FROM futures_sim_config WHERE id = 1").fetchone())
                if not (
                    cfg.get("btc_enabled") or cfg.get("eth_enabled") or cfg.get("bnb_enabled")
                    or cfg.get("sol_enabled") or cfg.get("xrp_enabled") or cfg.get("doge_enabled") or cfg.get("ada_enabled")
                ):
                    return {"ok": False, "error": "Please select at least 1 asset before starting."}
                floor_usd = float(cfg["initial_balance"]) * (1.0 - float(cfg["max_loss_pct"]) / 100.0)
                if float(cfg["balance"]) <= floor_usd:
                    return {"ok": False, "error": f"Balance (${cfg['balance']:.2f}) is below stop-loss floor (${floor_usd:.2f}). Click Reset Paper Capital first."}
                if float(cfg["balance"]) >= float(cfg["target_equity_usd"]):
                    return {"ok": False, "error": f"KPI target (${cfg['target_equity_usd']:.2f}) already reached. Raise KPI target or Reset Paper Capital."}
                c.execute("UPDATE futures_sim_config SET running=1, stop_reason=NULL, updated_ts=? WHERE id=1", (time.time(),))
            else:
                c.execute("UPDATE futures_sim_config SET running=0, updated_ts=? WHERE id=1", (time.time(),))
        return {"ok": True, "state": self.get_state()}

    def _close_trade_in_db(self, c: sqlite3.Connection, tr: dict[str, Any], exit_price: float, close_reason: str) -> float:
        entry = float(tr["entry_price"])
        qty = float(tr["qty"])
        side = str(tr["side"])
        raw_pnl = (exit_price - entry) * qty if side == "LONG" else (entry - exit_price) * qty
        close_fee = exit_price * qty * _FEE_RATE
        open_fee = float(tr["fee_usd"] or 0.0)
        net_pnl = raw_pnl - close_fee - open_fee
        # Isolated margin protection: max loss on one position is its margin
        margin = float(tr["margin_usd"])
        if net_pnl < -margin:
            net_pnl = -margin
        status = "WIN" if net_pnl > 0 else ("LOSS" if net_pnl < 0 else "DRAW")
        c.execute(
            """
            UPDATE futures_sim_trades
            SET closed_ts=?, exit_price=?, fee_usd=?, pnl_usd=?, status=?, close_reason=?
            WHERE id=?
            """,
            (time.time(), exit_price, round(open_fee + close_fee, 4), round(net_pnl, 4), status, close_reason, tr["id"]),
        )
        # Return margin + net_pnl to balance
        c.execute(
            "UPDATE futures_sim_config SET balance = MAX(0.0, balance + ?), updated_ts=? WHERE id=1",
            (margin + net_pnl, time.time()),
        )
        # Update Autopilot same-direction loss circuit breaker
        side_k = str(tr.get("side") or "")
        if side_k in ("LONG", "SHORT"):
            if status == "LOSS":
                self.dir_loss_streak[side_k] = self.dir_loss_streak.get(side_k, 0) + 1
                if self.dir_loss_streak[side_k] >= 2:
                    self.dir_pause_until[side_k] = time.time() + 5400.0  # 90m cooldown on that direction
                    self.dir_loss_streak[side_k] = 0
            elif status == "WIN":
                self.dir_loss_streak[side_k] = 0
        return net_pnl

    def close_trade_now(self, trade_id: Optional[int] = None, reason: str = "Manual close") -> dict[str, Any]:
        init_futures_sim_db()
        with _LOCK, _conn() as c:
            if trade_id is not None:
                rows = c.execute("SELECT * FROM futures_sim_trades WHERE id=? AND status='OPEN'", (trade_id,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM futures_sim_trades WHERE status='OPEN'").fetchall()
            for r in rows:
                tr = dict(r)
                px = float((self.snapshots.get(tr["symbol"]) or {}).get("price") or tr["entry_price"])
                self._close_trade_in_db(c, tr, px, reason)
        return {"ok": True, "state": self.get_state()}

    def step(self) -> None:
        """Called every ~2.5s from dashboard background loop."""
        init_futures_sim_db()
        cfg = self.get_config()
        # Only poll Binance if running OR there are open positions OR never polled yet
        with _conn() as c:
            open_rows = [dict(r) for r in c.execute("SELECT * FROM futures_sim_trades WHERE status='OPEN'").fetchall()]

        now = time.time()
        if not cfg.get("running") and not open_rows and (now - self.last_poll_ts) < 15.0:
            return

        tf = str(cfg.get("timeframe") or "1h").lower()
        if tf not in ("1h", "2h", "3h", "4h"):
            tf = "1h"
        adx_min = 20.0 if tf == "4h" else 22.0
        htf_lbl = "1D" if tf == "4h" else "4H"

        with ThreadPoolExecutor(max_workers=12) as ex:
            results = list(ex.map(lambda s: _fetch_asset_snapshot(s, tf), ASSETS))
        for res in results:
            if res.get("ok"):
                self.snapshots[res["symbol"]] = res
        self.last_poll_ts = now

        # Annotate strict Swing 1H/2H/3H signal for each asset (ZERO sideway churn!)
        for sym in ASSETS:
            snap = self.snapshots.get(sym)
            if not snap or not snap.get("ok"):
                continue
            htf_dir = str(snap.get("htf_dir") or "NEUTRAL")
            sig_side: Optional[str] = None
            sig_reason = ""
            regime = snap["regime"]
            adx = float(snap["adx14"])
            t_dir, r_dir, c_dir = snap["trend_dir"], snap["rev_dir"], snap["cvd_dir"]

            for cand in ("LONG", "SHORT"):
                opp = "SHORT" if cand == "LONG" else "LONG"
                # Rule 1 (Aura F v7.0 Strict 3/4 Consensus): ADX >= adx_min + Price/EMA9/EMA21 + HTF (4H or 1D) + Volume MUST confirm!
                if adx >= adx_min and t_dir == cand and htf_dir == cand and c_dir == cand and r_dir != opp:
                    sig_side = cand
                    sig_reason = f"[Aura F v7.1 {tf.upper()} ADX {adx:.0f}] 3/4 Consensus: {htf_lbl} + EMA9/21 + Vol {tf.upper()}"
                    break
                # Rule 2 (Extreme Swing Reversion): ONLY when RSI hits true extreme (<=28 or >=72) + candle volume confirms!
                if adx < adx_min and r_dir == cand and c_dir == cand:
                    sig_side = cand
                    sig_reason = f"[Aura F v7.1 {tf.upper()} RSI {snap['rsi14']}] Extreme reversal + Volume confirmed"
                    break

            snap["signal_side"] = sig_side
            if sig_reason:
                snap["signal_reason"] = sig_reason
            elif adx < adx_min:
                snap["signal_reason"] = f"Standby (Sideway ADX {adx:.0f} < {adx_min:.0f} · {htf_lbl}={htf_dir})"
            else:
                snap["signal_reason"] = f"Waiting consensus · EMA={t_dir}, {htf_lbl}={htf_dir}, Vol={c_dir}"

            # Build full 4-Bot Council per asset (matching BotCouncil schema for UI)
            def _to_ud(d: str) -> str:
                return "UP" if d == "LONG" else ("DOWN" if d == "SHORT" else "NEUTRAL")

            coin = sym.replace("USDT", "")
            u_t, u_r, u_c, u_h = _to_ud(t_dir), _to_ud(r_dir), _to_ud(c_dir), _to_ud(htf_dir)
            uv = [u_t, u_r, u_c, u_h]
            up_v = sum(1 for x in uv if x == "UP")
            dn_v = sum(1 for x in uv if x == "DOWN")
            nt_v = sum(1 for x in uv if x == "NEUTRAL")
            if sig_side == "LONG":
                c_dir_ud, c_lbl = "UP", f"LONG READY ({coin} {tf.upper()})"
            elif sig_side == "SHORT":
                c_dir_ud, c_lbl = "DOWN", f"SHORT READY ({coin} {tf.upper()})"
            elif adx < adx_min:
                c_dir_ud, c_lbl = "NEUTRAL", f"SIDEWAY ADX {adx:.0f} — STANDBY ({coin})"
            else:
                c_dir_ud, c_lbl = "NEUTRAL", f"WAIT {htf_lbl} ALIGNMENT ({coin})"
            c_str = "STRONG" if sig_side else "WEAK"
            reg_lbl = f"TRENDING (ADX {adx:.0f} ≥ {adx_min:.0f})" if adx >= adx_min else f"SIDEWAY (ADX {adx:.0f} < {adx_min:.0f} · TREND LOCK)"
            dec_n = 1 if sym == "BTCUSDT" else (4 if float(snap["price"]) < 2.0 else 2)
            ema9_v, ema21_v = float(snap["ema5"]), float(snap["ema13"])
            rsi_v = float(snap["rsi14"])
            cvd_v = float(snap["taker_buy_pct"])
            dp_v = float(snap["delta_pct"])

            snap["council"] = {
                "tf": tf,
                "adx14": adx,
                "regime": regime,
                "regime_label": reg_lbl,
                "consensus_direction": c_dir_ud,
                "consensus_label": c_lbl,
                "consensus_strength": c_str,
                "up_votes": up_v,
                "down_votes": dn_v,
                "neutral_votes": nt_v,
                "bots": [
                    {
                        "id": f"{coin.lower()}_trend",
                        "name": f"BOT 1 · TREND {coin} ({tf.upper()})",
                        "style": f"EMA(9/21) + {tf.upper()} Candle",
                        "direction": u_t,
                        "confidence": 78 if u_t != "NEUTRAL" else 50,
                        "metric": f"EMA9 {ema9_v:.{dec_n}f} / EMA21 {ema21_v:.{dec_n}f}",
                        "reason": (
                            f"EMA9 > EMA21 & bullish {tf.upper()} ({dp_v:+.2f}%) → LONG" if t_dir == "LONG"
                            else (f"EMA9 < EMA21 & bearish {tf.upper()} ({dp_v:+.2f}%) → SHORT" if t_dir == "SHORT"
                                  else f"{tf.upper()} trend neutral ({dp_v:+.2f}%)")
                        ),
                        "weight": 1.3,
                    },
                    {
                        "id": f"{coin.lower()}_rev",
                        "name": f"BOT 2 · RSI EXTREME ({tf.upper()})",
                        "style": f"RSI(14) ≤28 / ≥72",
                        "direction": u_r,
                        "confidence": 75 if u_r != "NEUTRAL" else 50,
                        "metric": f"RSI(14) = {rsi_v:.1f}",
                        "reason": (
                            f"{coin} deeply oversold (RSI {rsi_v:.1f} ≤ 28) → LONG zone" if r_dir == "LONG"
                            else (f"{coin} deeply overbought (RSI {rsi_v:.1f} ≥ 72) → SHORT zone" if r_dir == "SHORT"
                                  else f"RSI neutral ({rsi_v:.1f}) — no extreme reversal")
                        ),
                        "weight": 1.0,
                    },
                    {
                        "id": f"{coin.lower()}_cvd",
                        "name": f"BOT 3 · {tf.upper()} VOLUME FLOW",
                        "style": f"3-candle {tf.upper()} Taker Buy/Sell",
                        "direction": u_c,
                        "confidence": int(min(88, 50 + abs(cvd_v - 50.0) * 2.0)),
                        "metric": f"Buy Vol {cvd_v:.1f}%",
                        "reason": (
                            f"3-candle {tf.upper()} buyer flow ({cvd_v:.1f}%)" if c_dir == "LONG"
                            else (f"3-candle {tf.upper()} seller flow ({100.0 - cvd_v:.1f}%)" if c_dir == "SHORT"
                                  else f"3-candle buy/sell volume balanced ({cvd_v:.1f}%)")
                        ),
                        "weight": 1.2,
                    },
                    {
                        "id": f"{coin.lower()}_htf",
                        "name": f"BOT 4 · {htf_lbl} HIGHER TIMEFRAME",
                        "style": f"{htf_lbl} Closed EMA(9/21)",
                        "direction": u_h,
                        "confidence": 80 if u_h != "NEUTRAL" else 50,
                        "metric": f"{htf_lbl}: {htf_dir}",
                        "reason": (
                            f"{htf_lbl} closed trend UPTREND → LONG bias" if htf_dir == "LONG"
                            else (f"{htf_lbl} closed trend DOWNTREND → SHORT bias" if htf_dir == "SHORT"
                                  else f"{htf_lbl} trend flat — no directional lock")
                        ),
                        "weight": 1.4,
                    },
                ],
            }

        with _LOCK, _conn() as c:
            cfg = dict(c.execute("SELECT * FROM futures_sim_config WHERE id=1").fetchone())
            open_rows = [dict(r) for r in c.execute("SELECT * FROM futures_sim_trades WHERE status='OPEN'").fetchall()]

            # 1. Manage open positions (SL, TP, Breakeven + Trailing Stop)
            sl_pct = float(cfg["sl_pct"])
            tp_pct = float(cfg["tp_pct"])
            trail_act = float(cfg["trail_activate_pct"])
            trail_cb = float(cfg["trail_callback_pct"])

            still_open: list[dict[str, Any]] = []
            ap_on = int(cfg.get("autopilot_enabled", 0)) == 1
            for tr in open_rows:
                sym = tr["symbol"]
                snap = self.snapshots.get(sym)
                if not snap or not snap.get("price"):
                    still_open.append(tr)
                    continue
                px = float(snap["price"])
                entry = float(tr["entry_price"])
                # Autopilot Smart Early Exit: if 4H HTF AND 1H Trend BOTH flip against open trade, exit early!
                if ap_on and (now - float(tr.get("opened_ts") or 0.0)) >= 300.0:
                    opp = "SHORT" if tr["side"] == "LONG" else "LONG"
                    if snap.get("htf_dir") == opp and snap.get("trend_dir") == opp:
                        self._close_trade_in_db(c, tr, px, f"🤖 Autopilot early exit (HTF + Main TF flipped to {opp})")
                        self.last_trade_ts[sym] = now
                        continue
                side = tr["side"]
                best = float(tr["best_price"])
                sl_px = float(tr["sl_price"])
                tp_px = float(tr["tp_price"])
                t_active = int(tr["trailing_active"] or 0)

                if side == "LONG":
                    if px > best:
                        best = px
                    gain_pct = (best - entry) / entry * 100.0
                    if gain_pct >= trail_act:
                        t_active = 1
                        # Move SL at least to breakeven (+0.05%) and trail behind best by trail_cb%
                        new_sl = max(entry * 1.0005, best * (1.0 - trail_cb / 100.0))
                        if new_sl > sl_px:
                            sl_px = new_sl
                    if px >= tp_px:
                        self._close_trade_in_db(c, tr, px, f"Take-Profit (+{tp_pct:.2f}% price)")
                        self.last_trade_ts[sym] = now
                        continue
                    if px <= sl_px:
                        lbl = f"Trailing Stop (+{((px - entry)/entry*100):.2f}% price)" if t_active else f"Hard Stop-Loss (-{sl_pct:.2f}% price)"
                        self._close_trade_in_db(c, tr, px, lbl)
                        self.last_trade_ts[sym] = now
                        continue
                else:
                    if px < best:
                        best = px
                    gain_pct = (entry - best) / entry * 100.0
                    if gain_pct >= trail_act:
                        t_active = 1
                        new_sl = min(entry * 0.9995, best * (1.0 + trail_cb / 100.0))
                        if new_sl < sl_px:
                            sl_px = new_sl
                    if px <= tp_px:
                        self._close_trade_in_db(c, tr, px, f"Take-Profit (+{tp_pct:.2f}% price)")
                        self.last_trade_ts[sym] = now
                        continue
                    if px >= sl_px:
                        lbl = f"Trailing Stop (+{((entry - px)/entry*100):.2f}% price)" if t_active else f"Hard Stop-Loss (-{sl_pct:.2f}% price)"
                        self._close_trade_in_db(c, tr, px, lbl)
                        self.last_trade_ts[sym] = now
                        continue

                c.execute(
                    "UPDATE futures_sim_trades SET best_price=?, sl_price=?, trailing_active=? WHERE id=?",
                    (best, sl_px, t_active, tr["id"]),
                )
                tr["best_price"] = best
                tr["sl_price"] = sl_px
                tr["trailing_active"] = t_active
                still_open.append(tr)

            # 2. Check Equity KPI Target & Max Drawdown Auto-Stop (50% loss floor!)
            cfg = dict(c.execute("SELECT * FROM futures_sim_config WHERE id=1").fetchone())
            bal = float(cfg["balance"])
            locked = sum(float(t["margin_usd"]) for t in still_open)
            unreal = 0.0
            for tr in still_open:
                px = float((self.snapshots.get(tr["symbol"]) or {}).get("price") or tr["entry_price"])
                raw = (px - float(tr["entry_price"])) * float(tr["qty"]) if tr["side"] == "LONG" else (float(tr["entry_price"]) - px) * float(tr["qty"])
                unreal += max(-float(tr["margin_usd"]), raw - float(tr["fee_usd"] or 0.0))
            equity = bal + locked + unreal

            target_eq = float(cfg["target_equity_usd"])
            floor_eq = float(cfg["initial_balance"]) * (1.0 - float(cfg["max_loss_pct"]) / 100.0)

            if cfg.get("running"):
                if equity >= target_eq:
                    for tr in still_open:
                        px = float((self.snapshots.get(tr["symbol"]) or {}).get("price") or tr["entry_price"])
                        self._close_trade_in_db(c, tr, px, f"KPI target reached ${target_eq:.2f}")
                    c.execute(
                        "UPDATE futures_sim_config SET running=0, stop_reason=?, updated_ts=? WHERE id=1",
                        (f"🎯 KPI TARGET REACHED ${target_eq:.2f} (Equity ${equity:.2f}) — AUTO-STOPPED!", now),
                    )
                    return
                if equity <= floor_eq:
                    for tr in still_open:
                        px = float((self.snapshots.get(tr["symbol"]) or {}).get("price") or tr["entry_price"])
                        self._close_trade_in_db(c, tr, px, f"Max drawdown stop {cfg['max_loss_pct']:.0f}%")
                    c.execute(
                        "UPDATE futures_sim_config SET running=0, stop_reason=?, updated_ts=? WHERE id=1",
                        (f"🛑 MAX DRAWDOWN {cfg['max_loss_pct']:.0f}% HIT (${floor_eq:.2f}) — AUTO-STOPPED!", now),
                    )
                    return

            if not cfg.get("running"):
                return

            # 3. Open new virtual Futures positions for enabled assets (BTC / ETH / BNB)
            open_syms = {t["symbol"] for t in still_open}
            enabled_map = {
                "BTCUSDT": int(cfg.get("btc_enabled", 1)) == 1,
                "ETHUSDT": int(cfg.get("eth_enabled", 1)) == 1,
                "BNBUSDT": int(cfg.get("bnb_enabled", 1)) == 1,
                "SOLUSDT": int(cfg.get("sol_enabled", 1)) == 1,
                "XRPUSDT": int(cfg.get("xrp_enabled", 1)) == 1,
                "DOGEUSDT": int(cfg.get("doge_enabled", 0)) == 1,
                "ADAUSDT": int(cfg.get("ada_enabled", 0)) == 1,
                "NEARUSDT": int(cfg.get("near_enabled", 1)) == 1,
                "SUIUSDT": int(cfg.get("sui_enabled", 1)) == 1,
                "LINKUSDT": int(cfg.get("link_enabled", 1)) == 1,
                "AVAXUSDT": int(cfg.get("avax_enabled", 1)) == 1,
                "UNIUSDT": int(cfg.get("uni_enabled", 1)) == 1,
            }
            ap_on = int(cfg.get("autopilot_enabled", 0)) == 1
            margin = max(2.0, round(equity * 0.15, 2)) if ap_on else float(cfg["margin_per_trade"])
            lev = int(cfg["leverage"])

            max_open_trades = 3 if ap_on else 2
            # Rank candidate assets by trend+volume strength when Autopilot is ON
            ranked_syms = list(ASSETS)
            if ap_on:
                def _score_sym(s: str) -> float:
                    sn = self.snapshots.get(s) or {}
                    return float(sn.get("adx14") or 0.0) + abs(float(sn.get("taker_buy_pct") or 50.0) - 50.0) * 1.5 + abs(float(sn.get("delta_pct") or 0.0)) * 10.0
                ranked_syms.sort(key=_score_sym, reverse=True)

            for sym in ranked_syms:
                if len(open_syms) >= max_open_trades:
                    break
                if not enabled_map.get(sym) or sym in open_syms:
                    continue
                # 15m (900s) cooldown per symbol after closing a swing trade so Aura F never churns!
                if (now - self.last_trade_ts.get(sym, 0.0)) < 900.0:
                    continue
                snap = self.snapshots.get(sym)
                if not snap or not snap.get("ok") or snap.get("signal_side") not in ("LONG", "SHORT"):
                    continue
                side = str(snap["signal_side"])
                # Autopilot same-direction loss circuit breaker (90m pause after 2 consecutive losses in same dir)
                if ap_on and now < self.dir_pause_until.get(side, 0.0):
                    continue
                if bal < margin:
                    break
                px = float(snap["price"])
                notional = margin * lev
                qty = notional / px
                open_fee = notional * _FEE_RATE
                sl_px = px * (1.0 - sl_pct / 100.0) if side == "LONG" else px * (1.0 + sl_pct / 100.0)
                tp_px = px * (1.0 + tp_pct / 100.0) if side == "LONG" else px * (1.0 - tp_pct / 100.0)

                c.execute(
                    """
                    INSERT INTO futures_sim_trades
                        (symbol, side, margin_usd, leverage, notional_usd, qty, entry_price,
                         sl_price, tp_price, best_price, trailing_active, opened_ts, fee_usd, status, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'OPEN', ?)
                    """,
                    (sym, side, margin, lev, notional, qty, px, sl_px, tp_px, px, now, round(open_fee, 4), snap.get("signal_reason", "")),
                )
                bal -= margin
                c.execute("UPDATE futures_sim_config SET balance=?, updated_ts=? WHERE id=1", (round(bal, 4), now))
                open_syms.add(sym)

    def get_state(self) -> dict[str, Any]:
        init_futures_sim_db()
        with _conn() as c:
            cfg = dict(c.execute("SELECT * FROM futures_sim_config WHERE id=1").fetchone())
            open_rows = [dict(r) for r in c.execute("SELECT * FROM futures_sim_trades WHERE status='OPEN' ORDER BY id DESC").fetchall()]
            hist_rows = [dict(r) for r in c.execute("SELECT * FROM futures_sim_trades WHERE status!='OPEN' ORDER BY id DESC LIMIT 40").fetchall()]
            agg = c.execute(
                """
                SELECT
                    SUM(CASE WHEN status='WIN' THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN status='LOSS' THEN 1 ELSE 0 END) AS losses,
                    COALESCE(SUM(pnl_usd), 0.0) AS realized_pnl
                FROM futures_sim_trades WHERE status!='OPEN'
                """
            ).fetchone()

        wins = int(agg["wins"] or 0)
        losses = int(agg["losses"] or 0)
        realized_pnl = round(float(agg["realized_pnl"] or 0.0), 4)
        wr = round((wins / (wins + losses)) * 100.0, 1) if (wins + losses) > 0 else None

        locked = 0.0
        unreal = 0.0
        open_enriched = []
        for tr in open_rows:
            px = float((self.snapshots.get(tr["symbol"]) or {}).get("price") or tr["entry_price"])
            raw = (px - float(tr["entry_price"])) * float(tr["qty"]) if tr["side"] == "LONG" else (float(tr["entry_price"]) - px) * float(tr["qty"])
            upnl = max(-float(tr["margin_usd"]), raw - float(tr["fee_usd"] or 0.0))
            upnl_pct = (upnl / float(tr["margin_usd"]) * 100.0) if float(tr["margin_usd"]) > 0 else 0.0
            locked += float(tr["margin_usd"])
            unreal += upnl
            open_enriched.append({
                **tr,
                "mark_price": px,
                "unrealized_pnl": round(upnl, 4),
                "unrealized_pnl_pct": round(upnl_pct, 1),
            })

        bal = float(cfg["balance"])
        equity = round(bal + locked + unreal, 4)
        init_bal = float(cfg["initial_balance"])
        roi_pct = round(((equity - init_bal) / init_bal) * 100.0, 1) if init_bal > 0 else 0.0
        floor_usd = round(init_bal * (1.0 - float(cfg["max_loss_pct"]) / 100.0), 2)

        return {
            "paper_only": True,
            "live_locked": True,
            "running": bool(cfg["running"]),
            "initial_balance": init_bal,
            "balance": round(bal, 4),
            "locked_margin": round(locked, 4),
            "unrealized_pnl": round(unreal, 4),
            "equity": equity,
            "realized_pnl": realized_pnl,
            "roi_pct": roi_pct,
            "target_equity_usd": float(cfg["target_equity_usd"]),
            "max_loss_pct": float(cfg["max_loss_pct"]),
            "floor_equity_usd": floor_usd,
            "stop_reason": cfg.get("stop_reason"),
            "wins": wins,
            "losses": losses,
            "win_rate_pct": wr,
            "config": {
                "margin_per_trade": float(cfg["margin_per_trade"]),
                "leverage": int(cfg["leverage"]),
                "timeframe": str(cfg.get("timeframe") or "1h"),
                "sl_pct": float(cfg["sl_pct"]),
                "tp_pct": float(cfg["tp_pct"]),
                "trail_activate_pct": float(cfg["trail_activate_pct"]),
                "trail_callback_pct": float(cfg["trail_callback_pct"]),
                "btc_enabled": int(cfg.get("btc_enabled", 1)),
                "eth_enabled": int(cfg.get("eth_enabled", 1)),
                "bnb_enabled": int(cfg.get("bnb_enabled", 1)),
                "sol_enabled": int(cfg.get("sol_enabled", 1)),
                "xrp_enabled": int(cfg.get("xrp_enabled", 1)),
                "doge_enabled": int(cfg.get("doge_enabled", 0)),
                "ada_enabled": int(cfg.get("ada_enabled", 0)),
                "near_enabled": int(cfg.get("near_enabled", 1)),
                "sui_enabled": int(cfg.get("sui_enabled", 1)),
                "link_enabled": int(cfg.get("link_enabled", 1)),
                "avax_enabled": int(cfg.get("avax_enabled", 1)),
                "uni_enabled": int(cfg.get("uni_enabled", 1)),
                "autopilot_enabled": int(cfg.get("autopilot_enabled", 0)),
            },
            "autopilot_status": {
                "enabled": int(cfg.get("autopilot_enabled", 0)) == 1,
                "dynamic_margin_usd": max(2.0, round(equity * 0.15, 2)),
                "paused_long_min": max(0, int((self.dir_pause_until.get("LONG", 0.0) - time.time()) / 60)),
                "paused_short_min": max(0, int((self.dir_pause_until.get("SHORT", 0.0) - time.time()) / 60)),
            },
            "assets": [self.snapshots.get(sym) or {"ok": False, "symbol": sym} for sym in ASSETS],
            "open_trades": open_enriched,
            "history": hist_rows,
        }


futures_sim = FuturesPaperEngine()
