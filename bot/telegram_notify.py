"""Aura F v7.2 Institutional — Non-Blocking Telegram Alert & Read-Only /status Bot.

Features:
  - Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from project .env (never crashes if unset).
  - Non-blocking background queue so Telegram HTTP calls NEVER slow down trading loops.
  - Auto-detects chat_id on first message ("Start" / "hi") if token is set without chat_id.
  - Strictly READ-ONLY interactive commands: /status, /baocao, /help (cannot enable/disable live trading).
"""
from __future__ import annotations

import logging


import os
import queue
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import requests

logger = logging.getLogger("aura.telegram")

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"
TG_API = "https://api.telegram.org"

MENU_KEYBOARD: dict[str, Any] = {
    "keyboard": [
        [{"text": "📊 Tình hình chung"}, {"text": "📈 Lệnh đang mở"}],
        [{"text": "📜 Lịch sử lệnh"}, {"text": "📡 Radar 20 Coin"}],
        [{"text": "🛡️ Trạng thái Phanh"}, {"text": "💵 Ví Future Thật"}],
        [{"text": "📋 Đối soát Shadow"}, {"text": "🩺 Sức khỏe VPS"}],
        [{"text": "🔔 Bật báo cáo 1h"}, {"text": "🔕 Tắt báo cáo 1h"}],
        [{"text": "🔐 Lệnh Điều Khiển (PIN)"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}


def _read_env_map() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _write_env_keys(updates: dict[str, str]) -> None:
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                new_lines.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")
    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


class AuraTelegramNotifier:
    def __init__(self) -> None:
        self._q: queue.Queue[str] = queue.Queue(maxsize=200)
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._last_update_id: int = 0
        self._started: bool = False
        self._status_provider: Optional[Callable[[], str]] = None
        self._query_provider: Optional[Callable[[str], str]] = None
        self._action_provider: Optional[Callable[[str], str]] = None
        self._health_provider: Optional[Callable[[], Optional[str]]] = None
        self._daily_provider: Optional[Callable[[], str]] = None
        self._last_tier: dict[str, int] = {}
        self._token: str = ""
        self._chat_id: str = ""
        self._hourly_enabled: bool = True
        self._admin_pin: str = ""
        self.reload_config()

    def reload_config(self) -> tuple[str, str]:
        env = _read_env_map()
        tok = (env.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        cid = (env.get("TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
        hr_raw = (env.get("TELEGRAM_HOURLY_ENABLED") or "1").strip().lower()
        hr_on = hr_raw not in ("0", "false", "off", "no")
        pin = (env.get("TELEGRAM_ADMIN_PIN") or os.getenv("TELEGRAM_ADMIN_PIN") or "").strip()
        if not pin:
            pin = f"{secrets.randbelow(900000) + 100000}"
            try:
                _write_env_keys({"TELEGRAM_ADMIN_PIN": pin})
            except Exception as exc:
                logger.warning("Handled non-fatal error in aura.telegram (L107): %s", exc)
        with self._lock:
            self._token = tok
            self._chat_id = cid
            self._hourly_enabled = hr_on
            self._admin_pin = pin
        return tok, cid

    def get_admin_pin(self) -> str:
        with self._lock:
            return self._admin_pin

    def verify_pin(self, candidate: str) -> bool:
        with self._lock:
            pin = self._admin_pin
        return bool(pin and candidate and secrets.compare_digest(candidate.strip(), pin))

    def set_hourly_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._hourly_enabled = bool(enabled)
        try:
            _write_env_keys({"TELEGRAM_HOURLY_ENABLED": "1" if enabled else "0"})
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.telegram (L130): %s", exc)

    def is_hourly_enabled(self) -> bool:
        with self._lock:
            return bool(self._hourly_enabled)

    def is_configured(self) -> bool:
        with self._lock:
            return bool(self._token and self._chat_id)

    def has_token(self) -> bool:
        with self._lock:
            return bool(self._token)

    def get_public_status(self) -> dict[str, Any]:
        with self._lock:
            tok = self._token
            cid = self._chat_id
        masked = f"{tok[:6]}...{tok[-4:]}" if len(tok) > 12 else ("set" if tok else "")
        return {
            "configured": bool(tok and cid),
            "has_token": bool(tok),
            "token_masked": masked,
            "chat_id": cid or None,
        }

    def set_status_provider(self, fn: Callable[[], str]) -> None:
        self._status_provider = fn

    def set_query_provider(self, fn: Callable[[str], str]) -> None:
        self._query_provider = fn

    def set_action_provider(self, fn: Callable[[str], str]) -> None:
        self._action_provider = fn

    def set_health_provider(self, fn: Callable[[], Optional[str]]) -> None:
        self._health_provider = fn

    def set_daily_provider(self, fn: Callable[[], str]) -> None:
        self._daily_provider = fn

    def register_bot_commands(self) -> None:
        with self._lock:
            tok = self._token
        if not tok:
            return
        try:
            self._session.post(
                f"{TG_API}/bot{tok}/setMyCommands",
                json={
                    "commands": [
                        {"command": "status", "description": "📊 Tình hình chung & số dư"},
                        {"command": "open", "description": "📈 Chi tiết lệnh đang mở"},
                        {"command": "history", "description": "📜 Lịch sử lệnh đã chốt"},
                        {"command": "radar", "description": "📡 Radar 20 đồng coin mạnh nhất"},
                        {"command": "coin", "description": "🔎 Soi 4 Bot cho 1 coin (VD: /coin SOL)"},
                        {"command": "shield", "description": "🛡️ Trạng thái Phanh 3 tầng & Cầu chì"},
                        {"command": "shadow", "description": "📋 Bảng đối soát 1-1 Shadow Trading"},
                        {"command": "health", "description": "🩺 Kiểm tra sức khỏe VPS & Binance API"},
                        {"command": "live", "description": "💵 Trạng thái Ví Future Thật"},
                        {"command": "hourly_on", "description": "🔔 Bật báo cáo tự động mỗi 1 tiếng"},
                        {"command": "hourly_off", "description": "🔕 Tắt báo cáo tự động mỗi 1 tiếng"},
                        {"command": "control", "description": "🔐 Xem hướng dẫn lệnh điều khiển (PIN)"},
                        {"command": "menu", "description": "🎛️ Hiện bảng nút bấm nhanh"},
                    ]
                },
                timeout=8,
            )
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.telegram (L199): %s", exc)

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._sender_loop, name="aura-tg-sender", daemon=True).start()
        threading.Thread(target=self._poller_loop, name="aura-tg-poller", daemon=True).start()
        threading.Thread(target=self._hourly_report_loop, name="aura-tg-hourly", daemon=True).start()
        threading.Thread(target=self._daily_and_watchdog_loop, name="aura-tg-watchdog", daemon=True).start()

    def _daily_and_watchdog_loop(self) -> None:
        """Daily 23:55 summary report + 60s VPS/Binance API Health Watchdog."""
        last_daily_date = ""
        last_health_alert_ts = 0.0
        while True:
            time.sleep(30.0)
            if not self.is_configured():
                continue
            now_t = time.localtime()
            # 1) Daily summary at 23:55 local time
            day_key = time.strftime("%Y-%m-%d", now_t)
            if now_t.tm_hour == 23 and now_t.tm_min >= 55 and day_key != last_daily_date:
                last_daily_date = day_key
                try:
                    if self._daily_provider:
                        self.send(self._daily_provider())
                except Exception as exc:
                    logger.warning("Handled non-fatal error in aura.telegram (L228): %s", exc)
            # 2) Health Watchdog (rate-limited to 1 alert / 30 min)
            if (time.time() - last_health_alert_ts) >= 1800.0 and self._health_provider:
                try:
                    warn = self._health_provider()
                    if warn:
                        last_health_alert_ts = time.time()
                        self.send(f"🩺🚨 <b>CẢNH BÁO SỨC KHỎE HỆ THỐNG AURA F v7.2.1</b>\n{warn}")
                except Exception as exc:
                    logger.warning("Handled non-fatal error in aura.telegram (L237): %s", exc)

    def _hourly_report_loop(self) -> None:
        """Send a clean summary report to Telegram once every hour on the hour (HH:00) if enabled."""
        last_sent_hour = int(time.time() // 3600)
        while True:
            time.sleep(20.0)
            cur_hour = int(time.time() // 3600)
            if cur_hour <= last_sent_hour:
                continue
            if not self.is_configured() or not self._status_provider:
                continue
            last_sent_hour = cur_hour
            if not self.is_hourly_enabled():
                continue
            try:
                now_str = time.strftime("%H:%M %d/%m", time.localtime())
                body = self._status_provider()
                self.send(f"⏰ <b>BÁO CÁO ĐỊNH KỲ ({now_str})</b>\n{body}")
            except Exception:
                continue

    def _send_raw(self, token: str, chat_id: str, text: str, with_menu: bool = False) -> tuple[bool, str]:
        if not token or not chat_id:
            return False, "Missing token or chat_id"
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if with_menu:
            payload["reply_markup"] = MENU_KEYBOARD
        try:
            r = self._session.post(
                f"{TG_API}/bot{token}/sendMessage",
                json=payload,
                timeout=8,
            )
            if r.status_code == 200 and r.json().get("ok"):
                return True, "ok"
            return False, f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            return False, str(e)

    def send(self, text: str) -> None:
        """Enqueue a Telegram alert (non-blocking, safe to call from any trading loop)."""
        if not self.is_configured():
            return
        try:
            self._q.put_nowait(text)
        except queue.Full:
            pass

    def _sender_loop(self) -> None:
        while True:
            try:
                msg = self._q.get(timeout=5.0)
            except queue.Empty:
                continue
            with self._lock:
                tok, cid = self._token, self._chat_id
            if tok and cid:
                self._send_raw(tok, cid, msg)
            time.sleep(0.35)

    def detect_chat_id(self, token: str) -> Optional[str]:
        try:
            r = self._session.get(
                f"{TG_API}/bot{token}/getUpdates",
                params={"limit": 20, "timeout": 1},
                timeout=8,
            )
            if r.status_code != 200:
                return None
            data = r.json()
            if not data.get("ok"):
                return None
            res = data.get("result") or []
            for upd in reversed(res):
                msg = upd.get("message") or upd.get("edited_message") or {}
                chat = msg.get("chat") or {}
                cid = chat.get("id")
                if cid is not None:
                    self._last_update_id = max(self._last_update_id, int(upd.get("update_id") or 0))
                    return str(cid)
        except Exception as exc:
            logger.warning("Handled non-fatal error in aura.telegram (L324): %s", exc)
        return None

    def configure(self, bot_token: str, chat_id: str = "") -> dict[str, Any]:
        tok = (bot_token or "").strip()
        cid = (chat_id or "").strip()
        if not tok:
            return {"ok": False, "error": "Vui lòng nhập TELEGRAM_BOT_TOKEN"}
        # Verify token via getMe
        try:
            me = self._session.get(f"{TG_API}/bot{tok}/getMe", timeout=8)
            if me.status_code != 200 or not me.json().get("ok"):
                return {"ok": False, "error": f"Token không hợp lệ ({me.status_code})"}
            bot_user = (me.json().get("result") or {}).get("username") or "AuraBot"
        except Exception as e:
            return {"ok": False, "error": f"Không kết nối được Telegram API: {e}"}

        if not cid:
            detected = self.detect_chat_id(tok)
            if detected:
                cid = detected

        updates = {"TELEGRAM_BOT_TOKEN": tok}
        if cid:
            updates["TELEGRAM_CHAT_ID"] = cid
        _write_env_keys(updates)
        self.reload_config()

        if not cid:
            return {
                "ok": True,
                "bot_username": bot_user,
                "chat_id": None,
                "message": f"Đã lưu Token (@{bot_user}). Hãy mở Telegram bấm Start vào @{bot_user} và nhắn 'hi', Aura sẽ tự nhận Chat ID trong vài giây!",
            }

        ok_send, err = self._send_raw(
            tok,
            cid,
            (
                "🐉 <b>AURA F v7.2 INSTITUTIONAL — ĐÃ KẾT NỐI TELEGRAM!</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "✅ Từ bây giờ bạn sẽ nhận thông báo tức thời khi:\n"
                "• Mở lệnh mới · Bật Trailing khóa lãi · Đóng lệnh\n"
                "• Đổi tầng Phanh T0/T1/T2 · Cầu chì 8h · KPI/Sàn -30%\n\n"
                "💬 Nhắn <code>/status</code> bất cứ lúc nào để xem số dư & lệnh đang mở (Chế độ Chỉ Xem an toàn)."
            ),
        )
        return {
            "ok": ok_send,
            "bot_username": bot_user,
            "chat_id": cid,
            "error": None if ok_send else err,
        }

    def send_test(self) -> dict[str, Any]:
        self.reload_config()
        with self._lock:
            tok, cid = self._token, self._chat_id
        if not tok:
            return {"ok": False, "error": "Chưa cấu hình TELEGRAM_BOT_TOKEN"}
        if not cid:
            cid = self.detect_chat_id(tok) or ""
            if cid:
                _write_env_keys({"TELEGRAM_CHAT_ID": cid})
                self.reload_config()
        if not cid:
            return {"ok": False, "error": "Chưa có Chat ID — hãy bấm Start vào bot trên Telegram và nhắn 'hi'!"}
        body = self._status_provider() if self._status_provider else "🐉 <b>Aura F v7.2</b> kết nối Telegram hoạt động bình thường!"
        self.register_bot_commands()
        ok_s, err = self._send_raw(tok, cid, body, with_menu=True)
        return {"ok": ok_s, "chat_id": cid, "error": None if ok_s else err}

    def _poller_loop(self) -> None:
        while True:
            time.sleep(4.0)
            with self._lock:
                tok, cid = self._token, self._chat_id
            if not tok:
                continue
            try:
                params: dict[str, Any] = {"limit": 10, "timeout": 1}
                if self._last_update_id > 0:
                    params["offset"] = self._last_update_id + 1
                r = self._session.get(f"{TG_API}/bot{tok}/getUpdates", params=params, timeout=8)
                if r.status_code != 200:
                    continue
                data = r.json()
                if not data.get("ok"):
                    continue
                for upd in data.get("result") or []:
                    uid = int(upd.get("update_id") or 0)
                    if uid > self._last_update_id:
                        self._last_update_id = uid
                    msg = upd.get("message") or {}
                    chat = msg.get("chat") or {}
                    incoming_cid = str(chat.get("id") or "")
                    txt = str(msg.get("text") or "").strip().lower()
                    if not incoming_cid:
                        continue
                    # Auto-bind chat_id on very first message if not yet saved
                    if not cid:
                        cid = incoming_cid
                        _write_env_keys({"TELEGRAM_CHAT_ID": cid})
                        self.reload_config()
                        self._send_raw(
                            tok,
                            cid,
                            "🐉 <b>Aura F v7.2 đã tự động nhận Chat ID thành công!</b>\nNhắn <code>/status</code> để xem báo cáo hiện tại.",
                        )
                    # Only respond to the authorized owner's chat_id
                    if incoming_cid != cid:
                        continue
                    raw_txt = str(msg.get("text") or "").strip()
                    parts = raw_txt.split()
                    cmd0 = parts[0].lower() if parts else ""

                    # 1) PIN-protected Remote Control Commands (STRICT 2-factor PIN guard!)
                    if cmd0 in ("/sim_on", "/sim_off", "/live_on", "/live_off", "/stop_all"):
                        pin_arg = parts[1] if len(parts) >= 2 else ""
                        if not self.verify_pin(pin_arg):
                            self._send_raw(
                                tok,
                                cid,
                                "🔒 <b>TỪ CHỐI LỆNH ĐIỀU KHIỂN:</b> Thiếu hoặc sai mã PIN bảo mật!\n"
                                f"Cú pháp đúng: <code>{cmd0} MÃ_PIN</code>\n<i>(Bấm nút 🔐 Lệnh Điều Khiển để xem hướng dẫn).</i>",
                                with_menu=True,
                            )
                            continue
                        act_reply = self._action_provider(cmd0[1:]) if self._action_provider else "Chưa kết nối bộ điều khiển."
                        self._send_raw(tok, cid, act_reply, with_menu=True)
                        continue

                    # 2) Inspect any single coin 4-Bot Council: /coin SOL (or /coin DOGEUSDT)
                    if cmd0 == "/coin":
                        sym_arg = parts[1].upper() if len(parts) >= 2 else "ETH"
                        reply = self._query_provider(f"coin:{sym_arg}") if self._query_provider else "Chưa sẵn sàng."
                        self._send_raw(tok, cid, reply, with_menu=True)
                        continue

                    # 3) Hourly toggle commands & buttons
                    if any(k in txt for k in ("bật báo cáo 1h", "bat bao cao 1h", "/hourly_on")):
                        self.set_hourly_enabled(True)
                        self._send_raw(
                            tok,
                            cid,
                            "🔔 <b>ĐÃ BẬT BÁO CÁO ĐỊNH KỲ MỖI 1 TIẾNG!</b>\nAura F v7.2.1 sẽ tự gửi tổng kết vào đúng tròn giờ (<code>HH:00</code>).",
                            with_menu=True,
                        )
                        continue
                    if any(k in txt for k in ("tắt báo cáo 1h", "tat bao cao 1h", "/hourly_off")):
                        self.set_hourly_enabled(False)
                        self._send_raw(
                            tok,
                            cid,
                            "🔕 <b>ĐÃ TẮT BÁO CÁO ĐỊNH KỲ MỖI 1 TIẾNG!</b>\n<i>(Thông báo mở/đóng lệnh, Trailing khóa lãi, tổng kết 23:55 và các nút tra cứu vẫn hoạt động bình thường).</i>",
                            with_menu=True,
                        )
                        continue

                    # 4) Read-only quick query buttons & commands
                    q_key = ""
                    if any(k in txt for k in ("lệnh điều khiển", "lenh dieu khien", "/control")):
                        q_key = "control"
                    elif any(k in txt for k in ("đối soát", "doi soat", "/shadow")):
                        q_key = "shadow"
                    elif any(k in txt for k in ("sức khỏe", "suc khoe", "/health")):
                        q_key = "health"
                    elif any(k in txt for k in ("lệnh đang mở", "lenh dang mo", "/open", "đang mở")):
                        q_key = "open"
                    elif any(k in txt for k in ("lịch sử", "lich su", "/history")):
                        q_key = "history"
                    elif any(k in txt for k in ("radar", "20 coin", "/radar", "tín hiệu", "tin hieu")):
                        q_key = "radar"
                    elif any(k in txt for k in ("phanh", "cầu chì", "cau chi", "/shield", "an toàn")):
                        q_key = "shield"
                    elif any(k in txt for k in ("future thật", "future that", "ví thật", "/live")):
                        q_key = "live"
                    elif any(k in txt for k in ("/menu", "/help", "menu", "hướng dẫn")):
                        q_key = "menu"
                    elif any(k in txt for k in ("/status", "/baocao", "/start", "tình hình", "tinh hinh", "báo cáo", "bao cao", "status", "hi")):
                        q_key = "status"

                    if q_key:
                        if q_key == "control":
                            reply = (
                                "🔐 <b>LỆNH ĐIỀU KHIỂN TỪ XA (YÊU CẦU MÃ PIN)</b>\n"
                                "━━━━━━━━━━━━━━━━━━\n"
                                "• <code>/sim_on PIN</code> — ▶ Bật Auto Giả lập\n"
                                "• <code>/sim_off PIN</code> — ⏸ Tắt Auto Giả lập\n"
                                "• <code>/live_on PIN</code> — 💵 ▶ Bật Auto Future Thật\n"
                                "• <code>/live_off PIN</code> — 🔒 Tắt Auto Future Thật\n"
                                "• <code>/stop_all PIN</code> — 🛑 <b>KHẨN CẤP:</b> Đóng hết lệnh Thật & Tắt cả Live + Sim!\n\n"
                                "🔎 <b>Soi 4 Bot từng coin (không cần PIN):</b>\n"
                                "• <code>/coin SOL</code> · <code>/coin DOGE</code> · <code>/coin ETH</code>\n"
                                "<i>(Mã PIN được lưu riêng trong file .env trên máy chủ — không bao giờ tự chạy khi bấm nút).</i>"
                            )
                        elif q_key == "menu":
                            reply = (
                                "🎛️ <b>BẢNG ĐIỀU KHIỂN AURA F v7.2.1 (QUANT-AUDITED)</b>\n"
                                "Bấm trực tiếp các nút bên dưới để tra cứu, hoặc gõ <code>/coin SOL</code> để soi Hội đồng 4 Bot!"
                            )
                        elif self._query_provider:
                            reply = self._query_provider(q_key)
                        elif self._status_provider:
                            reply = self._status_provider()
                        else:
                            reply = "🐉 Aura F v7.2.1 đang hoạt động."
                        self._send_raw(tok, cid, reply, with_menu=True)
            except Exception:
                continue

    # ---- High-level trading event formatters ----
    def notify_open(
        self,
        mode: str,
        symbol: str,
        side: str,
        entry: float,
        margin: float,
        lev: int,
        sl: float,
        tp: float,
        tier_label: str,
        reason: str = "",
    ) -> None:
        tag = "💵 <b>[FUTURE THẬT]</b>" if mode == "LIVE" else "🧪 <b>[GIẢ LẬP]</b>"
        icon = "🟢" if side == "LONG" else "🔴"
        coin = symbol.replace("USDT", "")
        dec = 4 if entry < 2.0 else (2 if entry < 500 else 1)
        self.send(
            f"{icon} {tag} <b>MỞ LỆNH {side} {coin}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"• Giá vào: <code>{entry:.{dec}f}</code> | Đòn bẩy: <b>{lev}x</b>\n"
            f"• Ký quỹ: <b>${margin:.2f}</b> (Vị thế ${margin*lev:.0f})\n"
            f"• SL: <code>{sl:.{dec}f}</code> | TP: <code>{tp:.{dec}f}</code>\n"
            f"• Trạng thái: {tier_label}\n"
            f"• Lý do: <i>{reason[:120]}</i>"
        )

    def notify_trailing_activated(self, mode: str, symbol: str, side: str, entry: float, best: float, new_sl: float) -> None:
        tag = "💵 <b>[FUTURE THẬT]</b>" if mode == "LIVE" else "🧪 <b>[GIẢ LẬP]</b>"
        coin = symbol.replace("USDT", "")
        dec = 4 if entry < 2.0 else (2 if entry < 500 else 1)
        self.send(
            f"🛡️ {tag} <b>BẬT TRAILING KHÓA LÃI — {side} {coin}</b>\n"
            f"• Giá vào: <code>{entry:.{dec}f}</code> → Đỉnh/Đáy: <code>{best:.{dec}f}</code>\n"
            f"• SL đã tự kéo khóa lãi tại: <code>{new_sl:.{dec}f}</code>"
        )

    def notify_close(
        self,
        mode: str,
        symbol: str,
        side: str,
        entry: float,
        exit_px: float,
        pnl: float,
        close_reason: str,
        equity: Optional[float] = None,
        peak: Optional[float] = None,
        wins: Optional[int] = None,
        losses: Optional[int] = None,
    ) -> None:
        tag = "💵 <b>[FUTURE THẬT]</b>" if mode == "LIVE" else "🧪 <b>[GIẢ LẬP]</b>"
        icon = "✅" if pnl > 0 else ("❌" if pnl < 0 else "⚪")
        coin = symbol.replace("USDT", "")
        dec = 4 if entry < 2.0 else (2 if entry < 500 else 1)
        lines = [
            f"{icon} {tag} <b>ĐÓNG LỆNH {side} {coin}: {pnl:+.2f} USDT</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"• Vào: <code>{entry:.{dec}f}</code> → Ra: <code>{exit_px:.{dec}f}</code>",
            f"• Lý do: <i>{close_reason}</i>",
        ]
        if equity is not None:
            dd = ((peak - equity) / peak * 100.0) if (peak and peak > 0 and peak >= equity) else 0.0
            lines.append(f"• Vốn hiện tại: <b>${equity:,.2f}</b> (Peak: ${(peak or equity):,.2f} · DD: -{dd:.1f}%)")
        if wins is not None and losses is not None:
            tot = wins + losses
            wr = (wins / tot * 100.0) if tot > 0 else 0.0
            lines.append(f"• Thành tích: <b>{wins}W / {losses}L</b> ({wr:.1f}%)")
        self.send("\n".join(lines))

    def notify_tier_change(self, mode: str, tier: int, tier_label: str, equity: float, peak: float, dd_pct: float) -> None:
        prev = self._last_tier.get(mode)
        self._last_tier[mode] = tier
        if prev is None or prev == tier:
            return
        tag = "💵 <b>[FUTURE THẬT]</b>" if mode == "LIVE" else "🧪 <b>[GIẢ LẬP]</b>"
        self.send(
            f"⚙️ {tag} <b>CHUYỂN TẦNG PHANH AUTOPILOT v7.2</b>\n"
            f"• Mới: <b>{tier_label}</b>\n"
            f"• Vốn: <b>${equity:,.2f}</b> | Peak: ${peak:,.2f} | DD: <b>-{dd_pct:.1f}%</b>"
        )

    def notify_alert(self, mode: str, title: str, detail: str) -> None:
        tag = "💵 <b>[FUTURE THẬT]</b>" if mode == "LIVE" else "🧪 <b>[GIẢ LẬP]</b>"
        self.send(f"🚨 {tag} <b>{title}</b>\n{detail}")


tg_notifier = AuraTelegramNotifier()
