"""FastAPI dashboard backend.

Polls the local SQLite (trades.db), the CLOB book of the live market, the
deposit wallet's positions, and on-chain pUSD balance. Serves /api/state for
the UI to poll, and /api/events for incremental new-row pulls.

Run:  .venv/bin/uvicorn server.dashboard:app --host 127.0.0.1 --port 8787
"""
from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import requests
from fastapi import Body, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from bot.assistant import analyze_btc_5m
from bot.binance_bridge import bridge as binance_bridge, save_api_keys as save_binance_keys
from bot.book import fetch_book
from bot.config import load as load_cfg
from bot.eth_assistant import analyze_eth_5m
from bot.futures_live import futures_live
from bot.futures_sim import futures_sim
from bot.telegram_notify import tg_notifier
from bot.local_llm import ask_local_llm, detect_local_llm
from bot.local_ml import predictor as ml_predictor
from bot.markets import LiveMarket, fetch_live_market
from bot.simulator import (
    auto_sim_step,
    compute_dynamic_odds,
    get_sim_state,
    place_sim_bet,
    reset_sim_account,
    set_strategy_mode,
    settle_due_trades,
)

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"

cfg = load_cfg()

# In-memory rolling state, refreshed by background tasks.
_state: dict[str, Any] = {
    "ts": 0.0,
    "market": None,           # LiveMarket as dict
    "book_up": None,
    "book_down": None,
    "balance_pusd": None,     # on-chain pUSD in deposit wallet
    "positions": [],          # data-api positions for deposit wallet
    "value_usd": None,        # data-api value endpoint
    "bot_running": False,
    "assistant": None,        # real-time BTC 5m AI/quantitative advisory
    "eth_assistant": None,    # real-time ETH 5m AI/quantitative advisory (Aura v5)
    "assistant_history": [],  # recent advisory snapshots
    "local_llm": None,        # detected local Ollama / LM Studio info
    "llm_result": None,       # latest Local LLM deep analysis output
    "errors": {},             # last error per poller for debugging
}


# ---------------------------------------------------------------------------
# SQLite reads


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA journal_mode=WAL;")
        c.execute("PRAGMA busy_timeout=15000;")
    except Exception:
        pass
    return c


def _is_valid_eth_address(addr: str) -> bool:
    return bool(addr and re.fullmatch(r"0x[0-9a-fA-F]{40}", addr.strip()))


PURE_FUTURES_MODE = os.environ.get("AURA_PURE_FUTURES", "1").strip().lower() not in ("0", "false", "no")


def _row(r: sqlite3.Row) -> dict:
    return {k: r[k] for k in r.keys()}


def recent_decisions(limit: int = 50, since_id: int = 0) -> list[dict]:
    if not DB_PATH.exists():
        return []
    try:
        with db() as c:
            rows = c.execute(
                "SELECT id, ts, market_slug, side, t_remaining, ask_price, ask_size, "
                "action, reason, dry_run FROM decisions WHERE id > ? "
                "ORDER BY id DESC LIMIT ?",
                (since_id, limit),
            ).fetchall()
            return [_row(r) for r in rows]
    except sqlite3.OperationalError:
        return []


def recent_orders(limit: int = 50, since_id: int = 0) -> list[dict]:
    if not DB_PATH.exists():
        return []
    try:
        with db() as c:
            rows = c.execute(
                "SELECT id, ts, market_slug, condition_id, token_id, side, size, "
                "price, order_id, status, filled_size, error, dry_run FROM orders "
                "WHERE id > ? ORDER BY id DESC LIMIT ?",
                (since_id, limit),
            ).fetchall()
            return [_row(r) for r in rows]
    except sqlite3.OperationalError:
        return []


def realized_pnl_today() -> dict:
    """Compute realized PnL from filled orders. Uses the bot's resolutions table
    (populated by bot.resolver) and back-fills any new resolutions on demand."""
    if not DB_PATH.exists():
        return {"realized_usd": 0.0, "wins": 0, "losses": 0, "pending": 0}
    cutoff = time.time() - 86400
    try:
        with db() as c:
            orders = c.execute(
                "SELECT o.condition_id, o.market_slug, o.token_id, o.size, o.price, "
                "r.winning_token "
                "FROM orders o LEFT JOIN resolutions r ON r.condition_id = o.condition_id "
                "WHERE o.dry_run=0 AND o.status IN ('filled','matched') AND o.ts > ?",
                (cutoff,),
            ).fetchall()
    except sqlite3.OperationalError:
        return {"realized_usd": 0.0, "wins": 0, "losses": 0, "pending": 0}
    if not orders:
        return {"realized_usd": 0.0, "wins": 0, "losses": 0, "pending": 0}

    realized = 0.0
    wins = 0
    losses = 0
    pending = 0
    for o in orders:
        winner = o["winning_token"]
        if winner is None:
            winner = _resolved_winning_token(o["market_slug"])
            if winner is not None:
                _record_resolution(o["condition_id"], winner)
        if winner is None:
            pending += 1
            continue
        if winner == o["token_id"]:
            realized += float(o["size"]) * (1.0 - float(o["price"]))
            wins += 1
        else:
            realized -= float(o["size"]) * float(o["price"])
            losses += 1
    return {"realized_usd": realized, "wins": wins, "losses": losses, "pending": pending}


_resolved_cache: dict[str, Optional[str]] = {}


def _resolved_winning_token(market_slug: str) -> Optional[str]:
    """Return the winning token_id for a resolved market, or None if unresolved.

    Gamma's `condition_ids` filter hides closed markets — query by slug instead.
    Cached in-process; markets resolve immutably so cache hits are safe.
    """
    if not market_slug:
        return None
    if market_slug in _resolved_cache:
        return _resolved_cache[market_slug]
    try:
        r = requests.get(
            f"{cfg.gamma_host}/markets",
            params={"slug": market_slug, "closed": "true"},
            timeout=3,
        )
        if r.status_code != 200:
            return None
        markets = r.json()
        if not markets:
            return None
        m = markets[0] if isinstance(markets, list) else markets
        if not m.get("closed"):
            return None
        prices = m.get("outcomePrices")
        if isinstance(prices, str):
            import json as _json
            prices = _json.loads(prices)
        if not prices or len(prices) != 2:
            return None
        token_ids = m.get("clobTokenIds")
        if isinstance(token_ids, str):
            import json as _json
            token_ids = _json.loads(token_ids)
        if not token_ids or len(token_ids) != 2:
            return None
        winner_idx = 0 if float(prices[0]) > float(prices[1]) else 1
        winner = str(token_ids[winner_idx])
        _resolved_cache[market_slug] = winner
        return winner
    except Exception:
        return None


