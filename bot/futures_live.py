"""Aura F v7.2 Institutional — Real Binance USDT-M Futures Execution Engine (Adaptive Fog Radar).

Uses the Binance API key/secret from `.env`.
v7.2 Institutional Safety & Execution Upgrades:
  - Always starts with `auto_enabled = False`.
  - Verifies `enableFutures` API permission before allowing live orders.
  - Audited v7.2 defaults: 20 Pure-20 top-liquid USDT-M Futures coins, 4H + 1D closed-candle signals,
    5x ISOLATED, SL 3.0%, TP 10.0%, Trailing 2.5% / 1.2%.
  - Persistent High-Water Mark (`peak_equity`) + 3-Tier Global Drawdown Brake + Adaptive Fog Radar:
      * T0 (DD < 15%)      : 10.0%/trade, Max 5 open, Max 3 same-dir, Fog Radar standby
      * T1 (15% <= DD <25%): 6.5%/trade, Max 3 open, Max 2 same-dir, Fog Radar Body >= 45%
      * T2 (DD >= 25%)     : 4.5%/trade, Max 2 open, Max 1 same-dir, Fog Radar Body >= 50%
  - True 8-Hour (2 x 4H candles) direction loss circuit breaker via exact `/fapi/v1/income` PnL.
  - Guaranteed server-side Stop-Loss (3 attempts + Algo/Standard fallback -> immediate MARKET emergency close if failed).
  - Continuous Protection Watchdog supporting all 5 concurrent positions.
"""
from __future__ import annotations

import logging


import hashlib
import hmac
import math
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import requests

from bot.env_utils import mask_key as _mask_key, read_env_keys as _read_env_keys
from bot.futures_sim import (
    ASSETS,
    COIN_CFG_KEYS,
    DEFAULT_ON_V72,
    DIR_PAUSE_SECONDS_V72,
    SYMBOL_COOLDOWN_SECONDS_V72,
    compute_v72_autopilot_tier,
    futures_sim,
)
from bot.telegram_notify import tg_notifier

logger = logging.getLogger("aura.futures_live")

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"
FAPI_BASE = "https://fapi.binance.com"
SPOT_BASE = "https://api.binance.com"

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "Aura-F-Live/7.2"})
_LOCK = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA journal_mode=WAL;")
        c.execute("PRAGMA busy_timeout=15000;")
    except Exception as exc:
        logger.warning("Handled non-fatal error in aura.futures_live (L63): %s", exc)
    return c


def init_futures_live_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_live_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                target_equity_usd REAL NOT NULL DEFAULT 100.0,
                max_loss_pct REAL NOT NULL DEFAULT 30.0,
                margin_per_trade REAL NOT NULL DEFAULT 5.0,
                peak_equity REAL NOT NULL DEFAULT 0.0,
                leverage INTEGER NOT NULL DEFAULT 5,
                timeframe TEXT NOT NULL DEFAULT '4h',
                sl_pct REAL NOT NULL DEFAULT 3.00,
                tp_pct REAL NOT NULL DEFAULT 10.00,
                trail_activate_pct REAL NOT NULL DEFAULT 2.50,
                trail_callback_pct REAL NOT NULL DEFAULT 1.20,
                btc_enabled INTEGER NOT NULL DEFAULT 0,
                eth_enabled INTEGER NOT NULL DEFAULT 1,
                bnb_enabled INTEGER NOT NULL DEFAULT 1,
                sol_enabled INTEGER NOT NULL DEFAULT 1,
                xrp_enabled INTEGER NOT NULL DEFAULT 1,
                doge_enabled INTEGER NOT NULL DEFAULT 1,
                ada_enabled INTEGER NOT NULL DEFAULT 1,
                near_enabled INTEGER NOT NULL DEFAULT 1,
                sui_enabled INTEGER NOT NULL DEFAULT 1,
                link_enabled INTEGER NOT NULL DEFAULT 1,
                avax_enabled INTEGER NOT NULL DEFAULT 1,
                uni_enabled INTEGER NOT NULL DEFAULT 1,
                ltc_enabled INTEGER NOT NULL DEFAULT 1,
                dot_enabled INTEGER NOT NULL DEFAULT 1,
                atom_enabled INTEGER NOT NULL DEFAULT 1,
                etc_enabled INTEGER NOT NULL DEFAULT 1,
                fil_enabled INTEGER NOT NULL DEFAULT 1,
                algo_enabled INTEGER NOT NULL DEFAULT 1,
                aave_enabled INTEGER NOT NULL DEFAULT 1,
                bch_enabled INTEGER NOT NULL DEFAULT 1,
                trx_enabled INTEGER NOT NULL DEFAULT 1,
                autopilot_enabled INTEGER NOT NULL DEFAULT 1,
                v71_migrated INTEGER NOT NULL DEFAULT 1,
                v72_migrated INTEGER NOT NULL DEFAULT 1,
                updated_ts REAL NOT NULL
            )
            """
        )
        existing_cols = {r[1] for r in c.execute("PRAGMA table_info(futures_live_config)").fetchall()}
        for col, ddl in (
            ("peak_equity", "REAL NOT NULL DEFAULT 0.0"),
            ("near_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("sui_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("link_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("avax_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("uni_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("ltc_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("dot_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("atom_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("etc_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("fil_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("algo_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("aave_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("bch_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("trx_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("autopilot_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("v71_migrated", "INTEGER NOT NULL DEFAULT 1"),
            ("v72_migrated", "INTEGER NOT NULL DEFAULT 0"),
            ("session_start_balance", "REAL NOT NULL DEFAULT 0.0"),
        ):
            if col not in existing_cols:
                c.execute(f"ALTER TABLE futures_live_config ADD COLUMN {col} {ddl}")
        row = c.execute("SELECT id, v72_migrated FROM futures_live_config WHERE id = 1").fetchone()
        if row is None:
            c.execute(
                """
                INSERT INTO futures_live_config
                    (id, target_equity_usd, max_loss_pct, margin_per_trade, peak_equity, leverage, timeframe,
                     sl_pct, tp_pct, trail_activate_pct, trail_callback_pct,
                     btc_enabled, eth_enabled, bnb_enabled, sol_enabled, xrp_enabled, doge_enabled, ada_enabled,
                     near_enabled, sui_enabled, link_enabled, avax_enabled, uni_enabled,
                     ltc_enabled, dot_enabled, atom_enabled, etc_enabled, fil_enabled, algo_enabled,
                     aave_enabled, bch_enabled, trx_enabled,
                     autopilot_enabled, v71_migrated, v72_migrated, updated_ts)
                VALUES (1, 100.0, 30.0, 5.0, 0.0, 5, '4h', 3.00, 10.00, 2.50, 1.20,
                        0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, ?)
                """,
                (time.time(),),
            )
        elif int(row["v72_migrated"] or 0) == 0:
            # One-time migration to audited Aura F v7.2 Institutional (Pure-20 + Adaptive Fog Radar)
            c.execute(
                """
                UPDATE futures_live_config
                SET max_loss_pct=30.0, leverage=5, timeframe='4h',
                    sl_pct=3.00, tp_pct=10.00, trail_activate_pct=2.50, trail_callback_pct=1.20,
                    btc_enabled=0, eth_enabled=1, bnb_enabled=1, sol_enabled=1, xrp_enabled=1,
                    doge_enabled=1, ada_enabled=1, near_enabled=1, sui_enabled=1, link_enabled=1,
                    avax_enabled=1, uni_enabled=1, ltc_enabled=1, dot_enabled=1, atom_enabled=1,
                    etc_enabled=1, fil_enabled=1, algo_enabled=1, aave_enabled=1, bch_enabled=1,
                    trx_enabled=1, autopilot_enabled=1, v71_migrated=1, v72_migrated=1, updated_ts=?
                WHERE id = 1
                """,
                (time.time(),),
            )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_live_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                qty REAL NOT NULL,
                entry_price REAL,
                order_id TEXT,
                status TEXT NOT NULL,
                reason TEXT,
                error TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_bar_guard (
                engine TEXT NOT NULL,
                symbol TEXT NOT NULL,
                last_bar_ts INTEGER NOT NULL DEFAULT 0,
                last_trade_ts REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (engine, symbol)
            )
            """
        )


