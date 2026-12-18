# 🔐 Security Policy & Audit Status

## 1. Current Audit Status (Full Transparency)
**Aura F v7.2.1 has NOT undergone a paid third-party security or financial audit.**
- All quantitative checks, unit tests (`tests/`), and 8-year stress benchmarks (`benchmarks/`) represent an **open internal self-audit** that anyone can inspect and reproduce independently.
- We explicitly welcome **independent peer review** of our signal logic, Binance API signing, risk controls, and backtest methodology.

## 2. Security Design Guarantees
- **100% Open & Unobfuscated Source:** Plain Python (`bot/`, `server/`) and TypeScript/React (`ui/src/`). Zero telemetry, zero hidden binaries, zero third-party data exfiltration.
- **Local-Only Secrets:** API keys and Telegram tokens are read strictly from your local `.env` (excluded via `.gitignore`).
- **Least-Privilege API Policy:** Users should **NEVER** enable `Withdrawals` on any Binance API key used with Aura F, and should always enforce **IP Whitelisting**.

## 3. Reporting a Vulnerability
If you discover a security bug, look-ahead leak, or execution flaw:
- Open a GitHub Issue at https://github.com/mandecouvrir-dot/aura-f-quant/issues (for non-sensitive bugs), or
- Contact the maintainer privately via Telegram: [@milkstudio789](https://t.me/milkstudio789).