def _record_resolution(condition_id: str, winning_token: str) -> None:
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO resolutions (condition_id, winning_token, resolved_ts) "
            "VALUES (?,?,?)",
            (condition_id, winning_token, time.time()),
        )


# ---------------------------------------------------------------------------
# Background pollers


async def poll_market_loop():
    while True:
        try:
            m = await asyncio.to_thread(fetch_live_market, cfg.gamma_host, cfg.series_slug)
            _state["market"] = (
                {
                    "condition_id": m.condition_id,
                    "market_slug": m.market_slug,
                    "up_token": m.up_token,
                    "down_token": m.down_token,
                    "start_ts": m.start_ts,
                    "end_ts": m.end_ts,
                    "tick_size": m.tick_size,
                    "neg_risk": m.neg_risk,
                }
                if m
                else None
            )
            _state["errors"].pop("market", None)
        except Exception as e:
            _state["errors"]["market"] = str(e)
        await asyncio.sleep(3.0)


async def poll_book_loop():
    while True:
        m = _state.get("market")
        if not m:
            await asyncio.sleep(1.0)
            continue
        try:
            bu = await asyncio.to_thread(fetch_book, cfg.clob_host, m["up_token"])
            bd = await asyncio.to_thread(fetch_book, cfg.clob_host, m["down_token"])
            _state["book_up"] = {
                "best_bid": bu.best_bid,
                "bid_size": bu.bid_size,
                "best_ask": bu.best_ask,
                "ask_size": bu.ask_size,
            }
            _state["book_down"] = {
                "best_bid": bd.best_bid,
                "bid_size": bd.bid_size,
                "best_ask": bd.best_ask,
                "ask_size": bd.ask_size,
            }
            _state["errors"].pop("book", None)
        except Exception as e:
            _state["errors"]["book"] = str(e)
        await asyncio.sleep(2.5)


def _fetch_positions_sync() -> Any:
    r = requests.get(
        "https://data-api.polymarket.com/positions",
        params={"user": cfg.funder_address},
        timeout=3,
    )
    r.raise_for_status()
    return r.json()


def _fetch_value_sync() -> Any:
    r = requests.get(
        "https://data-api.polymarket.com/value",
        params={"user": cfg.funder_address},
        timeout=3,
    )
    r.raise_for_status()
    return r.json()


async def poll_positions_loop():
    while True:
        try:
            _state["positions"] = await asyncio.to_thread(_fetch_positions_sync)
            _state["errors"].pop("positions", None)
        except Exception as e:
            _state["errors"]["positions"] = str(e)

        try:
            data = await asyncio.to_thread(_fetch_value_sync)
            if isinstance(data, list) and data:
                _state["value_usd"] = float(data[0].get("value") or 0.0)
            _state["errors"].pop("value", None)
        except Exception as e:
            _state["errors"]["value"] = str(e)

        await asyncio.sleep(3.0)


def _fetch_balance_pusd_sync() -> Optional[float]:
    PUSD = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
    SELECTOR = "0x70a08231"
    data = SELECTOR + cfg.funder_address.lower().replace("0x", "").rjust(64, "0")
    r = requests.post(
        cfg.polygon_rpc,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [{"to": PUSD, "data": data}, "latest"],
        },
        timeout=5,
    )
    r.raise_for_status()
    raw = r.json().get("result")
    return (int(raw, 16) / 1e6) if raw else None


async def poll_balance_loop():
    """Read pUSD balance of deposit wallet on-chain (non-blocking)."""
    while True:
        try:
            bal = await asyncio.to_thread(_fetch_balance_pusd_sync)
            if bal is not None:
                _state["balance_pusd"] = bal
            _state["errors"].pop("balance", None)
        except Exception as e:
            _state["errors"]["balance"] = str(e)
        await asyncio.sleep(5.0)


async def poll_bot_running_loop():
    pid_path = ROOT / "bot.pid"
    mode_path = ROOT / "bot.mode"
    while True:
        running = False
        if pid_path.exists():
            try:
                pid = int(pid_path.read_text().strip())
                import os
                os.kill(pid, 0)  # signal 0 = check existence
                running = True
            except (ProcessLookupError, ValueError, PermissionError):
                running = False
        mode = "unknown"
        if mode_path.exists():
            try:
                mode = mode_path.read_text().strip() or "unknown"
            except Exception:
                pass
        if not running:
            mode = "stopped"
        _state["bot_running"] = running
        _state["bot_mode"] = mode
        await asyncio.sleep(2.0)


# ---------------------------------------------------------------------------
# FastAPI app

app = FastAPI(title="Aura F v7.2 Institutional Dashboard")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8787",
        "http://localhost:8787",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


