# Aura F v7.3 — Adaptive Fog-Radar Quantitative Futures Terminal (Open Self-Audit)

[![Aura F CI](https://github.com/mandecouvrir-dot/aura-f-quant/actions/workflows/ci.yml/badge.svg)](https://github.com/mandecouvrir-dot/aura-f-quant/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-amber.svg)](LICENSE)
[![Status: Experimental Test Build](https://img.shields.io/badge/Status-Experimental%20Test%20Build-orange.svg)](DISCLAIMER.md)

> **⚠️ IMPORTANT NOTICE — EXPERIMENTAL TEST VERSION (v7.3) & OPEN SELF-AUDIT**
>
> **Aura F v7.3 is an experimental quantitative research & testing release.**
> It has **NOT** undergone a paid third-party financial or security audit — instead, we publish our **CI pipeline (`ruff` + `pytest` + TypeScript build), shared signal core (`bot/signal_core.py`), unit/mock-live tests (`tests/`), architecture/latency docs (`docs/ARCHITECTURE.md`), Dockerfile, and reproducible raw-data benchmarks (`benchmarks/`)** so anyone can inspect and verify every claim independently.
>
> - **Do NOT over-trust Aura** or treat historical backtests as guaranteed future profits.
> - **Always start in Paper Trading Mode** before considering any live capital.
> - **Never trade with money you cannot afford to lose.** Leveraged futures trading carries a high risk of rapid capital loss.
> - Read [DISCLAIMER.md](DISCLAIMER.md) and [SECURITY.md](SECURITY.md) before running this software.

---

## 🌐 Languages Supported (English Default + 5-Language UI)

Aura F v7.2.1 defaults to **English (`EN`)** with an instant 1-click language switcher in the top navigation bar:

| Code | Language | Status |
|---|---|---|
| **`EN`** | **English (Default)** | Full UI & Backend |
| **`中文`** | **Chinese (简体中文)** | Full UI |
| **`VI`** | **Vietnamese (Tiếng Việt)** | Full UI |
| **`RU`** | **Russian (Русский)** | Full UI |
| **`KO`** | **Korean (한국어)** | Full UI |

---

## 🔥 What's New in **v7.2.1 (Quant-Audited)**

Upgraded from `v7.1` through an institutional quant audit targeting live execution parity and drawdown resilience:

1. **Dual Closed-Candle Anti-Repainting (`strict shift(1)` on BOTH `4H` & `1D`):**
   - Pulls klines directly from **Binance USDⓈ-M Futures (`fapi.binance.com`)** and drops forming candles on **both** `4H` and `1D` — zero intra-candle repainting, backed by a persistent SQLite `bar_guard` (immune to restarts).
2. **3-Tier Adaptive Drawdown Brake + Adaptive Fog Radar (`peak_equity` High-Water Mark in SQLite):**
   - 🟢 **Tier 0 (`DD < 15%`):** `10.0%/trade`, max **5 open** positions, max **3 same-direction** (correlation cap).
   - 🟡 **Tier 1 (`15% ≤ DD < 25%`):** Auto-scales down to `6.5%/trade`, max **3 open** (2 same-dir) + activates **Fog Radar (`Body/Range ≥ 45%`)** to block wicky stop-hunt bars.
   - 🔴 **Tier 2 (`DD ≥ 25%`):** Storm survival mode `4.5%/trade`, max **2 open** (1 same-dir) + **Fog Radar (`Body/Range ≥ 50%`)**.
3. **Pure-20 Top-Liquid Futures Basket:**
   - Expanded from 8 coins to **20 liquid USDT-M pairs** (`ETH, BNB, SOL, XRP, DOGE, ADA, NEAR, SUI, LINK, AVAX, UNI, LTC, DOT, ATOM, ETC, FIL, ALGO, AAVE, BCH, TRX` + `BTC` macro reference) — tripling trade opportunities while lowering per-trade risk.
4. **Institutional Live Execution Safety:**
   - **Guaranteed Server-Side Stop-Loss (`_place_sl_guaranteed`):** Retries `STOP_MARKET` 3 times across Binance's Algo Order API (`/fapi/v1/algoOrder`) & Standard fallback — if all 3 fail, immediately executes a **MARKET emergency close** so no position is ever left unprotected.
   - **True 8-Hour (`2 × 4H`) Direction Circuit Breaker** using exact realized PnL from `/fapi/v1/income` (unaffected by manual deposits/withdrawals) + **4-Hour per-symbol cooldown**.
5. **1-to-1 Paper-Live Parity & Shadow Reconciliation:**
   - Paper Simulator now models realistic slippage (`0.04%` RT), `0.01%/8h` Funding, Binance `min_notional`, and pure Binance trailing callbacks. Includes `scripts/shadow_reconcile.py` to audit Live vs Paper divergence (`< 15%` threshold).
6. **Built-in Telegram Bot Notifications & Remote Monitoring (`bot/telegram_notify.py`):**
   - Receive real-time trade alerts, hourly wallet/tier digests, and remote status checks directly on your phone.

---

## 📊 8-Year Stress Gauntlet (`2019 → 2026` · Spot Proxy · `$5,000` Start)

> **⚠️ Quantitative Caveats:**
> - The 8-year simulation uses **Binance Spot klines (`api.binance.com`) as a historical proxy** (since USD-M Futures launched in late 2019–2020) and tests the 2026 `Pure-20` universe backward (**Survivorship / Selection Bias applies** — see [docs/BACKTEST_REPORT.md](docs/BACKTEST_REPORT.md)).
> - For **native Binance USD-M Futures klines (`fapi.binance.com`)**, see the 5-Year Head-to-Head directly below (`2021-12 → 2026-12`). Live forward-testing is still ongoing.

| Stress Scenario (`2019-01 → 2026-12`, `$5,000` Start, `Pure-20`, `5x ISOLATED`) | Final Equity | Multiple | CAGR / Yr | Trades | WR% | PF | Max DD | Positive Years |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **1. Real Market Baseline (`0.14%` RT + Funding)** | **`$2,988,116`** | `x597.6` | `+122.4%` | `2,916` | `55.0%` | `1.36` | **`-25.8%`** | **8 / 8** |
| **2. Super-Storm (`-75%` Crash + `-18%` Flash Wicks + V-Recovery)** | **`$2,994,546`** | `x598.9` | `+122.4%` | `2,984` | `55.3%` | `1.34` | **`-22.3%`** | **8 / 8** |
| **3. Blind / Extreme Friction (`0.30%` RT + `2×` Funding + 25% Missed Signals)** | **`$62,934`** | `x12.6` | `+37.2%` | `2,268` | `54.6%` | `1.13` | **`-27.8%`** | **8 / 8** |
| **4. 3 Random Coins Collapse `-98%` Permanently (`SOL, AVAX, FIL` LUNA-Style)** | **`$3,033,118`** | `x606.6` | `+122.8%` | `2,917` | `55.1%` | `1.36` | **`-25.8%`** | **8 / 8** |
| **5A. Continuous Stop-Hunt Noise (`±0.5%` every 4H bar)** | **`$453,776`** | `x90.8` | `+75.7%` | `2,509` | `54.5%` | `1.23` | **`-27.7%`** | **8 / 8** |
| **5B. Heavy Continuous Whipsaw Noise (`±0.8%` every 4H bar)** | **`$97,874`** | `x19.6` | `+45.0%` | `2,180` | `53.0%` | `1.17` | **`-27.6%`** | **8 / 8** |

**5-Year Head-to-Head (`2021-12 → 2026-12`, `$5,000`, `0.14%` RT + Funding — starting at the Dec 2021 peak):**
- `v7.1` (8 coins, `15%×3`): `$26,294` (`x5.3`, `+39.4%/yr`, `MaxDD -28.6%`)
- **`v7.2.1` (`Pure-20` + 3-Tier Brake + Fog Radar):** **`$73,980`** (**`x14.8`**, **`+71.4%/yr`**, **`MaxDD -25.2%`** — **nearly 3× higher return with LOWER drawdown!**)

- Full yearly breakdowns, tier activation logs, liquidity caveats, and **rejected strategies** (`Aura K`, `S1/S2/S3`) are documented transparently in [docs/BACKTEST_REPORT.md](docs/BACKTEST_REPORT.md).
- **Verify it yourself from raw Binance data (zero API key needed):**
  ```bash
  python benchmarks/run_8y_stress_gauntlet.py
  ```
- **Engineering & Audit Docs:** [System Architecture & Latency Budget](docs/ARCHITECTURE.md) · [Unit Tests](tests/test_aura_core.py) · [Security & Audit Status](SECURITY.md) · [Peer Review & Contributing](CONTRIBUTING.md)

---

## 🚀 Quick Start (Paper Mode — No API Key Required)

```bash
# 1. Clone the repository
git clone https://github.com/mandecouvrir-dot/aura-f-quant.git
cd aura-f-quant

# 2. Create Python virtual environment & install dependencies
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt

# 3. Copy clean environment template (leave API keys blank for Paper Mode)
cp .env.example .env

# 4. Build the frontend (requires Node.js 18+)
cd ui && npm install && npm run build && cd ..

# 5. Launch Aura F v7.2.1 Dashboard
uvicorn server.dashboard:app --host 127.0.0.1 --port 8787 --no-access-log
```

Open **`http://127.0.0.1:8787`** — Aura F v7.2.1 opens directly in **Paper Futures Mode** in **English** by default.

---

## 🤖 Telegram Bot Alerts Setup (Quick Guide)

Want real-time order alerts and hourly status reports on your phone?

1. Open Telegram, search for **`@BotFather`**, send `/newbot`, choose a name & username, and copy your **`BOT TOKEN`**.
2. Search for **`@userinfobot`** (or message your new bot once), and get your numeric **`CHAT ID`**.
3. Open `.env` and fill in:
   ```env
   TELEGRAM_BOT_TOKEN=your_bot_token_here
   TELEGRAM_CHAT_ID=your_numeric_chat_id
   TELEGRAM_HOURLY_ENABLED=1
   TELEGRAM_ADMIN_PIN=1234
   ```
4. Restart Aura F — you will receive instant notifications whenever positions open, close, or trigger Drawdown Tier changes.

See [docs/INSTALL.md](docs/INSTALL.md) for the complete Telegram Bot + Binance Futures API + Shadow Reconciliation setup guide.

---

## 🔐 Security Guidelines (If Testing Live API)

1. **Never commit `.env` or `trades.db`** — both are ignored in `.gitignore`.
2. When creating a Binance API Key:
   - ✅ Enable `Reading` & `Enable Futures`
   - ✅ Restrict access to **Trusted IP only**
   - ❌ **NEVER enable Withdrawals**
3. Use **One-Way Mode** and **Single-Asset Mode (USDT)** on Binance Futures.
4. Start with **very small live test capital** and run `python scripts/shadow_reconcile.py` to verify real execution fills against Paper Mode.

---

## ☕ Support & Donate

Aura F is shared openly for research and testing. If you find this project helpful and would like to support ongoing live verification, server costs, and future improvements, **every `$1 USDT` donation helps make Aura even better** — thank you!

| Asset / Network | Wallet Address |
|---|---|
| **USDT / TRX (`TRON · TRC20`)** | ``TAA8J79K11qqwpMmh5cLqPmgsAkJ95yJam`` |

> *Please ensure you select the **TRON (`TRX` / `TRC20`)** network when sending. Donations are completely voluntary and greatly appreciated.*

---

## 📬 Contact & Community

Have questions, feedback, live test observations, or want to collaborate on future Aura F releases?

- **Telegram:** [@milkstudio789](https://t.me/milkstudio789)
- **GitHub Issues:** [Open an issue / feedback](https://github.com/mandecouvrir-dot/aura-f-quant/issues)

---

## 📜 License

Released under the [MIT License](LICENSE). Provided **"AS IS"**, without warranty of any kind.
