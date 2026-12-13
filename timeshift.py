import ctypes
import datetime
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageEnhance, ImageTk


APP_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
CONFIG_PATH = os.path.join(APP_DIR, "timeshift_cfg.json")


def resource_path(filename: str) -> str:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = os.path.join(sys._MEIPASS, filename)
        if os.path.exists(bundled):
            return bundled
    return os.path.join(APP_DIR, filename)


def find_default_bg() -> str:
    for name in ("bg.jpg", "images (1).jpg", "background.jpg", "background.png"):
        p = resource_path(name)
        if os.path.exists(p):
            return p
    for base in {APP_DIR, getattr(sys, "_MEIPASS", APP_DIR)}:
        if os.path.isdir(base):
            for f in sorted(os.listdir(base)):
                if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    return os.path.join(base, f)
    return ""


class SYSTEMTIME(ctypes.Structure):
    _fields_ = [
        ("wYear", ctypes.c_ushort),
        ("wMonth", ctypes.c_ushort),
        ("wDayOfWeek", ctypes.c_ushort),
        ("wDay", ctypes.c_ushort),
        ("wHour", ctypes.c_ushort),
        ("wMinute", ctypes.c_ushort),
        ("wSecond", ctypes.c_ushort),
        ("wMilliseconds", ctypes.c_ushort),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_ulong), ("HighPart", ctypes.c_long)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", ctypes.c_ulong)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", ctypes.c_ulong), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32


def enable_systemtime_privilege() -> None:
    try:
        h_token = ctypes.c_void_p()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(h_token)):
            return
        luid = LUID()
        if advapi32.LookupPrivilegeValueW(None, "SeSystemtimePrivilege", ctypes.byref(luid)):
            tp = TOKEN_PRIVILEGES(1, (LUID_AND_ATTRIBUTES(luid, 0x00000002),))
            advapi32.AdjustTokenPrivileges(h_token, False, ctypes.byref(tp), 0, None, None)
        kernel32.CloseHandle(h_token)
    except Exception:
        pass


def set_utc_clock(dt_utc: datetime.datetime) -> bool:
    enable_systemtime_privilege()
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
    ok1 = bool(kernel32.SetSystemTime(ctypes.byref(st)))
    ok2 = bool(kernel32.SetSystemTime(ctypes.byref(st)))
    return ok1 or ok2


def query_ntp_utc(timeout: float = 2.0) -> datetime.datetime | None:
    servers = ["time.windows.com", "pool.ntp.org", "time.google.com", "time.cloudflare.com"]
    pkt = b"\x1b" + 47 * b"\0"
    ntp_epoch_offset = 2208988800
    for host in servers:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                s.sendto(pkt, (host, 123))
                data, _ = s.recvfrom(1024)
                if len(data) >= 48:
                    secs = struct.unpack("!I", data[40:44])[0]
                    unix_ts = secs - ntp_epoch_offset
                    if unix_ts > 0:
                        return datetime.datetime.fromtimestamp(unix_ts, tz=datetime.timezone.utc)
        except Exception:
            continue
    return None


def restore_clock(orig_utc: datetime.datetime, elapsed: float) -> str:
    ntp_dt = query_ntp_utc()
    if ntp_dt is not None and set_utc_clock(ntp_dt):
        return "ntp_ok"
    fallback_utc = orig_utc + datetime.timedelta(seconds=max(0.0, elapsed))
    if set_utc_clock(fallback_utc):
        return "offline_ok"
    return "restore_fail"


def pid_alive(pid: int) -> bool:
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


def proc_name_alive(name: str) -> bool:
    name = name.strip()
    if not name:
        return False
    if not name.lower().endswith(".exe"):
        name += ".exe"
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            text=True,
            errors="ignore",
        )
        return name.lower() in out.lower()
    except Exception:
        return False


