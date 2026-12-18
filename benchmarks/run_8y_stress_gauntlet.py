"""Reproducible 8-Year Stress Gauntlet Benchmark — Aura F v7.2.1 (2019-01-01 -> Present)

Anyone can run this script directly against public Binance historical klines (no API key needed)
to independently verify every metric reported in `docs/BACKTEST_REPORT.md`.

Usage:
  python benchmarks/run_8y_stress_gauntlet.py

Methodology:
  - Asset Universe: Pure-20 top-liquid Binance pairs (natural listing dates, zero look-ahead)
  - Strict shift(1) on BOTH 4H and 1D closed candles; trades enter at next 4H bar OPEN
  - Conservative bar fills: if a 4H bar touches both SL and TP, Stop-Loss is triggered first
  - Full friction modeled: Taker fee + slippage + 0.01% Funding every 8 hours held
  - Deterministic RNG seeds for synthetic crash / blind-market / whipsaw stress scenarios
"""
from __future__ import annotations

import datetime
import pickle
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bot.signal_core import (  # noqa: E402
    compute_v72_autopilot_tier,
    evaluate_swing_signal,
    rank_signal_score,
)

CACHE_DIR = Path(__file__).resolve().parent / "data_cache"
CACHE_PATH = CACHE_DIR / "spot_4h_1d_2019_present_pure20.pkl"
PURE_20 = [
    "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT",
    "NEARUSDT", "SUIUSDT", "LINKUSDT", "AVAXUSDT", "UNIUSDT",
    "LTCUSDT", "DOTUSDT", "ATOMUSDT", "ETCUSDT", "FILUSDT", "ALGOUSDT",
    "AAVEUSDT", "BCHUSDT", "TRXUSDT",
]
START_MS = int(datetime.datetime(2019, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)


def fetch_klines(symbol: str, interval: str) -> dict[str, np.ndarray]:
    sess = requests.Session()
    end_ms = int(time.time() * 1000)
    cur = START_MS - 40 * 86400 * 1000
    rows = []
    while cur < end_ms:
        r = None
        for att in range(5):
            try:
                r = sess.get(
                    "https://api.binance.com/api/v3/klines",
                    params={"symbol": symbol, "interval": interval, "startTime": cur, "endTime": end_ms, "limit": 1000},
                    timeout=15,
                )
                if r.status_code == 200:
                    break
                time.sleep(0.4 * (att + 1))
            except Exception:
                time.sleep(0.4 * (att + 1))
        if r is None or r.status_code != 200:
            break
        batch = r.json()
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        last_open = int(batch[-1][0])
        if last_open <= cur or len(batch) < 1000:
            break
        cur = last_open + 1
        time.sleep(0.03)

    seen = {int(x[0]): x for x in rows}
    ordered = [seen[k] for k in sorted(seen.keys())]
    return {
        "t": np.array([int(x[0]) for x in ordered], dtype=np.int64),
        "o": np.array([float(x[1]) for x in ordered], dtype=np.float64),
        "h": np.array([float(x[2]) for x in ordered], dtype=np.float64),
        "l": np.array([float(x[3]) for x in ordered], dtype=np.float64),
        "c": np.array([float(x[4]) for x in ordered], dtype=np.float64),
        "v": np.array([float(x[5]) for x in ordered], dtype=np.float64),
        "tb": np.array([float(x[9]) for x in ordered], dtype=np.float64),
    }


def load_data():
    if CACHE_PATH.exists():
        with open(CACHE_PATH, "rb") as f:
            return pickle.load(f)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out = {}

    def _w(sym: str):
        return sym, (fetch_klines(sym, "4h"), fetch_klines(sym, "1d"))

    with ThreadPoolExecutor(max_workers=4) as ex:
        for sym, pair in ex.map(_w, PURE_20):
            out[sym] = pair
            print(f"Fetched {sym:<9}: 4H={len(pair[0]['t']):>5}, 1D={len(pair[1]['t']):>4}", flush=True)
    with open(CACHE_PATH, "wb") as f:
        pickle.dump(out, f)
    return out


def ema_np(arr: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(arr)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def rma_np(arr: np.ndarray, period: int) -> np.ndarray:
    alpha = 1.0 / period
    out = np.empty_like(arr)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_rsi(c: np.ndarray, period: int = 14) -> np.ndarray:
    diff = np.zeros_like(c)
    diff[1:] = c[1:] - c[:-1]
    ag = rma_np(np.where(diff > 0, diff, 0.0), period)
    al = rma_np(np.where(diff < 0, -diff, 0.0), period)
    return 100.0 - 100.0 / (1.0 + ag / (al + 1e-12))


def compute_adx(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int = 14) -> np.ndarray:
    up = np.zeros_like(c)
    dn = np.zeros_like(c)
    up[1:] = h[1:] - h[:-1]
    dn[1:] = l[:-1] - l[1:]
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.zeros_like(c)
    tr[0] = h[0] - l[0]
    tr[1:] = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
    atr = rma_np(tr, period)
    pdi = 100.0 * rma_np(pdm, period) / (atr + 1e-12)
    mdi = 100.0 * rma_np(ndm, period) / (atr + 1e-12)
    dx = 100.0 * np.abs(pdi - mdi) / (pdi + mdi + 1e-12)
    return rma_np(dx, period)


def resample_1d_from_4h(d4: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    day_ms = 86400 * 1000
    buckets = (d4["t"] // day_ms) * day_ms
    chg = np.nonzero(np.r_[True, buckets[1:] != buckets[:-1]])[0]
    ends = np.r_[chg[1:], len(buckets)]
    n = len(chg)
    t_o = np.empty(n, dtype=np.int64)
    c_o = np.empty(n, dtype=np.float64)
    c4 = d4["c"]
    for idx in range(n):
        t_o[idx] = buckets[chg[idx]]
        c_o[idx] = c4[ends[idx] - 1]
    return {"t": t_o, "c": c_o}


def perturb_data(raw, scenario: str, seed: int = 721):
    rng = np.random.default_rng(seed)
    out = {}
    t_s1 = int(datetime.datetime(2020, 6, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
    t_s2 = int(datetime.datetime(2021, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
    t_s3 = int(datetime.datetime(2021, 8, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)

    death_map = {
        "SOLUSDT": int(datetime.datetime(2022, 5, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000),
        "AVAXUSDT": int(datetime.datetime(2023, 6, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000),
        "FILUSDT": int(datetime.datetime(2024, 9, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000),
    }

    for sym, (d4, _) in raw.items():
        t = d4["t"].copy()
        o = d4["o"].copy()
        h = d4["h"].copy()
        l = d4["l"].copy()
        c = d4["c"].copy()
        v = d4["v"].copy()
        tb = d4["tb"].copy()

        if scenario == "STORM":
            mult = np.ones(len(t))
            m1 = (t >= t_s1) & (t < t_s2)
            if np.any(m1):
                mult[m1] *= np.power(0.25, (t[m1] - t_s1) / (t_s2 - t_s1))
            m2 = (t >= t_s2) & (t < t_s3)
            if np.any(m2):
                mult[m2] *= 0.25 * np.power(4.0, (t[m2] - t_s2) / (t_s3 - t_s2))
            o *= mult; h *= mult; l *= mult; c *= mult
            flash_idx = rng.choice(np.arange(50, len(t) - 10), size=min(12, max(1, len(t) // 800)), replace=False)
            for fi in flash_idx:
                l[fi] = min(l[fi], o[fi] * rng.uniform(0.82, 0.88))
                h[fi] = max(h[fi], o[fi] * rng.uniform(1.06, 1.12))

        elif scenario == "COIN_DEATH" and sym in death_map:
            ts0 = death_map[sym]
            dur = 45 * 86400 * 1000
            mult = np.ones(len(t))
            m1 = (t >= ts0) & (t < ts0 + dur)
            if np.any(m1):
                mult[m1] = np.power(0.02, (t[m1] - ts0) / dur)
            mult[t >= ts0 + dur] = 0.02
            o *= mult; h *= mult; l *= mult; c *= mult

        elif scenario in ("NOISE_05", "NOISE_08"):
            sig = 0.005 if scenario == "NOISE_05" else 0.008
            body_n = np.clip(rng.normal(0.0, sig * 0.5, len(t)), -sig * 2.5, sig * 2.5)
            wu = np.abs(rng.normal(0.0, sig * 1.1, len(t)))
            wd = np.abs(rng.normal(0.0, sig * 1.1, len(t)))
            c = c * (1.0 + body_n)
            o = o * (1.0 + body_n * 0.5)
            h = np.maximum(h * (1.0 + wu), np.maximum(o, c))
            l = np.maximum(np.minimum(l * np.maximum(0.05, 1.0 - wd), np.minimum(o, c)), 1e-8)

        d4_new = {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v, "tb": tb}
        out[sym] = (d4_new, resample_1d_from_4h(d4_new))
    return out


def build_bars(pert):
    data = {}
    all_ts_set = set()
    for sym, (d4, d1) in pert.items():
        if len(d4["t"]) < 50 or len(d1["t"]) < 30:
            continue
        e9_1d = ema_np(d1["c"], 9)
        e21_1d = ema_np(d1["c"], 21)
        htf_raw = np.where(e9_1d > e21_1d * 1.001, 1, np.where(e9_1d < e21_1d * 0.999, -1, 0))

        t4, t1 = d4["t"], d1["t"]
        idx1 = np.searchsorted(t1, t4, side="right") - 2
        htf = np.where(idx1 >= 0, htf_raw[np.clip(idx1, 0, len(t1) - 1)], 0)

        o, h, l, c, v, tb = d4["o"], d4["h"], d4["l"], d4["c"], d4["v"], d4["tb"]
        e9, e21 = ema_np(c, 9), ema_np(c, 21)
        rsi, adx = compute_rsi(c, 14), compute_adx(h, l, c, 14)
        dp = (c - o) / np.maximum(o, 1e-9) * 100.0
        v3 = np.convolve(v, np.ones(3), mode="full")[:len(v)]
        tb3 = np.convolve(tb, np.ones(3), mode="full")[:len(tb)]
        tb_pct = np.where(v3 > 0, tb3 / v3 * 100.0, 50.0)
        body_ratio = np.abs(c - o) / np.maximum(h - l, 1e-12)

        sym_map = {}
        for i in range(30, len(t4)):
            ts = int(t4[i])
            if ts < START_MS:
                continue
            p = i - 1
            sym_map[ts] = {
                "open": float(o[i]), "high": float(h[i]), "low": float(l[i]), "close": float(c[i]),
                "p_close": float(c[p]), "e9": float(e9[p]), "e21": float(e21[p]),
                "rsi": float(rsi[p]), "adx": float(adx[p]), "dp": float(dp[p]),
                "tb_pct": float(tb_pct[p]), "htf": int(htf[p]), "body_ratio": float(body_ratio[p]),
            }
            all_ts_set.add(ts)
        data[sym] = sym_map
    return data, sorted(all_ts_set)


def simulate_v721(data, all_ts, fee_rt=0.0014, funding_8h=0.0001, blind_drop_prob=0.0, init_bal=5000.0, lev=5):
    rng = np.random.default_rng(999)
    fee_side = fee_rt / 2.0
    sl_pct, tp_pct, trail_act, trail_cb = 3.0, 10.0, 2.5, 1.2
    adx_min, dp_min = 20.0, 0.70

    bal = peak_eq = init_bal
    max_dd = 0.0
    open_trades: list[dict[str, Any]] = []
    dir_loss_streak = {1: 0, -1: 0}
    dir_pause_until = {1: 0, -1: 0}
    last_close_ts: dict[str, int] = {}
    wins = losses = 0
    gw = gl = 0.0
    yearly = defaultdict(float)
    tiers = {0: 0, 1: 0, 2: 0}

    def close_tr(tr, exit_px, ts):
        nonlocal bal, wins, losses, gw, gl
        raw = (exit_px - tr["entry"]) * tr["qty"] if tr["side"] == 1 else (tr["entry"] - exit_px) * tr["qty"]
        held_8h = max(0, int((ts - tr["open_ts"]) / (8 * 3600 * 1000)))
        fee = tr["notional"] * fee_side + (exit_px * tr["qty"]) * fee_side + tr["notional"] * funding_8h * held_8h
        net = max(-tr["margin"], raw - fee)
        bal = max(0.0, bal + tr["margin"] + net)
        last_close_ts[tr["sym"]] = ts
        yearly[datetime.datetime.fromtimestamp(ts / 1000.0, tz=datetime.timezone.utc).year] += net
        if net > 0:
            wins += 1; gw += net; dir_loss_streak[tr["side"]] = 0
        else:
            losses += 1; gl += abs(net)
            dir_loss_streak[tr["side"]] += 1
            if dir_loss_streak[tr["side"]] >= 2:
                dir_pause_until[tr["side"]] = ts + 8 * 3600 * 1000
                dir_loss_streak[tr["side"]] = 0

    for ts in all_ts:
        still = []
        for tr in open_trades:
            b = data[tr["sym"]].get(ts)
            if not b:
                still.append(tr); continue
            hi, lo, cl, op = b["high"], b["low"], b["close"], b["open"]
            entry = tr["entry"]
            if tr["side"] == 1:
                if lo <= tr["sl"]: close_tr(tr, tr["sl"], ts); continue
                if hi >= tr["tp"]: close_tr(tr, tr["tp"], ts); continue
                if hi > tr["best"]:
                    tr["best"] = hi
                    if ((tr["best"] - entry) / entry * 100.0) >= trail_act:
                        tr["trail_on"] = True
                        tr["sl"] = max(tr["sl"], tr["best"] * (1.0 - trail_cb / 100.0))
                if tr["trail_on"] and cl <= tr["sl"]: close_tr(tr, tr["sl"], ts); continue
            else:
                if hi >= tr["sl"]: close_tr(tr, tr["sl"], ts); continue
                if lo <= tr["tp"]: close_tr(tr, tr["tp"], ts); continue
                if lo < tr["best"]:
                    tr["best"] = lo
                    if ((entry - tr["best"]) / entry * 100.0) >= trail_act:
                        tr["trail_on"] = True
                        tr["sl"] = min(tr["sl"], tr["best"] * (1.0 + trail_cb / 100.0))
                if tr["trail_on"] and cl >= tr["sl"]: close_tr(tr, tr["sl"], ts); continue

            t_dir = 1 if (b["p_close"] > b["e9"] > b["e21"] and b["dp"] >= dp_min) else (-1 if (b["p_close"] < b["e9"] < b["e21"] and b["dp"] <= -dp_min) else 0)
            if b["htf"] == -tr["side"] and t_dir == -tr["side"]:
                close_tr(tr, op, ts); continue
            still.append(tr)
        open_trades = still

        unreal = sum(
            max(-t["margin"], (data[t["sym"]][ts]["open"] - t["entry"]) * t["qty"] if t["side"] == 1 else (t["entry"] - data[t["sym"]][ts]["open"]) * t["qty"])
            for t in open_trades if ts in data[t["sym"]]
        )
        eq = bal + sum(t["margin"] for t in open_trades) + unreal
        peak_eq = max(peak_eq, eq)
        dd = (peak_eq - eq) / peak_eq * 100.0 if peak_eq > 0 else 0.0
        max_dd = max(max_dd, dd)

        tier_info = compute_v72_autopilot_tier(eq, peak_eq)
        tier = int(tier_info["tier"])
        pct = float(tier_info["margin_pct"]) / 100.0
        max_open = int(tier_info["max_open_trades"])
        max_same_dir = int(tier_info["max_same_dir"])
        min_body = float(tier_info["min_body_ratio"])
        tiers[tier] += 1

        open_syms = {t["sym"] for t in open_trades}
        if len(open_syms) >= max_open or eq < 20.0:
            continue

        cands = []
        for sym in PURE_20:
            if sym in open_syms or ts not in data[sym]:
                continue
            b = data[sym][ts]
            if min_body > 0.0 and b["body_ratio"] < min_body:
                continue
            htf_str = "LONG" if b["htf"] == 1 else ("SHORT" if b["htf"] == -1 else "NEUTRAL")
            sig_str, _, _, _ = evaluate_swing_signal(
                close_tf=b["p_close"],
                ema9=b["e9"],
                ema21=b["e21"],
                delta_pct=b["dp"],
                rsi14=b["rsi"],
                adx=b["adx"],
                taker_buy=b["tb_pct"],
                htf_dir=htf_str,
                adx_min=adx_min,
                dp_min=dp_min,
            )
            sig = 1 if sig_str == "LONG" else (-1 if sig_str == "SHORT" else 0)
            if sig != 0:
                if blind_drop_prob > 0.0 and rng.random() < blind_drop_prob:
                    continue
                score = rank_signal_score(b["adx"], b["body_ratio"], b["tb_pct"], b["dp"])
                cands.append((score, sym, sig, b["open"]))

        if not cands:
            continue
        cands.sort(reverse=True)
        margin = min(100_000.0, max(2.0, round(eq * pct, 2)))
        for _, sym, side, px in cands:
            if len(open_syms) >= max_open:
                break
            if sum(1 for t in open_trades if t["side"] == side) >= max_same_dir:
                continue
            if ts < dir_pause_until[side] or ts - last_close_ts.get(sym, 0) < 4 * 3600 * 1000 or bal < margin:
                continue
            notional = margin * lev
            sl = px * (1.0 - sl_pct / 100.0) if side == 1 else px * (1.0 + sl_pct / 100.0)
            tp = px * (1.0 + tp_pct / 100.0) if side == 1 else px * (1.0 - tp_pct / 100.0)
            bal -= margin
            open_trades.append({
                "sym": sym, "side": side, "entry": px, "qty": notional / px,
                "margin": margin, "notional": notional,
                "sl": sl, "tp": tp, "best": px, "trail_on": False, "open_ts": ts,
            })
            open_syms.add(sym)

    if open_trades and all_ts:
        last_ts = all_ts[-1]
        for tr in list(open_trades):
            if last_ts in data[tr["sym"]]:
                close_tr(tr, data[tr["sym"]][last_ts]["close"], last_ts)

    tot = wins + losses
    pf = gw / gl if gl > 0 else 99.0
    wr = wins / tot * 100.0 if tot else 0.0
    pos_yrs = sum(1 for v in yearly.values() if v > 0)
    return {
        "final": bal, "mult": bal / init_bal, "trades": tot, "wr": wr,
        "pf": pf, "max_dd": max_dd, "pos_yrs": f"{pos_yrs}/{len(yearly)}",
        "yearly": {k: int(round(yearly[k])) for k in sorted(yearly.keys())},
    }


def main():
    raw = load_data()
    tests = [
        ("1. Real Market Baseline (0.14% RT)", "REAL", 0.0014, 0.0001, 0.0),
        ("2. Super-Storm (-75% Crash + Flash Wicks)", "STORM", 0.0014, 0.0001, 0.0),
        ("3. Blind Market (0.30% RT + 2x Funding + 25% Miss)", "REAL", 0.0030, 0.0002, 0.25),
        ("4. 3 Coins Collapse -98% (SOL, AVAX, FIL)", "COIN_DEATH", 0.0014, 0.0001, 0.0),
        ("5A. Continuous Whipsaw Noise (+-0.5% / 4H bar)", "NOISE_05", 0.0014, 0.0001, 0.0),
        ("5B. Heavy Whipsaw Noise (+-0.8% / 4H bar)", "NOISE_08", 0.0014, 0.0001, 0.0),
    ]
    print("Aura F v7.2.1 — Reproducible 8-Year Stress Gauntlet ($5,000 Start, Pure-20)")
    for label, scen, fee, fund, drop_p in tests:
        data, all_ts = build_bars(perturb_data(raw, scen))
        r = simulate_v721(data, all_ts, fee_rt=fee, funding_8h=fund, blind_drop_prob=drop_p)
        print(f"\n[{label}]")
        print(f"  Final=${r['final']:>11,.0f} (x{r['mult']:>5.1f}) | Trades={r['trades']:>4} | WR={r['wr']:>5.1f}% | PF={r['pf']:.2f} | MaxDD=-{r['max_dd']:>4.1f}% | PosYr={r['pos_yrs']}")
        print(f"  Yearly($): {r['yearly']}")


if __name__ == "__main__":
    main()
