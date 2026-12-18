# 🛠️ Installation & Setup Guide — Aura F v7.1

> **Reminder:** Aura F v7.1 is an **experimental test build**. Always start in **Paper Mode** first.

## 1. Prerequisites
- **Python 3.10+** (Windows users: check **"Add Python to PATH"** during installation)
- **Node.js 18+** *(only needed if you modify the React frontend; pre-built `ui/dist` runs without Node.js)*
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
uvicorn server.dashboard:app --host 127.0.0.1 --port 8787 --no-access-log
```

Open **`http://127.0.0.1:8787`** in your browser.
- Default language is **English (`EN`)**.
- Switch anytime between **EN / 中文 / VI / RU / KO** using the 🌐 language bar at the top.

---

## 3. Building the Frontend (Optional, for Developers)
```bash
cd ui
npm install
npm run build
```

---

## 4. Connecting Binance Futures API (Optional — For Small Live Testing Only)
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

## 5. Recommended Research Parameters (`v7.1`)
- **Timeframe:** `4H` (auto-pairs with closed `1D` trend filter)
- **Leverage:** `5x` (`ISOLATED`)
- **SL / TP / Trailing:** `3.0% / 10.0% / 2.5% (1.2% callback)`
- **Core 8 Assets:** `SOL, UNI, XRP, LINK, ADA, BNB, ETH, DOGE`
- **Autopilot:** Optional `15%` dynamic compounding with KPI & Max Drawdown auto-stop (or use small fixed margin for conservative testing).