async def poll_assistant_loop():
    """Continuously analyze live BTC 5m price action and generate Vietnamese advice."""
    last_hist_ts = 0.0
    last_dir = None
    while True:
        try:
            m = _state.get("market")
            t_rem = (m["end_ts"] - time.time()) if m else None
            res = await asyncio.to_thread(
                analyze_btc_5m,
                _state.get("book_up"),
                _state.get("book_down"),
                t_rem,
            )
            _state["assistant"] = res
            if res.get("ok"):
                _state["errors"].pop("assistant", None)
                now = res["ts"]
                if res.get("price"):
                    p5m = (res.get("profiles") or {}).get("5m") or res
                    p1m = (res.get("profiles") or {}).get("1m")
                    k5_raw = [
                        [c["t"] * 1000.0, c["o"], c["h"], c["l"], c["c"], c["v"]]
                        for c in (res.get("candles_5m") or [])
                    ]
                    settle_due_trades(float(res["price"]), now, k5=k5_raw)
                    sim_res = auto_sim_step(
                        price=float(res["price"]),
                        k5=k5_raw,
                        council_5m=p5m.get("council"),
                        p5m=p5m,
                        p1m=p1m,
                        intel=res.get("intel"),
                        hourly=res.get("hourly"),
                        book_up=_state.get("book_up"),
                        book_down=_state.get("book_down"),
                        delta_pct=float(res.get("delta_pct") or 0.0),
                        market_end_ts=float(m["end_ts"]) if m else None,
                        now=now,
                        ignore_sim_cooldown=bool(binance_bridge.auto_enabled),
                    )
                    # Mirror Aura's live signal to Binance Futures bridge (only executes if user turned ON auto_enabled!)
                    if k5_raw and binance_bridge.connected:
                        cur_win_ts = int(float(k5_raw[-1][0]) / 1000.0)
                        win_end_ts = float(m["end_ts"]) if (m and float(m["end_ts"]) > now) else float(cur_win_ts + 300)
                        t_rem_now = win_end_ts - now
                        sig_side = None
                        sig_reason = ""
                        if isinstance(sim_res, dict) and sim_res.get("ok"):
                            st_open = (sim_res.get("state") or {}).get("open_trades") or []
                            if st_open:
                                sig_side = st_open[0].get("side")
                                sig_reason = st_open[0].get("reason", "Aura v4")
                        elif t_rem_now >= 180.0:
                            # Keep forwarding active signal during 30s-120s window so Binance bridge
                            # can re-check price pullback into [$0.38, $0.62] every 8s!
                            cur_sim_open = (get_sim_state().get("open_trades") or [])
                            if cur_sim_open and int(cur_sim_open[0].get("window_ts") or 0) == cur_win_ts:
                                sig_side = cur_sim_open[0].get("side")
                                sig_reason = cur_sim_open[0].get("reason", "Aura v4")
                        await asyncio.to_thread(
                            binance_bridge.step_auto_trade,
                            price=float(res["price"]),
                            open_5m=float(res.get("open_5m") or 0.0),
                            cur_win_ts=cur_win_ts,
                            t_rem=t_rem_now,
                            signal_side=sig_side,
                            signal_reason=sig_reason,
                        )
                # Aura v5: Parallel ETH 5M analysis & Binance Prediction execution when ETH 5M is checked
                try:
                    b_cfg = binance_bridge.get_config()
                    if int(b_cfg.get("eth_enabled") or 0) == 1 or binance_bridge.eth_active_pos is not None:
                        eth_res = await asyncio.to_thread(
                            analyze_eth_5m,
                            res.get("direction") if isinstance(res, dict) else None,
                        )
                        _state["eth_assistant"] = eth_res
                        if eth_res.get("ok") and binance_bridge.connected:
                            await asyncio.to_thread(
                                binance_bridge.step_eth_prediction_trade,
                                price=float(eth_res["price"]),
                                open_5m=float(eth_res.get("open_5m") or 0.0),
                                cur_win_ts=int(eth_res["cur_win_ts"]),
                                t_rem=float(eth_res["t_rem"]),
                                signal_side=eth_res.get("signal_side"),
                                signal_reason=str(eth_res.get("signal_reason") or "Aura v5 ETH"),
                            )
                    else:
                        _state["eth_assistant"] = None
                except Exception as eth_err:
                    _state["errors"]["eth_assistant"] = str(eth_err)
                direction = res.get("direction")
                if direction != last_dir or (now - last_hist_ts) >= 15.0:
                    entry = {
                        "ts": now,
                        "price": res.get("price"),
                        "delta_pct": res.get("delta_pct"),
                        "direction": direction,
                        "signal": res.get("signal"),
                        "confidence": res.get("confidence"),
                        "score": res.get("score"),
                        "rsi14": res.get("rsi14"),
                        "obi": res.get("obi"),
                    }
                    hist = _state["assistant_history"]
                    hist.insert(0, entry)
                    del hist[40:]
                    last_hist_ts = now
                    last_dir = direction
            else:
                _state["errors"]["assistant"] = res.get("error", "unavailable")
        except Exception as e:
            _state["errors"]["assistant"] = str(e)
        await asyncio.sleep(2.5)


async def ml_retrain_loop():
    """Train Aura Local ML (3,000 candles, 20 features) on startup, then every 45 min."""
    while True:
        try:
            await asyncio.to_thread(ml_predictor.train)
        except Exception as e:
            _state["errors"]["ml"] = str(e)
        await asyncio.sleep(2700.0)


async def poll_local_llm_loop():
    """Auto-detect local Ollama / LM Studio models every 15s."""
    while True:
        try:
            _state["local_llm"] = await asyncio.to_thread(detect_local_llm)
        except Exception as e:
            _state["errors"]["local_llm"] = str(e)
        await asyncio.sleep(15.0)


async def poll_binance_loop():
    """Sync Binance USDT-M Futures wallet balance & open position every 5s when configured."""
    while True:
        try:
            await asyncio.to_thread(binance_bridge.sync_account)
        except Exception as e:
            _state["errors"]["binance"] = str(e)
        await asyncio.sleep(5.0)


async def poll_futures_sim_loop():
    """Aura v6 Futures Paper Simulator loop (BTC / ETH / BNB / SOL / XRP / DOGE / ADA)."""
    while True:
        try:
            await asyncio.to_thread(futures_sim.step)
        except Exception as e:
            _state["errors"]["futures_sim"] = str(e)
        await asyncio.sleep(3.0)


async def poll_futures_live_loop():
    """Aura F Live Binance Futures sync & execution loop (always starts AUTO=OFF for safety)."""
    while True:
        try:
            await asyncio.to_thread(futures_live.sync_account)
            await asyncio.to_thread(futures_live.step)
        except Exception as e:
            _state["errors"]["futures_live"] = str(e)
        await asyncio.sleep(6.0)


def _build_telegram_status_text() -> str:
    sim = futures_sim.get_state()
    live = futures_live.get_state()
    ap = sim.get("autopilot_status") or {}
    sim_open = sim.get("open_trades") or []
    lines = [
        "🐉 <b>BÁO CÁO AURA F v7.2 INSTITUTIONAL</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"🧪 <b>GIẢ LẬP:</b> {'🟢 ĐANG CHẠY' if sim.get('running') else '⏸ TẠM DỪNG'}",
        f"• Vốn (Equity): <b>${float(sim.get('equity') or 0):,.2f}</b> (Peak: ${float(sim.get('peak_equity') or 0):,.2f} · DD: -{float(ap.get('drawdown_pct') or 0):.2f}%)",
        f"• Đã chốt: <b>{float(sim.get('realized_pnl') or 0):+.2f} USDT</b> | {sim.get('wins', 0)}W / {sim.get('losses', 0)}L ({float(sim.get('win_rate_pct') or 0):.1f}%)",
        f"• Phanh: {ap.get('tier_label', 'T0')}",
    ]
    if sim_open:
        lines.append(f"• <b>Đang mở ({len(sim_open)}/{ap.get('max_open_trades', 5)} lệnh):</b>")
        for t in sim_open:
            c = str(t["symbol"]).replace("USDT", "")
            tr_tag = " 🛡️TRAIL" if int(t.get("trailing_active") or 0) else ""
            lines.append(
                f"  - <b>{t['side']} {c}</b>: <code>{float(t['unrealized_pnl']):+.2f}$</code> ({float(t['unrealized_pnl_pct']):+.1f}%){tr_tag}"
            )
    else:
        lines.append("• Đang mở: <i>0 lệnh (đang canh nến đóng 4H+1D)</i>")

    live_pos = live.get("open_positions") or []
    lines.append("")
    lines.append(
        f"💵 <b>FUTURE THẬT:</b> {'🟢 AUTO BẬT' if live.get('auto_enabled') else '🔒 KHÓA TẮT'} · Ví: <b>${float(live.get('wallet_balance') or 0):,.2f}</b> · Mở: {len(live_pos)} lệnh"
    )
    return "\n".join(lines)