def _floor_step(val: float, step: float) -> float:
    if step <= 0:
        return val
    dec = max(0, int(round(-math.log10(step))))
    return round(math.floor(val / step + 1e-9) * step, dec)


def _round_tick(val: float, tick: float) -> float:
    if tick <= 0:
        return val
    dec = max(0, int(round(-math.log10(tick))))
    return round(round(val / tick) * tick, dec)


def _fmt_num(val: float, step: float) -> str:
    dec = max(0, int(round(-math.log10(step)))) if step > 0 else 4
    return f"{val:.{dec}f}"


class AuraFLiveEngine:
    def __init__(self) -> None:
        init_futures_live_db()
        self.connected: bool = False
        self.can_trade_futures: bool = False
        self.enable_futures_api: bool = False
        self.ip_restricted: bool = False
        self.auto_enabled: bool = False  # ALWAYS OFF on startup for safety!
        self.last_error: Optional[str] = None
        self.stop_reason: Optional[str] = None
        self.last_sync_ts: float = 0.0
        self.wallet_balance: Optional[float] = None
        self.available_balance: Optional[float] = None
        self.unrealized_pnl: float = 0.0
        self.session_start_balance: Optional[float] = None
        try:
            _ss = float(self.get_config().get("session_start_balance") or 0.0)
            if _ss > 0.0:
                self.session_start_balance = _ss
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L236): %s", exc)
        self.open_positions: list[dict[str, Any]] = []
        self.open_algo_orders: list[dict[str, Any]] = []
        self.symbol_limits: dict[str, dict[str, Any]] = {}
        self._time_offset_ms: int = 0
        self._time_sync_ts: float = 0.0
        self._limits_ts: float = 0.0
        self._last_trade_ts: dict[str, float] = {}
        self._last_signal_bar_ts: dict[str, int] = {}
        self._prev_positions: dict[str, str] = {}
        self._prev_wallet: Optional[float] = None
        self.dir_loss_streak: dict[str, int] = {"LONG": 0, "SHORT": 0}
        self.dir_pause_until: dict[str, float] = {"LONG": 0.0, "SHORT": 0.0}
        self._load_bar_guard()
        # Ensure signal scanner timeframe is always synced with Live config right from startup
        try:
            live_tf = str(self.get_config().get("timeframe") or "4h").lower()
            sim_tf = str(futures_sim.get_config().get("timeframe") or "4h").lower()
            if live_tf != sim_tf:
                futures_sim.update_config({"timeframe": live_tf})
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L257): %s", exc)

    def _load_bar_guard(self) -> None:
        try:
            with _conn() as c:
                for r in c.execute(
                    "SELECT symbol, last_bar_ts, last_trade_ts FROM futures_bar_guard WHERE engine='live'"
                ).fetchall():
                    sym = str(r["symbol"])
                    if int(r["last_bar_ts"] or 0) > 0:
                        self._last_signal_bar_ts[sym] = int(r["last_bar_ts"])
                    if float(r["last_trade_ts"] or 0.0) > 0.0:
                        self._last_trade_ts[sym] = float(r["last_trade_ts"])
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L271): %s", exc)

    def _save_bar_guard(self, sym: str, bar_ts: int, trade_ts: float) -> None:
        try:
            with _conn() as c:
                c.execute(
                    """
                    INSERT INTO futures_bar_guard (engine, symbol, last_bar_ts, last_trade_ts)
                    VALUES ('live', ?, ?, ?)
                    ON CONFLICT(engine, symbol) DO UPDATE SET
                        last_bar_ts = CASE WHEN excluded.last_bar_ts > 0 THEN excluded.last_bar_ts ELSE futures_bar_guard.last_bar_ts END,
                        last_trade_ts = MAX(futures_bar_guard.last_trade_ts, excluded.last_trade_ts)
                    """,
                    (sym, int(bar_ts or 0), float(trade_ts or 0.0)),
                )
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L287): %s", exc)

    def _sync_time(self, force: bool = False) -> None:
        now = time.time()
        if not force and self._time_sync_ts > 0 and (now - self._time_sync_ts) < 600:
            return
        try:
            r = _SESSION.get(f"{FAPI_BASE}/fapi/v1/time", timeout=5)
            if r.status_code == 200:
                st = int(r.json().get("serverTime") or 0)
                if st > 0:
                    self._time_offset_ms = st - int(time.time() * 1000)
                    self._time_sync_ts = now
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L301): %s", exc)

    def _fapi_signed(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
        base: str = FAPI_BASE,
    ) -> tuple[bool, Any]:
        api_key, api_secret = _read_env_keys()
        if not api_key or not api_secret:
            return False, "BINANCE_API_KEY / BINANCE_API_SECRET not configured in .env."
        self._sync_time()
        p = dict(params or {})
        p["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
        p["recvWindow"] = 10000
        qs = urllib.parse.urlencode(p, quote_via=urllib.parse.quote)
        sig = hmac.new(api_secret.encode("utf-8"), qs.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{base}{path}?{qs}&signature={sig}"
        headers = {"X-MBX-APIKEY": api_key}
        try:
            r = _SESSION.request(method, url, headers=headers, timeout=8)
            data = r.json() if r.content else {}
            if r.status_code >= 400 or (isinstance(data, dict) and data.get("code") and int(data["code"]) < 0):
                code = data.get("code") if isinstance(data, dict) else r.status_code
                msg = data.get("msg") if isinstance(data, dict) else str(data)
                if code == -1021:
                    self._sync_time(force=True)
                return False, f"Binance [{code}]: {msg}"
            return True, data
        except Exception as e:
            return False, f"Lỗi kết nối Futures API: {e}"

    def _load_symbol_limits(self) -> None:
        now = time.time()
        if self.symbol_limits and (now - self._limits_ts) < 3600:
            return
        try:
            r = _SESSION.get(f"{FAPI_BASE}/fapi/v1/exchangeInfo", timeout=8)
            if r.status_code != 200:
                return
            wanted = set(ASSETS)
            out: dict[str, dict[str, Any]] = {}
            for s_info in r.json().get("symbols", []):
                sym = s_info.get("symbol")
                if sym in wanted:
                    fmap = {f["filterType"]: f for f in s_info.get("filters", [])}
                    lot = fmap.get("LOT_SIZE", {})
                    mn = fmap.get("MIN_NOTIONAL", {})
                    pf = fmap.get("PRICE_FILTER", {})
                    out[sym] = {
                        "status": s_info.get("status"),
                        "min_notional": float(mn.get("notional") or 5.0),
                        "step_size": float(lot.get("stepSize") or 0.01),
                        "min_qty": float(lot.get("minQty") or 0.01),
                        "tick_size": float(pf.get("tickSize") or 0.01),
                    }
            if out:
                self.symbol_limits = out
                self._limits_ts = now
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L362): %s", exc)

    def _log_order(
        self,
        symbol: str,
        side: str,
        qty: float,
        entry_price: Optional[float],
        order_id: Optional[str],
        status: str,
        reason: str = "",
        error: Optional[str] = None,
    ) -> None:
        init_futures_live_db()
        with _conn() as c:
            c.execute(
                """
                INSERT INTO futures_live_orders (ts, symbol, side, qty, entry_price, order_id, status, reason, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (time.time(), symbol, side, qty, entry_price, order_id, status, reason, error),
            )

    def sync_account(self) -> dict[str, Any]:
        """Read-only sync of Binance Futures wallet, API permissions, open positions & SL/TP orders."""
        api_key, api_secret = _read_env_keys()
        if not api_key or not api_secret:
            self.connected = False
            self.last_error = "No Binance API Key found in .env."
            return self.get_state()

        self._load_symbol_limits()
        with _LOCK:
            ok_acc, acc = self._fapi_signed("GET", "/fapi/v2/account")
            if not ok_acc or not isinstance(acc, dict):
                self.connected = False
                self.last_error = str(acc)
                return self.get_state()

            self.connected = True
            self.can_trade_futures = bool(acc.get("canTrade"))
            self.wallet_balance = round(float(acc.get("totalWalletBalance") or 0.0), 4)
            self.available_balance = round(float(acc.get("availableBalance") or 0.0), 4)
            self.unrealized_pnl = round(float(acc.get("totalUnrealizedProfit") or 0.0), 4)
            self.last_sync_ts = time.time()
            self.last_error = None

            # Check real open positions
            pos_list: list[dict[str, Any]] = []
            for p in acc.get("positions") or []:
                amt = float(p.get("positionAmt") or 0.0)
                if abs(amt) > 0:
                    entry = float(p.get("entryPrice") or 0.0)
                    upnl = float(p.get("unrealizedProfit") or 0.0)
                    lev = int(float(p.get("leverage") or 1))
                    notional = abs(amt) * entry
                    margin = notional / max(1, lev)
                    pos_list.append({
                        "symbol": p.get("symbol"),
                        "side": "LONG" if amt > 0 else "SHORT",
                        "qty": abs(amt),
                        "entry_price": entry,
                        "leverage": lev,
                        "margin_usd": round(margin, 2),
                        "notional_usd": round(notional, 2),
                        "unrealized_pnl": round(upnl, 4),
                        "unrealized_pnl_pct": round((upnl / margin * 100.0) if margin > 0 else 0.0, 1),
                    })
            self.open_positions = pos_list

            # Check API restrictions (enableFutures)
            ok_res, res = self._fapi_signed("GET", "/sapi/v1/account/apiRestrictions", base=SPOT_BASE)
            if ok_res and isinstance(res, dict):
                self.enable_futures_api = bool(res.get("enableFutures"))
                self.ip_restricted = bool(res.get("ipRestrict"))

            # Check open SL/TP/Trailing orders on Binance server (Algo Order API + regular openOrders)
            algo_list: list[dict[str, Any]] = []
            ok_ao, ao = self._fapi_signed("GET", "/fapi/v1/openAlgoOrders")
            if ok_ao and isinstance(ao, list):
                for o in ao:
                    algo_list.append({
                        "symbol": o.get("symbol"),
                        "type": o.get("orderType") or o.get("type") or o.get("algoType"),
                        "side": o.get("side"),
                        "stopPrice": o.get("triggerPrice") or o.get("activatePrice") or o.get("stopPrice"),
                        "orderId": o.get("algoId") or o.get("orderId"),
                    })
            ok_oo, oo = self._fapi_signed("GET", "/fapi/v1/openOrders")
            if ok_oo and isinstance(oo, list):
                for o in oo:
                    algo_list.append({
                        "symbol": o.get("symbol"),
                        "type": o.get("type"),
                        "side": o.get("side"),
                        "stopPrice": o.get("stopPrice") or o.get("activatePrice"),
                        "orderId": o.get("orderId"),
                    })
            self.open_algo_orders = algo_list

        return self.get_state()

    def toggle_auto(self, want: bool) -> dict[str, Any]:
        if want:
            self.sync_account()
            if not self.connected:
                return {"ok": False, "error": self.last_error or "Unable to connect to Binance Futures API."}
            if not self.enable_futures_api:
                return {
                    "ok": False,
                    "error": "API Key hiện tại CHƯA BẬT quyền 'Enable Futures' trên Binance! Hãy vào Binance → Quản lý API → Chỉnh sửa → tích ☑ Cho phép Futures (Enable Futures) rồi bấm Đồng bộ lại.",
                }
            if (self.available_balance or 0.0) < 1.0:
                return {
                    "ok": False,
                    "error": f"Ví Binance Futures hiện có ${(self.available_balance or 0.0):.2f} USDT. Hãy chuyển USDT sang ví USDⓈ-M Futures trên Binance trước khi bật tự đánh thật!",
                }
            self.stop_reason = None
            eq_now = float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0)
            cfg_now = self.get_config()
            max_lp = float(cfg_now.get("max_loss_pct") or 30.0)
            with _LOCK, _conn() as c:
                row_p = c.execute("SELECT peak_equity, session_start_balance FROM futures_live_config WHERE id=1").fetchone()
                cur_pk = float((row_p["peak_equity"] if row_p else 0.0) or 0.0)
                cur_ss = float((row_p["session_start_balance"] if row_p else 0.0) or 0.0)
                # Preserve existing SQLite peak_equity across VPS restarts; only reset peak on explicit restart AFTER a -30% breaker hit!
                if cur_pk > 0.0 and eq_now <= cur_pk * (1.0 - max_lp / 100.0):
                    new_pk = eq_now
                    new_ss = eq_now
                else:
                    new_pk = max(cur_pk, eq_now)
                    new_ss = cur_ss if cur_ss > 0.0 else eq_now
                self.session_start_balance = new_ss
                c.execute(
                    "UPDATE futures_live_config SET peak_equity=?, session_start_balance=?, updated_ts=? WHERE id=1",
                    (round(new_pk, 4), round(new_ss, 4), time.time()),
                )
            self.auto_enabled = True
        else:
            self.auto_enabled = False
        return {"ok": True, "state": self.get_state()}

    def close_position_now(self, symbol: Optional[str] = None, reason: str = "Manual close") -> dict[str, Any]:
        """Close one or all live Futures positions and cancel their leftover SL/TP orders."""
        self.sync_account()
        targets = [p for p in self.open_positions if (symbol is None or p["symbol"] == symbol)]
        for pos in targets:
            sym = pos["symbol"]
            close_side = "SELL" if pos["side"] == "LONG" else "BUY"
            lim = self.symbol_limits.get(sym) or {"step_size": 0.01}
            qty_str = _fmt_num(float(pos["qty"]), float(lim["step_size"]))
            with _LOCK:
                self._fapi_signed("DELETE", "/fapi/v1/allOpenOrders", {"symbol": sym})
                self._fapi_signed("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": sym})
                ok, data = self._fapi_signed(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": sym,
                        "side": close_side,
                        "type": "MARKET",
                        "quantity": qty_str,
                        "reduceOnly": "true",
                    },
                )
            if ok:
                self._log_order(sym, f"CLOSE_{pos['side']}", float(pos["qty"]), pos["entry_price"], str((data or {}).get("orderId") or ""), "CLOSED", reason)
            else:
                self.last_error = str(data)
                self._log_order(sym, f"CLOSE_{pos['side']}", float(pos["qty"]), pos["entry_price"], None, "ERROR", reason, str(data))
        self.sync_account()
        return {"ok": True, "state": self.get_state()}

    def emergency_stop(self) -> dict[str, Any]:
        self.auto_enabled = False
        self.stop_reason = "🛑 EMERGENCY STOP — ALL LIVE POSITIONS CLOSED!"
        return self.close_position_now(None, "Emergency stop")

    def get_config(self) -> dict[str, Any]:
        init_futures_live_db()
        with _conn() as c:
            row = c.execute("SELECT * FROM futures_live_config WHERE id = 1").fetchone()
            return dict(row) if row else {}

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        init_futures_live_db()
        cur = self.get_config()
        target_eq = max(1.0, float(payload.get("target_equity_usd", cur["target_equity_usd"])))
        max_loss_pct = max(5.0, min(95.0, float(payload.get("max_loss_pct", cur["max_loss_pct"]))))
        margin = max(1.0, float(payload.get("margin_per_trade", cur["margin_per_trade"])))
        lev = max(1, min(20, int(payload.get("leverage", cur["leverage"]))))
        tf = str(payload.get("timeframe", cur.get("timeframe", "4h"))).lower()
        if tf not in ("1h", "2h", "3h", "4h"):
            tf = "4h"
        sl_pct = max(0.20, min(10.0, float(payload.get("sl_pct", cur["sl_pct"]))))
        tp_pct = max(0.40, min(25.0, float(payload.get("tp_pct", cur["tp_pct"]))))
        trail_act = max(0.20, min(10.0, float(payload.get("trail_activate_pct", cur["trail_activate_pct"]))))
        trail_cb = max(0.10, min(5.0, float(payload.get("trail_callback_pct", cur["trail_callback_pct"]))))
        coin_vals: dict[str, int] = {}
        for sym, key in COIN_CFG_KEYS.items():
            default_v = 1 if sym in DEFAULT_ON_V72 else 0
            coin_vals[key] = 1 if bool(payload.get(key, cur.get(key, default_v))) else 0
        ap_en = 1 if bool(payload.get("autopilot_enabled", cur.get("autopilot_enabled", 1))) else 0
        set_cols = [
            "target_equity_usd=?", "max_loss_pct=?", "margin_per_trade=?", "leverage=?", "timeframe=?",
            "sl_pct=?", "tp_pct=?", "trail_activate_pct=?", "trail_callback_pct=?",
            "autopilot_enabled=?", "updated_ts=?",
        ] + [f"{k}=?" for k in coin_vals.keys()]
        vals = [
            target_eq, max_loss_pct, margin, lev, tf, sl_pct, tp_pct, trail_act, trail_cb, ap_en, time.time(),
            *coin_vals.values(),
        ]
        with _LOCK, _conn() as c:
            c.execute(f"UPDATE futures_live_config SET {', '.join(set_cols)} WHERE id = 1", vals)
        # Keep market scanner timeframe synced so Radar, Council & Live signals match the selected timeframe!
        if "timeframe" in payload:
            try:
                futures_sim.update_config({"timeframe": tf})
            except Exception as exc:
                logger.warning("Handled non-fatal error in aura.futures_live (L581): %s", exc)
        return {"ok": True, "state": self.get_state()}

    def _place_sl_guaranteed(
        self, sym: str, close_side: str, sl_px: float, tick: float
    ) -> tuple[bool, str]:
        """Place server-side STOP_MARKET with retry + Algo/Standard endpoint fallback."""
        px_str = _fmt_num(sl_px, tick)
        attempts = [
            (
                "/fapi/v1/algoOrder",
                {
                    "algoType": "CONDITIONAL",
                    "symbol": sym,
                    "side": close_side,
                    "type": "STOP_MARKET",
                    "triggerPrice": px_str,
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                },
            ),
            (
                "/fapi/v1/algoOrder",
                {
                    "algoType": "CONDITIONAL",
                    "symbol": sym,
                    "side": close_side,
                    "type": "STOP_MARKET",
                    "triggerPrice": px_str,
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                },
            ),
            (
                "/fapi/v1/order",
                {
                    "symbol": sym,
                    "side": close_side,
                    "type": "STOP_MARKET",
                    "stopPrice": px_str,
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                },
            ),
        ]
        last_err = ""
        for idx, (path, params) in enumerate(attempts):
            if idx > 0:
                time.sleep(0.35)
            ok, res = self._fapi_signed("POST", path, params)
            if ok:
                return True, ""
            last_err = str(res)
        return False, last_err

    def _place_tp_and_trail(
        self,
        sym: str,
        close_side: str,
        qty_str: str,
        tp_px: float,
        act_px: float,
        trail_cb: float,
        tick: float,
    ) -> list[str]:
        """Place server-side TP & Trailing Stop with Algo -> Standard endpoint fallback."""
        errs: list[str] = []
        tp_str = _fmt_num(tp_px, tick)
        ok_tp, res_tp = self._fapi_signed(
            "POST",
            "/fapi/v1/algoOrder",
            {
                "algoType": "CONDITIONAL",
                "symbol": sym,
                "side": close_side,
                "type": "TAKE_PROFIT_MARKET",
                "triggerPrice": tp_str,
                "closePosition": "true",
                "workingType": "MARK_PRICE",
            },
        )
        if not ok_tp:
            ok_tp2, res_tp2 = self._fapi_signed(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": sym,
                    "side": close_side,
                    "type": "TAKE_PROFIT_MARKET",
                    "stopPrice": tp_str,
                    "closePosition": "true",
                    "workingType": "MARK_PRICE",
                },
            )
            if not ok_tp2:
                errs.append(f"TP: {res_tp} / {res_tp2}")

        act_str = _fmt_num(act_px, tick)
        ok_tr, res_tr = self._fapi_signed(
            "POST",
            "/fapi/v1/algoOrder",
            {
                "algoType": "CONDITIONAL",
                "symbol": sym,
                "side": close_side,
                "type": "TRAILING_STOP_MARKET",
                "quantity": qty_str,
                "activatePrice": act_str,
                "callbackRate": f"{trail_cb:.1f}",
                "reduceOnly": "true",
                "workingType": "MARK_PRICE",
            },
        )
        if not ok_tr:
            ok_tr2, res_tr2 = self._fapi_signed(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": sym,
                    "side": close_side,
                    "type": "TRAILING_STOP_MARKET",
                    "quantity": qty_str,
                    "activationPrice": act_str,
                    "callbackRate": f"{trail_cb:.1f}",
                    "reduceOnly": "true",
                    "workingType": "MARK_PRICE",
                },
            )
            if not ok_tr2:
                errs.append(f"TRAIL: {res_tr} / {res_tr2}")
        return errs

    def _fetch_recent_realized_pnl(self, symbol: str, lookback_sec: int = 120) -> Optional[float]:
        """Fetch exact per-symbol realized PnL from Binance Futures income ledger."""
        start_ms = int((time.time() - lookback_sec) * 1000)
        ok, data = self._fapi_signed(
            "GET",
            "/fapi/v1/income",
            {"symbol": symbol, "incomeType": "REALIZED_PNL", "startTime": start_ms, "limit": 20},
        )
        if ok and isinstance(data, list) and data:
            try:
                return sum(
                    float(item.get("income") or 0.0)
                    for item in data
                    if not item.get("symbol") or item.get("symbol") == symbol
                )
            except Exception:
                return None
        return None

    def step(self) -> None:
        """Called every ~6s from dashboard loop. Only places live orders when auto_enabled == True!"""
        if not self.connected or not self.auto_enabled or not self.enable_futures_api:
            return
        cfg = self.get_config()
        live_tf = str(cfg.get("timeframe") or "4h").lower()
        htf_lbl = "1D" if live_tf == "4h" else "4H"
        # Ensure scanner timeframe stays locked to Live timeframe & has fresh snapshots
        try:
            sim_tf = str(futures_sim.get_config().get("timeframe") or "4h").lower()
            if sim_tf != live_tf:
                futures_sim.update_config({"timeframe": live_tf})
            if (time.time() - futures_sim.last_poll_ts) >= 8.0 or not futures_sim.snapshots:
                futures_sim.step(force_poll=True)
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.futures_live (L743): %s", exc)

        equity = float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0)
        # v7.2 Persistent High-Water Mark (Peak Equity) update in SQLite
        prev_peak = float(cfg.get("peak_equity") or 0.0)
        peak_eq = max(prev_peak, float(self.session_start_balance or 0.0), equity)
        if peak_eq > prev_peak + 1e-6:
            with _LOCK, _conn() as c:
                c.execute("UPDATE futures_live_config SET peak_equity=?, updated_ts=? WHERE id=1", (round(peak_eq, 4), time.time()))
        target_eq = float(cfg.get("target_equity_usd") or 120.0)
        base_bal = float(self.session_start_balance or self.wallet_balance or 0.0)
        # v7.2.1 Quant-Audited: Trailing Peak-DD circuit breaker persisted via SQLite peak_equity (immune to VPS restarts!)
        floor_eq = peak_eq * (1.0 - float(cfg.get("max_loss_pct") or 30.0) / 100.0)

        # 1. KPI Target & Trailing Peak-DD Auto-Stop
        if base_bal > 0 and equity >= target_eq:
            self.auto_enabled = False
            self.stop_reason = f"🎯 LIVE KPI TARGET REACHED ${target_eq:.2f} (Tài sản ${equity:.2f}) — CLOSED ALL & STOPPED!"
            self.close_position_now(None, f"Đạt KPI ${target_eq:.2f}")
            tg_notifier.notify_alert("LIVE", "🎯 LIVE KPI TARGET REACHED", self.stop_reason)
            return
        if peak_eq > 0 and equity <= floor_eq:
            self.auto_enabled = False
            self.stop_reason = f"🛑 CHẠM CẦU CHÌ PEAK-DD -{float(cfg.get('max_loss_pct') or 30.0):.0f}% (${floor_eq:.2f} từ Peak ${peak_eq:.2f}) — CLOSED ALL & CAPITAL LOCKED!"
            self.close_position_now(None, "Chạm cầu chì Peak-DD -30%")
            tg_notifier.notify_alert("LIVE", "🛑 CHẠM CẦU CHÌ PEAK-DD -30%", self.stop_reason)
            return

        # 1.4 Continuous Protection Watchdog: verify EVERY open position has an active server-side STOP_MARKET!
        sl_pct = float(cfg.get("sl_pct") or 3.0)
        for pos in list(self.open_positions):
            psym = pos["symbol"]
            has_sl = any(
                o.get("symbol") == psym and "STOP" in str(o.get("type") or "").upper() and "PROFIT" not in str(o.get("type") or "").upper()
                for o in self.open_algo_orders
            )
            if not has_sl:
                lim = self.symbol_limits.get(psym) or {"tick_size": 0.01, "step_size": 0.01}
                tick = float(lim["tick_size"])
                entry = float(pos["entry_price"])
                close_side = "SELL" if pos["side"] == "LONG" else "BUY"
                sl_px = _round_tick(
                    entry * (1.0 - sl_pct / 100.0) if pos["side"] == "LONG" else entry * (1.0 + sl_pct / 100.0),
                    tick,
                )
                with _LOCK:
                    ok_sl, sl_err = self._place_sl_guaranteed(psym, close_side, sl_px, tick)
                if ok_sl:
                    self._log_order(psym, f"WATCHDOG_SL_{pos['side']}", float(pos["qty"]), sl_px, None, "PROTECTED", "Watchdog tự bổ sung Stop-Loss bảo vệ")
                    self.sync_account()
                else:
                    self.last_error = f"CRITICAL: Không đặt được SL bảo vệ cho {psym} ({sl_err}) — tự đóng vị thế an toàn!"
                    self._log_order(psym, f"CRITICAL_ABORT_{pos['side']}", float(pos["qty"]), entry, None, "CRITICAL_ABORT", "Tự đóng khẩn cấp do thiếu SL", sl_err)
                    self.close_position_now(psym, "Watchdog đóng khẩn cấp (không đặt được SL)")

        # 1.5 Detect recently closed positions for Autopilot direction loss circuit breaker (exact per-symbol PnL!)
        cur_pos_map = {p["symbol"]: p["side"] for p in self.open_positions}
        if self._prev_wallet is not None and self.wallet_balance is not None:
            closed_syms = set(self._prev_positions.keys()) - set(cur_pos_map.keys())
            if closed_syms:
                fallback_delta = float(self.wallet_balance) - float(self._prev_wallet)
                for csym in closed_syms:
                    cside = self._prev_positions.get(csym, "")
                    # Enforce 4H per-symbol cooldown after any live position closes (SL/TP/Trailing)
                    close_now = time.time()
                    self._last_trade_ts[csym] = close_now
                    self._save_bar_guard(csym, self._last_signal_bar_ts.get(csym, 0), close_now)
                    if cside in ("LONG", "SHORT"):
                        rpnl = self._fetch_recent_realized_pnl(csym)
                        pnl_val = rpnl if rpnl is not None else fallback_delta
                        tg_notifier.notify_close(
                            "LIVE", csym, cside, 0.0, 0.0, float(pnl_val),
                            "Đóng vị thế trên Binance Futures (SL/TP/Trailing)",
                            equity=equity, peak=peak_eq,
                        )
                        if pnl_val < -0.05:
                            self.dir_loss_streak[cside] = self.dir_loss_streak.get(cside, 0) + 1
                            if self.dir_loss_streak[cside] >= 2:
                                # v7.2 TRUE 8-hour (2 x 4H candles) direction loss circuit breaker!
                                self.dir_pause_until[cside] = time.time() + DIR_PAUSE_SECONDS_V72
                                self.dir_loss_streak[cside] = 0
                                tg_notifier.notify_alert(
                                    "LIVE",
                                    f"CẦU CHÌ 8H KHÓA CHIỀU {cside}",
                                    f"2 lệnh thua liên tiếp chiều {cside} → tạm khóa riêng chiều {cside} trong 8 giờ.",
                                )
                        elif pnl_val > 0.05:
                            self.dir_loss_streak[cside] = 0
        self._prev_positions = cur_pos_map
        if self.wallet_balance is not None:
            self._prev_wallet = float(self.wallet_balance)

        # 1.6 Autopilot Smart Early Exit: if HTF AND Main TF Trend BOTH flip against open position, exit early!
        ap_on = int(cfg.get("autopilot_enabled", 1)) == 1
        now = time.time()
        if ap_on and self.open_positions:
            for pos in list(self.open_positions):
                psym = pos["symbol"]
                if (now - self._last_trade_ts.get(psym, 0.0)) < 300.0:
                    continue
                snap = futures_sim.snapshots.get(psym)
                if not snap or not snap.get("ok"):
                    continue
                opp = "SHORT" if pos["side"] == "LONG" else "LONG"
                if snap.get("htf_dir") == opp and snap.get("trend_dir") == opp:
                    self.close_position_now(psym, f"🤖 Autopilot xả sớm (Sóng {htf_lbl}+{live_tf.upper()} đảo sang {opp})")

        # 1.7 Clean up orphaned SL/TP/Trailing algo orders for symbols whose position already closed
        open_syms = {p["symbol"] for p in self.open_positions}
        orphan_syms = {o["symbol"] for o in self.open_algo_orders if o.get("symbol") and o["symbol"] not in open_syms}
        if orphan_syms:
            with _LOCK:
                for osym in orphan_syms:
                    self._fapi_signed("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": osym})
                    self._fapi_signed("DELETE", "/fapi/v1/allOpenOrders", {"symbol": osym})
            self.sync_account()
            open_syms = {p["symbol"] for p in self.open_positions}

        # 2. v7.2 Adaptive Drawdown Brake & Fog Radar (5 slots / Cap 3 same-dir -> 3/2 -> 2/1)
        tier_info = compute_v72_autopilot_tier(equity, peak_eq)
        if ap_on:
            tg_notifier.notify_tier_change(
                "LIVE", int(tier_info["tier"]), str(tier_info["tier_label"]),
                equity, peak_eq, float(tier_info["drawdown_pct"]),
            )
        if ap_on:
            margin = float(tier_info["dynamic_margin_usd"])
            max_open_trades = int(tier_info["max_open_trades"])
            max_same_dir = int(tier_info["max_same_dir"])
            min_body_ratio = float(tier_info["min_body_ratio"])
        else:
            margin = float(cfg.get("margin_per_trade") or 5.0)
            max_open_trades = 3
            max_same_dir = 3
            min_body_ratio = 0.0

        if len(open_syms) >= max_open_trades:
            return

        dir_counts = {
            "LONG": sum(1 for p in self.open_positions if p.get("side") == "LONG"),
            "SHORT": sum(1 for p in self.open_positions if p.get("side") == "SHORT"),
        }
        enabled_map = {
            sym: int(cfg.get(key, 1 if sym in DEFAULT_ON_V72 else 0)) == 1
            for sym, key in COIN_CFG_KEYS.items()
        }
        lev = int(cfg.get("leverage") or 5)
        tp_pct = float(cfg.get("tp_pct") or 10.0)
        trail_act = float(cfg.get("trail_activate_pct") or 2.5)
        trail_cb = max(0.1, min(5.0, float(cfg.get("trail_callback_pct") or 1.2)))

        ranked_syms = list(ASSETS)
        if ap_on:
            def _score_sym(s: str) -> float:
                sn = futures_sim.snapshots.get(s) or {}
                br = float(sn.get("body_ratio") or 0.5)
                return (
                    float(sn.get("adx14") or 0.0) * (0.5 + br)
                    + abs(float(sn.get("taker_buy_pct") or 50.0) - 50.0) * 1.5
                    + abs(float(sn.get("delta_pct") or 0.0)) * 8.0
                )
            ranked_syms.sort(key=_score_sym, reverse=True)

        for sym in ranked_syms:
            if len(open_syms) >= max_open_trades:
                break
            if not enabled_map.get(sym) or sym in open_syms:
                continue
            if (now - self._last_trade_ts.get(sym, 0.0)) < SYMBOL_COOLDOWN_SECONDS_V72:
                continue
            snap = futures_sim.snapshots.get(sym)
            if not snap or not snap.get("ok") or snap.get("signal_side") not in ("LONG", "SHORT"):
                continue
            # v7.2 Adaptive Fog Radar: block wicky stop-hunt bars during T1/T2 drawdown!
            if min_body_ratio > 0.0 and float(snap.get("body_ratio") or 0.0) < min_body_ratio:
                continue
            # Closed-bar deduplication: never enter twice on the same closed candle!
            bar_ts = int(snap.get("signal_bar_ts") or 0)
            if bar_ts > 0 and self._last_signal_bar_ts.get(sym) == bar_ts:
                continue
            side = str(snap["signal_side"])
            if dir_counts.get(side, 0) >= max_same_dir:
                continue
            if ap_on and now < self.dir_pause_until.get(side, 0.0):
                continue
            lim = self.symbol_limits.get(sym)
            if not lim:
                continue
            notional = margin * lev
            if notional < float(lim["min_notional"]):
                continue
            if (self.available_balance or 0.0) < margin:
                break

            px = float(snap["price"])
            qty = _floor_step(notional / px, float(lim["step_size"]))
            if qty < float(lim["min_qty"]) or (qty * px) < float(lim["min_notional"]):
                continue

            order_side = "BUY" if side == "LONG" else "SELL"
            close_side = "SELL" if side == "LONG" else "BUY"
            tick = float(lim["tick_size"])
            qty_str = _fmt_num(qty, float(lim["step_size"]))

            with _LOCK:
                self._fapi_signed("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"})
                self._fapi_signed("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": lev})
                ok_o, o_data = self._fapi_signed(
                    "POST",
                    "/fapi/v1/order",
                    {"symbol": sym, "side": order_side, "type": "MARKET", "quantity": qty_str},
                )
                if ok_o:
                    self._last_trade_ts[sym] = now
                    if bar_ts > 0:
                        self._last_signal_bar_ts[sym] = bar_ts
                    self._save_bar_guard(sym, bar_ts, now)
                    open_syms.add(sym)
                    dir_counts[side] = dir_counts.get(side, 0) + 1
                    oid = str((o_data or {}).get("orderId") or "")
                    avg_px = float((o_data or {}).get("avgPrice") or 0.0)
                    fill_px = avg_px if avg_px > 0 else px
                    sl_px = _round_tick(fill_px * (1.0 - sl_pct / 100.0) if side == "LONG" else fill_px * (1.0 + sl_pct / 100.0), tick)
                    tp_px = _round_tick(fill_px * (1.0 + tp_pct / 100.0) if side == "LONG" else fill_px * (1.0 - tp_pct / 100.0), tick)
                    act_px = _round_tick(fill_px * (1.0 + trail_act / 100.0) if side == "LONG" else fill_px * (1.0 - trail_act / 100.0), tick)
                    reason_tag = str(snap.get("signal_reason") or "Aura F v7.2 Live").replace("v7.1", f"v7.2 T{tier_info['tier']}")
                    self._log_order(sym, side, qty, fill_px, oid, "FILLED", reason_tag)

                    # 1) GUARANTEED SERVER-SIDE STOP-LOSS (Retry + Fallback -> Emergency Close if STILL failed!)
                    ok_sl, sl_err = self._place_sl_guaranteed(sym, close_side, sl_px, tick)
                    if not ok_sl:
                        ok_em, em_res = self._fapi_signed(
                            "POST",
                            "/fapi/v1/order",
                            {
                                "symbol": sym,
                                "side": close_side,
                                "type": "MARKET",
                                "quantity": qty_str,
                                "reduceOnly": "true",
                            },
                        )
                        open_syms.discard(sym)
                        dir_counts[side] = max(0, dir_counts.get(side, 0) - 1)
                        abort_msg = f"KHÔNG ĐẶT ĐƯỢC STOP-LOSS ({sl_err}) → ĐÃ ĐÓNG KHẨN CẤP (ok={ok_em})"
                        self.last_error = f"CRITICAL {sym}: {abort_msg}"
                        self._log_order(sym, f"CRITICAL_ABORT_{side}", qty, fill_px, oid, "CRITICAL_ABORT", abort_msg, str(em_res) if not ok_em else sl_err)
                        tg_notifier.notify_alert("LIVE", f"CRITICAL_ABORT {sym}", abort_msg)
                    else:
                        tg_notifier.notify_open(
                            "LIVE", sym, side, fill_px, margin, lev, sl_px, tp_px,
                            str(tier_info["tier_label"]), reason_tag,
                        )
                        algo_errs = self._place_tp_and_trail(sym, close_side, qty_str, tp_px, act_px, trail_cb, tick)
                        if algo_errs:
                            err_txt = " | ".join(algo_errs)
                            self.last_error = f"Cảnh báo TP/Trailing {sym} (SL đã khóa an toàn): {err_txt}"
                            self._log_order(sym, f"PROTECT_{side}", qty, fill_px, oid, "WARN", "SL OK · Lỗi phụ TP/Trailing", err_txt)
                else:
                    self.last_error = str(o_data)
                    self._log_order(sym, side, qty, px, None, "ERROR", str(snap.get("signal_reason") or ""), str(o_data))
            self.sync_account()

    def recent_orders(self, limit: int = 20) -> list[dict[str, Any]]:
        init_futures_live_db()
        with _conn() as c:
            rows = c.execute("SELECT * FROM futures_live_orders ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def get_state(self) -> dict[str, Any]:
        api_key, api_secret = _read_env_keys()
        cfg = self.get_config()
        eq = round(float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0), 4) if self.wallet_balance is not None else 0.0
        peak_eq = max(float(cfg.get("peak_equity") or 0.0), float(self.session_start_balance or 0.0), eq)
        tier_info = compute_v72_autopilot_tier(eq, peak_eq)
        floor_eq = round(peak_eq * (1.0 - float(cfg.get("max_loss_pct") or 30.0) / 100.0), 2)
        return {
            "version": "7.2.1-quant-audited",
            "configured": bool(api_key and api_secret),
            "api_key_masked": _mask_key(api_key),
            "connected": self.connected,
            "can_trade_futures": self.can_trade_futures,
            "enable_futures_api": self.enable_futures_api,
            "ip_restricted": self.ip_restricted,
            "auto_enabled": self.auto_enabled,
            "last_error": self.last_error,
            "stop_reason": self.stop_reason,
            "last_sync_ts": self.last_sync_ts,
            "wallet_balance": self.wallet_balance,
            "available_balance": self.available_balance,
            "unrealized_pnl": self.unrealized_pnl,
            "equity": eq if self.wallet_balance is not None else None,
            "peak_equity": round(peak_eq, 4) if self.wallet_balance is not None else None,
            "floor_equity_usd": floor_eq if self.wallet_balance is not None else None,
            "open_positions": self.open_positions,
            "open_algo_orders": self.open_algo_orders,
            "symbol_limits": self.symbol_limits,
            "config": cfg,
            "autopilot_status": {
                "enabled": int(cfg.get("autopilot_enabled", 1)) == 1,
                **tier_info,
                "paused_long_min": max(0, int((self.dir_pause_until.get("LONG", 0.0) - time.time()) / 60)),
                "paused_short_min": max(0, int((self.dir_pause_until.get("SHORT", 0.0) - time.time()) / 60)),
            },
            "orders": self.recent_orders(20),
        }


futures_live = AuraFLiveEngine()
