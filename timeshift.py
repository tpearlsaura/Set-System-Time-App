import ctypes
from ctypes import wintypes
import datetime
import os
import socket
import struct
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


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
                    secs = struct.unpack("!I", data[40:44])[0]
                    ntp_epoch = datetime.datetime(1900, 1, 1, tzinfo=datetime.timezone.utc)
                    return ntp_epoch + datetime.timedelta(seconds=secs)
        except Exception:
            continue
    return None


def restore_real_time(start_real_local: datetime.datetime, elapsed_sec: float) -> str:
    ntp_utc = fetch_ntp_utc_time()
    if ntp_utc is not None and set_system_utc_time(ntp_utc):
        return "Restored real time via NTP."

    fallback_local = start_real_local + datetime.timedelta(seconds=max(0.0, elapsed_sec))
    fallback_utc = fallback_local.astimezone(datetime.timezone.utc)
    if set_system_utc_time(fallback_utc):
        return "Restored real time (offline mode)."

    return "Failed to restore time. Run as Administrator."


def is_process_running(pid: int) -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            text=True,
            errors="ignore",
        )
        return str(pid) in out
    except Exception:
        return False


def is_image_running(image_name: str) -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            text=True,
            errors="ignore",
        )
        return image_name.lower() in out.lower()
    except Exception:
        return False


class TimeShiftApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Time Shift Launcher")
        self.root.geometry("460x210")
        self.root.resizable(False, False)

        self.running = False
        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 14, "pady": (12, 4)}

        # Game file
        ttk.Label(self.root, text="Game File").pack(anchor="w", **pad)
        file_row = ttk.Frame(self.root)
        file_row.pack(fill="x", padx=14)

        self.file_var = tk.StringVar()
        ttk.Entry(file_row, textvariable=self.file_var).pack(side="left", fill="x", expand=True)
        ttk.Button(file_row, text="Browse", command=self.browse_file).pack(side="left", padx=(8, 0))

        # Days back
        ttk.Label(self.root, text="Days Back").pack(anchor="w", **pad)
        days_row = ttk.Frame(self.root)
        days_row.pack(fill="x", padx=14)

        self.days_var = tk.StringVar(value="30")
        ttk.Spinbox(days_row, from_=1, to=36500, textvariable=self.days_var, width=12).pack(side="left")

        self.start_btn = ttk.Button(days_row, text="Start", command=self.start_app)
        self.start_btn.pack(side="right")

        # Status
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(self.root, textvariable=self.status_var, foreground="#333333").pack(
            anchor="w", padx=14, pady=(16, 0)
        )

    def browse_file(self):
        path = filedialog.askopenfilename(
            title="Select Game",
            filetypes=[("Executable", "*.exe"), ("All Files", "*.*")],
        )
        if path:
            self.file_var.set(path)

    def start_app(self):
        if self.running:
            return

        exe_path = self.file_var.get().strip()
        if not exe_path or not os.path.isfile(exe_path):
            messagebox.showwarning("Missing File", "Select a valid executable file.")
            return

        try:
            days = int(self.days_var.get().strip())
            if days < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Input", "Enter a valid number of days.")
            return

        self.running = True
        self.start_btn.config(state="disabled")
        threading.Thread(target=self._worker, args=(exe_path, days), daemon=True).start()

    def _set_status(self, text: str):
        self.root.after(0, lambda: self.status_var.set(text))

    def _worker(self, exe_path: str, days: int):
        start_real_local = datetime.datetime.now().astimezone()
        t_start_mono = time.monotonic()

        target_local = start_real_local - datetime.timedelta(days=days)
        target_utc = target_local.astimezone(datetime.timezone.utc)

        self._set_status("Shifting time...")
        if not set_system_utc_time(target_utc):
            self._set_status("Failed: Run as Administrator.")
            self.root.after(0, self._unlock_ui)
            return

        try:
            self._set_status(f"Launching ({days}d back)...")
            work_dir = os.path.dirname(os.path.abspath(exe_path)) or None
            base_name = os.path.basename(exe_path)
            proc = subprocess.Popen([exe_path], cwd=work_dir)

            grace_sec = 10.0
            t_wait = time.monotonic()
            while time.monotonic() - t_wait < grace_sec:
                time.sleep(1)

            while is_process_running(proc.pid) or is_image_running(base_name):
                self._set_status("Running...")
                time.sleep(2)

        except Exception as exc:
            self._set_status(f"Error: {exc}")
        finally:
            elapsed = time.monotonic() - t_start_mono
            self._set_status("Restoring time...")
            msg = restore_real_time(start_real_local, elapsed)
            self._set_status(msg)
            self.root.after(0, self._unlock_ui)

    def _unlock_ui(self):
        self.running = False
        self.start_btn.config(state="normal")


if __name__ == "__main__":
    root = tk.Tk()
    app = TimeShiftApp(root)
    root.mainloop()