def _handle_telegram_query(q_key: str) -> str:
    if q_key == "status":
        return _build_telegram_status_text()
    sim = futures_sim.get_state()
    live = futures_live.get_state()
    ap = sim.get("autopilot_status") or {}

    if q_key == "open":
        opens = sim.get("open_trades") or []
        if not opens:
            return "📈 <b>LỆNH ĐANG MỞ (GIẢ LẬP)</b>\nHiện tại: <i>0/5 lệnh — đang canh nến đóng 4H + 1D.</i>"
        lines = [f"📈 <b>CHI TIẾT LỆNH ĐANG MỞ ({len(opens)}/{ap.get('max_open_trades', 5)} SLOT)</b>", "━━━━━━━━━━━━━━━━━━"]
        for t in opens:
            c = str(t["symbol"]).replace("USDT", "")
            ent = float(t["entry_price"])
            mk = float(t.get("mark_price") or ent)
            sl = float(t["sl_price"])
            tp = float(t["tp_price"])
            dec = 4 if ent < 2.0 else (2 if ent < 500 else 1)
            tr_txt = "🛡️ <b>ĐÃ KHÓA TRAILING</b>" if int(t.get("trailing_active") or 0) else "⏳ Chờ +2.5% bật Trailing"
            lines.append(
                f"• <b>{t['side']} {c}</b> ({t['leverage']}x · Margin ${float(t['margin_usd']):.1f})\n"
                f"  Vào: <code>{ent:.{dec}f}</code> → Hiện: <code>{mk:.{dec}f}</code> | PnL: <b>{float(t['unrealized_pnl']):+.2f}$</b> ({float(t['unrealized_pnl_pct']):+.1f}%)\n"
                f"  SL: <code>{sl:.{dec}f}</code> | TP: <code>{tp:.{dec}f}</code> | {tr_txt}"
            )
        return "\n".join(lines)

    if q_key == "history":
        hist = (sim.get("history") or [])[:8]
        if not hist:
            return "📜 <b>LỊCH SỬ LỆNH ĐÃ CHỐT</b>\nChưa có lệnh nào đóng trong phiên này."
        lines = [
            f"📜 <b>LỊCH SỬ {len(hist)} LỆNH GẦN NHẤT</b>",
            f"Tổng kết: <b>{sim.get('wins', 0)}W / {sim.get('losses', 0)}L ({float(sim.get('win_rate_pct') or 0):.1f}%)</b> · Đã chốt: <b>{float(sim.get('realized_pnl') or 0):+.2f}$</b>",
            "━━━━━━━━━━━━━━━━━━",
        ]
        for h in hist:
            c = str(h["symbol"]).replace("USDT", "")
            pnl = float(h.get("pnl_usd") or 0.0)
            ic = "✅" if pnl > 0 else "❌"
            lines.append(
                f"{ic} <b>{h['side']} {c}</b>: <b>{pnl:+.2f}$</b> — <i>{h.get('close_reason') or h.get('status')}</i>"
            )
        return "\n".join(lines)

    if q_key == "radar":
        assets = [a for a in (sim.get("assets") or []) if a.get("ok")]
        cfg_sim = sim.get("config") or {}
        on_cnt = sum(1 for k, v in cfg_sim.items() if k.endswith("_enabled") and k != "autopilot_enabled" and v == 1)
        sigs = [a for a in assets if a.get("signal_side")]
        top_adx = sorted(assets, key=lambda a: float(a.get("adx14") or 0.0), reverse=True)[:6]
        lines = [f"📡 <b>RADAR 21 COIN AURA F v7.2</b> (Đang bật: <b>{on_cnt}/21</b>)", "━━━━━━━━━━━━━━━━━━"]
        if sigs:
            lines.append("🔥 <b>ĐANG CÓ TÍN HIỆU NẾN ĐÓNG:</b>")
            for a in sigs:
                c = str(a["symbol"]).replace("USDT", "")
                br = int(round(float(a.get("body_ratio") or 0) * 100))
                lines.append(f"  • <b>{a['signal_side']} {c}</b> · ADX {a.get('adx14')} · 1D:{a.get('htf_dir')} · Body {br}%")
        else:
            lines.append("⏳ <i>Chưa có tín hiệu mới — chờ đóng nến 4H kế tiếp.</i>")
        lines.append("\n📊 <b>Top 6 đồng sóng khỏe nhất (ADX cao):</b>")
        for a in top_adx:
            c = str(a["symbol"]).replace("USDT", "")
            htf = "▲" if a.get("htf_dir") == "LONG" else ("▼" if a.get("htf_dir") == "SHORT" else "—")
            br = int(round(float(a.get("body_ratio") or 0) * 100))
            lines.append(f"  • <b>{c}</b>: ADX {a.get('adx14')} · 1D:{htf} · CVD {a.get('taker_buy_pct')}% · Body {br}%")
        return "\n".join(lines)

    if q_key == "shield":
        fog_txt = f"🛡️ ĐANG LỌC (Body ≥ {int(round(float(ap.get('min_body_ratio') or 0)*100))}%)" if ap.get("fog_radar_active") else "🟢 CHỜ (T0 bình thường)"
        pl = int(ap.get("paused_long_min") or 0)
        ps = int(ap.get("paused_short_min") or 0)
        fuse = f"Khóa LONG ({pl}p) · Khóa SHORT ({ps}p)" if (pl > 0 or ps > 0) else "🟢 Mở cả 2 chiều"
        return (
            "🛡️ <b>TRẠNG THÁI PHANH & BẢO VỆ v7.2</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"• Tầng hiện tại: <b>{ap.get('tier_label')}</b>\n"
            f"• Vốn: <b>${float(sim.get('equity') or 0):,.2f}</b> | Đỉnh (Peak): <b>${float(sim.get('peak_equity') or 0):,.2f}</b> | DD: <b>-{float(ap.get('drawdown_pct') or 0):.2f}%</b>\n"
            f"• Margin/lệnh: <b>${float(ap.get('dynamic_margin_usd') or 0):,.2f}</b> ({ap.get('margin_pct')}%)\n"
            f"• Giới hạn: <b>{ap.get('max_open_trades')} slot</b> (Cap <b>{ap.get('max_same_dir')}/chiều</b>) · Nghỉ 4h/đồng\n"
            f"• Radar Sương Mù: {fog_txt}\n"
            f"• Cầu chì 8h: {fuse}\n"
            f"• Mục tiêu KPI: <b>${float(sim.get('target_equity_usd') or 0):,.0f}</b> | Sàn bảo toàn (-{float(sim.get('max_loss_pct') or 30):.0f}%): <b>${float(sim.get('floor_equity_usd') or 0):,.0f}</b>"
        )

    if q_key == "live":
        l_ap = live.get("autopilot_status") or {}
        l_pos = live.get("open_positions") or []
        lines = [
            "💵 <b>TRẠNG THÁI BINANCE FUTURE THẬT</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• Kết nối API: {'🟢 Đã kết nối' if live.get('connected') else '🔴 Chưa kết nối'}",
            f"• Tự đánh Auto Live: {'🟢 ĐANG BẬT' if live.get('auto_enabled') else '🔒 ĐANG KHÓA TẮT AN TOÀN'}",
            f"• Số dư ví Futures: <b>${float(live.get('wallet_balance') or 0):,.2f}</b> (Khả dụng: ${float(live.get('available_balance') or 0):,.2f})",
            f"• Phanh Autopilot: {l_ap.get('tier_label', 'T0')}",
            f"• Vị thế thật đang mở: <b>{len(l_pos)} lệnh</b>",
        ]
        for p in l_pos:
            lines.append(f"  - <b>{p.get('side')} {str(p.get('symbol','')).replace('USDT','')}</b>: PnL <code>{float(p.get('unrealized_pnl') or 0):+.2f}$</code>")
        return "\n".join(lines)

    if q_key.startswith("coin:"):
        raw_c = q_key.split(":", 1)[1].strip().upper()
        sym = raw_c if raw_c.endswith("USDT") else f"{raw_c}USDT"
        assets = sim.get("assets") or []
        a = next((x for x in assets if str(x.get("symbol", "")).upper() == sym), None)
        if not a or not a.get("ok"):
            return f"🔎 Không tìm thấy đồng <code>{sym}</code> trong rổ 21 coin của Aura F v7.2.1 (VD: <code>/coin SOL</code>, <code>/coin DOGE</code>, <code>/coin ETH</code>)."
        cn = a.get("council") or {}
        bots = cn.get("bots") or []
        br = int(round(float(a.get("body_ratio") or 0.0) * 100))
        px = float(a.get("price") or 0.0)
        dec = 4 if px < 2.0 else (2 if px < 500 else 1)
        lines = [
            f"🔎 <b>SOI HỘI ĐỒNG 4 BOT — {sym.replace('USDT','')} ({a.get('timeframe','4h').upper()})</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• Giá: <code>{px:.{dec}f}</code> | 1D: <b>{a.get('htf_dir')}</b> | ADX: <b>{a.get('adx14')}</b> | Body: <b>{br}%</b>",
            f"• Kết luận: <b>{cn.get('consensus_label') or a.get('signal_reason')}</b>",
            f"• Phiếu bầu: 🟢 {cn.get('up_votes',0)} LÊN · 🔴 {cn.get('down_votes',0)} XUỐNG · ⚪ {cn.get('neutral_votes',0)} TRUNG LẬP",
            "",
        ]
        for b in bots:
            ic = "🟢" if b.get("direction") == "UP" else ("🔴" if b.get("direction") == "DOWN" else "⚪")
            lines.append(f"{ic} <b>{b.get('name')}</b>\n   <i>{b.get('reason')}</i>")
        return "\n".join(lines)

    if q_key == "shadow":
        hist = sim.get("history") or []
        sim_all = hist + (sim.get("open_trades") or [])
        live_ords = [o for o in futures_live.recent_orders(limit=100) if o.get("status") == "FILLED"]
        matched = 0
        slips = []
        used = set()
        for lo in live_ords:
            for st in sim_all:
                if st["id"] in used:
                    continue
                if st["symbol"] == lo["symbol"] and st["side"] == lo["side"] and abs(float(lo["ts"]) - float(st["opened_ts"])) <= 120.0:
                    used.add(st["id"])
                    matched += 1
                    sp = float(st["entry_price"])
                    lp = float(lo.get("entry_price") or sp)
                    if sp > 0:
                        slips.append(abs((lp - sp) / sp * 100.0))
                    break
        avg_slip = (sum(slips) / len(slips)) if slips else 0.0
        return (
            "📋 <b>ĐỐI SOÁT 1-1 SHADOW TRADING (v7.2.1)</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"• <b>Giả lập (Sim):</b> {len(sim_all)} lệnh ({len(hist)} đã đóng · {sim.get('wins',0)}W/{sim.get('losses',0)}L · PnL chốt: <b>{float(sim.get('realized_pnl') or 0):+.2f}$</b>)\n"
            f"• <b>Thực chiến (Live FILLED):</b> {len(live_ords)} lệnh\n"
            f"• <b>Khớp cặp 1-1 (±120s):</b> <b>{matched}</b> cặp | Trượt giá TB: <b>{avg_slip:.4f}%</b>\n"
            f"• <b>Trạng thái Live:</b> {'🟢 ĐANG CHẠY' if live.get('auto_enabled') else '🔒 ĐANG KHÓA TẮT'}\n"
            "<i>(Để xuất bảng chi tiết từng lệnh .md, chạy scripts/shadow_reconcile.py trên máy chủ).</i>"
        )

    if q_key == "health":
        import shutil as _sh
        poll_age = int(max(0.0, time.time() - float(futures_sim.last_poll_ts or 0.0)))
        ok_cnt = sum(1 for a in (sim.get("assets") or []) if a.get("ok"))
        disk = _sh.disk_usage(str(ROOT))
        free_gb = disk.free / (1024 ** 3)
        live_err = live.get("last_error") or "Không có lỗi"
        return (
            "🩺 <b>SỨC KHỎE HỆ THỐNG AURA F v7.2.1</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"• Quét nến Binance FAPI: <b>{ok_cnt}/21 đồng OK</b> (cập nhật cách đây <b>{poll_age}s</b>)\n"
            f"• Kết nối Live API: {'🟢 Thông suốt' if live.get('connected') else '🔴 Mất kết nối'} (Lỗi gần nhất: <i>{str(live_err)[:100]}</i>)\n"
            f"• Ổ đĩa còn trống: <b>{free_gb:.1f} GB</b>\n"
            f"• Báo cáo 1h tự động: {'🔔 ĐANG BẬT' if tg_notifier.is_hourly_enabled() else '🔕 ĐANG TẮT'}\n"
            f"• Tổng kết cuối ngày: ⏰ <b>23:55 hằng ngày</b>"
        )

    return _build_telegram_status_text()


