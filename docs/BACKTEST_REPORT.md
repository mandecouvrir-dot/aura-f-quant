# 📊 Aura F v7.3 — Backtest & Stress-Test Research Report (Open Self-Audit)

> **⚠️ VERIFICATION STATUS: IN PROGRESS (EXPERIMENTAL TEST BUILD)**
>
> All figures below are **historical backtest simulations**. **Live forward-testing is still ongoing.**
> Please read the **Methodological Limitations** below carefully — especially the **Spot Proxy** and **Survivorship Bias** disclosures for the 8-year simulation.

---

## ⚠️ Important Quantitative Disclosures (Read First)

1. **Spot Proxy in the 8-Year (`2019–2026`) Stress Gauntlet:**
   - Because Binance USD-M Futures (`fapi.binance.com`) launched in late 2019 / 2020, the 8-year script (`benchmarks/run_8y_stress_gauntlet.py`) fetches `2019–2026` klines from the **Binance Spot API (`api.binance.com/api/v3/klines`)** as a historical proxy. Spot candles do **not** reflect perpetual basis spreads, exchange-specific liquidation wicks, or historical dynamic funding spikes.
   - For **true USD-M Futures klines (`fapi.binance.com`)**, refer to **Section 3 (5-Year Head-to-Head `2021-12 → 2026-12`)**.
2. **Survivorship / Selection Bias in `Pure-20`:**
   - The `Pure-20` universe consists of 20 liquid assets selected in 2026 (`SOL, SUI, AVAX, NEAR, UNI, AAVE...`) tested backward to 2019. Although each coin only enters after its real listing date and Scenario 4 simulates 3 permanent `-98%` collapses, excluding failed 2019–2021 top-20 coins (e.g., `LUNA, FTT, EOS, WAVES`) upward-biases long-horizon CAGR.
3. **Shared Production Signal Core:**
   - Both `bot/futures_sim.py` and `benchmarks/run_8y_stress_gauntlet.py` import the exact same `compute_v72_autopilot_tier`, `evaluate_swing_signal`, and `rank_signal_score` functions from `bot/signal_core.py` to prevent Research–Production Drift.

---

## 1. Audit Methodology (Zero-Cheating Standards)

Every `v7.2.1` benchmark enforces:
1. **Dual Closed-Candle `shift(1)` (BOTH `4H` & `1D`):** Signals are evaluated strictly on closed `4H` and closed `1D` bars, and orders enter at the **OPEN of the next `4H` bar** — zero look-ahead bias or intra-candle repainting.
2. **Conservative Bar Fill Rule:** If a single `4H` bar's high/low touches both Stop-Loss and Take-Profit, the engine **conservatively counts it as a Stop-Loss**.
3. **Full Transaction Friction:** Tested at realistic (`0.14%` RT = `0.10%` Binance Taker + `0.04%` slippage), brutal (`0.20%` RT), and extreme blind-market (`0.30%` RT + `2×` Funding + 25% randomly missed signals), always including **`0.01%` Funding every 8 hours held**.
4. **Natural Listing Entry (No Survivorship Look-Ahead):** Each `Pure-20` asset enters the tradable pool only after its real Binance listing + warmup period.

---

## 2. 8-Year Extreme Stress Gauntlet (`2019-01 → 2026-12` · `$5,000` Start · No Withdrawals)

Engine: **Aura F v7.2.1** (`Pure-20`, `5x ISOLATED`, `SL 3.0% / TP 10.0% / Trail 2.5%/1.2%`, **3-Tier Adaptive Drawdown Brake + Adaptive Fog Radar**, `8H` directional circuit breaker, `4H` per-symbol cooldown).

| Scenario | Final Equity | Multiple | CAGR / Yr | Trades | Win Rate | Profit Factor | Max DD | Positive Years | Tier Brake Activity |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **1. Real Market Baseline (`0.14%` RT + Funding)** | **`$2,988,116`** | `x597.6` | `+122.4%` | `2,916` | `55.0%` | `1.36` | **`-25.8%`** | **8 / 8** | `T0 80.4% · T1 19.4% · T2 0.2%` |
| **2. Super-Storm (`-75%` Crash + `-18%` Flash Wicks + V-Recovery)** | **`$2,994,546`** | `x598.9` | `+122.4%` | `2,984` | `55.3%` | `1.34` | **`-22.3%`** | **8 / 8** | `T0 81.6% · T1 18.4% · T2 0.0%` |
| **3. Blind Market (`0.30%` RT + `2×` Funding + 25% Missed Signals)** | **`$62,934`** | `x12.6` | `+37.2%` | `2,268` | `54.6%` | `1.13` | **`-27.8%`** | **8 / 8** | `T0 56.9% · T1 39.1% · T2 3.9%` |
| **4. 3 Random Coins Collapse `-98%` Permanently (`SOL, AVAX, FIL`)** | **`$3,033,118`** | `x606.6` | `+122.8%` | `2,917` | `55.1%` | `1.36` | **`-25.8%`** | **8 / 8** | `T0 80.5% · T1 19.3% · T2 0.2%` |
| **5A. Continuous Stop-Hunt Noise (`±0.5%` every 4H bar)** | **`$453,776`** | `x90.8` | `+75.7%` | `2,509` | `54.5%` | `1.23` | **`-27.7%`** | **8 / 8** | `T0 56.6% · T1 40.2% · T2 3.2%` |
| **5B. Heavy Continuous Whipsaw Noise (`±0.8%` every 4H bar)** | **`$97,874`** | `x19.6` | `+45.0%` | `2,180` | `53.0%` | `1.17` | **`-27.6%`** | **8 / 8** | **`T0 45.5% · T1 48.6% · T2 5.9%`** |

