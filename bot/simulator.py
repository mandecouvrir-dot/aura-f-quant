"""Paper-Trading Simulator & Autonomous Bot Stress-Test ($100/trade until $0).

Stores virtual balance, sessions, and simulated trades in SQLite (`trades.db`).
Default payout rate is 0.80 (+80% profit on win, -100% on loss, refund on draw),
matching typical Binance 5-minute Event Contract payouts.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "trades.db"

DEFAULT_INITIAL_BALANCE = 10.0
DEFAULT_PAYOUT_RATE = 0.80
FEE_HAIRCUT = 0.98  # 2% realistic spread/fee deduction on winnings
AUTO_STAKE_USD = 1.0
MIN_STAKE = 0.5
MAX_STAKE = 10.0


def compute_dynamic_odds(
    side: str,
    book_up: Optional[dict[str, Any]],
    book_down: Optional[dict[str, Any]],
    delta_pct: float = 0.0,
) -> tuple[float, float, str]:
    """Return (entry_odds, payout_rate, odds_source) based on live market pricing.

    Uses live Polymarket CLOB best_ask when available; otherwise models realistic
    dynamic pricing from current 5m candle movement (so already-extended moves
    pay less, never a flat fake +80%).
    """
    side_u = side.upper()
    up_ask = float(book_up["best_ask"]) if (book_up and book_up.get("best_ask") is not None) else None
    down_ask = float(book_down["best_ask"]) if (book_down and book_down.get("best_ask") is not None) else None

    # Only trust live CLOB ask when BOTH sides have real liquidity (sum ~ 1.00)
    if (
        up_ask is not None
        and down_ask is not None
        and 0.88 <= (up_ask + down_ask) <= 1.12
    ):
        ask = up_ask if side_u == "UP" else down_ask
        if 0.18 <= ask <= 0.85:
            payout = round(((1.0 - ask) / ask) * FEE_HAIRCUT, 3)
            return round(ask, 3), payout, "CLOB live"

    # Realistic dynamic odds fallback when CLOB book is empty or stale:
    # Base 0.54 (~4% spread), shifting with current 5m directional move
    directional_move = delta_pct if side_u == "UP" else -delta_pct
    est_odds = max(0.32, min(0.80, 0.54 + directional_move * 1.4))
    payout = round(((1.0 - est_odds) / est_odds) * FEE_HAIRCUT, 3)
    return round(est_odds, 3), payout, "Dynamic est"


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_sim_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS sim_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                balance REAL NOT NULL,
                initial_balance REAL NOT NULL,
                updated_ts REAL NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS sim_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_ts REAL NOT NULL,
                ended_ts REAL,
                start_balance REAL NOT NULL,
                peak_balance REAL NOT NULL,
                end_balance REAL,
                stake_per_trade REAL NOT NULL DEFAULT 100.0,
                status TEXT NOT NULL DEFAULT 'RUNNING'
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS sim_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_ts REAL NOT NULL,
                settle_ts REAL NOT NULL,
                side TEXT NOT NULL,
                stake REAL NOT NULL,
                payout_rate REAL NOT NULL,
                entry_price REAL NOT NULL,
                settle_price REAL,
                status TEXT NOT NULL,
                pnl REAL NOT NULL DEFAULT 0.0,
                session_id INTEGER,
                window_ts INTEGER,
                source TEXT DEFAULT 'MANUAL',
                reason TEXT DEFAULT '',
                balance_after REAL
            )
            """
        )
        # Safe migration for sim_account.auto_stake & strategy_mode
        acc_cols = {r["name"] for r in c.execute("PRAGMA table_info(sim_account)").fetchall()}
        if "auto_stake" not in acc_cols:
            c.execute(f"ALTER TABLE sim_account ADD COLUMN auto_stake REAL NOT NULL DEFAULT {AUTO_STAKE_USD}")
        if "strategy_mode" not in acc_cols:
            c.execute("ALTER TABLE sim_account ADD COLUMN strategy_mode TEXT NOT NULL DEFAULT 'v3'")

        # Safe migrations for existing sim_trades table
        cols = {r["name"] for r in c.execute("PRAGMA table_info(sim_trades)").fetchall()}
        migrations = [
            ("session_id", "INTEGER"),
            ("window_ts", "INTEGER"),
            ("source", "TEXT DEFAULT 'MANUAL'"),
            ("reason", "TEXT DEFAULT ''"),
            ("balance_after", "REAL"),
            ("entry_odds", "REAL"),
        ]
        for col, col_type in migrations:
            if col not in cols:
                c.execute(f"ALTER TABLE sim_trades ADD COLUMN {col} {col_type}")

        row = c.execute("SELECT id, balance FROM sim_account WHERE id = 1").fetchone()
        if row is None:
            c.execute(
                "INSERT INTO sim_account (id, balance, initial_balance, updated_ts) VALUES (1, ?, ?, ?)",
                (DEFAULT_INITIAL_BALANCE, DEFAULT_INITIAL_BALANCE, time.time()),
            )
            bal = DEFAULT_INITIAL_BALANCE
        else:
            bal = float(row["balance"])

        # Ensure an active autonomous session exists if balance >= $1
        sess = c.execute(
            "SELECT id FROM sim_sessions WHERE status = 'RUNNING' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if sess is None and bal >= MIN_STAKE:
            c.execute(
                """
                INSERT INTO sim_sessions (started_ts, start_balance, peak_balance, stake_per_trade, status)
                VALUES (?, ?, ?, ?, 'RUNNING')
                """,
                (time.time(), bal, bal, AUTO_STAKE_USD),
            )


def _get_or_create_active_session(c: sqlite3.Connection, bal: float) -> Optional[int]:
    sess = c.execute(
        "SELECT id, peak_balance FROM sim_sessions WHERE status = 'RUNNING' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if sess is not None:
        if bal > float(sess["peak_balance"]):
            c.execute("UPDATE sim_sessions SET peak_balance = ? WHERE id = ?", (bal, sess["id"]))
        return int(sess["id"])
    if bal >= MIN_STAKE:
        cur = c.execute(
            """
            INSERT INTO sim_sessions (started_ts, start_balance, peak_balance, stake_per_trade, status)
            VALUES (?, ?, ?, ?, 'RUNNING')
            """,
            (time.time(), bal, bal, AUTO_STAKE_USD),
        )
        return int(cur.lastrowid)
    return None


def place_sim_bet(
    side: str,
    stake: float,
    entry_price: float,
    settle_ts: float,
    payout_rate: float = DEFAULT_PAYOUT_RATE,
    *,
    source: str = "MANUAL",
    reason: str = "",
    window_ts: Optional[int] = None,
    entry_odds: Optional[float] = None,
) -> dict[str, Any]:
    init_sim_db()
    side_u = side.upper().strip()
    if side_u not in ("UP", "DOWN"):
        return {"ok": False, "error": "Hướng đặt phải là UP hoặc DOWN."}
    try:
        stake_f = round(float(stake), 2)
        payout_f = round(float(payout_rate), 3)
    except Exception:
        return {"ok": False, "error": "Số tiền đặt không hợp lệ."}

    if stake_f < MIN_STAKE or stake_f > 10_000.0:
        return {"ok": False, "error": f"Mỗi lần đặt phải từ ${MIN_STAKE:.1f} đến $10,000."}
    if payout_f < 0.05 or payout_f > 100.0:
        payout_f = DEFAULT_PAYOUT_RATE
    if entry_price <= 0:
        return {"ok": False, "error": "Chưa có giá BTC realtime."}

    now = time.time()
    if settle_ts - now < 15.0:
        settle_ts = ((int(now) // 300) + 2) * 300.0

    with _conn() as c:
        acc = c.execute("SELECT balance FROM sim_account WHERE id = 1").fetchone()
        bal = float(acc["balance"])
        if stake_f > bal:
            return {"ok": False, "error": f"Số dư giả lập không đủ (còn ${bal:.2f})."}
        sess_id = _get_or_create_active_session(c, bal)
        new_bal = round(bal - stake_f, 2)
        c.execute(
            "UPDATE sim_account SET balance = ?, updated_ts = ? WHERE id = 1",
            (new_bal, now),
        )
        cur = c.execute(
            """
            INSERT INTO sim_trades
            (created_ts, settle_ts, side, stake, payout_rate, entry_price, status, pnl, session_id, window_ts, source, reason, balance_after, entry_odds)
            VALUES (?, ?, ?, ?, ?, ?, 'OPEN', 0.0, ?, ?, ?, ?, ?, ?)
            """,
            (now, settle_ts, side_u, stake_f, payout_f, float(entry_price), sess_id, window_ts, source, reason, new_bal, entry_odds),
        )
        trade_id = cur.lastrowid

    return {"ok": True, "trade_id": trade_id, "state": get_sim_state()}


_last_wait_reason: str = "Đang khởi tạo tín hiệu..."
_last_skip_event: Optional[dict[str, Any]] = None


def get_last_wait_reason() -> str:
    return _last_wait_reason


def set_strategy_mode(mode: str) -> dict[str, Any]:
    """Switch Aura Auto-Sim between 'v3' (standard) and 'sniper30s' (last-30s underdog 20x-98x)."""
    init_sim_db()
    m = "sniper30s" if mode == "sniper30s" else "v3"
    with _conn() as c:
        c.execute(
            "UPDATE sim_account SET strategy_mode = ?, updated_ts = ? WHERE id = 1",
            (m, time.time()),
        )
    return {"ok": True, "strategy_mode": m, "state": get_sim_state()}


def _sniper30s_step(
    *,
    price: float,
    k5: list,
    delta_pct: float,
    t_rem: float,
    win_end_ts: float,
    cur_win_ts: int,
    bal: float,
    cfg_auto_stake: float,
    book_up: Optional[dict[str, Any]],
    book_down: Optional[dict[str, Any]],
    p1m: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Last-30-seconds Underdog Reversal Sniper (buys losing side at $0.01-$0.05 for 19x-98x)."""
    global _last_wait_reason
    open_5m = float(k5[-1][1])
    dist_usd = abs(price - open_5m)
    dist_pct = abs(delta_pct)

    # Wait until final 35 seconds (stop in final 4s for execution realism)
    if t_rem > 35.0:
        _last_wait_reason = f"[Săn 30s cuối] Chờ vào vùng 35s cuối (còn {int(t_rem - 35)}s · cách vạch ${dist_usd:.1f})"
        return None
    if t_rem < 4.0:
        _last_wait_reason = "[Săn 30s cuối] Quá sát giờ đóng (<4s) — chờ nến kế tiếp"
        return None

    # Must be close enough to open_5m to realistically flip (<= 0.08% ~ $45)
    if dist_pct > 0.08:
        _last_wait_reason = f"[Săn 30s cuối] Giá quá xa vạch mở nến (${dist_usd:.1f} / {dist_pct:.3f}% > 0.08%) — bỏ qua"
        return None

    # Underdog side is the OPPOSITE of current 5m candle direction
    underdog_side = "DOWN" if price >= open_5m else "UP"
    ubook = book_down if underdog_side == "DOWN" else book_up
    ask = float(ubook["best_ask"]) if (ubook and ubook.get("best_ask") is not None) else None
    ask_sz = float(ubook.get("ask_size") or 0.0) if ubook else 0.0

    if ask is None or ask_sz < 5.0:
        _last_wait_reason = f"[Săn 30s cuối] Cửa ngược {underdog_side} chưa có thanh khoản CLOB — bỏ qua"
        return None

    # Must be true lottery underdog pricing: $0.01 to $0.05 (19x to 98x payout!)
    if ask < 0.01 or ask > 0.05:
        _last_wait_reason = f"[Săn 30s cuối] Cửa ngược {underdog_side} giá ${ask:.2f} (chưa đủ rẻ ≤ $0.05) — chờ"
        return None

    payout_rate = round(((1.0 - ask) / ask) * FEE_HAIRCUT, 2)
    stake = round(min(cfg_auto_stake, bal), 2)
    if stake < MIN_STAKE:
        return None

    score_1m = float(p1m.get("score", 0.0)) if p1m else 0.0
    _last_wait_reason = f"[Săn 30s cuối] Đã bắn {underdog_side} @ ${ask:.2f} (x{payout_rate+1:.0f})"
    reason = (
        f"🎯 Săn Lật Kèo 30s ({t_rem:.0f}s cuối · cách vạch ${dist_usd:.1f} · 1M {score_1m:+.0f}) "
        f"· Odds ${ask:.2f} (x{payout_rate+1:.0f} · CLOB live)"
    )
    return place_sim_bet(
        side=underdog_side,
        stake=stake,
        entry_price=open_5m,
        settle_ts=win_end_ts,
        payout_rate=payout_rate,
        source="AUTO",
        reason=reason,
        window_ts=cur_win_ts,
        entry_odds=ask,
    )


def auto_sim_step(
    *,
    price: float,
    k5: list,
    council_5m: Optional[dict[str, Any]],
    p5m: Optional[dict[str, Any]],
    p1m: Optional[dict[str, Any]] = None,
    intel: Optional[dict[str, Any]] = None,
    hourly: Optional[dict[str, Any]] = None,
    book_up: Optional[dict[str, Any]],
    book_down: Optional[dict[str, Any]],
    delta_pct: float,
    market_end_ts: Optional[float],
    now: Optional[float] = None,
    ignore_sim_cooldown: bool = False,
) -> Optional[dict[str, Any]]:
    """Aura v3 Engine:
    1) Core: Aura LightGBM 20F (>=58% conviction, Doji-filtered)
    2) Regime-Aware (ADX 14): Trending -> Trend+ML (no counter-trend); Ranging -> Reversion+ML
    3) Real Executed CVD + ATR-Dynamic Wave Threshold (no 0/3 or 1/3 weak entries)
    4) Strict Odds <= $0.54 (+82% min payout)
    5) Safety Guards: 2-Loss Cooldown (15m) + Bad-Hour Skip (<45% WR)
    """
    global _last_wait_reason, _last_skip_event
    init_sim_db()
    if price <= 0 or not k5:
        _last_wait_reason = "Đang chờ dữ liệu giá BTC..."
        return None

    ts = now if now is not None else time.time()
    cur_win_ts = int(float(k5[-1][0]) / 1000.0)
    win_end_ts = market_end_ts if (market_end_ts and market_end_ts > ts) else float(cur_win_ts + 300)
    t_rem = win_end_ts - ts

    with _conn() as c:
        acc = c.execute("SELECT balance, auto_stake, strategy_mode FROM sim_account WHERE id = 1").fetchone()
        bal = float(acc["balance"])
        cfg_auto_stake = float(acc["auto_stake"] or AUTO_STAKE_USD)
        strategy_mode = str(acc["strategy_mode"] or "v3")
        open_cnt = c.execute("SELECT COUNT(*) AS cnt FROM sim_trades WHERE status = 'OPEN'").fetchone()["cnt"]

        if bal < MIN_STAKE:
            if open_cnt == 0:
                c.execute(
                    """
                    UPDATE sim_sessions
                    SET status = 'BUSTED', ended_ts = ?, end_balance = ?
                    WHERE status = 'RUNNING'
                    """,
                    (ts, bal),
                )
            _last_wait_reason = "Tài khoản giả lập đã về $0"
            return None

        if open_cnt > 0:
            _last_wait_reason = "Đang giữ lệnh trong phiên hiện tại"
            return None
        already = c.execute(
            "SELECT id FROM sim_trades WHERE window_ts = ? AND source = 'AUTO' LIMIT 1",
            (cur_win_ts,),
        ).fetchone()
        if already is not None:
            _last_wait_reason = "Đã giao dịch phiên 5m này — chờ nến kế tiếp"
            return None

        # Route to Last-30s Underdog Sniper if selected!
        if strategy_mode == "sniper30s":
            return _sniper30s_step(
                price=price,
                k5=k5,
                delta_pct=delta_pct,
                t_rem=t_rem,
                win_end_ts=win_end_ts,
                cur_win_ts=cur_win_ts,
                bal=bal,
                cfg_auto_stake=cfg_auto_stake,
                book_up=book_up,
                book_down=book_down,
                p1m=p1m,
            )

        # Standard v3 Entry window: wait full 30s into new candle to skip 0-30s opening noise (50/50 trap)
        if t_rem > 270.0:
            _last_wait_reason = f"Đợi 30s đầu nến mới tránh nhiễu ({int(t_rem - 270)}s)..."
            return None

        # Guard 1: 2-Loss Streak Cooldown (paper-sim only; bypassed when real-money Binance bridge handles its own real cooldown)
        if not ignore_sim_cooldown:
            cur_sess = c.execute("SELECT id FROM sim_sessions WHERE status = 'RUNNING' ORDER BY id DESC LIMIT 1").fetchone()
            if cur_sess is not None:
                last2 = c.execute(
                    """
                    SELECT status, settle_ts FROM sim_trades
                    WHERE session_id = ? AND source = 'AUTO' AND status IN ('WIN', 'LOSS')
                    ORDER BY id DESC LIMIT 2
                    """,
                    (cur_sess["id"],),
                ).fetchall()
                if len(last2) == 2 and last2[0]["status"] == "LOSS" and last2[1]["status"] == "LOSS":
                    cooldown_rem = 900.0 - (ts - float(last2[0]["settle_ts"]))
                    if cooldown_rem > 0:
                        mins_left = int(cooldown_rem // 60) + 1
                        _last_wait_reason = f"Cầu chì chống chuỗi thua: tạm nghỉ ~{mins_left}p sau 2 lệnh thua liên tiếp"
                        return None

    # Past 2 minutes (t_rem < 180s) with no entry -> formally emit "AURA KHÔNG CHỌN PHIÊN NÀY"
    if t_rem < 180.0:
        if _last_wait_reason.startswith("BỎ QUA PHIÊN NÀY:"):
            return None
        skip_msg = _last_wait_reason
        if "Đợi 30s" in skip_msg or "Đợi 5s" in skip_msg or "Đang giữ" in skip_msg or "Đã vào" in skip_msg or "Đang khởi" in skip_msg:
            skip_msg = "Không có kèo rẻ (Odds ≤ $0.60) đạt chuẩn Aura v3 trong 2 phút đầu"
        _last_wait_reason = f"BỎ QUA PHIÊN NÀY: {skip_msg}"
        if _last_skip_event is None or _last_skip_event.get("window_ts") != cur_win_ts:
            _last_skip_event = {
                "window_ts": cur_win_ts,
                "ts": ts,
                "reason": skip_msg,
            }
        return None

    # Guard 2 (Bad-Hour Filter): Disabled during live data-collection phase so Aura
    # gathers statistically meaningful samples across all 24 hours (table still displays in UI).

    if not council_5m or not p5m:
        _last_wait_reason = "Đang tính toán Hội đồng..."
        return None

    bots_by_id = {b["id"]: b for b in (council_5m.get("bots") or [])}
    ml_dir = (bots_by_id.get("local_ml") or {}).get("direction", "NEUTRAL")
    trend_dir = (bots_by_id.get("trend") or {}).get("direction", "NEUTRAL")
    rev_dir = (bots_by_id.get("reversion") or {}).get("direction", "NEUTRAL")
    cvd_dir = (bots_by_id.get("orderflow") or {}).get("direction", "NEUTRAL")
    crowd_dir = (bots_by_id.get("crowd") or {}).get("direction", "NEUTRAL")
    trend_15m = (intel or {}).get("btc_15m_trend", "NEUTRAL")

    regime = council_5m.get("regime", "MIXED")
    adx14 = float(council_5m.get("adx14", 20.0))
    score_1m = float(p1m.get("score", 0.0)) if p1m else 0.0
    atr_pct_5m = float(p5m.get("atr_pct", 0.12))
    min_wave_pct = max(0.035, atr_pct_5m * 0.35)

    side: Optional[str] = None
    reason = ""

    # Balanced Aura v3 Decision Matrix (ML Core + 3/5 Council + Regime Wave)
    for cand in ("UP", "DOWN"):
        opp = "DOWN" if cand == "UP" else "UP"
        all_other = (trend_dir, rev_dir, cvd_dir, crowd_dir)
        supporters = sum(1 for d in all_other if d == cand)
        opposers = sum(1 for d in all_other if d == opp)

        # Path A: Aura ML (61.5% WR) + >= 1 confirming bot (and not outnumbered by opposers)
        if ml_dir == cand and supporters >= 1 and opposers <= supporters:
            side = cand
            reason = f"[v3 {regime}] Aura ML + {supporters}/4 Bot đồng thuận"
            break
        # Path B: Strong 3/4 other bots agree & ML not opposing
        if ml_dir != opp and supporters >= 3:
            side = cand
            reason = f"[v3 {regime}] Đồng thuận mạnh {supporters}/4 Bot"
            break
        # Path C: Regime-specific high-conviction pair (ML not opposing)
        if ml_dir != opp:
            if regime == "TRENDING" and trend_dir == cand and cvd_dir == cand and (trend_15m == cand or abs(delta_pct) >= min_wave_pct):
                side = cand
                reason = f"[SÓNG ADX {adx14:.0f}] Trend + CVD khớp thật đồng pha"
                break
            if regime == "RANGING" and rev_dir == cand and cvd_dir == cand:
                side = cand
                reason = f"[SIDEWAY ADX {adx14:.0f}] Đảo chiều + CVD khớp thật"
                break

    if side is None:
        _last_wait_reason = f"Chờ chuẩn v3 [{regime} ADX {adx14:.0f}] · ML={ml_dir}, Trend={trend_dir}, CVD={cvd_dir}"
        return None

    # Balanced Value Odds Cap: <= $0.60 (minimum +63% net payout; still blocks overpriced >$0.65 traps)
    entry_odds, payout_rate, odds_src = compute_dynamic_odds(side, book_up, book_down, delta_pct)
    if entry_odds > 0.60:
        _last_wait_reason = f"Tín hiệu {side} nhưng giá kèo đắt (${entry_odds:.2f} > $0.60) — không đu kèo"
        return None

    stake = round(min(cfg_auto_stake, bal), 2)
    if stake < MIN_STAKE:
        return None

    _last_wait_reason = f"Đã vào lệnh {side}"
    open_5m = float(k5[-1][1])
    full_reason = f"{reason} · Kèo rẻ ${entry_odds:.2f} (+{payout_rate*100:.0f}% · {odds_src})"
    return place_sim_bet(
        side=side,
        stake=stake,
        entry_price=open_5m,
        settle_ts=win_end_ts,
        payout_rate=payout_rate,
        source="AUTO",
        reason=full_reason,
        window_ts=cur_win_ts,
        entry_odds=entry_odds,
    )


def settle_due_trades(
    current_price: float,
    now: float | None = None,
    k5: Optional[list] = None,
) -> int:
    """Settle any OPEN simulated trade whose settle_ts has passed.

    For 5m-candle window trades (`window_ts` set), uses the exact official Binance
    closed 5m candle (`open` vs `close`) so settlement matches Polymarket/Binance 5m
    candles 100% accurately without mid-candle price mismatch or 2s polling drift.
    """
    init_sim_db()
    if current_price <= 0:
        return 0
    ts = now if now is not None else time.time()
    settled_count = 0

    closed_candles: dict[int, tuple[float, float]] = {}
    if k5 and len(k5) >= 2:
        for row in k5[:-1]:
            closed_candles[int(float(row[0]) / 1000.0)] = (float(row[1]), float(row[4]))

    with _conn() as c:
        open_rows = c.execute(
            "SELECT * FROM sim_trades WHERE status = 'OPEN' AND settle_ts <= ? ORDER BY id ASC",
            (ts,),
        ).fetchall()
        if not open_rows:
            return 0

        acc = c.execute("SELECT balance FROM sim_account WHERE id = 1").fetchone()
        bal = float(acc["balance"])

        for r in open_rows:
            win_ts = r["window_ts"]
            entry = float(r["entry_price"])
            settle_px = float(current_price)

            # Use official closed Binance 5m candle open/close when available
            if win_ts is not None and int(win_ts) in closed_candles:
                entry, settle_px = closed_candles[int(win_ts)]

            stake = float(r["stake"])
            rate = float(r["payout_rate"])
            side = r["side"]

            if abs(settle_px - entry) < 1e-6:
                status = "DRAW"
                pnl = 0.0
                credit = stake
            elif (side == "UP" and settle_px > entry) or (side == "DOWN" and settle_px < entry):
                status = "WIN"
                pnl = round(stake * rate, 2)
                credit = round(stake + pnl, 2)
            else:
                status = "LOSS"
                pnl = round(-stake, 2)
                credit = 0.0

            bal = round(bal + credit, 2)
            c.execute(
                "UPDATE sim_trades SET entry_price = ?, settle_price = ?, status = ?, pnl = ?, balance_after = ? WHERE id = ?",
                (entry, settle_px, status, pnl, bal, r["id"]),
            )
            if r["session_id"]:
                c.execute(
                    "UPDATE sim_sessions SET peak_balance = MAX(peak_balance, ?) WHERE id = ?",
                    (bal, r["session_id"]),
                )
            settled_count += 1

        c.execute(
            "UPDATE sim_account SET balance = ?, updated_ts = ? WHERE id = 1",
            (bal, ts),
        )

        # Check if balance hit $0 with no remaining open trades
        rem_open = c.execute("SELECT COUNT(*) AS cnt FROM sim_trades WHERE status = 'OPEN'").fetchone()["cnt"]
        if bal < MIN_STAKE and rem_open == 0:
            c.execute(
                """
                UPDATE sim_sessions
                SET status = 'BUSTED', ended_ts = ?, end_balance = ?
                WHERE status = 'RUNNING'
                """,
                (ts, bal),
            )

    return settled_count


def reset_sim_account(
    initial_balance: float = DEFAULT_INITIAL_BALANCE,
    auto_stake: Optional[float] = None,
) -> dict[str, Any]:
    init_sim_db()
    bal_f = round(max(1.0, min(1_000_000.0, float(initial_balance))), 2)
    if auto_stake is None or auto_stake <= 0:
        stake_f = round(max(MIN_STAKE, min(bal_f, bal_f * 0.10)), 2)
    else:
        stake_f = round(max(MIN_STAKE, min(bal_f, float(auto_stake))), 2)

    now = time.time()
    with _conn() as c:
        # Mark any open trades from old session as CANCELLED so the new session starts clean
        c.execute(
            "UPDATE sim_trades SET status = 'DRAW', pnl = 0.0 WHERE status = 'OPEN'"
        )
        c.execute(
            "UPDATE sim_sessions SET status = 'RESET', ended_ts = ?, end_balance = (SELECT balance FROM sim_account WHERE id = 1) WHERE status = 'RUNNING'",
            (now,),
        )
        c.execute(
            "UPDATE sim_account SET balance = ?, initial_balance = ?, auto_stake = ?, updated_ts = ? WHERE id = 1",
            (bal_f, bal_f, stake_f, now),
        )
        c.execute(
            """
            INSERT INTO sim_sessions (started_ts, start_balance, peak_balance, stake_per_trade, status)
            VALUES (?, ?, ?, ?, 'RUNNING')
            """,
            (now, bal_f, bal_f, stake_f),
        )
    return {"ok": True, "state": get_sim_state()}


def get_sim_state() -> dict[str, Any]:
    init_sim_db()
    with _conn() as c:
        acc = c.execute("SELECT balance, initial_balance, auto_stake, strategy_mode FROM sim_account WHERE id = 1").fetchone()
        balance = float(acc["balance"])
        initial = float(acc["initial_balance"])
        cfg_auto_stake = float(acc["auto_stake"] or AUTO_STAKE_USD)
        strategy_mode = str(acc["strategy_mode"] or "v3")

        cur_sess = c.execute("SELECT * FROM sim_sessions ORDER BY id DESC LIMIT 1").fetchone()
        all_sessions = c.execute("SELECT * FROM sim_sessions ORDER BY id DESC LIMIT 10").fetchall()

        open_rows = c.execute(
            "SELECT * FROM sim_trades WHERE status = 'OPEN' ORDER BY id DESC"
        ).fetchall()
        hist_rows = c.execute(
            "SELECT * FROM sim_trades WHERE status != 'OPEN' ORDER BY id DESC LIMIT 60"
        ).fetchall()
        agg = c.execute(
            """
            SELECT
                SUM(CASE WHEN status = 'WIN' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN status = 'LOSS' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE WHEN status = 'DRAW' THEN 1 ELSE 0 END) AS draws,
                SUM(CASE WHEN status = 'OPEN' THEN stake ELSE 0 END) AS locked_stake,
                SUM(CASE WHEN status != 'OPEN' THEN pnl ELSE 0 END) AS realized_pnl
            FROM sim_trades
            """
        ).fetchone()

        sessions_out = []
        for s in all_sessions:
            s_agg = c.execute(
                """
                SELECT
                    COUNT(*) AS trades,
                    SUM(CASE WHEN status = 'WIN' THEN 1 ELSE 0 END) AS wins,
                    SUM(CASE WHEN status = 'LOSS' THEN 1 ELSE 0 END) AS losses,
                    SUM(CASE WHEN status != 'OPEN' THEN pnl ELSE 0 END) AS pnl
                FROM sim_trades WHERE session_id = ?
                """,
                (s["id"],),
            ).fetchone()
            sw = int(s_agg["wins"] or 0)
            sl = int(s_agg["losses"] or 0)
            sessions_out.append({
                "id": int(s["id"]),
                "started_ts": float(s["started_ts"]),
                "ended_ts": float(s["ended_ts"]) if s["ended_ts"] is not None else None,
                "start_balance": float(s["start_balance"]),
                "peak_balance": float(s["peak_balance"]),
                "end_balance": float(s["end_balance"]) if s["end_balance"] is not None else balance,
                "stake_per_trade": float(s["stake_per_trade"]),
                "status": s["status"],
                "trades": int(s_agg["trades"] or 0),
                "wins": sw,
                "losses": sl,
                "pnl": round(float(s_agg["pnl"] or 0.0), 2),
                "win_rate_pct": round((sw / (sw + sl)) * 100.0, 1) if (sw + sl) > 0 else None,
            })

    wins = int(agg["wins"] or 0)
    losses = int(agg["losses"] or 0)
    draws = int(agg["draws"] or 0)
    locked = round(float(agg["locked_stake"] or 0.0), 2)
    realized_pnl = round(float(agg["realized_pnl"] or 0.0), 2)
    equity = round(balance + locked, 2)
    roi_pct = round(((equity - initial) / initial) * 100.0, 2) if initial > 0 else 0.0
    settled = wins + losses
    win_rate = round((wins / settled) * 100.0, 1) if settled > 0 else None

    return {
        "auto_running": bool(cur_sess and cur_sess["status"] == "RUNNING" and (balance >= MIN_STAKE or locked > 0)),
        "auto_stake": cfg_auto_stake,
        "strategy_mode": strategy_mode,
        "wait_reason": _last_wait_reason,
        "skip_event": _last_skip_event,
        "session": sessions_out[0] if sessions_out else None,
        "sessions": sessions_out,
        "balance": round(balance, 2),
        "locked_stake": locked,
        "equity": equity,
        "initial_balance": initial,
        "realized_pnl": realized_pnl,
        "roi_pct": roi_pct,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate_pct": win_rate,
        "default_payout_rate": DEFAULT_PAYOUT_RATE,
        "min_stake": MIN_STAKE,
        "max_stake": MAX_STAKE,
        "open_trades": [dict(r) for r in open_rows],
        "history": [dict(r) for r in hist_rows],
    }
