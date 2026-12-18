"""Lightweight local .env key utilities (zero external legacy dependencies)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


def mask_key(k: str) -> str:
    k = (k or "").strip()
    if len(k) <= 10:
        return "***" if k else ""
    return f"{k[:5]}...{k[-4:]}"


def read_env_keys() -> tuple[str, str]:
    """Read BINANCE_API_KEY and BINANCE_API_SECRET from local .env or process env."""
    vals: dict[str, str] = {}
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    api_key = vals.get("BINANCE_API_KEY") or os.getenv("BINANCE_API_KEY", "")
    api_secret = vals.get("BINANCE_API_SECRET") or os.getenv("BINANCE_API_SECRET", "")
    return api_key.strip(), api_secret.strip()


def write_env_keys(updates: dict[str, str]) -> None:
    """Safely update or append key=value entries in local .env."""
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                out.append(f"{k}={remaining.pop(k)}")
                continue
        out.append(line)
    for k, v in remaining.items():
        out.append(f"{k}={v}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