def _build_telegram_daily_summary() -> str:
    sim = futures_sim.get_state()
    ap = sim.get("autopilot_status") or {}
    now_t = time.localtime()
    day_start = time.mktime((now_t.tm_year, now_t.tm_mon, now_t.tm_mday, 0, 0, 0, 0, 0, -1))
    hist_today = [h for h in (sim.get("history") or []) if float(h.get("closed_ts") or 0.0) >= day_start]
    pnl_today = sum(float(h.get("pnl_usd") or 0.0) for h in hist_today)
    w_today = sum(1 for h in hist_today if float(h.get("pnl_usd") or 0.0) > 0)
    l_today = sum(1 for h in hist_today if float(h.get("pnl_usd") or 0.0) < 0)
    best_line = "Chưa có lệnh đóng hôm nay"
    if hist_today:
        best_h = max(hist_today, key=lambda x: float(x.get("pnl_usd") or 0.0))
        best_line = f"{best_h['side']} {str(best_h['symbol']).replace('USDT','')} ({float(best_h['pnl_usd']):+.2f}$)"
    day_lbl = time.strftime("%d/%m/%Y", now_t)
    return (
        f"🌙 <b>TỔNG KẾT CUỐI NGÀY AURA F v7.2.1 ({day_lbl})</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"• Lệnh đã chốt hôm nay: <b>{len(hist_today)} lệnh</b> ({w_today}W / {l_today}L)\n"
        f"• Lãi/Lỗ chốt hôm nay: <b>{pnl_today:+.2f} USDT</b>\n"
        f"• Kèo sáng nhất hôm nay: <b>{best_line}</b>\n"
        f"• Tổng vốn (Equity): <b>${float(sim.get('equity') or 0):,.2f}</b> (Peak: ${float(sim.get('peak_equity') or 0):,.2f} · DD: -{float(ap.get('drawdown_pct') or 0):.2f}%)\n"
        f"• Đang mở qua đêm: <b>{len(sim.get('open_trades') or [])}/{ap.get('max_open_trades', 5)} lệnh</b> | Phanh: {ap.get('tier_label')}"
    )


