# 📊 Aura F v7.1 — Backtest & Stress-Test Research Report

> **⚠️ VERIFICATION STATUS: IN PROGRESS (TEST BUILD)**
>
> All figures below are **historical backtest simulations** conducted on Binance historical OHLCV data. **Live forward-testing is still ongoing.** Do **not** assume future live performance will match these simulations.

---

## 1. Audit Methodology (Anti-Cheating Standards)

To avoid the most common pitfalls in retail trading bots, every v7.x test enforces:
1. **Strict `shift(1)` Higher-Timeframe Filter:** When evaluating `4H` entries, the `1D` trend filter only reads the **previously closed daily candle** (`k1d[:-1]`). Zero look-ahead bias or intra-day repainting.
2. **Heavy Transaction Friction:** Tested at both realistic (`0.14%` round-trip) and brutal (`0.20%` round-trip) fee + slippage assumptions, **plus `0.01%` Funding Rate every 8 hours held**.
3. **Zero-Compounding Core Audit:** Strategy edge is first measured with **fixed `$50` margin per trade** (no compounding illusion) before testing dynamic compounding.
4. **Out-of-Sample Validation:** Evaluated on **6 completely unseen coins** (`LTC, DOT, ATOM, ETC, FIL, ALGO`) that were never used during parameter selection.

---

## 2. Core Strategy Configuration (`Aura F v7.1`)

- **Timeframe:** `4H` execution + `1D` closed-candle trend filter
- **Trend Gate:** `ADX(14) ≥ 20`, `EMA(9) / EMA(21)` alignment, `≥ 0.70%` directional move, 3-candle Taker volume confirmation
- **Risk Parameters:** `5x ISOLATED` · `SL 3.0%` · `TP 10.0%` · `Trailing Stop 2.5% activation / 1.2% callback`
- **Trade Frequency:** Low frequency (~`18–22` trades/year per coin; ~`150–180` trades/year across 8 coins). The engine stays flat during low-ADX sideway chop.

---

## 3. Zero-Compounding Audit (Fixed `$50/trade`, `2023–2026`, `0.20%` RT + Funding)

| Basket | Net Profit (4 Yrs, `$1,000` base) | Profit Factor | Win Rate | Max Drawdown | Positive Years |
|---|---:|---:|---:|---:|---:|
| **8 Core Coins** (`SOL, UNI, XRP, LINK, ADA, BNB, ETH, DOGE`) | `+$839.54 (+84.0%)` | **`1.39`** | `59.5%` | `-10.7%` | **4 / 4** |
| **6 Unseen Coins (Out-of-Sample)** (`LTC, DOT, ATOM, ETC, FIL, ALGO`) | `+$1,012.74 (+101.3%)` | **`1.47`** | `61.1%` | **`-6.7%`** | **4 / 4** |

**Yearly Breakdown (8 Core Coins, Fixed `$50/trade`, `0.20%` RT + Funding):**
- `2023`: `+$176` · `2024`: `+$205` · `2025`: `+$160` · `2026`: `+$299`

---

## 4. Architecture Evolution: `v6.2 (1H+4H)` vs `v7.0/v7.1 (4H+1D)` Stress Test

Tested over **7 years (`2020–2026`)**, starting from `$2,000` with `15%` dynamic Autopilot compounding, `5x`, no withdrawals, across **9 coins** (`BTC` + 8 Core):

### A. Brutal Friction (`0.20%` RT + `0.01%/8h` Funding)
| Stress Scenario | `v6.2 (1H + 4H)` | `v7.0 / v7.1 (4H + 1D)` | Observation |
|---|---:|---:|---|
| 1. Real Historical Data (`2020–2026`) | `$64` (`-96.8%`, `PF 0.97`) | **`$70,864` (`PF 1.11`, DD `-48.0%`)** | `1H` breaks under `0.20%` friction; `4H+1D` survives |
| 2. Synthetic Black Swan (`BTC -80%` & `BNB -90%` crash → recovery) | `$78` (`-96.1%`, `PF 0.97`) | **`$123,125` (`PF 1.13`, DD `-40.5%`)** | Two-way trend following profits from sustained crashes |
| 3. Crash + Light Whipsaw Noise (`±0.5%` per 1H bar) | Blown (`-99%`) | **Survived** (`$1,352`, DD `-79.6%`) | `v7` endures moderate stop-hunt noise |
| 4–5. Extreme Random Chaos (`±1.0%` to `±2.0%` per 1H bar) | Blown (`-99%`) | Blown (`-99%`) | **Known failure mode:** pure chaotic whipsaw > SL |

---

## 5. Strategies Tested & Rejected (Transparency Log)

To save other researchers time, here are ideas we backtested on real Binance data and **explicitly rejected**:
- ❌ **Dynamic Channel / Grid Mean-Reversion (`Aura K`, 180d):** Lost `-30%` to `-45%` (`PF 0.58–0.86`) when caught against strong trends.
- ❌ **15m Liquidity Sweep Reversal (`S1`, 180d, 6 coins):** Lost `-8.8%` (Maker) to `-11.4%` (Taker), `PF 0.52–0.61`.
- ❌ **15m EMA21 Micro-Pullback (`S2`, 180d, 2,657 trades):** Lost `-46.0%` (Maker) to `-82.1%` (Taker), `0/7` winning months.
- ⚠️ **15m ADX-Locked Range Mean-Reversion (`S3`, 180d):** Barely positive at Maker fees (`+0.3%`, `PF 1.18`, 19 trades) and flat/negative at Taker fees (`PF 0.98`).

---

## 6. Known Limitations & Open Risks
1. **Live Track Record Is Still Short:** Forward live verification is ongoing; real fills may diverge from simulated candles.
2. **Choppy High-Volatility Regimes:** Extended multi-month whipsaw markets with swings larger than `3.0%` can trigger consecutive stop-losses.
3. **Compounding Drawdowns:** While `15%` dynamic margin accelerates growth in favorable years, it also amplifies drawdowns (`-35%` to `-48%` observed in 7-year stress tests). Conservative users should lower margin % or use fixed sizing.
4. **Exchange & Counterparty Risk:** No trading algorithm can protect against exchange insolvency or prolonged API outages.