**Yearly PnL Breakdown — Scenario 1 (Real Market Baseline, `$5,000` start):**
- `2019`: `+$8,870` · `2020`: `+$7,515` · `2021`: `+$20,501` · `2022`: `+$68,620` · `2023`: `+$82,907` · `2024`: `+$438,305` · `2025`: `+$723,899` · `2026`: `+$1,632,500`

### Key Engineering Takeaway: Why `v7.2.1` Survived Heavy Whipsaw Noise (`±0.8%`)
In earlier versions (`v6.2` and `v7.0` without drawdown brake), continuous `±0.8%` stop-hunt noise blew up the account (`-99%`). In **`v7.2.1`**, the **3-Tier Brake + Adaptive Fog Radar** automatically throttled exposure into `T1/T2` for **54.5% of the timeline**, rejecting wicky bars (`Body/Range < 45%–50%`) and capping `Max Drawdown` at **`-27.6%`** while still finishing **`8/8` positive years (`x19.6`)**.

---

## 3. 5-Year Head-to-Head (`2021-12 → 2026-12` · Real `fapi.binance.com` Futures Data · `$5,000` Start)
*Starting directly at the December 2021 market top (excluding the 2020–2021 bull run):*

| Friction Level | **`Aura F v7.1`** (`8 Elite`, `15%×3`) | **`Aura F v7.2.1`** (`Pure-20`, `3-Tier Brake + Fog Radar`) | Improvement |
|---|---|---|---|
| **Realistic (`0.14%` RT + Funding)** | `$26,294` (`x5.3`, `+39.4%/yr`, `MaxDD -28.6%`, `321` trades) | **`$73,980`** (**`x14.8`**, **`+71.4%/yr`**, **`MaxDD -25.2%`**, `882` trades) | **2.8× higher equity, LOWER DD** |
| **Brutal (`0.20%` RT + Funding)** | `$22,794` (`x4.6`, `+35.4%/yr`, `MaxDD -29.4%`) | **`$54,155`** (**`x10.8`**, **`+61.0%/yr`**, **`MaxDD -27.8%`**) | **2.4× higher equity, LOWER DD** |

---

## 4. Zero-Compounding Core Edge Audit (Fixed `$50/trade`, `2023–2026`, `0.20%` RT + Funding)

| Basket | Net Profit (4 Yrs, `$1,000` base) | Profit Factor | Win Rate | Max Drawdown | Positive Years |
|---|---:|---:|---:|---:|---:|
| **8 Core Coins** (`SOL, UNI, XRP, LINK, ADA, BNB, ETH, DOGE`) | `+$839.54 (+84.0%)` | **`1.39`** | `59.5%` | `-10.7%` | **4 / 4** |
| **6 Unseen Coins (Out-of-Sample)** (`LTC, DOT, ATOM, ETC, FIL, ALGO`) | `+$1,012.74 (+101.3%)` | **`1.47`** | `61.1%` | **`-6.7%`** | **4 / 4** |

---

## 5. Strategies Tested & Rejected (Transparency Log)
- ❌ **Dynamic Channel / Grid Mean-Reversion (`Aura K`, 180d):** Lost `-30%` to `-45%` (`PF 0.58–0.86`).
- ❌ **15m Liquidity Sweep Reversal (`S1`, 180d):** Lost `-8.8%` (Maker) to `-11.4%` (Taker), `PF 0.52–0.61`.
- ❌ **15m EMA21 Micro-Pullback (`S2`, 180d, 2,657 trades):** Lost `-46.0%` (Maker) to `-82.1%` (Taker), `0/7` winning months.
- ⚠️ **15m ADX-Locked Range Mean-Reversion (`S3`, 180d):** Flat/marginal (`+0.3%` Maker, `-0.0%` Taker).

---

## 6. Known Limitations & Real-World Caveats
1. **Liquidity Ceiling at Large Capital (`$500k+`):** Simulated compounding above `$500k–$1M` assumes order books absorb 5× leveraged market orders at `0.04%–0.10%` slippage. Real accounts at that size require TWAP/limit slicing or lower notional caps (see Scenario 3 — Blind Market `0.30%` RT for a conservative high-friction reference).
2. **Ongoing Live Verification:** Forward-test live fills must continue to be reconciled against Paper Mode using `scripts/shadow_reconcile.py`.
3. **Exchange & Counterparty Risk:** No algorithm can protect against exchange insolvency, API bans, or prolonged exchange downtime.