def _check_telegram_health_watchdog() -> Optional[str]:
    import shutil as _sh
    warns: list[str] = []
    if futures_sim.last_poll_ts > 0 and (time.time() - futures_sim.last_poll_ts) > 600.0:
        warns.append(f"• Bộ quét nến Binance FAPI bị trễ > 10 phút ({int(time.time() - futures_sim.last_poll_ts)}s)!")
    if futures_live.auto_enabled and not futures_live.connected:
        warns.append(f"• Mất kết nối Binance Futures API trong khi Auto Live đang BẬT! ({futures_live.last_error or 'unknown'})")
    try:
        free_gb = _sh.disk_usage(str(ROOT)).free / (1024 ** 3)
        if free_gb < 1.0:
            warns.append(f"• Ổ đĩa máy chủ sắp đầy (chỉ còn {free_gb:.2f} GB)!")
    except Exception:
        pass
    return "\n".join(warns) if warns else None


def _handle_telegram_action(action: str) -> str:
    if action == "sim_on":
        res = futures_sim.toggle_running(True)
        return "▶️ <b>ĐÃ BẬT AUTO GIẢ LẬP!</b>" if res.get("ok") else f"❌ Không bật được Giả lập: {res.get('error')}"
    if action == "sim_off":
        futures_sim.toggle_running(False)
        return "⏸️ <b>ĐÃ TẠM DỪNG AUTO GIẢ LẬP!</b>"
    if action == "live_on":
        res = futures_live.toggle_auto(True)
        if res.get("ok"):
            st = res.get("state") or {}
            return (
                "💵 ▶️ <b>ĐÃ BẬT AUTO FUTURE THẬT (BINANCE LIVE)!</b>\n"
                f"• Ví Futures: <b>${float(st.get('wallet_balance') or 0):,.2f}</b> | Sàn Peak-DD -30%: <b>${float(st.get('floor_equity_usd') or 0):,.2f}</b>"
            )
        return f"❌ Không bật được Future Thật: {res.get('error')}"
    if action == "live_off":
        futures_live.toggle_auto(False)
        return "🔒 <b>ĐÃ TẮT AUTO FUTURE THẬT!</b>\n<i>(Các lệnh đang mở trên sàn vẫn giữ nguyên SL/TP cứng; muốn đóng hết ngay hãy dùng /stop_all PIN).</i>"
    if action == "stop_all":
        futures_sim.toggle_running(False)
        res = futures_live.emergency_stop()
        return (
            "🛑 <b>ĐÃ KÍCH HOẠT DỪNG KHẨN CẤP (EMERGENCY STOP)!</b>\n"
            "• Đã khóa TẮT Auto Future Thật & đóng toàn bộ vị thế thật trên Binance.\n"
            "• Đã tạm dừng Auto Giả lập.\n"
            f"• Trạng thái: {'OK' if res.get('ok') else res.get('error')}"
        )
    return "Lệnh không hợp lệ."


@app.on_event("startup")
async def _startup():
    # Start non-blocking Telegram Notifier & full v7.2.1 Watchdog + Daily + PIN Control listener
    tg_notifier.set_status_provider(_build_telegram_status_text)
    tg_notifier.set_query_provider(_handle_telegram_query)
    tg_notifier.set_action_provider(_handle_telegram_action)
    tg_notifier.set_health_provider(_check_telegram_health_watchdog)
    tg_notifier.set_daily_provider(_build_telegram_daily_summary)
    tg_notifier.register_bot_commands()
    tg_notifier.start()

    # Core Aura F v7.2 Institutional Futures loops (always active, non-blocking)
    asyncio.create_task(poll_futures_sim_loop())
    asyncio.create_task(poll_futures_live_loop())
    asyncio.create_task(poll_local_llm_loop())
    asyncio.create_task(poll_bot_running_loop())

    # Legacy Polymarket / 5m Prediction loops (disabled by default in AURA_PURE_FUTURES=1 for zero lag & zero ISP timeout!)
    if not PURE_FUTURES_MODE:
        asyncio.create_task(poll_binance_loop())
        asyncio.create_task(poll_market_loop())
        asyncio.create_task(poll_book_loop())
        asyncio.create_task(poll_assistant_loop())
        asyncio.create_task(ml_retrain_loop())
        if _is_valid_eth_address(cfg.funder_address):
            asyncio.create_task(poll_positions_loop())
            asyncio.create_task(poll_balance_loop())


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "version": "7.2.1-quant-audited",
        "pure_futures_mode": PURE_FUTURES_MODE,
        "ts": time.time(),
        "assistant_only": cfg.assistant_only,
    }


