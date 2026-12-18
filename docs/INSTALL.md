# 🛠️ Installation, Telegram Bot & API Setup Guide — Aura F v7.2.1

> **Reminder:** Aura F v7.2.1 is an **experimental test build**. Always start in **Paper Mode** first.

## 1. Prerequisites
- **Python 3.10+** (Windows users: check **"Add Python to PATH"** during installation)
- **Node.js 18+** (to build the React frontend in `ui/`)
- **Hardware:** Minimal — `1–2 vCPU / 2 GB RAM` for headless server, `2–4 vCPU / 4–8 GB RAM` for desktop use. The Aura F backend uses ~`200 MB` RAM.

---

## 2. Installation

### Windows (PowerShell / CMD)
```powershell
git clone https://github.com/mandecouvrir-dot/aura-f-quant.git
cd aura-f-quant
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
cd ui; npm install; npm run build; cd ..
.\.venv\Scripts\uvicorn.exe server.dashboard:app --host 127.0.0.1 --port 8787 --no-access-log
```

### macOS / Linux
```bash
git clone https://github.com/mandecouvrir-dot/aura-f-quant.git
cd aura-f-quant
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
cd ui && npm install && npm run build && cd ..
uvicorn server.dashboard:app --host 127.0.0.1 --port 8787 --no-access-log
```

Open **`http://127.0.0.1:8787`** in your browser.
- Default language is **English (`EN`)**.
- Switch anytime between **EN / 中文 / VI / RU / KO** using the 🌐 language bar at the top.

---

## 3. Creating & Connecting Your Own Telegram Bot (Recommended)

Aura F v7.2.1 includes `bot/telegram_notify.py` so you can monitor trades, Drawdown Tier shifts (`T0 / T1 / T2`), and hourly status digests directly on your phone.

### Step 1: Create a Bot with `@BotFather`
1. Open Telegram and search for the official **`@BotFather`** (verified blue checkmark).
2. Send `/newbot`.
3. Choose a display name (e.g., `My Aura F Bot`).
4. Choose a unique username ending in `bot` (e.g., `my_auraf_monitor_bot`).
5. `@BotFather` will reply with your **HTTP API Token** (format: `123456789:ABCdefGHIjklMNO...`). **Keep this token private!**

### Step 2: Get Your Telegram `CHAT_ID`
1. Open your newly created bot in Telegram and click **Start** (send `/start` so the bot is allowed to message you).
2. Search for **`@userinfobot`** on Telegram and send `/start` — it will reply with your numeric **Id** (e.g., `987654321`).
   - *(Alternative: visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in your browser after messaging your bot and copy the `"chat":{"id":...}` number.)*

### Step 3: Add to `.env`
Open your local `.env` file and add:
```env
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNO...
TELEGRAM_CHAT_ID=987654321
TELEGRAM_HOURLY_ENABLED=1
# Optional 4-6 digit PIN to protect sensitive remote actions
TELEGRAM_ADMIN_PIN=2468
```
Restart Aura F — you can verify it anytime via `POST /api/telegram/test` or by waiting for the startup ping on Telegram!

---

## 4. Connecting Binance Futures API (Optional — Small Live Testing Only)
1. In **Binance → API Management**, create a new API Key.
2. Enable **ONLY**:
   - ✅ `Enable Reading`
   - ✅ `Enable Futures`
   - ✅ **Restrict access to trusted IPs only** (enter your machine/VPS public IP)
   - ❌ **DO NOT enable Withdrawals**
3. On Binance Futures, verify your account is set to:
   - **One-Way Position Mode** (not Hedge Mode)
   - **Single-Asset Mode (USDT)**
4. Add your keys to `.env`:
   ```env
   BINANCE_API_KEY=your_api_key_here
   BINANCE_API_SECRET=your_api_secret_here
   ```
5. Restart the server, switch to **LIVE FUTURES**, and click **↻ SYNC WALLET**.

---

## 5. Shadow Trading Reconciliation (Live vs Paper Audit)
After running Live and Paper side-by-side, generate a 1-to-1 slippage & PnL divergence report:
```bash
python scripts/shadow_reconcile.py
```
This outputs `shadow_trading_reconcile_report.md` comparing execution latency, entry price slippage (%), and PnL parity against the `< 15%` quant acceptance threshold.

---

## 6. Default Audited Parameters (`v7.2.1`)
- **Timeframe:** `4H` + `1D` (strict `shift(1)` closed bars on BOTH timeframes)
- **Leverage:** `5x` (`ISOLATED`)
- **SL / TP / Trailing:** `3.0% / 10.0% / 2.5% (1.2% callback)`
- **Asset Universe:** `Pure-20` (`ETH, BNB, SOL, XRP, DOGE, ADA, NEAR, SUI, LINK, AVAX, UNI, LTC, DOT, ATOM, ETC, FIL, ALGO, AAVE, BCH, TRX`)
- **3-Tier Adaptive Drawdown Brake:**
  - `T0 (DD < 15%)`: `10.0%/trade`, max 5 open (max 3 same-dir)
  - `T1 (15% ≤ DD < 25%)`: `6.5%/trade`, max 3 open (max 2 same-dir), Fog Radar `Body ≥ 45%`
  - `T2 (DD ≥ 25%)`: `4.5%/trade`, max 2 open (max 1 same-dir), Fog Radar `Body ≥ 50%`
