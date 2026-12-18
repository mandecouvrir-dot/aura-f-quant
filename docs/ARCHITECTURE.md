# 🏗️ System Architecture, Latency Budget & Failure Modes — Aura F v7.2.1

This document describes how **Aura F v7.2.1** ingests market data, evaluates multi-timeframe signals, enforces risk controls, and handles network/exchange failure modes.

---

## 1. High-Level Architecture

```mermaid
flowchart LR
    A["Binance USD-M Futures\nfapi.binance.com"] -->|4H & 1D Closed Klines\nstrict shift(1)| B["Signal Engine\nbot/futures_sim.py"]
    B --> C["4-Bot Signal Council\nEMA + RSI + CVD + 1D HTF"]
    C --> D["3-Tier Drawdown Brake\n& Adaptive Fog Radar"]
    D -->|Paper Mode| E["Virtual Execution\nSQLite trades.db"]
    D -->|Live Mode| F["Live Engine\nbot/futures_live.py"]
    F -->|POST /fapi/v1/order\nMARKET + ISOLATED| A
    F -->|POST /fapi/v1/algoOrder\nSL / TP / Trailing| A
    F -->|Realized PnL\n/fapi/v1/income| G["8H Direction\nCircuit Breaker"]
    E --> H["FastAPI Server\nserver/dashboard.py"]
    F --> H
    H -->|REST /api/state| I["React 5-Lang UI\nui/src/App.tsx"]
    F -->|Alerts| J["Telegram Bot\nbot/telegram_notify.py"]
```

---

## 2. Execution & Network Latency Budget

Aura F v7.2.1 is a **higher-timeframe swing engine (`4H + 1D`)**, **not** an ultra-low-latency HFT market maker. Its latency architecture deliberately separates **entry decision latency** (tolerant of seconds) from **risk exit latency** (sub-millisecond on Binance matching engine):

| Path | Mechanism | Typical Latency | Why It Matters |
|---|---|---:|---|
| **Market Data Ingestion** | `ThreadPoolExecutor` parallel REST fetch of closed `4H` & `1D` klines (`fapi.binance.com`) | `~400–900 ms` across 21 assets | Signals trigger only on closed 4H bar boundaries (`00:00, 04:00, 08:00... UTC`) |
| **Entry Execution** | Signed `POST /fapi/v1/order` (`MARKET`, `ISOLATED`, `5x`) | `~80–250 ms` (depends on VPS region vs Tokyo/AWS ap-northeast-1) | Acceptable for `SL 3.0% / TP 10.0%` swing targets; modeled with `0.04%–0.10%` slippage |
| **Hard Stop-Loss / TP / Trailing** | Server-side conditional orders via `POST /fapi/v1/algoOrder` (`MARK_PRICE`) | **`< 1 ms` (Exchange-side)** | Triggers directly inside Binance's matching engine even if your PC/VPS loses power or internet |
| **Reversal Early Exit** | Evaluated on closed `4H + 1D` flip | Next polling cycle (`≤ 5 s`) | Secondary soft exit; never replaces hard server-side SL |
| **Dashboard UI Refresh** | Local FastAPI poll (`GET /api/state`) | `2,000 ms` | Decoupled from trading execution thread |

> **VPS Recommendation:** For lowest REST latency to Binance Futures, deploy on a server in **Tokyo (`ap-northeast-1`)** or **Singapore (`ap-southeast-1`)**.

---

## 3. State Persistence & Crash Recovery

| State | Storage | Behavior After Crash / VPS Restart |
|---|---|---|
| **High-Water Mark (`peak_equity`)** | SQLite (`futures_sim_config` / `futures_live_config`) | Persisted on every tick — Drawdown Tier (`T0/T1/T2`) never resets after restart |
| **Bar Guard (`signal_bar_ts`)** | SQLite (`futures_*_bar_guard`) | Prevents duplicate entries on the same closed `4H` candle after restart |
| **Live Auto Switch (`auto_enabled`)** | In-memory (`False` on boot) | **Fail-safe default:** Live auto-trading always boots `OFF` until explicitly enabled |
| **Server-Side SL/TP/Trailing** | Binance Exchange | Continues protecting open positions autonomously while local host is offline |
| **Orphan Algo Order Cleanup** | `futures_live.step()` | Automatically cancels leftover SL/TP/Trailing orders once a position closes |

---

## 4. Failure-Mode Matrix

| Failure Mode | Built-in Mitigation | Residual Risk |
|---|---|---|
| **SL Order Placement Fails After Entry** | `_place_sl_guaranteed()` retries 3× (Algo + Standard fallback); if all 3 fail, executes **immediate `MARKET` emergency close** | Severe Binance API outage during the 1–2s window could delay emergency close |
| **ISP Dynamic IP Change (`Binance [-2015]`)** | Engine logs error, halts new orders safely; existing exchange SL/TP stays active | Manual IP whitelist update required (or use static-IP VPS) |
| **Clock Drift (`Binance [-1021]`)** | `_sync_time()` offsets local clock against `/fapi/v1/time` | Negligible unless system clock jumps mid-request |
| **Manual Deposit/Withdrawal Confusing Loss Counter** | Live circuit breaker reads exact trade PnL from `/fapi/v1/income` rather than raw wallet delta | Global equity drawdown floor still monitors total equity |
| **Extended High-Volatility Whipsaw** | 3-Tier Brake (`10% → 6.5% → 4.5%`) + Fog Radar (`Body/Range ≥ 45%/50%`) + 8H directional pause | Sustained chaotic swings `> 3.0%` can still cause drawdowns |
