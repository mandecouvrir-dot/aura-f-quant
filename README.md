# Aura F v7.1 — Multi-Timeframe Quantitative Futures Terminal (Experimental Test Build)

> **⚠️ IMPORTANT NOTICE — EXPERIMENTAL TEST VERSION (v7.1)**
>
> **Aura F v7.1 is an experimental research & testing release.**
> All backtest figures reported in this repository are **historical simulations** and are **still under ongoing live market verification**.
>
> - **Do NOT over-trust Aura** or treat backtest metrics as guaranteed future returns.
> - **Always start in Paper Trading Mode** before considering any live capital.
> - **Never trade with money you cannot afford to lose.** Leverage trading carries a high risk of rapid capital loss.
> - Read the full [DISCLAIMER.md](DISCLAIMER.md) before running this software.

---

## 🌐 Languages Supported (Built-in UI Switcher)

Aura F v7.1 defaults to **English (`EN`)** with an instant 1-click language switcher in the top navigation bar:

| Code | Language | Status |
|---|---|---|
| **`EN`** | **English (Default)** | Full UI & Backend |
| **`中文`** | **Chinese (简体中文)** | Full UI |
| **`VI`** | **Vietnamese (Tiếng Việt)** | Full UI |
| **`RU`** | **Russian (Русский)** | Full UI |
| **`KO`** | **Korean (한국어)** | Full UI |

---

## 🧠 What Is Aura F v7.1?

**Aura F** is a rule-based, multi-timeframe swing trend-following engine and web dashboard built for **Binance USDⓈ-M Futures** (with a 100% isolated **Paper Simulator** and optional **Live API** execution).

Instead of high-frequency scalping (which our own 180-day tests showed gets destroyed by fees and market noise), **Aura F v7.1** focuses on **low-frequency, higher-timeframe trend alignment (`4H + 1D`)**:

- **Anti-Look-Ahead Architecture (`strict shift(1)`):** Higher-timeframe (`1D`) trend filter strictly reads **closed daily candles only** — zero intra-day repainting.
- **4-Bot Signal Council:** Evaluates Trend (`EMA 9/21` + candle momentum), Momentum (`RSI 14`), Volume Flow (`3-candle Taker Buy/Sell`), and Closed Higher-Timeframe Direction (`1D`), gated by `ADX ≥ 20` to stay flat during choppy sideway markets.
- **Server-Side Risk Protection (Binance Algo Order API):** Every live position immediately places hard `STOP_MARKET`, `TAKE_PROFIT_MARKET`, and `TRAILING_STOP_MARKET` orders via Binance's `/fapi/v1/algoOrder` endpoint — plus automatic orphan order cleanup.
- **Autopilot KPI Mode (Optional):** Dynamic position sizing (`15%` equity per trade, max 3 concurrent positions), top-score coin ranking, early reversal exit, 2-loss directional circuit breaker, and KPI / Max-Drawdown auto-stop.
- **Paper vs Live Isolation:** Separate SQLite configuration tables so paper testing never overwrites live parameters.

---

## 📊 Backtest Summary *(Historical Simulation — Under Live Verification)*

> **Reminder:** Historical backtests **cannot** fully predict future market regimes, extreme exchange outages, sudden liquidity gaps, or execution slippage during flash crashes. Treat these numbers strictly as research benchmarks, **not** profit promises.

| Test Suite (Binance Historical Data, `4H + 1D` strict `shift(1)`) | Friction Modeled | Profit Factor | Win Rate | Max DD | Positive Years |
|---|---|---:|---:|---:|---:|
| **Zero-Compounding Fixed `$50/trade`** — 8 Elite Coins (`2023–2026`) | `0.20%` RT + `0.01%/8h` Funding | `1.39` | `59.5%` | `-10.7%` | `4 / 4` |
| **Out-of-Sample Fixed `$50/trade`** — 6 Unseen Coins (`2023–2026`) | `0.20%` RT + `0.01%/8h` Funding | `1.47` | `61.1%` | `-6.7%` | `4 / 4` |
| **Stress Test (`v6.2` vs `v7.0`, `2020–2026`)** — Synthetic `BTC -80%` & `BNB -90%` Crash + Recovery | `0.20%` RT + `0.01%/8h` Funding | `1.13` | `54.9%` | `-40.5%` | Survived & positive |

- Full methodology, stress tests, and **failed strategies we rejected** (`Aura K`, `Aura S1/S2/S3`) are documented transparently in [docs/BACKTEST_REPORT.md](docs/BACKTEST_REPORT.md).

---

## 🚀 Quick Start (Paper Mode — No API Key Required)

Full installation instructions for Windows, macOS, and Linux are in [docs/INSTALL.md](docs/INSTALL.md).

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

# 3. Copy sample environment file (leave API keys blank for Paper Mode)
cp .env.example .env

# 4. (Optional) Build the frontend if ui/dist is not present
cd ui && npm install && npm run build && cd ..

# 5. Launch Aura F v7.1 Dashboard
uvicorn server.dashboard:app --host 127.0.0.1 --port 8787 --no-access-log
```

Open your browser at **`http://127.0.0.1:8787`** — Aura F v7.1 launches directly in **Paper Futures Mode** in **English** by default.

---

## 🔐 Security Guidelines (If Testing Live API)

1. **Never commit `.env` or `trades.db`** — both are excluded in `.gitignore`.
2. When creating a Binance API Key:
   - ✅ Enable `Reading` & `Enable Futures`
   - ✅ Restrict access to **Trusted IP only**
   - ❌ **NEVER enable Withdrawals**
3. Use **One-Way Mode** and **Single-Asset Mode (USDT)** on Binance Futures.
4. Keep **Live testing to very small capital** while verifying real execution fills against backtest assumptions.

---

## 📁 Project Structure

```text
├── bot/
│   ├── futures_sim.py       # Multi-timeframe signal council & Paper Futures engine
│   ├── futures_live.py      # Binance USDⓈ-M Live execution & Algo Order protection
│   └── ...
├── server/
│   └── dashboard.py         # FastAPI backend & REST endpoints
├── ui/
│   ├── src/
│   │   ├── i18n.ts          # 5-language dictionary (EN default, ZH, VI, RU, KO)
│   │   ├── App.tsx          # Aura F v7.1 Web Terminal
│   │   └── ...
│   └── dist/                # Production build
├── docs/
│   ├── INSTALL.md           # Full setup guide (Windows / macOS / Linux)
│   └── BACKTEST_REPORT.md   # Transparent historical test report & limitations
├── DISCLAIMER.md            # Risk disclosure & test-build notice
├── LICENSE                  # MIT License
└── .env.example             # Clean template (zero secrets)
```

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
