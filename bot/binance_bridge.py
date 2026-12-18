"""Binance Prediction Trading & USDT-M Futures API Bridge for Aura v3 (Guarded Auto-Execution).

Supports 3 modes:
  1. `prediction` (default): Binance Wallet Prediction Trading (`https://api.binance.com/sapi/v1/w3w/wallet/prediction/...`)
     - Requires API key with `Enable Prediction Trading` + Prediction SAS enabled in Binance App
     - Syncs Prediction wallet address, payment-option USDT balances (CeDeFi / SPOT / FUNDING),
       portfolio PnL, and live BTC Up or Down 5m market odds + tokenIds
     - Executes 5m UP/DOWN orders via `get-quote` + `place-order-bundle`
  2. `futures_testnet`: Binance Futures Testnet (`https://testnet.binancefuture.com`)
  3. `futures_live`: Binance Live USDT-M Futures (`https://fapi.binance.com`)

Security & Risk Guardrails:
  - Stores API Key & Secret strictly in local `.env` (never exposed back to UI)
  - Auto-syncs Binance server time offset to eliminate `-1021` clock-drift errors
  - Master auto-trade switch ALWAYS defaults to OFF on startup
  - Enforces Balance Floor, Daily Max Loss, Run Mode (`until_stop` / `target`), & Emergency Stop
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode

import requests

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
DB_PATH = ROOT / "trades.db"

SPOT_LIVE_BASE = "https://api.binance.com"
TESTNET_BASE = "https://testnet.binancefuture.com"
LIVE_BASE = "https://fapi.binance.com"

_LOCK = threading.Lock()
_SESSION = requests.Session()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_binance_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS binance_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                use_testnet INTEGER NOT NULL DEFAULT 0,
                symbol TEXT NOT NULL DEFAULT 'BTCUSDT',
                margin_usd REAL NOT NULL DEFAULT 1.0,
                leverage INTEGER NOT NULL DEFAULT 3,
                sl_pct REAL NOT NULL DEFAULT 0.40,
                tp_pct REAL NOT NULL DEFAULT 0.65,
                max_daily_loss_usd REAL NOT NULL DEFAULT 2.00,
                daily_profit_target_usd REAL NOT NULL DEFAULT 3.00,
                updated_ts REAL NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS binance_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                env TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                qty REAL NOT NULL,
                entry_price REAL,
                order_id TEXT,
                status TEXT NOT NULL,
                reason TEXT DEFAULT '',
                error TEXT
            )
            """
        )
        if c.execute("SELECT id FROM binance_config WHERE id = 1").fetchone() is None:
            c.execute(
                "INSERT INTO binance_config (id, updated_ts) VALUES (1, ?)",
                (time.time(),),
            )
        cols = {r["name"] for r in c.execute("PRAGMA table_info(binance_config)").fetchall()}
        for col, ctype in [
            ("run_mode", "TEXT NOT NULL DEFAULT 'until_stop'"),
            ("min_balance_floor_usd", "REAL NOT NULL DEFAULT 5.0"),
            ("use_balance_floor", "INTEGER NOT NULL DEFAULT 0"),
            ("max_consec_losses", "INTEGER NOT NULL DEFAULT 3"),
            ("account_mode", "TEXT NOT NULL DEFAULT 'prediction'"),
            ("early_tp_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("early_tp_pct", "REAL NOT NULL DEFAULT 50.0"),
            ("skip_london_session", "INTEGER NOT NULL DEFAULT 1"),
            ("use_loss_cooldown", "INTEGER NOT NULL DEFAULT 0"),
            ("btc_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("eth_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("eth_margin_usd", "REAL NOT NULL DEFAULT 1.0"),
        ]:
            if col not in cols:
                c.execute(f"ALTER TABLE binance_config ADD COLUMN {col} {ctype}")


def _read_env_keys() -> tuple[str, str]:
    api_key = os.environ.get("BINANCE_API_KEY", "").strip()
    api_secret = os.environ.get("BINANCE_API_SECRET", "").strip()
    if (not api_key or not api_secret) and ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "BINANCE_API_KEY" and not api_key:
                api_key = v
            elif k == "BINANCE_API_SECRET" and not api_secret:
                api_secret = v
    return api_key, api_secret


def save_api_keys(api_key: str, api_secret: str) -> dict[str, Any]:
    """Persist Binance API key & secret into local .env and process env."""
    k = api_key.strip()
    s = api_secret.strip()
    if not k or not s:
        return {"ok": False, "error": "API Key và API Secret không được để trống."}

    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()

    def _upsert(rows: list[str], key: str, val: str) -> list[str]:
        out = []
        found = False
        for row in rows:
            if row.strip().startswith(f"{key}="):
                out.append(f"{key}={val}")
                found = True
            else:
                out.append(row)
        if not found:
            out.append(f"{key}={val}")
        return out

    lines = _upsert(lines, "BINANCE_API_KEY", k)
    lines = _upsert(lines, "BINANCE_API_SECRET", s)
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")

    os.environ["BINANCE_API_KEY"] = k
    os.environ["BINANCE_API_SECRET"] = s
    return {"ok": True}


def _mask_key(k: str) -> str:
    if not k:
        return ""
    if len(k) <= 10:
        return "*" * len(k)
    return f"{k[:5]}...{k[-4:]}"


class BinanceBridge:
    def __init__(self) -> None:
        init_binance_db()
        # Master auto-trade switch ALWAYS defaults to OFF on startup for safety!
        self.auto_enabled: bool = False
        self.last_sync_ts: float = 0.0
        self.connected: bool = False
        self.last_error: Optional[str] = None
        self.wallet_balance: Optional[float] = None
        self.available_balance: Optional[float] = None
        self.unrealized_pnl: float = 0.0
        self.daily_realized_pnl: float = 0.0
        self.open_position: Optional[dict[str, Any]] = None
        self.open_window_ts: Optional[int] = None
        self.last_traded_window_ts: Optional[int] = None
        self.locked_reason: Optional[str] = None

        # Server time offset sync (ms) to prevent -1021 clock drift errors
        self._time_offset_ms: int = 0
        self._time_sync_ts: float = 0.0

        # Binance Prediction Trading specific state
        self.prediction_wallet: Optional[dict[str, Any]] = None
        self.prediction_balances: list[dict[str, Any]] = []
        self.prediction_portfolio: Optional[dict[str, Any]] = None
        self.prediction_market: Optional[dict[str, Any]] = None
        self._pred_market_ts: float = 0.0
        self.active_prediction_pos: Optional[dict[str, Any]] = None
        self._last_sell_quote_ts: float = 0.0
        self._last_skip_quote_ts: float = 0.0
        self._logged_skip_win_ts: Optional[int] = None
        self._recent_prices: list[tuple[float, float]] = []
        self.real_cooldown_reason: Optional[str] = None
        self.cooldown_reset_ts: float = 0.0

        # Aura v5: Parallel ETH 5M Prediction state
        self.eth_prediction_market: Optional[dict[str, Any]] = None
        self._eth_pred_market_ts: float = 0.0
        self.eth_active_pos: Optional[dict[str, Any]] = None
        self.eth_last_traded_window_ts: Optional[int] = None
        self._eth_last_sell_quote_ts: float = 0.0
        self._eth_last_skip_quote_ts: float = 0.0
        self._eth_logged_skip_win_ts: Optional[int] = None
        self._eth_recent_prices: list[tuple[float, float]] = []

    def get_config(self) -> dict[str, Any]:
        init_binance_db()
        with _conn() as c:
            r = c.execute("SELECT * FROM binance_config WHERE id = 1").fetchone()
            d = dict(r)
            if not d.get("account_mode"):
                d["account_mode"] = "prediction"
            return d

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        init_binance_db()
        cur = self.get_config()

        account_mode = str(payload.get("account_mode") or cur.get("account_mode") or "prediction").strip().lower()
        if account_mode not in ("prediction", "futures_testnet", "futures_live"):
            # Fallback if caller only passed use_testnet
            if "use_testnet" in payload:
                account_mode = "futures_testnet" if payload["use_testnet"] else "futures_live"
            else:
                account_mode = "prediction"

        use_testnet = 1 if account_mode == "futures_testnet" else 0
        symbol = str(payload.get("symbol") or cur["symbol"]).upper().strip()
        if symbol not in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
            symbol = "BTCUSDT"
        margin_usd = round(max(1.0, min(10_000.0, float(payload.get("margin_usd", cur["margin_usd"])))), 2)
        leverage = max(1, min(10, int(payload.get("leverage", cur["leverage"]))))
        sl_pct = round(max(0.10, min(5.0, float(payload.get("sl_pct", cur["sl_pct"])))), 2)
        tp_pct = round(max(0.10, min(10.0, float(payload.get("tp_pct", cur["tp_pct"])))), 2)
        max_loss = round(max(0.50, min(5000.0, float(payload.get("max_daily_loss_usd", cur["max_daily_loss_usd"])))), 2)
        daily_tp = round(max(0.50, min(5000.0, float(payload.get("daily_profit_target_usd", cur["daily_profit_target_usd"])))), 2)
        run_mode = "target" if payload.get("run_mode", cur.get("run_mode", "until_stop")) == "target" else "until_stop"
        floor_usd = round(max(0.0, min(100_000.0, float(payload.get("min_balance_floor_usd", cur.get("min_balance_floor_usd", 5.0))))), 2)
        use_floor = 1 if payload.get("use_balance_floor", cur.get("use_balance_floor", 0)) else 0
        early_tp_enabled = 1 if payload.get("early_tp_enabled", cur.get("early_tp_enabled", 0)) else 0
        early_tp_pct = round(max(5.0, min(1000.0, float(payload.get("early_tp_pct", cur.get("early_tp_pct", 50.0))))), 1)
        skip_london = 1 if payload.get("skip_london_session", cur.get("skip_london_session", 1)) else 0
        use_cooldown = 1 if payload.get("use_loss_cooldown", cur.get("use_loss_cooldown", 0)) else 0
        btc_enabled = 1 if payload.get("btc_enabled", cur.get("btc_enabled", 1)) else 0
        eth_enabled = 1 if payload.get("eth_enabled", cur.get("eth_enabled", 0)) else 0
        eth_margin_usd = round(max(1.0, min(10_000.0, float(payload.get("eth_margin_usd", cur.get("eth_margin_usd", 1.0))))), 2)
        max_consec = max(1, min(20, int(payload.get("max_consec_losses", cur.get("max_consec_losses", 3)))))

        with _conn() as c:
            c.execute(
                """
                UPDATE binance_config
                SET use_testnet=?, account_mode=?, symbol=?, margin_usd=?, leverage=?, sl_pct=?, tp_pct=?,
                    max_daily_loss_usd=?, daily_profit_target_usd=?,
                    run_mode=?, min_balance_floor_usd=?, use_balance_floor=?,
                    early_tp_enabled=?, early_tp_pct=?, skip_london_session=?, use_loss_cooldown=?,
                    btc_enabled=?, eth_enabled=?, eth_margin_usd=?, max_consec_losses=?, updated_ts=?
                WHERE id = 1
                """,
                (use_testnet, account_mode, symbol, margin_usd, leverage, sl_pct, tp_pct, max_loss, daily_tp, run_mode, floor_usd, use_floor, early_tp_enabled, early_tp_pct, skip_london, use_cooldown, btc_enabled, eth_enabled, eth_margin_usd, max_consec, time.time()),
            )

        if account_mode != cur.get("account_mode"):
            self.auto_enabled = False
            self.connected = False
            self.last_error = None
            self.open_position = None
            self._time_sync_ts = 0.0
        return {"ok": True, "config": self.get_config()}

    def _base_url(self, cfg: dict[str, Any]) -> str:
        mode = cfg.get("account_mode") or "prediction"
        if mode == "prediction":
            return SPOT_LIVE_BASE
        return TESTNET_BASE if mode == "futures_testnet" else LIVE_BASE

    def _sync_time_offset(self, base: str, force: bool = False) -> None:
        now = time.time()
        if not force and self._time_sync_ts > 0 and (now - self._time_sync_ts) < 600:
            return
        try:
            time_path = "/api/v3/time" if "api.binance.com" in base else "/fapi/v1/time"
            r = _SESSION.get(f"{base}{time_path}", timeout=5)
            if r.status_code == 200:
                st = int(r.json().get("serverTime") or 0)
                if st > 0:
                    self._time_offset_ms = st - int(time.time() * 1000)
                    self._time_sync_ts = now
        except Exception:
            pass

    def _signed_request(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
        cfg: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        _retry_time: bool = True,
    ) -> tuple[bool, Any]:
        api_key, api_secret = _read_env_keys()
        if not api_key or not api_secret:
            return False, "Chưa nhập Binance API Key & Secret."

        cfg = cfg or self.get_config()
        base = self._base_url(cfg)
        self._sync_time_offset(base)

        q = dict(params or {})
        q["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
        q["recvWindow"] = 10000
        query_str = urlencode(q, quote_via=quote)
        sig = hmac.new(api_secret.encode("utf-8"), query_str.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{base}{path}?{query_str}&signature={sig}"
        headers = {"X-MBX-APIKEY": api_key}

        try:
            if json_body is not None:
                headers["Content-Type"] = "application/json"
                r = _SESSION.request(method, url, headers=headers, json=json_body, timeout=8)
            else:
                r = _SESSION.request(method, url, headers=headers, timeout=8)
            data = r.json()
            if r.status_code != 200:
                code = data.get("code", r.status_code)
                msg = data.get("msg", str(data))
                # Auto-resync time offset once on -1021
                if code == -1021 and _retry_time:
                    self._sync_time_offset(base, force=True)
                    return self._signed_request(method, path, params=params, cfg=cfg, json_body=json_body, _retry_time=False)
                return False, f"Binance [{code}]: {msg}"
            return True, data
        except Exception as e:
            return False, f"Lỗi kết nối Binance: {e}"

    def _sync_prediction(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Sync live Binance Prediction Trading wallet, payment options, portfolio & BTC 5m market."""
        ok_w, w_data = self._signed_request("GET", "/sapi/v1/w3w/wallet/prediction/wallet/list", cfg=cfg)
        if not ok_w:
            self.connected = False
            self.last_error = str(w_data)
            return self.get_state()

        wallets = w_data.get("wallets") or []
        wallet = wallets[0] if wallets else None
        self.prediction_wallet = wallet

        ok_b, b_data = self._signed_request("GET", "/sapi/v1/w3w/wallet/prediction/balance/payment-options", cfg=cfg)
        if ok_b and isinstance(b_data, dict):
            items = b_data.get("items") or []
            self.prediction_balances = items
            total_avail = 0.0
            for it in items:
                if it.get("enabled"):
                    try:
                        total_avail += float(it.get("availableBalanceDisplay") or 0.0)
                    except Exception:
                        pass
            self.available_balance = round(total_avail, 4)
        else:
            self.available_balance = 0.0

        # Query portfolio for walletAddress to get active positions & PnL
        if wallet and wallet.get("walletAddress"):
            wa = wallet["walletAddress"]
            ok_p, p_data = self._signed_request(
                "GET",
                "/sapi/v1/w3w/wallet/prediction/pnl/portfolio",
                {"walletAddress": wa},
                cfg=cfg,
            )
            if ok_p and isinstance(p_data, dict):
                positions = p_data.get("positions") or []
                # Only count truly open (unresolved) positions; ignore tiny resolved dust shares
                open_val = 0.0
                open_cnt = 0
                for pos in positions:
                    if not pos.get("isResolved"):
                        sh = float(pos.get("currentShares") or 0.0)
                        px = float(pos.get("currentPrice") or 0.0)
                        val = sh * px
                        if val >= 0.01:
                            open_val += val
                            open_cnt += 1
                            # Sync exact filled shares_wei into active_prediction_pos (prevents -9000 exceeded shares on SELL!)
                            tid = str(pos.get("tokenId") or "")
                            if self.active_prediction_pos and str(self.active_prediction_pos.get("token_id")) == tid:
                                # Cap synced shares at Aura's own bought shares so manual adds on same tokenId
                                # NEVER get absorbed or mistaken for fake profit!
                                port_wei = int(sh * (10 ** 18))
                                max_wei = int(self.active_prediction_pos.get("aura_max_shares_wei") or port_wei)
                                safe_wei = min(port_wei, max_wei) if max_wei > 0 else port_wei
                                self.active_prediction_pos["shares"] = round(safe_wei / (10 ** 18), 6)
                                self.active_prediction_pos["shares_wei"] = str(safe_wei)
                                if port_wei <= max_wei:
                                    self.active_prediction_pos["entry_price"] = round(float(pos.get("avgPrice") or self.active_prediction_pos.get("entry_price") or 0.0), 4)
                                self.active_prediction_pos["shares_synced"] = True
                            elif self.eth_active_pos and str(self.eth_active_pos.get("token_id")) == tid:
                                port_wei = int(sh * (10 ** 18))
                                max_wei = int(self.eth_active_pos.get("aura_max_shares_wei") or port_wei)
                                safe_wei = min(port_wei, max_wei) if max_wei > 0 else port_wei
                                self.eth_active_pos["shares"] = round(safe_wei / (10 ** 18), 6)
                                self.eth_active_pos["shares_wei"] = str(safe_wei)
                                if port_wei <= max_wei:
                                    self.eth_active_pos["entry_price"] = round(float(pos.get("avgPrice") or self.eth_active_pos.get("entry_price") or 0.0), 4)
                                self.eth_active_pos["shares_synced"] = True
                            elif not self.active_prediction_pos and val >= 0.05 and self.prediction_market:
                                # ONLY recover if:
                                # 1) prediction_market IS the current live 5m candle AND tokenId matches, AND
                                # 2) AURA ITSELF placed a FILLED BUY order in this exact 5m window!
                                # NEVER hijack or auto-sell positions that the user placed manually on Binance App!
                                now_i = int(time.time())
                                cur_w = now_i - (now_i % 300)
                                expected_s = f"btc-updown-5m-{cur_w}"
                                up_tid = str(self.prediction_market.get("up_token_id") or "")
                                dn_tid = str(self.prediction_market.get("down_token_id") or "")
                                if self.prediction_market.get("slug") == expected_s and tid and tid in (up_tid, dn_tid):
                                    side_match = "UP" if tid == up_tid else "DOWN"
                                    aura_opened_this_win = False
                                    try:
                                        with _conn() as c_chk:
                                            row_chk = c_chk.execute(
                                                "SELECT id FROM binance_orders WHERE env='PREDICTION' AND status='FILLED' AND side=? AND ts>=? AND ts<? LIMIT 1",
                                                (side_match, cur_w, cur_w + 300),
                                            ).fetchone()
                                            aura_opened_this_win = row_chk is not None
                                    except Exception:
                                        aura_opened_this_win = False
                                    if aura_opened_this_win:
                                        self.active_prediction_pos = {
                                            "token_id": tid,
                                            "side": side_match,
                                            "stake_usd": round(float(pos.get("buyAmtUsd") or val), 4),
                                            "shares_wei": str(int(sh * (10 ** 18))),
                                            "shares": round(sh, 6),
                                            "entry_price": round(float(pos.get("avgPrice") or px), 4),
                                            "current_value_usd": round(val, 4),
                                            "current_pnl_usd": round(float(pos.get("unrealizedPnl") or 0.0), 4),
                                            "window_ts": cur_w,
                                            "chain_id": str(pos.get("chainId") or "56"),
                                            "slippage_bps": 1000,
                                            "fee_rate_bps": 200,
                                            "shares_synced": True,
                                        }
                unr_pnl = float(p_data.get("totalUnrealizedPnl") or 0.0)
                real_pnl = float(p_data.get("totalRealizedPnl") or 0.0)
                self.unrealized_pnl = round(unr_pnl, 4)
                self.daily_realized_pnl = round(real_pnl, 4)
                self.wallet_balance = round((self.available_balance or 0.0) + open_val, 4)
                self.prediction_portfolio = {
                    "active_positions": open_cnt,
                    "total_current_value": round(open_val, 4),
                    "total_realized_pnl": round(real_pnl, 4),
                    "total_unrealized_pnl": round(unr_pnl, 4),
                    "total_pnl": round(float(p_data.get("totalPnl") or 0.0), 4),
                }
            else:
                self.wallet_balance = self.available_balance
        else:
            self.wallet_balance = self.available_balance

        # Refresh live BTC Up or Down 5m market immediately on candle rollover (or every 15s)
        now = time.time()
        cur_w_now = int(now) - (int(now) % 300)
        expected_slug_now = f"btc-updown-5m-{cur_w_now}"
        mkt_stale = (
            self.prediction_market is None
            or self.prediction_market.get("slug") != expected_slug_now
            or (now - self._pred_market_ts) >= 15.0
        )
        if mkt_stale:
            ok_m, m_data = self._signed_request(
                "GET",
                "/sapi/v1/w3w/wallet/prediction/market/search",
                {"query": expected_slug_now},
                cfg=cfg,
            )
            if not (ok_m and isinstance(m_data, list) and m_data):
                ok_m, m_data = self._signed_request(
                    "GET",
                    "/sapi/v1/w3w/wallet/prediction/market/search",
                    {"query": "btc-updown-5m"},
                    cfg=cfg,
                )
            if ok_m and isinstance(m_data, list):
                for item in m_data:
                    slug = str(item.get("slug") or "")
                    if slug == expected_slug_now or slug.startswith("btc-updown-5m-"):
                        mkts = item.get("markets") or []
                        if mkts:
                            m0 = mkts[0]
                            outs = m0.get("outcomes") or []
                            up_o = next((o for o in outs if str(o.get("name", "")).lower() == "up"), None)
                            dn_o = next((o for o in outs if str(o.get("name", "")).lower() == "down"), None)
                            self.prediction_market = {
                                "slug": slug,
                                "question": item.get("question") or m0.get("question"),
                                "chainId": str(item.get("chainId") or "56"),
                                "feeRateBps": int(item.get("feeRateBps") or 200),
                                "slippageBps": int(item.get("slippageBps") or 1000),
                                "up_price": float(up_o["price"]) if up_o and up_o.get("price") else None,
                                "up_token_id": up_o.get("tokenId") if up_o else None,
                                "down_price": float(dn_o["price"]) if dn_o and dn_o.get("price") else None,
                                "down_token_id": dn_o.get("tokenId") if dn_o else None,
                            }
                            self._pred_market_ts = now
                            if slug == expected_slug_now:
                                break

        # Clear any active_prediction_pos whose tokenId no longer matches the CURRENT 5m candle
        if self.active_prediction_pos and self.prediction_market and self.prediction_market.get("slug") == expected_slug_now:
            cur_tids = (
                str(self.prediction_market.get("up_token_id") or ""),
                str(self.prediction_market.get("down_token_id") or ""),
            )
            if str(self.active_prediction_pos.get("token_id") or "") not in cur_tids:
                self.active_prediction_pos = None

        # Aura v5: Refresh live ETH Up or Down 5m market when eth_enabled is ON
        if int(cfg.get("eth_enabled") or 0) == 1:
            expected_eth_slug = f"eth-updown-5m-{cur_w_now}"
            eth_stale = (
                self.eth_prediction_market is None
                or self.eth_prediction_market.get("slug") != expected_eth_slug
                or (now - self._eth_pred_market_ts) >= 15.0
            )
            if eth_stale:
                ok_em, em_data = self._signed_request(
                    "GET",
                    "/sapi/v1/w3w/wallet/prediction/market/search",
                    {"query": expected_eth_slug},
                    cfg=cfg,
                )
                if not (ok_em and isinstance(em_data, list) and em_data):
                    ok_em, em_data = self._signed_request(
                        "GET",
                        "/sapi/v1/w3w/wallet/prediction/market/search",
                        {"query": "eth-updown-5m"},
                        cfg=cfg,
                    )
                if ok_em and isinstance(em_data, list):
                    for item in em_data:
                        slug = str(item.get("slug") or "")
                        if slug == expected_eth_slug or slug.startswith("eth-updown-5m-"):
                            mkts = item.get("markets") or []
                            if mkts:
                                m0 = mkts[0]
                                outs = m0.get("outcomes") or []
                                up_o = next((o for o in outs if str(o.get("name", "")).lower() == "up"), None)
                                dn_o = next((o for o in outs if str(o.get("name", "")).lower() == "down"), None)
                                self.eth_prediction_market = {
                                    "slug": slug,
                                    "question": item.get("question") or m0.get("question"),
                                    "chainId": str(item.get("chainId") or "56"),
                                    "feeRateBps": int(item.get("feeRateBps") or 200),
                                    "slippageBps": int(item.get("slippageBps") or 1000),
                                    "up_price": float(up_o["price"]) if up_o and up_o.get("price") else None,
                                    "up_token_id": up_o.get("tokenId") if up_o else None,
                                    "down_price": float(dn_o["price"]) if dn_o and dn_o.get("price") else None,
                                    "down_token_id": dn_o.get("tokenId") if dn_o else None,
                                }
                                self._eth_pred_market_ts = now
                                if slug == expected_eth_slug:
                                    break
            if self.eth_active_pos and self.eth_prediction_market and self.eth_prediction_market.get("slug") == expected_eth_slug:
                eth_tids = (
                    str(self.eth_prediction_market.get("up_token_id") or ""),
                    str(self.eth_prediction_market.get("down_token_id") or ""),
                )
                if str(self.eth_active_pos.get("token_id") or "") not in eth_tids:
                    self.eth_active_pos = None

        self.open_position = None
        self.connected = True
        self.last_error = None
        self.last_sync_ts = time.time()
        self._check_circuit_breakers(cfg)
        return self.get_state()

    def _check_circuit_breakers(self, cfg: dict[str, Any]) -> None:
        self.locked_reason = None
        use_floor = int(cfg.get("use_balance_floor") or 0) == 1
        floor_usd = float(cfg.get("min_balance_floor_usd") or 0.0)
        if use_floor and self.wallet_balance is not None and floor_usd > 0 and self.wallet_balance <= floor_usd:
            self.locked_reason = f"Ví chạm mức bảo toàn tối thiểu (${self.wallet_balance:.2f} ≤ ${floor_usd:.2f})"
            self.auto_enabled = False
        elif cfg.get("account_mode") != "prediction" and self.daily_realized_pnl <= -float(cfg["max_daily_loss_usd"]):
            self.locked_reason = f"Đạt giới hạn cắt lỗ ngày (${self.daily_realized_pnl:.2f})"
            self.auto_enabled = False
        elif cfg.get("account_mode") != "prediction" and cfg.get("run_mode", "until_stop") == "target" and self.daily_realized_pnl >= float(cfg["daily_profit_target_usd"]):
            self.locked_reason = f"Đạt mục tiêu chốt lời ngày (+${self.daily_realized_pnl:.2f})"
            self.auto_enabled = False

    def sync_account(self) -> dict[str, Any]:
        """Fetch live balance, open position, and PnL according to active account_mode."""
        api_key, api_secret = _read_env_keys()
        if not api_key or not api_secret:
            self.connected = False
            self.last_error = None
            return self.get_state()

        cfg = self.get_config()
        if cfg.get("account_mode", "prediction") == "prediction":
            return self._sync_prediction(cfg)

        sym = cfg["symbol"]
        ok_bal, bal_data = self._signed_request("GET", "/fapi/v2/balance", cfg=cfg)
        if not ok_bal:
            self.connected = False
            self.last_error = str(bal_data)
            return self.get_state()

        usdt = next((x for x in bal_data if x.get("asset") == "USDT"), None)
        if usdt:
            self.wallet_balance = round(float(usdt.get("balance") or 0.0), 4)
            self.available_balance = round(float(usdt.get("availableBalance") or 0.0), 4)
            self.unrealized_pnl = round(float(usdt.get("crossUnPnl") or 0.0), 4)

        ok_pos, pos_data = self._signed_request("GET", "/fapi/v2/positionRisk", {"symbol": sym}, cfg=cfg)
        if ok_pos and isinstance(pos_data, list):
            active = None
            for p in pos_data:
                amt = float(p.get("positionAmt") or 0.0)
                if abs(amt) > 0:
                    active = {
                        "symbol": p.get("symbol"),
                        "side": "LONG" if amt > 0 else "SHORT",
                        "qty": abs(amt),
                        "entry_price": float(p.get("entryPrice") or 0.0),
                        "mark_price": float(p.get("markPrice") or 0.0),
                        "unrealized_pnl": round(float(p.get("unRealizedProfit") or 0.0), 4),
                        "leverage": int(float(p.get("leverage") or cfg["leverage"])),
                    }
                    break
            self.open_position = active

        start_ms = int((time.time() - 86400) * 1000)
        ok_inc, inc_data = self._signed_request(
            "GET",
            "/fapi/v1/income",
            {"symbol": sym, "incomeType": "REALIZED_PNL", "startTime": start_ms, "limit": 100},
            cfg=cfg,
        )
        if ok_inc and isinstance(inc_data, list):
            self.daily_realized_pnl = round(sum(float(x.get("income") or 0.0) for x in inc_data), 4)

        self.connected = True
        self.last_error = None
        self.last_sync_ts = time.time()
        self._check_circuit_breakers(cfg)
        return self.get_state()

    def _log_order(
        self,
        env: str,
        symbol: str,
        side: str,
        qty: float,
        entry_price: Optional[float],
        order_id: Optional[str],
        status: str,
        reason: str = "",
        error: Optional[str] = None,
    ) -> None:
        with _conn() as c:
            c.execute(
                """
                INSERT INTO binance_orders (ts, env, symbol, side, qty, entry_price, order_id, status, reason, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (time.time(), env, symbol, side, qty, entry_price, order_id, status, reason, error),
            )

    def _sell_prediction_position(
        self,
        cfg: dict[str, Any],
        reason: str,
        pre_quote: Optional[dict[str, Any]] = None,
        asset: str = "BTC",
    ) -> dict[str, Any]:
        """Sell the active BTC or ETH Prediction position immediately via get-quote + place-order-bundle (SELL)."""
        is_eth = asset.upper() == "ETH"
        pos = self.eth_active_pos if is_eth else self.active_prediction_pos
        sym_lbl = "ETH-5M" if is_eth else "BTC-5M"
        wallet = self.prediction_wallet
        if not pos or not wallet:
            return {"ok": True, "message": f"Không có vị thế Prediction {sym_lbl} đang mở."}

        # Use 99.5% of actual filled shares_wei to avoid -9000 rounding dust rejection
        sell_wei = str(int(int(pos["shares_wei"]) * 995 // 1000))
        q_data = pre_quote
        if not q_data or not q_data.get("quoteId"):
            quote_params: dict[str, Any] = {
                "walletAddress": wallet["walletAddress"],
                "tokenId": str(pos["token_id"]),
                "side": "SELL",
                "amountIn": sell_wei,
                "orderType": "MARKET",
                "slippageBps": int(pos.get("slippage_bps") or 1000),
                "chainId": str(pos.get("chain_id") or "56"),
                "feeRateBps": int(pos.get("fee_rate_bps") or 200),
                "fundingSource": "MPC",
            }
            ok_q, q_res = self._signed_request(
                "POST",
                "/sapi/v1/w3w/wallet/prediction/trade/get-quote",
                params=quote_params,
                cfg=cfg,
            )
            if not ok_q or not isinstance(q_res, dict) or not q_res.get("quoteId"):
                return {"ok": False, "error": f"Lỗi báo giá bán Prediction {sym_lbl}: {q_res}"}
            q_data = q_res

        order_params: dict[str, Any] = {
            "walletAddress": wallet["walletAddress"],
            "walletId": wallet["walletId"],
            "quoteId": q_data["quoteId"],
            "timeInForce": "FOK",
            "orderType": "MARKET",
            "slippageBps": int(pos.get("slippage_bps") or 1000),
            "fundingSource": "MPC",
            "accountType": "SPOT",
        }
        ok_o, o_data = self._signed_request(
            "POST",
            "/sapi/v1/w3w/wallet/prediction/trade/place-order-bundle",
            params=order_params,
            cfg=cfg,
        )
        est_recv = round(int(q_data.get("amountOut") or 0) / (10 ** 18), 4)
        if ok_o:
            oid = str((o_data or {}).get("orderId") or (o_data or {}).get("bundleId") or q_data["quoteId"])
            self._log_order(
                "PREDICTION", sym_lbl, f"SELL_TP_{pos['side']}", est_recv,
                float(q_data.get("averagePrice") or 0.0), oid, "CLOSED", reason,
            )
            if is_eth:
                self.eth_active_pos = None
            else:
                self.active_prediction_pos = None
            self.sync_account()
            return {"ok": True, "received_usd": est_recv, "order": o_data}
        self._log_order(
            "PREDICTION", sym_lbl, f"SELL_TP_{pos['side']}", est_recv,
            float(q_data.get("averagePrice") or 0.0), None, "ERROR", reason, str(o_data),
        )
        return {"ok": False, "error": str(o_data)}

    def close_position_now(self, reason: str = "Đóng thủ công / Hết nến 5m") -> dict[str, Any]:
        """Close any open Prediction (BTC & ETH) or Futures position immediately."""
        with _LOCK:
            cfg = self.get_config()
            if cfg.get("account_mode") == "prediction":
                results = []
                if self.active_prediction_pos:
                    results.append(self._sell_prediction_position(cfg, reason, asset="BTC"))
                if self.eth_active_pos:
                    results.append(self._sell_prediction_position(cfg, reason, asset="ETH"))
                if results:
                    return {"ok": True, "results": results}
                return {"ok": True, "message": "Không có vị thế Prediction đang mở (hoặc tự chốt khi hết nến 5m)."}
            if not self.open_position:
                self.sync_account()
            pos = self.open_position
            if not pos:
                return {"ok": True, "message": "Không có vị thế nào đang mở."}

            close_side = "SELL" if pos["side"] == "LONG" else "BUY"
            env_lbl = "TESTNET" if cfg.get("account_mode") == "futures_testnet" else "LIVE"
            ok, data = self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": pos["symbol"],
                    "side": close_side,
                    "type": "MARKET",
                    "quantity": f"{pos['qty']}",
                    "reduceOnly": "true",
                },
                cfg=cfg,
            )
            if ok:
                self._log_order(
                    env_lbl, pos["symbol"], f"CLOSE_{pos['side']}", pos["qty"],
                    pos["mark_price"], str(data.get("orderId") or ""), "CLOSED", reason,
                )
                self.open_position = None
                self.open_window_ts = None
                self.sync_account()
                return {"ok": True, "order": data}
            self._log_order(
                env_lbl, pos["symbol"], f"CLOSE_{pos['side']}", pos["qty"],
                pos["mark_price"], None, "ERROR", reason, str(data),
            )
            return {"ok": False, "error": str(data)}

    def emergency_stop(self) -> dict[str, Any]:
        """Immediately disable auto-trading and close any open position."""
        self.auto_enabled = False
        res = self.close_position_now("DỪNG KHẨN CẤP")
        return {"ok": True, "close_result": res, "state": self.get_state()}

    def _pick_prediction_funding(self, stake_usd: float) -> tuple[Optional[str], Optional[str]]:
        """Choose fundingSource ('MPC'/'CEX') & optional accountType ('SPOT'/'FUNDING') with enough balance."""
        bal_map: dict[str, float] = {}
        for it in self.prediction_balances:
            if it.get("enabled"):
                try:
                    bal_map[str(it.get("accountType") or "")] = float(it.get("availableBalanceDisplay") or 0.0)
                except Exception:
                    pass
        if bal_map.get("CeDeFi", 0.0) >= stake_usd:
            return "MPC", None
        if bal_map.get("SPOT", 0.0) >= stake_usd:
            return "CEX", "SPOT"
        if bal_map.get("FUNDING", 0.0) >= stake_usd:
            return "CEX", "FUNDING"
        return None, None

    def dismiss_cooldown_now(self) -> dict[str, Any]:
        """Dismiss current 15m loss cooldown once; will re-trigger if 2 NEW real trades lose consecutively."""
        self.cooldown_reset_ts = time.time()
        self.real_cooldown_reason = None
        return {"ok": True, "state": self.get_state()}

    def _settled_candle_dir(self, asset: str, win_ts: int) -> Optional[str]:
        """Return actual settled 5m candle direction ('UP' or 'DOWN') for BTC-5M or ETH-5M (cached)."""
        cache = getattr(self, "_kline_outcome_cache", None)
        if cache is None:
            cache = {}
            self._kline_outcome_cache = cache
        key = (asset, int(win_ts))
        if key in cache:
            return cache[key]
        pair = "ETHUSDT" if asset == "ETH-5M" else "BTCUSDT"
        try:
            r = _SESSION.get(
                f"{SPOT_LIVE_BASE}/api/v3/klines",
                params={"symbol": pair, "interval": "5m", "startTime": int(win_ts) * 1000, "limit": 1},
                timeout=4,
            )
            if r.status_code == 200:
                kl = r.json()
                if isinstance(kl, list) and kl and int(kl[0][0] // 1000) == int(win_ts):
                    actual = "UP" if float(kl[0][4]) >= float(kl[0][1]) else "DOWN"
                    cache[key] = actual
                    if len(cache) > 200:
                        for old_k in list(cache.keys())[:100]:
                            cache.pop(old_k, None)
                    return actual
        except Exception:
            pass
        return None

    def _check_real_loss_cooldown(self, now: float, asset: str = "BTC-5M") -> Optional[str]:
        """Independent per-asset real-money 2-loss streak cooldown (15 minutes).
        - BTC-5M and ETH-5M are tracked SEPARATELY: 1 loss on BTC + 1 loss on ETH = only 1 loss each!
        - If BTC loses 2 in a row -> only BTC pauses 15m; ETH keeps trading normally (and vice versa).
        - Counts ONLY real FILLED BUY orders for `asset` AFTER cooldown_reset_ts.
        - Any profitable Early TP / 35s Endgame SELL (received >= stake) counts as a REAL WIN!
        """
        try:
            with _conn() as c:
                buys = c.execute(
                    """
                    SELECT id, ts, side, qty FROM binance_orders
                    WHERE env='PREDICTION' AND symbol = ? AND status='FILLED'
                      AND side IN ('UP', 'DOWN') AND ts >= ?
                    ORDER BY id DESC LIMIT 4
                    """,
                    (asset, self.cooldown_reset_ts),
                ).fetchall()
                if len(buys) < 2:
                    return None
                outcomes: list[tuple[str, float]] = []
                for b in buys:
                    b_ts = float(b["ts"])
                    b_win = int(b_ts) - (int(b_ts) % 300)
                    settle_ts = float(b_win + 300)
                    stake = float(b["qty"] or 1.0)
                    # Check if Aura sold early for a profit in this same 5m window for THIS asset -> REAL WIN!
                    sp = c.execute(
                        """
                        SELECT qty FROM binance_orders
                        WHERE env='PREDICTION' AND symbol = ? AND status='CLOSED' AND side LIKE 'SELL_TP%'
                          AND ts >= ? AND ts <= ?
                        ORDER BY id DESC LIMIT 1
                        """,
                        (asset, b_win, b_win + 310),
                    ).fetchone()
                    if sp is not None and float(sp["qty"] or 0.0) >= stake:
                        outcomes.append(("WIN", settle_ts))
                        continue
                    # Otherwise check settled 5m candle outcome (only if candle already closed)
                    if now < settle_ts:
                        continue
                    actual = self._settled_candle_dir(asset, b_win)
                    if actual in ("UP", "DOWN"):
                        outcomes.append(("WIN" if actual == str(b["side"]) else "LOSS", settle_ts))
                if len(outcomes) >= 2 and outcomes[0][0] == "LOSS" and outcomes[1][0] == "LOSS":
                    rem = 900.0 - (now - outcomes[0][1])
                    if rem > 0:
                        mins = int(rem // 60) + 1
                        return f"Cầu chì {asset}: tạm nghỉ ~{mins}p sau 2 lệnh {asset} thua liên tiếp"
        except Exception:
            return None
        return None

    def _step_prediction_trade(
        self,
        *,
        cfg: dict[str, Any],
        price: float,
        open_5m: float,
        cur_win_ts: int,
        t_rem: float,
        signal_side: Optional[str],
        signal_reason: str,
    ) -> None:
        now = time.time()
        # Keep rolling 25s BTC price history to detect choppy last-20s whipsaws
        if price > 0:
            self._recent_prices.append((now, price))
            cutoff = now - 25.0
            self._recent_prices = [(ts, px) for ts, px in self._recent_prices if ts >= cutoff]

        # 1. Monitor active Prediction position for Early Take-Profit + 20s Endgame Protection
        if self.active_prediction_pos:
            pos = self.active_prediction_pos
            # Clear expired 5m window position
            if cur_win_ts > int(pos.get("window_ts") or 0):
                self.active_prediction_pos = None
            else:
                early_on = int(cfg.get("early_tp_enabled") or 0) == 1
                in_endgame = 12.0 <= t_rem <= 35.0
                poll_interval = 1.5 if in_endgame else 3.0
                if early_on and (now - self._last_sell_quote_ts) >= poll_interval and self.prediction_wallet:
                    self._last_sell_quote_ts = now
                    with _LOCK:
                        sell_wei = str(int(int(pos["shares_wei"]) * 995 // 1000))
                        q_params = {
                            "walletAddress": self.prediction_wallet["walletAddress"],
                            "tokenId": str(pos["token_id"]),
                            "side": "SELL",
                            "amountIn": sell_wei,
                            "orderType": "MARKET",
                            "slippageBps": int(pos.get("slippage_bps") or 1000),
                            "chainId": str(pos.get("chain_id") or "56"),
                            "feeRateBps": int(pos.get("fee_rate_bps") or 200),
                            "fundingSource": "MPC",
                        }
                        ok_q, q_data = self._signed_request(
                            "POST",
                            "/sapi/v1/w3w/wallet/prediction/trade/get-quote",
                            params=q_params,
                            cfg=cfg,
                        )
                        if ok_q and isinstance(q_data, dict) and q_data.get("amountOut"):
                            net_recv = int(q_data["amountOut"]) / (10 ** 18)
                            stake = float(pos["stake_usd"])
                            pos["current_value_usd"] = round(net_recv, 4)
                            pos["current_pnl_usd"] = round(net_recv - stake, 4)
                            target_usd = stake * (1.0 + float(cfg.get("early_tp_pct") or 50.0) / 100.0)
                            if net_recv >= target_usd:
                                self._sell_prediction_position(
                                    cfg,
                                    f"Chốt lời sớm ngay: ${stake:.2f} → ${net_recv:.2f} (+{((net_recv / stake) - 1) * 100:.1f}%)",
                                    pre_quote=q_data,
                                )
                                return

                            # Endgame 20s-to-5s Volatility Protection:
                            # If BTC is hovering close to open_5m (<= 0.065%) OR whipping >= 0.05% in last 20s
                            # AND trade is currently in >= +25% profit, liquidate immediately to avoid last-second flip!
                            if in_endgame and net_recv >= stake * 1.25 and open_5m > 0 and price > 0:
                                dist_pct = abs(price - open_5m) / open_5m * 100.0
                                recent_pxs = [px for _, px in self._recent_prices]
                                swing_pct = ((max(recent_pxs) - min(recent_pxs)) / open_5m * 100.0) if len(recent_pxs) >= 2 else 0.0
                                near_strike = dist_pct <= 0.065
                                volatile_near = dist_pct <= 0.10 and swing_pct >= 0.05
                                if near_strike or volatile_near:
                                    self._sell_prediction_position(
                                        cfg,
                                        f"Chốt lời {int(t_rem)}s cuối (biến động sát mốc ±{dist_pct:.3f}%): ${stake:.2f} → ${net_recv:.2f} (+{((net_recv / stake) - 1) * 100:.1f}%)",
                                        pre_quote=q_data,
                                    )
                                    return
                return

        if not self.auto_enabled or self.locked_reason:
            return
        if int(cfg.get("btc_enabled", 1)) != 1:
            return
        # Aura v4 Guard: Auto-skip UK/London session (13:00-18:59 local VN time, proven 31% WR trap)
        if int(cfg.get("skip_london_session") or 0) == 1:
            cur_hr = time.localtime().tm_hour
            if 13 <= cur_hr <= 18:
                return
        # Aura v5 Guard: Independent BTC-5M real-money 2-loss cooldown (never blocks ETH-5M!)
        if int(cfg.get("use_loss_cooldown") or 0) == 1:
            btc_cd = self._check_real_loss_cooldown(time.time(), "BTC-5M")
            if btc_cd:
                return
        if signal_side not in ("UP", "DOWN"):
            return
        if self.last_traded_window_ts == cur_win_ts:
            return
        # Throttle re-checking quote to every 8s when waiting for price to pull back into [$0.38, $0.62]
        if (time.time() - self._last_skip_quote_ts) < 8.0:
            return

        with _LOCK:
            stake_usd = float(cfg["margin_usd"])
            wallet = self.prediction_wallet
            expected_slug = f"btc-updown-5m-{cur_win_ts}"
            mkt = self.prediction_market
            if not mkt or mkt.get("slug") != expected_slug:
                # Force-fetch the exact active 5m candle market so Aura never buys a stale window
                ok_m, m_data = self._signed_request(
                    "GET",
                    "/sapi/v1/w3w/wallet/prediction/market/search",
                    {"query": expected_slug},
                    cfg=cfg,
                )
                if ok_m and isinstance(m_data, list):
                    for item in m_data:
                        if str(item.get("slug") or "") == expected_slug:
                            mkts = item.get("markets") or []
                            if mkts:
                                m0 = mkts[0]
                                outs = m0.get("outcomes") or []
                                up_o = next((o for o in outs if str(o.get("name", "")).lower() == "up"), None)
                                dn_o = next((o for o in outs if str(o.get("name", "")).lower() == "down"), None)
                                mkt = {
                                    "slug": expected_slug,
                                    "question": item.get("question") or m0.get("question"),
                                    "chainId": str(item.get("chainId") or "56"),
                                    "feeRateBps": int(item.get("feeRateBps") or 200),
                                    "slippageBps": int(item.get("slippageBps") or 1000),
                                    "up_price": float(up_o["price"]) if up_o and up_o.get("price") else None,
                                    "up_token_id": up_o.get("tokenId") if up_o else None,
                                    "down_price": float(dn_o["price"]) if dn_o and dn_o.get("price") else None,
                                    "down_token_id": dn_o.get("tokenId") if dn_o else None,
                                }
                                self.prediction_market = mkt
                                self._pred_market_ts = time.time()
                                break
            if not wallet or not wallet.get("walletAddress") or not wallet.get("walletId"):
                self.last_error = "Không tìm thấy ví Prediction. Hãy kiểm tra lại trên Binance App."
                return
            if not mkt or mkt.get("slug") != expected_slug:
                self.last_error = f"Chưa thấy phiên Binance Prediction khớp nến hiện tại ({expected_slug})."
                return

            funding_source, account_type = self._pick_prediction_funding(stake_usd)
            if not funding_source:
                self.last_error = f"Số dư khả dụng (${self.available_balance or 0:.2f}) nhỏ hơn mức cược (${stake_usd:.2f}). Hãy nạp USDT vào Ví Spot/Funding/Dự Đoán."
                return

            token_id = mkt.get("up_token_id") if signal_side == "UP" else mkt.get("down_token_id")
            est_px = mkt.get("up_price") if signal_side == "UP" else mkt.get("down_price")
            if not token_id:
                return

            amount_wei = str(int(round(stake_usd * (10 ** 18))))
            quote_params: dict[str, Any] = {
                "walletAddress": wallet["walletAddress"],
                "tokenId": str(token_id),
                "side": "BUY",
                "amountIn": amount_wei,
                "orderType": "MARKET",
                "slippageBps": int(mkt.get("slippageBps") or 1000),
                "chainId": str(mkt.get("chainId") or "56"),
                "feeRateBps": int(mkt.get("feeRateBps") or 200),
                "fundingSource": funding_source,
            }
            ok_q, q_data = self._signed_request(
                "POST",
                "/sapi/v1/w3w/wallet/prediction/trade/get-quote",
                params=quote_params,
                cfg=cfg,
            )
            if not ok_q or not isinstance(q_data, dict) or not q_data.get("quoteId"):
                self.last_error = f"Lỗi lấy báo giá Prediction: {q_data}"
                self._log_order("PREDICTION", "BTC-5M", signal_side, stake_usd, est_px, None, "ERROR", signal_reason, str(q_data))
                return

            # Aura v4 Guard: verify Binance Prediction's OWN live quote price is in the sweet spot [$0.38, $0.62]
            # Do NOT lock out the entire 5m window on a brief spike — re-check every 8s during 30s-120s!
            quote_avg_px = float(q_data.get("averagePrice") or est_px or 0.0)
            min_pred_px = 0.38
            max_pred_px = 0.62
            if quote_avg_px < min_pred_px or quote_avg_px > max_pred_px:
                self._last_skip_quote_ts = now
                if quote_avg_px < min_pred_px:
                    skip_msg = f"Chờ hồi giá (tránh bắt dao rơi ${quote_avg_px:.2f} < ${min_pred_px:.2f})"
                else:
                    skip_msg = f"Chờ hồi giá (tránh mua hớ ${quote_avg_px:.2f} > ${max_pred_px:.2f})"
                self.last_error = skip_msg
                if self._logged_skip_win_ts != cur_win_ts:
                    self._logged_skip_win_ts = cur_win_ts
                    self._log_order("PREDICTION", "BTC-5M", signal_side, stake_usd, quote_avg_px, None, "SKIPPED", skip_msg)
                return

            order_params: dict[str, Any] = {
                "walletAddress": wallet["walletAddress"],
                "walletId": wallet["walletId"],
                "quoteId": q_data["quoteId"],
                "timeInForce": "FOK",
                "orderType": "MARKET",
                "slippageBps": int(mkt.get("slippageBps") or 1000),
                "fundingSource": funding_source,
                "accountType": account_type or "SPOT",
            }

            ok_o, o_data = self._signed_request(
                "POST",
                "/sapi/v1/w3w/wallet/prediction/trade/place-order-bundle",
                params=order_params,
                cfg=cfg,
            )
            if ok_o:
                self.last_traded_window_ts = cur_win_ts
                oid = str((o_data or {}).get("orderId") or (o_data or {}).get("bundleId") or q_data["quoteId"])
                shares_wei = str(q_data.get("amountOut") or "0")
                avg_px = float(q_data.get("averagePrice") or est_px or 0.0)
                if int(shares_wei) > 0:
                    self.active_prediction_pos = {
                        "token_id": str(token_id),
                        "side": signal_side,
                        "stake_usd": stake_usd,
                        "shares_wei": shares_wei,
                        "aura_max_shares_wei": shares_wei,
                        "shares": round(int(shares_wei) / (10 ** 18), 4),
                        "entry_price": avg_px,
                        "current_value_usd": stake_usd,
                        "current_pnl_usd": 0.0,
                        "window_ts": cur_win_ts,
                        "chain_id": str(mkt.get("chainId") or "56"),
                        "slippage_bps": int(mkt.get("slippageBps") or 1000),
                        "fee_rate_bps": int(mkt.get("feeRateBps") or 200),
                    }
                self._log_order("PREDICTION", "BTC-5M", signal_side, stake_usd, avg_px, oid, "FILLED", signal_reason)
                self.sync_account()
            else:
                self.last_error = f"Lỗi đặt lệnh Prediction: {o_data}"
                self._log_order("PREDICTION", "BTC-5M", signal_side, stake_usd, est_px, None, "ERROR", signal_reason, str(o_data))

    def step_eth_prediction_trade(
        self,
        *,
        price: float,
        open_5m: float,
        cur_win_ts: int,
        t_rem: float,
        signal_side: Optional[str],
        signal_reason: str,
    ) -> None:
        """Aura v5 Direction B: Parallel ETH 5M Prediction trading with identical Aura v4 safety rules."""
        if not self.connected:
            return
        cfg = self.get_config()
        if cfg.get("account_mode", "prediction") != "prediction":
            return

        now = time.time()
        if price > 0:
            self._eth_recent_prices.append((now, price))
            cutoff = now - 25.0
            self._eth_recent_prices = [(ts, px) for ts, px in self._eth_recent_prices if ts >= cutoff]

        # 1. Monitor active ETH Prediction position for Early TP (+80%) & Endgame 35s-12s (+25%)
        if self.eth_active_pos:
            pos = self.eth_active_pos
            if cur_win_ts > int(pos.get("window_ts") or 0):
                self.eth_active_pos = None
            else:
                early_on = int(cfg.get("early_tp_enabled") or 0) == 1
                in_endgame = 12.0 <= t_rem <= 35.0
                poll_interval = 1.5 if in_endgame else 3.0
                if early_on and (now - self._eth_last_sell_quote_ts) >= poll_interval and self.prediction_wallet:
                    self._eth_last_sell_quote_ts = now
                    with _LOCK:
                        sell_wei = str(int(int(pos["shares_wei"]) * 995 // 1000))
                        q_params = {
                            "walletAddress": self.prediction_wallet["walletAddress"],
                            "tokenId": str(pos["token_id"]),
                            "side": "SELL",
                            "amountIn": sell_wei,
                            "orderType": "MARKET",
                            "slippageBps": int(pos.get("slippage_bps") or 1000),
                            "chainId": str(pos.get("chain_id") or "56"),
                            "feeRateBps": int(pos.get("fee_rate_bps") or 200),
                            "fundingSource": "MPC",
                        }
                        ok_q, q_data = self._signed_request(
                            "POST",
                            "/sapi/v1/w3w/wallet/prediction/trade/get-quote",
                            params=q_params,
                            cfg=cfg,
                        )
                        if ok_q and isinstance(q_data, dict) and q_data.get("amountOut"):
                            net_recv = int(q_data["amountOut"]) / (10 ** 18)
                            stake = float(pos["stake_usd"])
                            pos["current_value_usd"] = round(net_recv, 4)
                            pos["current_pnl_usd"] = round(net_recv - stake, 4)
                            target_usd = stake * (1.0 + float(cfg.get("early_tp_pct") or 50.0) / 100.0)
                            if net_recv >= target_usd:
                                self._sell_prediction_position(
                                    cfg,
                                    f"[ETH] Chốt lời sớm ngay: ${stake:.2f} → ${net_recv:.2f} (+{((net_recv / stake) - 1) * 100:.1f}%)",
                                    pre_quote=q_data,
                                    asset="ETH",
                                )
                                return

                            if in_endgame and net_recv >= stake * 1.25 and open_5m > 0 and price > 0:
                                dist_pct = abs(price - open_5m) / open_5m * 100.0
                                recent_pxs = [px for _, px in self._eth_recent_prices]
                                swing_pct = ((max(recent_pxs) - min(recent_pxs)) / open_5m * 100.0) if len(recent_pxs) >= 2 else 0.0
                                near_strike = dist_pct <= 0.065
                                volatile_near = dist_pct <= 0.10 and swing_pct >= 0.05
                                if near_strike or volatile_near:
                                    self._sell_prediction_position(
                                        cfg,
                                        f"[ETH] Chốt lời {int(t_rem)}s cuối (biến động sát mốc ±{dist_pct:.3f}%): ${stake:.2f} → ${net_recv:.2f} (+{((net_recv / stake) - 1) * 100:.1f}%)",
                                        pre_quote=q_data,
                                        asset="ETH",
                                    )
                                    return
                return

        if not self.auto_enabled or self.locked_reason:
            return
        if int(cfg.get("eth_enabled") or 0) != 1:
            return
        if int(cfg.get("skip_london_session") or 0) == 1:
            cur_hr = time.localtime().tm_hour
            if 13 <= cur_hr <= 18:
                return
        # Aura v5 Guard: Independent ETH-5M real-money 2-loss cooldown (never blocks BTC-5M!)
        if int(cfg.get("use_loss_cooldown") or 0) == 1:
            eth_cd = self._check_real_loss_cooldown(now, "ETH-5M")
            if eth_cd:
                return
        if signal_side not in ("UP", "DOWN"):
            return
        if self.eth_last_traded_window_ts == cur_win_ts:
            return
        if (now - self._eth_last_skip_quote_ts) < 8.0:
            return

        with _LOCK:
            stake_usd = max(1.0, float(cfg.get("eth_margin_usd") or 1.0))
            wallet = self.prediction_wallet
            expected_slug = f"eth-updown-5m-{cur_win_ts}"
            mkt = self.eth_prediction_market
            if not mkt or mkt.get("slug") != expected_slug:
                ok_m, m_data = self._signed_request(
                    "GET",
                    "/sapi/v1/w3w/wallet/prediction/market/search",
                    {"query": expected_slug},
                    cfg=cfg,
                )
                if ok_m and isinstance(m_data, list):
                    for item in m_data:
                        if str(item.get("slug") or "") == expected_slug:
                            mkts = item.get("markets") or []
                            if mkts:
                                m0 = mkts[0]
                                outs = m0.get("outcomes") or []
                                up_o = next((o for o in outs if str(o.get("name", "")).lower() == "up"), None)
                                dn_o = next((o for o in outs if str(o.get("name", "")).lower() == "down"), None)
                                mkt = {
                                    "slug": expected_slug,
                                    "question": item.get("question") or m0.get("question"),
                                    "chainId": str(item.get("chainId") or "56"),
                                    "feeRateBps": int(item.get("feeRateBps") or 200),
                                    "slippageBps": int(item.get("slippageBps") or 1000),
                                    "up_price": float(up_o["price"]) if up_o and up_o.get("price") else None,
                                    "up_token_id": up_o.get("tokenId") if up_o else None,
                                    "down_price": float(dn_o["price"]) if dn_o and dn_o.get("price") else None,
                                    "down_token_id": dn_o.get("tokenId") if dn_o else None,
                                }
                                self.eth_prediction_market = mkt
                                self._eth_pred_market_ts = time.time()
                                break
            if not wallet or not wallet.get("walletAddress") or not wallet.get("walletId"):
                self.last_error = "Không tìm thấy ví Prediction cho ETH."
                return
            if not mkt or mkt.get("slug") != expected_slug:
                self.last_error = f"Chưa thấy phiên ETH Prediction khớp nến hiện tại ({expected_slug})."
                return

            funding_source, account_type = self._pick_prediction_funding(stake_usd)
            if not funding_source:
                self.last_error = f"[ETH] Số dư khả dụng (${self.available_balance or 0:.2f}) nhỏ hơn mức cược ETH (${stake_usd:.2f})."
                return

            token_id = mkt.get("up_token_id") if signal_side == "UP" else mkt.get("down_token_id")
            est_px = mkt.get("up_price") if signal_side == "UP" else mkt.get("down_price")
            if not token_id:
                return

            amount_wei = str(int(round(stake_usd * (10 ** 18))))
            quote_params: dict[str, Any] = {
                "walletAddress": wallet["walletAddress"],
                "tokenId": str(token_id),
                "side": "BUY",
                "amountIn": amount_wei,
                "orderType": "MARKET",
                "slippageBps": int(mkt.get("slippageBps") or 1000),
                "chainId": str(mkt.get("chainId") or "56"),
                "feeRateBps": int(mkt.get("feeRateBps") or 200),
                "fundingSource": funding_source,
            }
            ok_q, q_data = self._signed_request(
                "POST",
                "/sapi/v1/w3w/wallet/prediction/trade/get-quote",
                params=quote_params,
                cfg=cfg,
            )
            if not ok_q or not isinstance(q_data, dict) or not q_data.get("quoteId"):
                self.last_error = f"[ETH] Lỗi lấy báo giá Prediction: {q_data}"
                self._log_order("PREDICTION", "ETH-5M", signal_side, stake_usd, est_px, None, "ERROR", signal_reason, str(q_data))
                return

            quote_avg_px = float(q_data.get("averagePrice") or est_px or 0.0)
            min_pred_px = 0.38
            max_pred_px = 0.62
            if quote_avg_px < min_pred_px or quote_avg_px > max_pred_px:
                self._eth_last_skip_quote_ts = now
                if quote_avg_px < min_pred_px:
                    skip_msg = f"[ETH] Chờ hồi giá (tránh bắt dao rơi ${quote_avg_px:.2f} < ${min_pred_px:.2f})"
                else:
                    skip_msg = f"[ETH] Chờ hồi giá (tránh mua hớ ${quote_avg_px:.2f} > ${max_pred_px:.2f})"
                self.last_error = skip_msg
                if self._eth_logged_skip_win_ts != cur_win_ts:
                    self._eth_logged_skip_win_ts = cur_win_ts
                    self._log_order("PREDICTION", "ETH-5M", signal_side, stake_usd, quote_avg_px, None, "SKIPPED", skip_msg)
                return

            order_params: dict[str, Any] = {
                "walletAddress": wallet["walletAddress"],
                "walletId": wallet["walletId"],
                "quoteId": q_data["quoteId"],
                "timeInForce": "FOK",
                "orderType": "MARKET",
                "slippageBps": int(mkt.get("slippageBps") or 1000),
                "fundingSource": funding_source,
                "accountType": account_type or "SPOT",
            }
            ok_o, o_data = self._signed_request(
                "POST",
                "/sapi/v1/w3w/wallet/prediction/trade/place-order-bundle",
                params=order_params,
                cfg=cfg,
            )
            if ok_o:
                self.eth_last_traded_window_ts = cur_win_ts
                oid = str((o_data or {}).get("orderId") or (o_data or {}).get("bundleId") or q_data["quoteId"])
                shares_wei = str(q_data.get("amountOut") or "0")
                avg_px = float(q_data.get("averagePrice") or est_px or 0.0)
                if int(shares_wei) > 0:
                    self.eth_active_pos = {
                        "token_id": str(token_id),
                        "side": signal_side,
                        "stake_usd": stake_usd,
                        "shares_wei": shares_wei,
                        "aura_max_shares_wei": shares_wei,
                        "shares": round(int(shares_wei) / (10 ** 18), 4),
                        "entry_price": avg_px,
                        "current_value_usd": stake_usd,
                        "current_pnl_usd": 0.0,
                        "window_ts": cur_win_ts,
                        "chain_id": str(mkt.get("chainId") or "56"),
                        "slippage_bps": int(mkt.get("slippageBps") or 1000),
                        "fee_rate_bps": int(mkt.get("feeRateBps") or 200),
                    }
                self._log_order("PREDICTION", "ETH-5M", signal_side, stake_usd, avg_px, oid, "FILLED", signal_reason)
                self.sync_account()
            else:
                self.last_error = f"[ETH] Lỗi đặt lệnh Prediction: {o_data}"
                self._log_order("PREDICTION", "ETH-5M", signal_side, stake_usd, est_px, None, "ERROR", signal_reason, str(o_data))

    def step_auto_trade(
        self,
        *,
        price: float,
        open_5m: float = 0.0,
        cur_win_ts: int,
        t_rem: float,
        signal_side: Optional[str],
        signal_reason: str,
    ) -> None:
        """Called from dashboard loop: manage open TP/SL/5m-close and fire new orders when auto_enabled."""
        if not self.connected:
            return
        cfg = self.get_config()

        if cfg.get("account_mode", "prediction") == "prediction":
            self._step_prediction_trade(
                cfg=cfg,
                price=price,
                open_5m=open_5m,
                cur_win_ts=cur_win_ts,
                t_rem=t_rem,
                signal_side=signal_side,
                signal_reason=signal_reason,
            )
            return

        # --- Futures Mode (HARD-LOCKED FOR SAFETY — USE FUTURES PAPER SIMULATOR FIRST!) ---
        self.last_error = "🔒 Chế độ đánh THẬT Binance Futures đang bị KHÓA AN TOÀN theo yêu cầu. Hãy dùng tab 'FUTURES GIẢ LẬP (BTC/ETH/BNB)' để test trước!"
        return

        if self.open_position:
            pos = self.open_position
            entry = float(pos["entry_price"] or price)
            if entry > 0:
                pnl_pct = ((price - entry) / entry) * 100.0 if pos["side"] == "LONG" else ((entry - price) / entry) * 100.0
                if pnl_pct <= -float(cfg["sl_pct"]):
                    self.close_position_now(f"Chạm Stop-Loss ({pnl_pct:.2f}%)")
                    return
                if pnl_pct >= float(cfg["tp_pct"]):
                    self.close_position_now(f"Chạm Take-Profit (+{pnl_pct:.2f}%)")
                    return
            if self.open_window_ts is not None and (cur_win_ts > self.open_window_ts or t_rem <= 5.0):
                self.close_position_now("Chốt cuối nến 5 phút")
                return
            return

        if not self.auto_enabled or self.locked_reason:
            return
        # Aura v4 Guard: Auto-skip UK/London session (13:00-18:59 local VN time, proven 31% WR trap)
        if int(cfg.get("skip_london_session") or 0) == 1:
            cur_hr = time.localtime().tm_hour
            if 13 <= cur_hr <= 18:
                return
        # Aura v5 Guard: Independent BTC-5M real-money 2-loss cooldown (never blocks ETH-5M!)
        if int(cfg.get("use_loss_cooldown") or 0) == 1:
            btc_cd = self._check_real_loss_cooldown(time.time(), "BTC-5M")
            if btc_cd:
                return
        if signal_side not in ("UP", "DOWN"):
            return
        if self.last_traded_window_ts == cur_win_ts:
            return
        # Throttle re-checking quote to every 8s when waiting for price to pull back into [$0.38, $0.62]
        if (time.time() - self._last_skip_quote_ts) < 8.0:
            return

        with _LOCK:
            sym = cfg["symbol"]
            env_lbl = "TESTNET" if cfg.get("account_mode") == "futures_testnet" else "LIVE"
            notional = float(cfg["margin_usd"]) * int(cfg["leverage"])

            step_map = {"BTCUSDT": 0.001, "ETHUSDT": 0.001, "SOLUSDT": 0.1, "BNBUSDT": 0.01}
            min_notional_map = {"BTCUSDT": 100.0, "ETHUSDT": 20.0, "SOLUSDT": 5.0, "BNBUSDT": 5.0}
            step = step_map.get(sym, 0.001)
            min_notional = min_notional_map.get(sym, 20.0)

            if notional < min_notional:
                self.last_error = (
                    f"Giá trị lệnh (${notional:.1f} = ${cfg['margin_usd']} × {cfg['leverage']}x) "
                    f"nhỏ hơn mức tối thiểu sàn cho {sym} (${min_notional:.0f}). "
                    f"Hãy tăng Ký quỹ/Đòn bẩy hoặc chuyển cặp sang SOLUSDT/BNBUSDT (tối thiểu $5)."
                )
                return

            exec_price = price
            if sym != "BTCUSDT":
                try:
                    pr = _SESSION.get(f"{self._base_url(cfg)}/fapi/v1/ticker/price", params={"symbol": sym}, timeout=3).json()
                    exec_price = float(pr["price"])
                except Exception:
                    return

            raw_qty = notional / exec_price
            qty = math.floor(raw_qty / step) * step
            decimals = max(0, int(round(-math.log10(step))))
            qty = round(qty, decimals)
            if qty <= 0:
                return

            self._signed_request("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"}, cfg=cfg)
            self._signed_request("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": int(cfg["leverage"])}, cfg=cfg)

            order_side = "BUY" if signal_side == "UP" else "SELL"
            ok, data = self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": sym,
                    "side": order_side,
                    "type": "MARKET",
                    "quantity": f"{qty}",
                },
                cfg=cfg,
            )
            if ok:
                self.open_window_ts = cur_win_ts
                self.last_traded_window_ts = cur_win_ts
                self._log_order(
                    env_lbl, sym, "LONG" if order_side == "BUY" else "SHORT", qty,
                    exec_price, str(data.get("orderId") or ""), "FILLED", signal_reason,
                )
                self.sync_account()
            else:
                self.last_error = str(data)
                self._log_order(
                    env_lbl, sym, "LONG" if order_side == "BUY" else "SHORT", qty,
                    exec_price, None, "ERROR", signal_reason, str(data),
                )

    def recent_orders(self, limit: int = 20) -> list[dict[str, Any]]:
        init_binance_db()
        with _conn() as c:
            rows = c.execute(
                "SELECT * FROM binance_orders ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_state(self) -> dict[str, Any]:
        api_key, api_secret = _read_env_keys()
        cfg = self.get_config()
        cur_hr = time.localtime().tm_hour
        london_paused = bool(int(cfg.get("skip_london_session") or 0) == 1 and 13 <= cur_hr <= 18)
        cd_reasons: list[str] = []
        if int(cfg.get("use_loss_cooldown") or 0) == 1:
            now_ts = time.time()
            if int(cfg.get("btc_enabled", 1)) == 1:
                r_btc = self._check_real_loss_cooldown(now_ts, "BTC-5M")
                if r_btc:
                    cd_reasons.append(r_btc)
            if int(cfg.get("eth_enabled") or 0) == 1:
                r_eth = self._check_real_loss_cooldown(now_ts, "ETH-5M")
                if r_eth:
                    cd_reasons.append(r_eth)
        return {
            "configured": bool(api_key and api_secret),
            "api_key_masked": _mask_key(api_key),
            "connected": self.connected,
            "auto_enabled": self.auto_enabled,
            "london_paused": london_paused,
            "real_cooldown_reason": " · ".join(cd_reasons) if cd_reasons else None,
            "locked_reason": self.locked_reason,
            "last_error": self.last_error,
            "last_sync_ts": self.last_sync_ts,
            "wallet_balance": self.wallet_balance,
            "available_balance": self.available_balance,
            "unrealized_pnl": self.unrealized_pnl,
            "daily_realized_pnl": self.daily_realized_pnl,
            "open_position": self.open_position,
            "prediction_wallet": self.prediction_wallet,
            "prediction_balances": self.prediction_balances,
            "prediction_portfolio": self.prediction_portfolio,
            "prediction_market": self.prediction_market,
            "active_prediction_pos": self.active_prediction_pos,
            "eth_prediction_market": self.eth_prediction_market,
            "eth_active_pos": self.eth_active_pos,
            "config": cfg,
            "orders": self.recent_orders(15),
        }


bridge = BinanceBridge()