def _risk_state(pnl: dict) -> str:
    """Approximate the bot's risk-gate state for UI display."""
    if cfg.assistant_only:
        return "ASSISTANT_ONLY"
    if not DB_PATH.exists():
        return "OK"
    if pnl["realized_usd"] <= -cfg.max_daily_loss_usd:
        return "LOSS_CAP"
    # consecutive-loss kill detection
    with db() as c:
        rows = c.execute(
            "SELECT o.token_id, r.winning_token FROM orders o "
            "JOIN resolutions r ON r.condition_id=o.condition_id "
            "WHERE o.status IN ('filled','matched') AND o.dry_run=0 "
            "ORDER BY r.resolved_ts DESC LIMIT 10"
        ).fetchall()
    streak = 0
    for token, winner in rows:
        if token == winner:
            break
        streak += 1
    if streak >= cfg.consecutive_loss_kill:
        return f"LOSS_STREAK({streak})"
    return "OK"


def _filter_active_positions(positions: list[dict]) -> list[dict]:
    """data-api keeps resolved positions in the list at curPrice=0; drop them."""
    out: list[dict] = []
    for p in positions:
        cp = p.get("curPrice")
        sz = p.get("size")
        if cp is None or sz is None:
            continue
        try:
            if float(cp) <= 0.0 or float(sz) <= 0.0:
                continue
        except Exception:
            continue
        out.append(p)
    return out


@app.get("/api/state")
def state():
    m = _state.get("market")
    now = time.time()
    pnl = realized_pnl_today()
    return {
        "now": now,
        "assistant_only": cfg.assistant_only,
        "bot_running": _state["bot_running"],
        "bot_mode": "assistant" if cfg.assistant_only else _state.get("bot_mode", "stopped"),
        "risk_state": _risk_state(pnl),
        "wallet": {
            "eoa": cfg.wallet_address,
            "deposit": cfg.funder_address,
            "balance_pusd": _state.get("balance_pusd"),
            "value_usd": _state.get("value_usd"),
        },
        "market": (
            None
            if not m
            else {
                **m,
                "t_remaining": m["end_ts"] - now,
            }
        ),
        "book_up": _state.get("book_up"),
        "book_down": _state.get("book_down"),
        "assistant": _state.get("assistant"),
        "eth_assistant": _state.get("eth_assistant"),
        "assistant_history": _state.get("assistant_history") or [],
        "local_llm": _state.get("local_llm"),
        "llm_result": _state.get("llm_result"),
        "sim": get_sim_state(),
        "futures_sim": futures_sim.get_state(),
        "futures_live": futures_live.get_state(),
        "binance": binance_bridge.get_state(),
        "positions": _filter_active_positions(_state.get("positions") or []),
        "pnl": pnl,
        "config": {
            "max_entry_price": cfg.max_entry_price,
            "loser_floor": 0.85,
            "seconds_before_close": cfg.seconds_before_close,
            "min_t_remaining_sec": cfg.min_t_remaining_sec,
            "order_size_shares": cfg.order_size_shares,
            "max_open_positions": cfg.max_open_positions,
            "max_daily_loss_usd": cfg.max_daily_loss_usd,
        },
        "decisions": recent_decisions(limit=80),
        "orders": recent_orders(limit=30),
        "errors": _state.get("errors") or {},
    }


@app.post("/api/assistant/retrain")
async def retrain_ml():
    st = await asyncio.to_thread(ml_predictor.train)
    return {"ok": st.get("last_error") is None, "status": st}


@app.post("/api/assistant/llm")
async def run_local_llm(payload: dict[str, Any] = Body(default={})):
    assistant = _state.get("assistant")
    if not assistant or not assistant.get("ok"):
        return {"ok": False, "error": "Chưa có dữ liệu BTC để phân tích."}
    tf = str(payload.get("tf") or "5m")
    model = payload.get("model") or None
    res = await asyncio.to_thread(
        ask_local_llm,
        assistant,
        _state.get("book_up"),
        _state.get("book_down"),
        tf,
        model,
    )
    _state["llm_result"] = res
    return res


