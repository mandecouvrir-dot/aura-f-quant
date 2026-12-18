"""Optional API token authentication guard for VPS deployments.

When `AURA_API_TOKEN` is set in `.env` or the process environment, all mutating
POST endpoints require `Authorization: Bearer <token>` or `X-Aura-Token: <token>`.
When unset (default for 127.0.0.1 local usage), requests are permitted locally.
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Optional

from fastapi import Header, HTTPException

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _configured_token() -> str:
    tok = os.getenv("AURA_API_TOKEN", "").strip()
    if tok:
        return tok
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == "AURA_API_TOKEN":
                    return v.strip().strip('"').strip("'")
    return ""


def require_api_token(
    authorization: Optional[str] = Header(default=None),
    x_aura_token: Optional[str] = Header(default=None),
) -> None:
    expected = _configured_token()
    if not expected:
        return
    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    elif x_aura_token:
        provided = x_aura_token.strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: valid AURA_API_TOKEN required (Bearer or X-Aura-Token header).",
        )
