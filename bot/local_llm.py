"""Local LLM Deep-Analysis Connector (Ollama & LM Studio).

Auto-detects locally running Ollama (http://127.0.0.1:11434) or LM Studio
(http://127.0.0.1:1234/v1) and sends a structured Vietnamese market snapshot
so the local LLM can write contextual commentary for the user.
"""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
LMSTUDIO_HOST = os.environ.get("LMSTUDIO_HOST", "http://127.0.0.1:1234").rstrip("/")


def detect_local_llm() -> dict[str, Any]:
    """Check if Ollama or LM Studio is running locally and list installed models."""
    # 1. Try Ollama
    try:
        r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=1.5)
        if r.status_code == 200:
            all_models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
            models = [m for m in all_models if "embed" not in m.lower()]
            # Prefer faster 3b/4b/7b models first as default for quick realtime analysis
            models.sort(key=lambda x: (0 if ("4b" in x or "3b" in x) else 1, x))
            if models:
                return {
                    "available": True,
                    "provider": "Ollama",
                    "host": OLLAMA_HOST,
                    "models": models,
                    "default_model": models[0],
                }
            return {
                "available": False,
                "provider": "Ollama (chưa tải model)",
                "host": OLLAMA_HOST,
                "models": [],
                "default_model": None,
                "hint": "Ollama đang chạy nhưng chưa có model. Chạy lệnh: ollama pull qwen2.5:7b",
            }
    except Exception:
        pass

    # 2. Try LM Studio (OpenAI-compatible)
    try:
        r = requests.get(f"{LMSTUDIO_HOST}/v1/models", timeout=1.5)
        if r.status_code == 200:
            models = [m.get("id", "") for m in r.json().get("data", []) if m.get("id")]
            if models:
                return {
                    "available": True,
                    "provider": "LM Studio",
                    "host": LMSTUDIO_HOST,
                    "models": models,
                    "default_model": models[0],
                }
    except Exception:
        pass

    return {
        "available": False,
        "provider": None,
        "host": None,
        "models": [],
        "default_model": None,
        "hint": "Chưa thấy Ollama (cổng 11434) hoặc LM Studio (cổng 1234). Cài Ollama từ ollama.com rồi chạy: ollama pull qwen2.5:3b",
    }


def _build_prompt(assistant: dict[str, Any], book_up: Optional[dict], book_down: Optional[dict], tf: str) -> str:
    prof = (assistant.get("profiles") or {}).get(tf) or assistant
    ml = assistant.get("ml") or {}
    candles = (assistant.get("candles_5m") if tf == "5m" else assistant.get("candles_1m")) or []
    recent_c = candles[-6:]
    candle_lines = []
    for c in recent_c:
        color = "XANH" if c["c"] >= c["o"] else "ĐỎ"
        candle_lines.append(f"O={c['o']:.1f} H={c['h']:.1f} L={c['l']:.1f} C={c['c']:.1f} ({color})")

    up_ask = book_up.get("best_ask") if book_up else None
    down_ask = book_down.get("best_ask") if book_down else None
    council = prof.get("council") or {}
    council_lines = [
        f"  - {b['name']} ({b['style']}): {b['direction']} ({b['confidence']}%) — {b['reason']}"
        for b in (council.get("bots") or [])
    ]
    council_block = (
        f"- Biểu quyết Hội đồng 5 Bot: {council.get('consensus_label', 'N/A')}\n"
        + "\n".join(council_lines)
        if council_lines
        else ""
    )

    return f"""Bạn là trợ lý phân tích kỹ thuật BTC/USD ngắn hạn (KHÔNG tự đặt lệnh, chỉ nhận xét trung thực để người dùng tự quyết định).
Hãy phân tích nhanh bằng tiếng Việt (tối đa 5 câu ngắn gọn, súc tích, thực tế) dựa trên dữ liệu realtime khung {tf.upper()} sau:

- Giá BTC hiện tại: ${assistant.get('price', 0):,.1f}
- Mở cửa nến 5m hiện tại: ${assistant.get('open_5m', 0):,.1f} (Biến động: {assistant.get('delta_usd', 0):+.1f}$ / {assistant.get('delta_pct', 0):+.3f}%)
- Chỉ báo khung {tf.upper()}: EMA5={prof.get('ema5', 0):.1f}, EMA13={prof.get('ema13', 0):.1f}, RSI(14)={prof.get('rsi14', 0):.1f}, VWAP={prof.get('vwap', 0):.1f}
- Áp lực sổ lệnh Binance OBI Top 20: {assistant.get('obi', 0):+.1f}%
- Dự đoán từ Local ML ({ml.get('model_name', 'N/A')}): {ml.get('label', 'N/A')} (Độ chính xác kiểm thử: {ml.get('val_accuracy', 'N/A')}%)
- Giá kèo Polymarket 5m: UP ask={up_ask}, DOWN ask={down_ask}
{council_block}
- 6 nến {tf.upper()} gần nhất:
  {chr(10).join('  ' + line for line in candle_lines)}

Yêu cầu trả lời:
1. Nhận định xu hướng ưu tiên (TĂNG / GIẢM / ĐỨNG NGOÀI) và lý do chính.
2. Đánh giá xem tín hiệu kỹ thuật và Local ML có đồng thuận không.
3. Cảnh báo rủi ro quan trọng nhất ngay lúc này (ví dụ đảo chiều, RSI cực trị hoặc giá kèo quá đắt)."""


def ask_local_llm(
    assistant: dict[str, Any],
    book_up: Optional[dict] = None,
    book_down: Optional[dict] = None,
    tf: str = "5m",
    model: Optional[str] = None,
) -> dict[str, Any]:
    info = detect_local_llm()
    if not info["available"]:
        return {
            "ok": False,
            "error": info.get("hint") or "Không tìm thấy Local LLM.",
            "ts": time.time(),
        }

    chosen_model = model or info["default_model"]
    prompt = _build_prompt(assistant, book_up, book_down, tf)
    t0 = time.time()

    try:
        if info["provider"] == "Ollama":
            r = requests.post(
                f"{info['host']}/api/generate",
                json={
                    "model": chosen_model,
                    "prompt": prompt,
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0.3, "num_predict": 320},
                },
                timeout=60,
            )
            r.raise_for_status()
            text = (r.json().get("response") or "").strip()
        else:
            r = requests.post(
                f"{info['host']}/v1/chat/completions",
                json={
                    "model": chosen_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                    "max_tokens": 260,
                },
                timeout=45,
            )
            r.raise_for_status()
            choices = r.json().get("choices") or []
            text = (choices[0]["message"]["content"] if choices else "").strip()

        return {
            "ok": True,
            "provider": info["provider"],
            "model": chosen_model,
            "tf": tf,
            "text": text,
            "elapsed_sec": round(time.time() - t0, 1),
            "ts": time.time(),
        }
    except Exception as e:
        return {
            "ok": False,
            "provider": info["provider"],
            "model": chosen_model,
            "error": f"Lỗi gọi {info['provider']} ({chosen_model}): {e}",
            "ts": time.time(),
        }