STRINGS = {
    "vi": {
        "title": "TimeShiftLauncher",
        "game_file": "File game (.exe)",
        "browse": "Chọn",
        "target_date": "Ngày / Tháng / Năm lùi về",
        "extra_proc": "Tiến trình phụ (tuỳ chọn, vd: GTA5.exe)",
        "start": "Start",
        "ready": "Sẵn sàng",
        "need_admin": "Cần chạy bằng quyền Administrator",
        "shifting": "Đang đổi ngày giờ...",
        "running": "Đang chạy game...",
        "restoring": "Đang trả lại giờ thực...",
        "ntp_ok": "Đã trả về giờ thực (NTP)",
        "offline_ok": "Đã trả về giờ thực",
        "restore_fail": "Không trả được giờ, kiểm tra quyền Admin",
        "err_file": "Chưa chọn file .exe hợp lệ",
        "err_date": "Ngày tháng năm không hợp lệ",
        "err_launch": "Không mở được file",
        "cfg_title": "Settings",
        "lang": "Ngôn ngữ",
        "bg_img": "Ảnh nền",
        "choose_img": "Đổi ảnh",
        "reset_img": "Ảnh gốc",
        "poll_mode": "Chế độ theo dõi",
        "poll_2s": "Quét tiến trình 2s",
        "poll_direct": "Không quét 2s (app chạy thẳng)",
        "save": "Lưu",
    },
    "en": {
        "title": "TimeShiftLauncher",
        "game_file": "Game File (.exe)",
        "browse": "Browse",
        "target_date": "Target Date (DD / MM / YYYY)",
        "extra_proc": "Extra Process (optional, e.g. GTA5.exe)",
        "start": "Start",
        "ready": "Ready",
        "need_admin": "Run as Administrator required",
        "shifting": "Shifting date...",
        "running": "Game running...",
        "restoring": "Restoring clock...",
        "ntp_ok": "Restored real time (NTP)",
        "offline_ok": "Restored real time",
        "restore_fail": "Failed to restore time (run as Admin)",
        "err_file": "Select a valid .exe file",
        "err_date": "Invalid date",
        "err_launch": "Failed to launch file",
        "cfg_title": "Settings",
        "lang": "Language",
        "bg_img": "Background",
        "choose_img": "Change",
        "reset_img": "Default",
        "poll_mode": "Watch Mode",
        "poll_2s": "2s process scan",
        "poll_direct": "No 2s scan (direct app)",
        "save": "Save",
    },
}


