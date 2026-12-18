"""Aura Windows System Tray Runner (Ultra-Low Resource Background Mode).

Runs Aura's backend silently in the background with a Dragon-BTC icon in the
Windows System Tray (next to the clock). Even when Chrome is completely closed,
Aura keeps monitoring BTC 5m, auto-training, and popping native Windows tray
notifications whenever Aura picks UP, picks DOWN, SKIPS a round, or settles!
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import pystray
import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
LOGO_PATH = ROOT / "ui" / "public" / "aura-logo.jpg"
SERVER_URL = "http://127.0.0.1:8787"

_stop_event = threading.Event()
_notify_enabled = True
_server_proc: subprocess.Popen | None = None


def _load_tray_icon() -> Image.Image:
    if LOGO_PATH.exists():
        img = Image.open(LOGO_PATH).convert("RGBA").resize((64, 64))
        # Circular mask so the Dragon-BTC logo looks crisp in Windows tray
        mask = Image.new("L", (64, 64), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 63, 63), fill=255)
        out = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        return out
    img = Image.new("RGBA", (64, 64), (10, 12, 16, 255))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(255, 176, 0, 255))
    return img


def _is_server_alive() -> bool:
    try:
        r = requests.get(f"{SERVER_URL}/api/health", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def _ensure_server_started() -> None:
    global _server_proc
    if _is_server_alive():
        return
    uvicorn_exe = ROOT / ".venv" / "Scripts" / "uvicorn.exe"
    cmd = [
        str(uvicorn_exe),
        "server.dashboard:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8787",
        "--no-access-log",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _server_proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    for _ in range(25):
        if _is_server_alive():
            break
        time.sleep(0.4)


def _monitor_loop(icon: pystray.Icon) -> None:
    """Poll /api/state every 3s to update tray tooltip & send native Windows notifications."""
    last_open_id = -1
    last_hist_id = -1
    last_skip_win = -1

    while not _stop_event.is_set():
        try:
            r = requests.get(f"{SERVER_URL}/api/state", timeout=3)
            if r.status_code == 200:
                s = r.json()
                sim = s.get("sim") or {}
                a = s.get("assistant") or {}
                price = a.get("price")
                bal = sim.get("balance", 0.0)
                wr = sim.get("win_rate_pct")
                wins = sim.get("wins", 0)
                losses = sim.get("losses", 0)
                open_trades = sim.get("open_trades") or []
                hist = sim.get("history") or []
                skip_ev = sim.get("skip_event")

                # Update hover tooltip
                pick_str = (
                    f"{'TANG' if open_trades[0]['side'] == 'UP' else 'GIAM'} ${open_trades[0]['stake']}"
                    if open_trades
                    else "Dang cho"
                )
                p_str = f"${price:,.0f}" if price else "..."
                wr_str = f"{wr}% ({wins}W/{losses}L)" if wr is not None else "—"
                icon.title = f"AURA BTC 5M | {p_str} | {pick_str} | Bal ${bal:.2f} | WR {wr_str}"[:120]

                # Notify on NEW bot pick
                if open_trades:
                    top = open_trades[0]
                    tid = int(top["id"])
                    if last_open_id < 0:
                        last_open_id = tid
                    elif tid > last_open_id:
                        last_open_id = tid
                        if _notify_enabled:
                            side_txt = "TĂNG (UP)" if top["side"] == "UP" else "GIẢM (DOWN)"
                            icon.notify(
                                f"Vào @ ${top['entry_price']:.1f} · {top.get('reason', '')}",
                                f"AURA CHỌN: {side_txt} ${top['stake']}",
                            )

                # Notify on NEW settled result
                if hist:
                    th = hist[0]
                    hid = int(th["id"])
                    if last_hist_id < 0:
                        last_hist_id = hid
                    elif hid > last_hist_id:
                        last_hist_id = hid
                        if _notify_enabled:
                            is_win = th.get("status") == "WIN"
                            title = (
                                f"AURA THẮNG +${th.get('pnl', 0):.2f}"
                                if is_win
                                else f"AURA THUA -${abs(th.get('pnl', 0)):.2f}"
                            )
                            icon.notify(
                                f"Số dư mới: ${bal:.2f} | Win-Rate: {wr_str}",
                                title,
                            )

                # Notify when Aura formally SKIPS a round
                if skip_ev and skip_ev.get("window_ts"):
                    sw = int(skip_ev["window_ts"])
                    if last_skip_win < 0:
                        last_skip_win = sw
                    elif sw > last_skip_win:
                        last_skip_win = sw
                        if _notify_enabled:
                            icon.notify(
                                f"{skip_ev.get('reason', '')} — Đứng ngoài bảo toàn vốn!",
                                "AURA KHÔNG CHỌN PHIÊN NÀY",
                            )
        except Exception:
            icon.title = "AURA BTC 5M | Đang kết nối lại..."
        _stop_event.wait(3.0)


def main() -> None:
    _ensure_server_started()

    def on_open(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        webbrowser.open(SERVER_URL)

    def on_toggle_notify(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        global _notify_enabled
        _notify_enabled = not _notify_enabled

    def on_quit(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        _stop_event.set()
        if _server_proc is not None and _server_proc.poll() is None:
            _server_proc.terminate()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Mở Dashboard Aura (Trình duyệt)", on_open, default=True),
        pystray.MenuItem(
            "Thông báo Windows khi chạy nền",
            on_toggle_notify,
            checked=lambda item: _notify_enabled,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Thoát hoàn toàn (Tắt Aura)", on_quit),
    )

    icon = pystray.Icon("AuraBTC5M", _load_tray_icon(), "AURA BTC 5M · Đang chạy nền", menu)

    def _setup(ic: pystray.Icon) -> None:
        ic.visible = True
        threading.Thread(target=_monitor_loop, args=(ic,), daemon=True).start()
        ic.notify(
            "Bạn có thể đóng trình duyệt để tiết kiệm RAM/CPU. Aura vẫn chạy nền và báo tín hiệu!",
            "AURA đã thu nhỏ xuống khay hệ thống",
        )

    icon.run(setup=_setup)


if __name__ == "__main__":
    main()
