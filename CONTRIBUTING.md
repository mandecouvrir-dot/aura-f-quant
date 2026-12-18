# 🤝 Contributing & Independent Peer Review

We welcome quantitative researchers, Python/TypeScript engineers, and crypto traders to audit, challenge, and improve **Aura F**.

## High-Value Contributions
- **Independent Backtest Audits:** Run `python benchmarks/run_8y_stress_gauntlet.py` and report any discrepancies, edge cases, or look-ahead concerns.
- **Live vs Paper Shadow Logs:** Share anonymized `shadow_reconcile.py` reports measuring real Binance slippage vs simulated fills.
- **Test Coverage & Execution Hardening:** Expand unit/integration tests in `tests/`.
- **Translations:** Improve UI strings in `ui/src/i18n.ts` (`EN`, `ZH`, `VI`, `RU`, `KO`) or add new languages.

## Development Workflow
```bash
# Run Python unit tests
pytest -v

# Build & type-check React frontend
cd ui && npm ci && npm run build
```

All Pull Requests are automatically verified by GitHub Actions CI (`.github/workflows/ci.yml`).