def load_cfg() -> dict:
    default = {
        "lang": "en",
        "bg_path": find_default_bg(),
        "last_exe": "",
        "extra_proc": "",
        "scan_2s": True,
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            default.update({k: v for k, v in data.items() if k in default})
        except Exception:
            pass
    default["scan_2s"] = bool(default.get("scan_2s", True))
    if not default["bg_path"] or not os.path.exists(default["bg_path"]):
        default["bg_path"] = find_default_bg()
    return default


def save_cfg(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class SettingsDialog(tk.Toplevel):
    def __init__(self, parent: "LauncherGUI"):
        super().__init__(parent.root)
        self.parent = parent
        t = parent.t()
        self.title(t["cfg_title"])
        self.geometry("410x235")
        self.resizable(False, False)
        self.transient(parent.root)
        self.grab_set()

        self.lang_var = tk.StringVar(value=parent.cfg.get("lang", "en"))
        self.bg_var = tk.StringVar(value=parent.cfg.get("bg_path", ""))
        self.scan_2s_var = tk.BooleanVar(value=bool(parent.cfg.get("scan_2s", True)))

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text=t["lang"]).grid(row=0, column=0, sticky="w", pady=(0, 8))
        lang_box = ttk.Combobox(body, textvariable=self.lang_var, values=["en", "vi"], state="readonly", width=10)
        lang_box.grid(row=0, column=1, sticky="w", pady=(0, 8))

        ttk.Label(body, text=t["bg_img"]).grid(row=1, column=0, sticky="w", pady=(0, 8))
        bg_row = ttk.Frame(body)
        bg_row.grid(row=1, column=1, sticky="ew", pady=(0, 8))

        ttk.Entry(bg_row, textvariable=self.bg_var).pack(side="left", fill="x", expand=True)
        ttk.Button(bg_row, text=t["choose_img"], command=self.pick_bg).pack(side="left", padx=(4, 0))
        ttk.Button(bg_row, text=t["reset_img"], command=self.reset_bg).pack(side="left", padx=(4, 0))

        ttk.Label(body, text=t["poll_mode"]).grid(row=2, column=0, sticky="w", pady=(0, 8))
        mode_row = ttk.Frame(body)
        mode_row.grid(row=2, column=1, sticky="w", pady=(0, 8))
        ttk.Radiobutton(mode_row, text=t["poll_2s"], variable=self.scan_2s_var, value=True).pack(anchor="w")
        ttk.Radiobutton(mode_row, text=t["poll_direct"], variable=self.scan_2s_var, value=False).pack(anchor="w")

        ttk.Button(body, text=t["save"], command=self.apply_save).grid(row=3, column=1, sticky="e", pady=(10, 0))

    def pick_bg(self):
        p = filedialog.askopenfilename(
            parent=self,
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")],
        )
        if p:
            self.bg_var.set(p)

    def reset_bg(self):
        self.bg_var.set(find_default_bg())

    def apply_save(self):
        self.parent.cfg["lang"] = self.lang_var.get()
        self.parent.cfg["bg_path"] = self.bg_var.get().strip()
        self.parent.cfg["scan_2s"] = bool(self.scan_2s_var.get())
        save_cfg(self.parent.cfg)
        self.parent.refresh_ui()
        self.destroy()


class LauncherGUI:
    W, H = 560, 310

    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_cfg()
        self.busy = False
        self._bg_photo = None
        self._last_status_key = "ready"
        self._last_status_raw = ""

        self.root.geometry(f"{self.W}x{self.H}")
        self.root.resizable(False, False)

        self.canvas = tk.Canvas(self.root, width=self.W, height=self.H, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self.panel = tk.Frame(self.root, bg="#14171d", padx=14, pady=12)
        self.canvas.create_window(self.W // 2, self.H // 2, window=self.panel, width=516, height=266)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Dark.TLabel", background="#14171d", foreground="#f2f4f8", font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background="#14171d", foreground="#9aa4b2", font=("Segoe UI", 9))
        style.configure("Dark.TButton", font=("Segoe UI", 9, "bold"), padding=5)
        style.configure("Icon.TButton", font=("Segoe UI Symbol", 10), padding=(4, 2))
        style.configure("Dark.TEntry", fieldbackground="#202530", foreground="#ffffff")

        self._build_controls()
        self._init_default_date()
        self.refresh_ui()

    def t(self) -> dict:
        return STRINGS.get(self.cfg.get("lang", "en"), STRINGS["en"])

    def _build_controls(self):
        self.lbl_file = ttk.Label(self.panel, style="Dark.TLabel")
        self.lbl_file.pack(anchor="w", pady=(2, 2))

        file_row = tk.Frame(self.panel, bg="#14171d")
        file_row.pack(fill="x")
        self.file_var = tk.StringVar(value=self.cfg.get("last_exe", ""))
        ttk.Entry(file_row, textvariable=self.file_var, style="Dark.TEntry").pack(
            side="left", fill="x", expand=True
        )
        self.btn_browse = ttk.Button(file_row, style="Dark.TButton", command=self.pick_exe)
        self.btn_browse.pack(side="left", padx=(6, 0))

        self.lbl_date = ttk.Label(self.panel, style="Dark.TLabel")
        self.lbl_date.pack(anchor="w", pady=(12, 2))

        date_row = tk.Frame(self.panel, bg="#14171d")
        date_row.pack(fill="x")

        self.day_var = tk.StringVar()
        self.month_var = tk.StringVar()
        self.year_var = tk.StringVar()

        ttk.Spinbox(date_row, from_=1, to=31, textvariable=self.day_var, width=5).pack(side="left")
        tk.Label(date_row, text="/", bg="#14171d", fg="#9aa4b2").pack(side="left", padx=3)
        ttk.Spinbox(date_row, from_=1, to=12, textvariable=self.month_var, width=5).pack(side="left")
        tk.Label(date_row, text="/", bg="#14171d", fg="#9aa4b2").pack(side="left", padx=3)
        ttk.Spinbox(date_row, from_=1980, to=2099, textvariable=self.year_var, width=7).pack(side="left")

        self.btn_start = ttk.Button(date_row, style="Dark.TButton", command=self.on_start)
        self.btn_start.pack(side="right")

        self.lbl_extra = ttk.Label(self.panel, style="Dark.TLabel")
        self.lbl_extra.pack(anchor="w", pady=(12, 2))
        self.extra_var = tk.StringVar(value=self.cfg.get("extra_proc", ""))
        ttk.Entry(self.panel, textvariable=self.extra_var, style="Dark.TEntry").pack(fill="x")

        bottom_row = tk.Frame(self.panel, bg="#14171d")
        bottom_row.pack(side="bottom", fill="x", pady=(10, 0))

        self.lbl_status = ttk.Label(bottom_row, style="Muted.TLabel")
        self.lbl_status.pack(side="left", anchor="s")

        self.btn_settings = ttk.Button(
            bottom_row, text="⚙", width=3, style="Icon.TButton", command=self.open_settings
        )
        self.btn_settings.pack(side="right", anchor="s")

    def _init_default_date(self):
        target = datetime.date.today() - datetime.timedelta(days=30)
        self.day_var.set(str(target.day))
        self.month_var.set(str(target.month))
        self.year_var.set(str(target.year))

    def _draw_bg(self):
        path = self.cfg.get("bg_path", "")
        self.canvas.delete("bg_img")
        if path and os.path.exists(path):
            try:
                with Image.open(path) as im:
                    src_w, src_h = im.size
                    scale = max(self.W / src_w, self.H / src_h)
                    nw, nh = int(src_w * scale), int(src_h * scale)
                    resized = im.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
                    left = (nw - self.W) // 2
                    top = (nh - self.H) // 2
                    cropped = resized.crop((left, top, left + self.W, top + self.H))
                    darkened = ImageEnhance.Brightness(cropped).enhance(0.55)
                    self._bg_photo = ImageTk.PhotoImage(darkened)
                    self.canvas.create_image(0, 0, anchor="nw", image=self._bg_photo, tags="bg_img")
                    self.canvas.tag_lower("bg_img")
                    return
            except Exception:
                pass
        self.canvas.configure(bg="#0d0f14")

    def refresh_ui(self):
        t = self.t()
        self.root.title(t["title"])
        self.lbl_file.config(text=t["game_file"])
        self.btn_browse.config(text=t["browse"])
        self.lbl_date.config(text=t["target_date"])
        self.lbl_extra.config(text=t["extra_proc"])
        self.btn_start.config(text=t["start"])
        self._draw_bg()
        self._render_status()

    def _set_status_key(self, key: str, raw: str = ""):
        self._last_status_key = key
        self._last_status_raw = raw
        self.root.after(0, self._render_status)

    def _render_status(self):
        t = self.t()
        if self._last_status_key in t:
            msg = t[self._last_status_key]
            if self._last_status_raw:
                msg = f"{msg}: {self._last_status_raw}"
        else:
            msg = self._last_status_raw
        self.lbl_status.config(text=msg)

    def open_settings(self):
        if not self.busy:
            SettingsDialog(self)

    def pick_exe(self):
        p = filedialog.askopenfilename(
            title=self.t()["game_file"],
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
        )
        if p:
            self.file_var.set(p)

    def on_start(self):
        if self.busy:
            return
        t = self.t()
        exe_path = self.file_var.get().strip()
        if not exe_path or not os.path.isfile(exe_path):
            messagebox.showwarning(t["title"], t["err_file"])
            return

        try:
            d = int(self.day_var.get().strip())
            m = int(self.month_var.get().strip())
            y = int(self.year_var.get().strip())
            target_date = datetime.date(y, m, d)
        except ValueError:
            messagebox.showerror(t["title"], t["err_date"])
            return

        extra_proc = self.extra_var.get().strip()
        scan_2s = bool(self.cfg.get("scan_2s", True))

        self.cfg["last_exe"] = exe_path
        self.cfg["extra_proc"] = extra_proc
        save_cfg(self.cfg)

        self.busy = True
        self.btn_start.config(state="disabled")
        self.btn_settings.config(state="disabled")

        threading.Thread(
            target=self._run_session,
            args=(exe_path, target_date, extra_proc, scan_2s),
            daemon=True,
        ).start()

    def _run_session(self, exe_path: str, target_date: datetime.date, extra_proc: str, scan_2s: bool):
        orig_utc = datetime.datetime.now(datetime.timezone.utc)
        orig_local = orig_utc.astimezone()
        t0 = time.monotonic()

        target_local = datetime.datetime.combine(
            target_date,
            orig_local.timetz().replace(tzinfo=None),
            tzinfo=orig_local.tzinfo,
        )
        target_utc = target_local.astimezone(datetime.timezone.utc)

        self._set_status_key("shifting")
        if not set_utc_clock(target_utc):
            self._set_status_key("need_admin")
            self.root.after(0, self._unlock)
            return

        try:
            self._set_status_key("running", target_date.strftime("%d/%m/%Y"))
            work_dir = os.path.dirname(os.path.abspath(exe_path)) or None
            exe_name = os.path.basename(exe_path)
            proc = subprocess.Popen([exe_path], cwd=work_dir)

            if scan_2s:
                time.sleep(8)
                while pid_alive(proc.pid) or proc_name_alive(exe_name) or proc_name_alive(extra_proc):
                    time.sleep(2)
            else:
                time.sleep(1)
                while (proc.poll() is None) or proc_name_alive(extra_proc):
                    time.sleep(1.5)

        except Exception as exc:
            self._set_status_key("err_launch", str(exc))
        finally:
            elapsed = time.monotonic() - t0
            self._set_status_key("restoring")
            res_key = restore_clock(orig_utc, elapsed)
            self._set_status_key(res_key)
            self.root.after(0, self._unlock)

    def _unlock(self):
        self.busy = False
        self.btn_start.config(state="normal")
        self.btn_settings.config(state="normal")


if __name__ == "__main__":
    root = tk.Tk()
    app = LauncherGUI(root)
    root.mainloop()
