import ctypes
from ctypes import wintypes
import datetime
import os
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import urllib.request
import struct
import socket


# --- Win32 SYSTEMTIME cho SetSystemTime (luôn dùng giờ UTC) ---
class SYSTEMTIME(ctypes.Structure):
    _fields_ = [
        ("wYear", wintypes.WORD),
        ("wMonth", wintypes.WORD),
        ("wDayOfWeek", wintypes.WORD),
        ("wDay", wintypes.WORD),
        ("wHour", wintypes.WORD),
        ("wMinute", wintypes.WORD),
        ("wSecond", wintypes.WORD),
        ("wMilliseconds", wintypes.WORD),
    ]


kernel32 = ctypes.windll.kernel32


def set_system_utc_time(dt_utc: datetime.datetime) -> bool:
    st = SYSTEMTIME(
        dt_utc.year,
        dt_utc.month,
        dt_utc.weekday(),
        dt_utc.day,
        dt_utc.hour,
        dt_utc.minute,
        dt_utc.second,
        dt_utc.microsecond // 1000,
    )
    return bool(kernel32.SetSystemTime(ctypes.byref(st)))


def fetch_ntp_utc_time(timeout: float = 2.5) -> datetime.datetime | None:
    """Lấy thời gian UTC chuẩn từ máy chủ NTP (không phụ thuộc đồng hồ máy hiện tại)."""
    ntp_servers = [
        "pool.ntp.org",
        "time.windows.com",
        "time.google.com",
        "time.cloudflare.com",
    ]
    packet = b"\x1b" + 47 * b"\0"
    for server in ntp_servers:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(timeout)
                sock.sendto(packet, (server, 123))
                data, _ = sock.recvfrom(1024)
                if len(data) >= 48:
                    # Timestamp bắt đầu từ byte 40, tính từ 1900-01-01
                    secs = struct.unpack("!I", data[40:44])[0]
                    ntp_epoch = datetime.datetime(1900, 1, 1, tzinfo=datetime.timezone.utc)
                    return ntp_epoch + datetime.timedelta(seconds=secs)
        except Exception:
            continue
    return None


def restore_real_time(start_real_local: datetime.datetime, elapsed_sec: float) -> str:
    """Khôi phục giờ thực: ưu tiên NTP, fallback sang giờ gốc + thời gian đã trôi qua."""
    ntp_utc = fetch_ntp_utc_time()
    if ntp_utc is not None:
        if set_system_utc_time(ntp_utc):
            return "Đã khôi phục giờ thực chuẩn qua NTP."

    # Fallback nếu mất mạng hoặc NTP bị chặn
    fallback_local = start_real_local + datetime.timedelta(seconds=max(0.0, elapsed_sec))
    fallback_utc = fallback_local.astimezone(datetime.timezone.utc)
    if set_system_utc_time(fallback_utc):
        return "Đã khôi phục giờ thực (chế độ ngoại tuyến)."

    return "Cảnh báo: Không thể tự đổi lại giờ. Hãy chạy lại với quyền Administrator!"


class TimeShiftLauncherApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Time Shift Game Launcher")
        self.root.geometry("520x320")
        self.root.resizable(False, False)

        self.running = False
        self._build_ui()
        self._fill_current_local_time()

    def _build_ui(self):
        pad = {"padx": 12, "pady": 6}

        # Chọn file game
        ttk.Label(self.root, text="1. Chọn file game / ứng dụng (.exe):").pack(anchor="w", **pad)
        file_frame = ttk.Frame(self.root)
        file_frame.pack(fill="x", padx=12)

        self.file_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self.file_var).pack(side="left", fill="x", expand=True)
        ttk.Button(file_frame, text="Chọn file...", command=self.browse_file).pack(side="left", padx=(6, 0))

        # Nhập thời gian lùi về (giờ địa phương máy tính)
        ttk.Label(self.root, text="2. Thời gian lùi về (Giờ máy tính: YYYY-MM-DD HH:MM:SS):").pack(anchor="w", **pad)
        time_frame = ttk.Frame(self.root)
        time_frame.pack(fill="x", padx=12)

        self.dt_var = tk.StringVar()
        ttk.Entry(time_frame, textvariable=self.dt_var, width=28).pack(side="left")
        ttk.Button(time_frame, text="Lùi 1 năm", command=lambda: self.shift_years(-1)).pack(side="left", padx=(6, 0))
        ttk.Button(time_frame, text="Lùi 30 ngày", command=lambda: self.shift_days(-30)).pack(side="left", padx=(4, 0))

        # Nút chạy
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(pady=16)

        self.run_btn = ttk.Button(btn_frame, text="Lùi giờ & Mở game", command=self.start_flow)
        self.run_btn.pack()

        # Trạng thái
        self.status_var = tk.StringVar(value="Sẵn sàng. Hãy chạy script bằng quyền Administrator.")
        ttk.Label(
            self.root,
            textvariable=self.status_var,
            wraplength=480,
            foreground="#1f4e78",
        ).pack(padx=12, pady=6)

        self.note_var = tk.StringVar(
            value="Lưu ý: Khi tắt game, script sẽ tự trả đồng hồ về thời gian thực."
        )
        ttk.Label(self.root, textvariable=self.note_var, wraplength=480, foreground="#666666").pack(padx=12)

    def _fill_current_local_time(self):
        now = datetime.datetime.now()
        self.dt_var.set(now.strftime("%Y-%m-%d %H:%M:%S"))

    def shift_years(self, years: int):
        try:
            dt = datetime.datetime.strptime(self.dt_var.get().strip(), "%Y-%m-%d %H:%M:%S")
            try:
                shifted = dt.replace(year=dt.year + years)
            except ValueError:
                # Xử lý năm nhuận 29/02
                shifted = dt.replace(month=2, day=28, year=dt.year + years)
            self.dt_var.set(shifted.strftime("%Y-%m-%d %H:%M:%S"))
        except ValueError:
            messagebox.showerror("Lỗi định dạng", "Thời gian phải theo dạng YYYY-MM-DD HH:MM:SS")

    def shift_days(self, days: int):
        try:
            dt = datetime.datetime.strptime(self.dt_var.get().strip(), "%Y-%m-%d %H:%M:%S")
            shifted = dt + datetime.timedelta(days=days)
            self.dt_var.set(shifted.strftime("%Y-%m-%d %H:%M:%S"))
        except ValueError:
            messagebox.showerror("Lỗi định dạng", "Thời gian phải theo dạng YYYY-MM-DD HH:MM:SS")

    def browse_file(self):
        path = filedialog.askopenfilename(
            title="Chọn file game",
            filetypes=[("Executable files", "*.exe"), ("All files", "*.*")],
        )
        if path:
            self.file_var.set(path)

    def start_flow(self):
        if self.running:
            return

        exe_path = self.file_var.get().strip()
        if not exe_path or not os.path.isfile(exe_path):
            messagebox.showwarning("Thiếu file", "Vui lòng chọn một file hợp lệ trước.")
            return

        try:
            target_local = datetime.datetime.strptime(self.dt_var.get().strip(), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            messagebox.showerror("Sai định dạng ngày giờ", "Nhập đúng định dạng: YYYY-MM-DD HH:MM:SS")
            return

        self.running = True
        self.run_btn.config(state="disabled")
        threading.Thread(target=self._worker, args=(exe_path, target_local), daemon=True).start()

    def _set_status(self, text: str):
        self.root.after(0, lambda: self.status_var.set(text))

    def _worker(self, exe_path: str, target_local: datetime.datetime):
        # Ghi nhận thời gian thực trước khi đổi giờ
        start_real_local = datetime.datetime.now().astimezone()
        t_start_mono = time.monotonic()

        local_tz = datetime.datetime.now().astimezone().tzinfo
        target_utc = target_local.replace(tzinfo=local_tz).astimezone(datetime.timezone.utc)

        self._set_status("Đang lùi đồng hồ hệ thống...")
        if not set_system_utc_time(target_utc):
            self._set_status("Lỗi: Không thể đổi giờ. Hãy mở Python/Terminal bằng Run as Administrator!")
            self.root.after(0, self._unlock_ui)
            return

        proc = None
        try:
            self._set_status(f"Đã lùi về {target_local}. Đang mở game...")
            work_dir = os.path.dirname(os.path.abspath(exe_path)) or None
            proc = subprocess.Popen([exe_path], cwd=work_dir)
            self._set_status("Game đang chạy với thời gian đã lùi. Hãy tắt game để trả về giờ thực...")
            proc.wait()
        except Exception as exc:
            self._set_status(f"Lỗi khi mở game: {exc}")
        finally:
            elapsed = time.monotonic() - t_start_mono
            self._set_status("Game đã tắt. Đang khôi phục thời gian thực...")
            msg = restore_real_time(start_real_local, elapsed)
            self._set_status(msg)
            self.root.after(0, self._unlock_ui)

    def _unlock_ui(self):
        self.running = False
        self.run_btn.config(state="normal")


if __name__ == "__main__":
    root = tk.Tk()
    app = TimeShiftLauncherApp(root)
    root.mainloop()