@app.post("/api/sim/bet")
async def sim_bet(payload: dict[str, Any] = Body(default={})):
    assistant = _state.get("assistant") or {}
    price = payload.get("entry_price") or assistant.get("price")
    if not price:
        return {"ok": False, "error": "Chưa có giá BTC realtime."}
    now = time.time()
    mode = str(payload.get("mode") or "window")
    window_ts = None
    if mode == "5m":
        settle_ts = now + 300.0
        strike_price = float(price)
    else:
        m = _state.get("market")
        settle_ts = float(m["end_ts"]) if m else (((int(now) // 300) + 1) * 300.0)
        # For "Chốt cuối nến 5m", the official strike price is the 5m candle's OPEN price!
        candles_5m = assistant.get("candles_5m") or []
        if candles_5m:
            window_ts = int(candles_5m[-1]["t"])
            strike_price = float(candles_5m[-1]["o"])
        else:
            strike_price = float(assistant.get("open_5m") or price)
    side = str(payload.get("side") or "")
    use_dynamic = payload.get("payout_rate") == "dynamic" or payload.get("dynamic_odds")
    entry_odds = None
    if use_dynamic:
        entry_odds, payout_rate, src = compute_dynamic_odds(
            side,
            _state.get("book_up"),
            _state.get("book_down"),
            float(assistant.get("delta_pct") or 0.0),
        )
        reason = f"Thủ công · Odds ${entry_odds:.2f} (+{payout_rate*100:.0f}% · {src})"
    else:
        payout_rate = float(payload.get("payout_rate") or 0.80)
        reason = f"Thủ công (+{payout_rate*100:.0f}%)"
    return place_sim_bet(
        side=side,
        stake=float(payload.get("stake") or 0),
        entry_price=strike_price,
        settle_ts=settle_ts,
        payout_rate=payout_rate,
        reason=reason,
        window_ts=window_ts,
        entry_odds=entry_odds,
    )


@app.post("/api/sim/reset")
async def sim_reset(payload: dict[str, Any] = Body(default={})):
    initial = float(payload.get("initial_balance") or 10.0)
    auto_stake = payload.get("auto_stake")
    return reset_sim_account(
        initial_balance=initial,
        auto_stake=float(auto_stake) if auto_stake is not None else None,
    )


@app.post("/api/sim/mode")
async def sim_mode(payload: dict[str, Any] = Body(default={})):
    return set_strategy_mode(str(payload.get("mode") or "v3"))


@app.post("/api/binance/keys")
async def binance_save_keys(payload: dict[str, Any] = Body(default={})):
    r = save_binance_keys(str(payload.get("api_key") or ""), str(payload.get("api_secret") or ""))
    if not r.get("ok"):
        return r
    fl_st = await asyncio.to_thread(futures_live.sync_account)
    st = await asyncio.to_thread(binance_bridge.sync_account) if not PURE_FUTURES_MODE else binance_bridge.get_state()
    if fl_st.get("connected"):
        warn = None
        if not fl_st.get("enable_futures_api"):
            warn = (
                "Đã lưu & kết nối Binance API thành công, nhưng API Key CHƯA BẬT quyền 'Enable Futures' "
                "(hãy thêm Trusted IP trên Binance rồi tích Enable Futures)."
            )
        return {
            "ok": True,
            "error": warn,
            "state": st,
            "futures_live": fl_st,
        }
    return {
        "ok": st.get("connected", False),
        "error": fl_st.get("last_error") or st.get("last_error"),
        "state": st,
        "futures_live": fl_st,
    }


@app.post("/api/binance/config")
async def binance_update_config(payload: dict[str, Any] = Body(default={})):
    r = binance_bridge.update_config(payload)
    st = await asyncio.to_thread(binance_bridge.sync_account)
    return {**r, "state": st}


@app.post("/api/binance/toggle")
async def binance_toggle(payload: dict[str, Any] = Body(default={})):
    want = bool(payload.get("enabled", False))
    if want:
        st = await asyncio.to_thread(binance_bridge.sync_account)
        if not st.get("connected"):
            return {"ok": False, "error": st.get("last_error") or "Chưa kết nối được Binance API."}
        if st.get("locked_reason"):
            return {"ok": False, "error": st.get("locked_reason")}
        binance_bridge.auto_enabled = True
    else:
        binance_bridge.auto_enabled = False
    return {"ok": True, "state": binance_bridge.get_state()}


@app.post("/api/binance/sync")
async def binance_sync():
    st = await asyncio.to_thread(binance_bridge.sync_account)
    return {"ok": st.get("connected", False), "state": st}


@app.post("/api/binance/emergency_stop")
async def binance_emergency_stop():
    return await asyncio.to_thread(binance_bridge.emergency_stop)


@app.post("/api/binance/dismiss_cooldown")
async def binance_dismiss_cooldown():
    return await asyncio.to_thread(binance_bridge.dismiss_cooldown_now)


@app.post("/api/futures_sim/config")
async def futures_sim_config(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(futures_sim.update_config, payload)


@app.post("/api/futures_sim/toggle")
async def futures_sim_toggle(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(futures_sim.toggle_running, bool(payload.get("running", False)))


@app.post("/api/futures_sim/reset")
async def futures_sim_reset(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(
        futures_sim.reset_account,
        float(payload.get("initial_balance") or 12.0),
        float(payload["target_equity_usd"]) if payload.get("target_equity_usd") is not None else None,
        float(payload["max_loss_pct"]) if payload.get("max_loss_pct") is not None else None,
    )


@app.post("/api/futures_sim/close")
async def futures_sim_close(payload: dict[str, Any] = Body(default={})):
    tid = payload.get("trade_id")
    return await asyncio.to_thread(
        futures_sim.close_trade_now,
        int(tid) if tid is not None else None,
        str(payload.get("reason") or "Đóng thủ công"),
    )


@app.post("/api/futures_live/config")
async def futures_live_config(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(futures_live.update_config, payload)


@app.post("/api/futures_live/sync")
async def futures_live_sync():
    st = await asyncio.to_thread(futures_live.sync_account)
    return {"ok": st.get("connected", False), "state": st}


@app.post("/api/futures_live/toggle")
async def futures_live_toggle(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(futures_live.toggle_auto, bool(payload.get("enabled", False)))


@app.post("/api/futures_live/close")
async def futures_live_close(payload: dict[str, Any] = Body(default={})):
    sym = payload.get("symbol") or None
    return await asyncio.to_thread(
        futures_live.close_position_now,
        str(sym) if sym else None,
        str(payload.get("reason") or "Đóng thủ công"),
    )


@app.post("/api/futures_live/emergency_stop")
async def futures_live_emergency_stop():
    return await asyncio.to_thread(futures_live.emergency_stop)


@app.get("/api/telegram/status")
async def telegram_status():
    return tg_notifier.get_public_status()


@app.post("/api/telegram/config")
async def telegram_config(payload: dict[str, Any] = Body(default={})):
    return await asyncio.to_thread(
        tg_notifier.configure,
        str(payload.get("bot_token") or ""),
        str(payload.get("chat_id") or ""),
    )


@app.post("/api/telegram/test")
async def telegram_test():
    return await asyncio.to_thread(tg_notifier.send_test)


@app.post("/api/tray/launch")
async def launch_tray():
    """Launch Aura Windows System Tray icon silently so the user can close Chrome to save RAM/CPU."""
    import subprocess
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    tray_script = ROOT / "scripts" / "aura_tray.py"
    if not tray_script.exists():
        return {"ok": False, "error": "Không tìm thấy scripts/aura_tray.py"}
    exe = str(pythonw if pythonw.exists() else (ROOT / ".venv" / "Scripts" / "python.exe"))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen([exe, str(tray_script)], cwd=str(ROOT), creationflags=creationflags)
    return {"ok": True}


@app.get("/api/events")
def events(since_decision: int = Query(0), since_order: int = Query(0)):
    return {
        "decisions": recent_decisions(limit=200, since_id=since_decision),
        "orders": recent_orders(limit=50, since_id=since_order),
    }


# Serve built UI directly so users only need to open http://127.0.0.1:8787
UI_DIST = ROOT / "ui" / "dist"
if UI_DIST.exists():
    app.mount("/", StaticFiles(directory=str(UI_DIST), html=True), name="ui")
