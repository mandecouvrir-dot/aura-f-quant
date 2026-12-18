"""Aura F Live — Real Binance USDT-M Futures Execution Engine (Swing 1H / 2H / 3H).

Uses the existing Binance API key/secret from `.env` (shared with Aura Prediction).
Safety features:
  - Always starts with `auto_enabled = False`.
  - Verifies `enableFutures` API permission before allowing live orders.
  - Uses exact Binance exchangeInfo limits (minNotional, stepSize, tickSize) for all 7 coins:
    BTCUSDT ($50), ETHUSDT ($20), BNBUSDT ($5), SOLUSDT ($5), XRPUSDT ($5), DOGEUSDT ($5), ADAUSDT ($5).
  - Immediately places server-side STOP_MARKET (SL), TAKE_PROFIT_MARKET (TP), and
    TRAILING_STOP_MARKET orders directly on Binance servers so trades remain 100% protected
    even if the laptop sleeps, shuts down, or loses internet!
  - Enforces KPI Target Auto-Stop and Max Drawdown % Auto-Stop.
"""
from __future__ import annotations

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

from bot.binance_bridge import _mask_key, _read_env_keys
from bot.futures_sim import ASSETS, futures_sim

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"
FAPI_BASE = "https://fapi.binance.com"
SPOT_BASE = "https://api.binance.com"

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "Aura-F-Live/1.0"})
_LOCK = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def init_futures_live_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS futures_live_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                target_equity_usd REAL NOT NULL DEFAULT 42.0,
                max_loss_pct REAL NOT NULL DEFAULT 25.0,
                margin_per_trade REAL NOT NULL DEFAULT 5.0,
                leverage INTEGER NOT NULL DEFAULT 5,
                timeframe TEXT NOT NULL DEFAULT '1h',
                sl_pct REAL NOT NULL DEFAULT 1.50,
                tp_pct REAL NOT NULL DEFAULT 4.00,
                trail_activate_pct REAL NOT NULL DEFAULT 1.20,
                trail_callback_pct REAL NOT NULL DEFAULT 0.60,
                btc_enabled INTEGER NOT NULL DEFAULT 0,
                eth_enabled INTEGER NOT NULL DEFAULT 0,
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
                updated_ts REAL NOT NULL
            )
            """
        )
        existing_cols = {r[1] for r in c.execute("PRAGMA table_info(futures_live_config)").fetchall()}
        for col, ddl in (
            ("near_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("sui_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("link_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("avax_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("uni_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("autopilot_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in existing_cols:
                c.execute(f"ALTER TABLE futures_live_config ADD COLUMN {col} {ddl}")
        row = c.execute("SELECT id FROM futures_live_config WHERE id = 1").fetchone()
        if row is None:
            c.execute(
                """
                INSERT INTO futures_live_config
                    (id, target_equity_usd, max_loss_pct, margin_per_trade, leverage, timeframe,
                     sl_pct, tp_pct, trail_activate_pct, trail_callback_pct,
                     btc_enabled, eth_enabled, bnb_enabled, sol_enabled, xrp_enabled, doge_enabled, ada_enabled, updated_ts)
                VALUES (1, 42.0, 25.0, 5.0, 5, '1h', 1.50, 1.50, 1.20, 0.60, 0, 0, 1, 1, 1, 1, 1, ?)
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
        self.open_positions: list[dict[str, Any]] = []
        self.open_algo_orders: list[dict[str, Any]] = []
        self.symbol_limits: dict[str, dict[str, Any]] = {}
        self._time_offset_ms: int = 0
        self._time_sync_ts: float = 0.0
        self._limits_ts: float = 0.0
        self._last_trade_ts: dict[str, float] = {}
        self._prev_positions: dict[str, str] = {}
        self._prev_wallet: Optional[float] = None
        self.dir_loss_streak: dict[str, int] = {"LONG": 0, "SHORT": 0}
        self.dir_pause_until: dict[str, float] = {"LONG": 0.0, "SHORT": 0.0}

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
        except Exception:
            pass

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
            return False, f"Futures API connection error: {e}"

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
        except Exception:
            pass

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
                    "error": "API Key does not have 'Enable Futures' permission! Go to Binance → API Management → Edit → check Enable Futures, then Sync Wallet.",
                }
            if (self.available_balance or 0.0) < 1.0:
                return {
                    "ok": False,
                    "error": f"Binance Futures wallet has ${(self.available_balance or 0.0):.2f} USDT. Transfer USDT to USDⓈ-M Futures wallet before enabling Live Auto.",
                }
            self.stop_reason = None
            self.session_start_balance = float(self.wallet_balance or 0.0)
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
        btc_en = 1 if bool(payload.get("btc_enabled", cur.get("btc_enabled", 0))) else 0
        eth_en = 1 if bool(payload.get("eth_enabled", cur.get("eth_enabled", 0))) else 0
        bnb_en = 1 if bool(payload.get("bnb_enabled", cur.get("bnb_enabled", 1))) else 0
        sol_en = 1 if bool(payload.get("sol_enabled", cur.get("sol_enabled", 1))) else 0
        xrp_en = 1 if bool(payload.get("xrp_enabled", cur.get("xrp_enabled", 1))) else 0
        doge_en = 1 if bool(payload.get("doge_enabled", cur.get("doge_enabled", 1))) else 0
        ada_en = 1 if bool(payload.get("ada_enabled", cur.get("ada_enabled", 1))) else 0
        near_en = 1 if bool(payload.get("near_enabled", cur.get("near_enabled", 1))) else 0
        sui_en = 1 if bool(payload.get("sui_enabled", cur.get("sui_enabled", 1))) else 0
        link_en = 1 if bool(payload.get("link_enabled", cur.get("link_enabled", 1))) else 0
        avax_en = 1 if bool(payload.get("avax_enabled", cur.get("avax_enabled", 1))) else 0
        uni_en = 1 if bool(payload.get("uni_enabled", cur.get("uni_enabled", 1))) else 0
        ap_en = 1 if bool(payload.get("autopilot_enabled", cur.get("autopilot_enabled", 0))) else 0
        with _LOCK, _conn() as c:
            c.execute(
                """
                UPDATE futures_live_config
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
        # Keep market scanner timeframe synced so Radar, Council & Live signals match the selected timeframe!
        if "timeframe" in payload:
            try:
                futures_sim.update_config({"timeframe": tf})
            except Exception:
                pass
        return {"ok": True, "state": self.get_state()}

    def step(self) -> None:
        """Called every ~5s from dashboard loop. Only places live orders when auto_enabled == True!"""
        if not self.connected or not self.auto_enabled or not self.enable_futures_api:
            return
        cfg = self.get_config()
        equity = float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0)
        target_eq = float(cfg.get("target_equity_usd") or 120.0)
        base_bal = float(self.session_start_balance or self.wallet_balance or 0.0)
        floor_eq = base_bal * (1.0 - float(cfg.get("max_loss_pct") or 25.0) / 100.0)

        # 1. KPI Target & Max Drawdown Auto-Stop
        if base_bal > 0 and equity >= target_eq:
            self.auto_enabled = False
            self.stop_reason = f"🎯 LIVE KPI TARGET REACHED ${target_eq:.2f} (Equity ${equity:.2f}) — CLOSED ALL & STOPPED!"
            self.close_position_now(None, f"KPI target ${target_eq:.2f}")
            return
        if base_bal > 0 and equity <= floor_eq:
            self.auto_enabled = False
            self.stop_reason = f"🛑 MAX DRAWDOWN FLOOR HIT (${floor_eq:.2f}) — CLOSED ALL & CAPITAL LOCKED!"
            self.close_position_now(None, "Max drawdown floor reached")
            return

        # 1.5 Detect recently closed positions for Autopilot direction loss circuit breaker
        cur_pos_map = {p["symbol"]: p["side"] for p in self.open_positions}
        if self._prev_wallet is not None and self.wallet_balance is not None:
            closed_syms = set(self._prev_positions.keys()) - set(cur_pos_map.keys())
            if closed_syms:
                bal_delta = float(self.wallet_balance) - float(self._prev_wallet)
                for csym in closed_syms:
                    cside = self._prev_positions.get(csym, "")
                    if cside in ("LONG", "SHORT"):
                        if bal_delta < -0.05:
                            self.dir_loss_streak[cside] = self.dir_loss_streak.get(cside, 0) + 1
                            if self.dir_loss_streak[cside] >= 2:
                                self.dir_pause_until[cside] = time.time() + 5400.0
                                self.dir_loss_streak[cside] = 0
                        elif bal_delta > 0.05:
                            self.dir_loss_streak[cside] = 0
        self._prev_positions = cur_pos_map
        if self.wallet_balance is not None:
            self._prev_wallet = float(self.wallet_balance)

        # 1.6 Autopilot Smart Early Exit: if 4H HTF AND 1H Trend BOTH flip against open position, exit early!
        ap_on = int(cfg.get("autopilot_enabled", 0)) == 1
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
                    self.close_position_now(psym, f"🤖 Autopilot early exit (HTF + Main TF flipped to {opp})")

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

        # 2. Respect Max 3 Open Positions
        if len(open_syms) >= 3:
            return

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
        margin = max(2.0, round(equity * 0.15, 2)) if ap_on else float(cfg.get("margin_per_trade") or 4.0)
        lev = int(cfg.get("leverage") or 5)
        sl_pct = float(cfg.get("sl_pct") or 1.5)
        tp_pct = float(cfg.get("tp_pct") or 4.0)
        trail_act = float(cfg.get("trail_activate_pct") or 1.2)
        trail_cb = max(0.1, min(5.0, float(cfg.get("trail_callback_pct") or 0.6)))

        ranked_syms = list(ASSETS)
        if ap_on:
            def _score_sym(s: str) -> float:
                sn = futures_sim.snapshots.get(s) or {}
                return float(sn.get("adx14") or 0.0) + abs(float(sn.get("taker_buy_pct") or 50.0) - 50.0) * 1.5 + abs(float(sn.get("delta_pct") or 0.0)) * 10.0
            ranked_syms.sort(key=_score_sym, reverse=True)

        for sym in ranked_syms:
            if len(open_syms) >= 3:
                break
            if not enabled_map.get(sym) or sym in open_syms:
                continue
            if (now - self._last_trade_ts.get(sym, 0.0)) < 900.0:
                continue
            snap = futures_sim.snapshots.get(sym)
            if not snap or not snap.get("ok") or snap.get("signal_side") not in ("LONG", "SHORT"):
                continue
            side = str(snap["signal_side"])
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
            sl_px = _round_tick(px * (1.0 - sl_pct / 100.0) if side == "LONG" else px * (1.0 + sl_pct / 100.0), tick)
            tp_px = _round_tick(px * (1.0 + tp_pct / 100.0) if side == "LONG" else px * (1.0 - tp_pct / 100.0), tick)
            act_px = _round_tick(px * (1.0 + trail_act / 100.0) if side == "LONG" else px * (1.0 - trail_act / 100.0), tick)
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
                    open_syms.add(sym)
                    oid = str((o_data or {}).get("orderId") or "")
                    avg_px = float((o_data or {}).get("avgPrice") or 0.0)
                    fill_px = avg_px if avg_px > 0 else px
                    sl_px = _round_tick(fill_px * (1.0 - sl_pct / 100.0) if side == "LONG" else fill_px * (1.0 + sl_pct / 100.0), tick)
                    tp_px = _round_tick(fill_px * (1.0 + tp_pct / 100.0) if side == "LONG" else fill_px * (1.0 - tp_pct / 100.0), tick)
                    act_px = _round_tick(fill_px * (1.0 + trail_act / 100.0) if side == "LONG" else fill_px * (1.0 - trail_act / 100.0), tick)
                    self._log_order(sym, side, qty, fill_px, oid, "FILLED", str(snap.get("signal_reason") or "Aura F Live"))
                    # Place SERVER-SIDE SL, TP & Trailing Stop via Binance Futures Algo Order API!
                    algo_errs: list[str] = []
                    ok_sl, res_sl = self._fapi_signed(
                        "POST",
                        "/fapi/v1/algoOrder",
                        {
                            "algoType": "CONDITIONAL",
                            "symbol": sym,
                            "side": close_side,
                            "type": "STOP_MARKET",
                            "triggerPrice": _fmt_num(sl_px, tick),
                            "closePosition": "true",
                            "workingType": "MARK_PRICE",
                        },
                    )
                    if not ok_sl:
                        algo_errs.append(f"SL: {res_sl}")
                    ok_tp, res_tp = self._fapi_signed(
                        "POST",
                        "/fapi/v1/algoOrder",
                        {
                            "algoType": "CONDITIONAL",
                            "symbol": sym,
                            "side": close_side,
                            "type": "TAKE_PROFIT_MARKET",
                            "triggerPrice": _fmt_num(tp_px, tick),
                            "closePosition": "true",
                            "workingType": "MARK_PRICE",
                        },
                    )
                    if not ok_tp:
                        algo_errs.append(f"TP: {res_tp}")
                    ok_tr, res_tr = self._fapi_signed(
                        "POST",
                        "/fapi/v1/algoOrder",
                        {
                            "algoType": "CONDITIONAL",
                            "symbol": sym,
                            "side": close_side,
                            "type": "TRAILING_STOP_MARKET",
                            "quantity": qty_str,
                            "activatePrice": _fmt_num(act_px, tick),
                            "callbackRate": f"{trail_cb:.1f}",
                            "reduceOnly": "true",
                            "workingType": "MARK_PRICE",
                        },
                    )
                    if not ok_tr:
                        algo_errs.append(f"TRAIL: {res_tr}")
                    if algo_errs:
                        err_txt = " | ".join(algo_errs)
                        self.last_error = f"Cảnh báo lệnh bảo vệ {sym}: {err_txt}"
                        self._log_order(sym, f"PROTECT_{side}", qty, fill_px, oid, "WARN", "Lỗi đặt SL/TP/Trailing", err_txt)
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
        return {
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
            "equity": round(float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0), 4) if self.wallet_balance is not None else None,
            "open_positions": self.open_positions,
            "open_algo_orders": self.open_algo_orders,
            "symbol_limits": self.symbol_limits,
            "config": self.get_config(),
            "autopilot_status": {
                "enabled": int(self.get_config().get("autopilot_enabled", 0)) == 1,
                "dynamic_margin_usd": max(2.0, round((float(self.wallet_balance or 0.0) + float(self.unrealized_pnl or 0.0)) * 0.15, 2)),
                "paused_long_min": max(0, int((self.dir_pause_until.get("LONG", 0.0) - time.time()) / 60)),
                "paused_short_min": max(0, int((self.dir_pause_until.get("SHORT", 0.0) - time.time()) / 60)),
            },
            "orders": self.recent_orders(20),
        }


futures_live = AuraFLiveEngine()
