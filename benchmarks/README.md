# 🔬 Reproducible Benchmarks — Aura F v7.2.1

Every number reported in [`docs/BACKTEST_REPORT.md`](../docs/BACKTEST_REPORT.md) is designed to be **independently reproducible from raw public Binance klines** — no private CSVs, no API keys required.

## Run the 8-Year 5-Scenario Stress Gauntlet

```bash
python benchmarks/run_8y_stress_gauntlet.py
```

- Automatically downloads public `4H` and `1D` klines from `api.binance.com` (`2019-01-01` → present) for all 20 `Pure-20` assets and caches them locally in `benchmarks/data_cache/` (ignored by git).
- Uses fixed deterministic RNG seeds (`seed=721` / `seed=999`) for synthetic crash, coin-extinction (`-98%`), blind-market (`0.30%` RT + 25% missed signals), and continuous whipsaw (`±0.5%` / `±0.8%`) tests.
- Runtime: ~25 seconds on first run (downloading data), ~2 seconds on subsequent runs.
