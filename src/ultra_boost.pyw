"""Ultra Boost - DPI-aware Windows 0-200% audio booster & speaker-safe DSP controller."""

import atexit
import ctypes
from ctypes import wintypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from audio_engine import (  # noqa: E402
    ApoStatus,
    BoostState,
    UltraBoostEngine,
    ceiling_norm_to_db,
    configure_win32_environment,
    kernel32,
    shell32,
    user32,
)

configure_win32_environment()

APP_TITLE = "Ultra Boost"
MUTEX_NAME = "Local\\UltraBoostSingleInstanceMutex"
ERROR_ALREADY_EXISTS = 183
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
ICON_PATH = os.path.join(REPO_ROOT, "assets", "ultra_boost.ico")
DSP_DLL_PATH = os.path.join(REPO_ROOT, "native", "ultra_boost_dsp.dll")
SETUP_APO_SCRIPT = os.path.join(REPO_ROOT, "setup_apo.ps1")

SW_RESTORE = 9
SW_SHOWNORMAL = 1
GWL_EXSTYLE = -20
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# Global hotkeys verified conflict-free on Windows 11 alongside Ultra Dimmer (Ctrl+Alt+Up/Down/D/0)
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_OEM_MINUS = 0xBD  # '-' key
VK_OEM_PLUS = 0xBB   # '=' / '+' key
VK_U = 0x55          # 'U' key (Show / Hide Ultra Boost)
VK_BACK = 0x08       # Backspace (Reset to 100%)


def ensure_single_instance() -> wintypes.HANDLE:
    """Acquire process mutex; if already running with a live window, restore it and exit."""
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        existing_hwnd = user32.FindWindowW(None, APP_TITLE)
        if not existing_hwnd:
            time.sleep(0.25)
            existing_hwnd = user32.FindWindowW(None, APP_TITLE)
        if existing_hwnd:
            user32.ShowWindow(existing_hwnd, SW_RESTORE)
            user32.SetForegroundWindow(existing_hwnd)
            sys.exit(0)
    return mutex


class UltraBoostApp:
    """Desktop control window paired with Core Audio + Speaker-Safe APO DSP and hotkeys."""

    def __init__(self, mutex: wintypes.HANDLE) -> None:
        self._mutex = mutex
        self.engine = UltraBoostEngine(local_dsp_dll=DSP_DLL_PATH)
        atexit.register(self.cleanup)

        self.current_percent = 100
        self.keep_on_top = False
        self.hotkey_thread_id = None
        self.hotkey_ready = threading.Event()
        self.is_closing = False
        self._hotkey_queue: queue.SimpleQueue[int] = queue.SimpleQueue()
        self._hotkeys_active = False
        self._apo_write_after_id: str | None = None
        self._last_user_action_ts = 0.0
        self._suppress_slider_cb = False
        self._latest_status = ApoStatus()

        self.build_ui()
        initial_state = self.engine.sync_initial_level()
        self._apply_ui_state(initial_state, sync_slider=True)

        self.schedule_monitor_check()
        self.schedule_hotkey_poll()
        self.hotkey_thread = threading.Thread(target=self.listen_hotkeys, daemon=True)
        self.hotkey_thread.start()

    def build_ui(self) -> None:
        """Build DPI-scaled Tkinter control panel matching Ultra Dimmer ergonomics."""
        self.root = tk.Tk()
        self.root.title(APP_TITLE)

        try:
            scale = user32.GetDpiForSystem() / 96.0
        except Exception:
            scale = 1.0
        self._scale = scale

        win_w = int(500 * scale)
        win_h = int(465 * scale)
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(win_w, win_h)
        self.root.resizable(False, False)
        self.root.configure(bg="#121318")

        if os.path.exists(ICON_PATH):
            try:
                self.root.iconbitmap(ICON_PATH)
            except Exception:
                pass

        self.root.attributes("-topmost", False)
        self.root.update_idletasks()
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex_style = (ex_style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        user32.SetWindowPos(
            hwnd, None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
        )

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Escape>", lambda _e: self.root.iconify())
        self.root.bind("<Up>", lambda _e: self.adjust_step(5))
        self.root.bind("<Right>", lambda _e: self.adjust_step(5))
        self.root.bind("<Down>", lambda _e: self.adjust_step(-5))
        self.root.bind("<Left>", lambda _e: self.adjust_step(-5))

        pad_x = int(20 * scale)
        pad_y = int(12 * scale)

        # Header
        header = tk.Frame(self.root, bg="#1a1c24", height=int(54 * scale))
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Label(
            header,
            text="🔊 Ultra Boost",
            fg="#e2e8f0",
            bg="#1a1c24",
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left", padx=int(16 * scale), pady=int(10 * scale))

        self.val_badge = tk.Label(
            header,
            text="100%",
            fg="#38bdf8",
            bg="#0f172a",
            font=("Segoe UI", 11, "bold"),
            padx=int(12 * scale),
            pady=int(3 * scale),
            relief="flat",
        )
        self.val_badge.pack(side="right", padx=int(16 * scale))

        body = tk.Frame(self.root, bg="#121318", padx=pad_x, pady=pad_y)
        body.pack(fill="both", expand=True)

        # Active device & DSP health banner
        banner = tk.Frame(body, bg="#1a1c24", padx=int(10 * scale), pady=int(8 * scale))
        banner.pack(fill="x", pady=(0, int(10 * scale)))

        device_row = tk.Frame(banner, bg="#1a1c24")
        device_row.pack(fill="x")

        self.device_label = tk.Label(
            device_row,
            text="Output: Detecting speakers...",
            fg="#cbd5e1",
            bg="#1a1c24",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.device_label.pack(side="left", fill="x", expand=True)

        self.devices_btn = tk.Button(
            device_row,
            text="Audio Devices...",
            font=("Segoe UI", 8),
            fg="#e2e8f0",
            bg="#262b3d",
            activeforeground="#ffffff",
            activebackground="#38bdf8",
            bd=0,
            padx=int(8 * scale),
            pady=int(2 * scale),
            cursor="hand2",
            command=self.open_device_selector,
        )
        self.devices_btn.pack(side="right", padx=(int(8 * scale), 0))

        status_row = tk.Frame(banner, bg="#1a1c24")
        status_row.pack(fill="x", pady=(int(4 * scale), 0))

        self.status_label = tk.Label(
            status_row,
            text="Checking system DSP engine...",
            fg="#94a3b8",
            bg="#1a1c24",
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
            wraplength=int(310 * scale),
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        self.action_btn = tk.Button(
            status_row,
            text="Enable 200% Engine",
            font=("Segoe UI", 8, "bold"),
            fg="#0f172a",
            bg="#38bdf8",
            activeforeground="#ffffff",
            activebackground="#0284c7",
            bd=0,
            padx=int(10 * scale),
            pady=int(4 * scale),
            cursor="hand2",
            command=self.on_engine_action,
        )
        self.action_btn.pack(side="right", padx=(int(8 * scale), 0))

        # Slider caption + scale
        self.range_label = tk.Label(
            body,
            text="System Volume & Safe Boost (0–100% Native • 101–200% Overdrive + Limiter)",
            fg="#94a3b8",
            bg="#121318",
            font=("Segoe UI", 8),
        )
        self.range_label.pack(anchor="w", pady=(0, int(6 * scale)))

        self.slider = tk.Scale(
            body,
            from_=0,
            to=200,
            orient="horizontal",
            showvalue=False,
            bg="#121318",
            troughcolor="#1e2230",
            activebackground="#38bdf8",
            highlightthickness=0,
            bd=0,
            sliderlength=int(24 * scale),
            width=int(18 * scale),
            sliderrelief="flat",
            command=self.on_slider_moved,
        )
        self.slider.bind("<ButtonRelease-1>", lambda _e: self._flush_apo_now())
        self.slider.set(self.current_percent)
        self.slider.pack(fill="x", pady=(0, int(10 * scale)))

        # Quick presets
        btn_frame = tk.Frame(body, bg="#121318")
        btn_frame.pack(fill="x", pady=(0, int(12 * scale)))

        presets = [
            ("50% Quiet", 50, "#64748b"),
            ("100% Normal", 100, "#38bdf8"),
            ("150% Boost", 150, "#f59e0b"),
            ("200% Max Safe", 200, "#10b981"),
        ]
        for text, val, color in presets:
            tk.Button(
                btn_frame,
                text=text,
                font=("Segoe UI", 8, "bold"),
                fg="#f8fafc",
                bg="#1e2230",
                activeforeground="#ffffff",
                activebackground=color,
                bd=0,
                padx=int(6 * scale),
                pady=int(6 * scale),
                cursor="hand2",
                command=lambda v=val: self.set_volume_level(v),
            ).pack(side="left", expand=True, fill="x", padx=2)

        # Speaker protection controls
        dsp_box = tk.Frame(body, bg="#161822", padx=int(10 * scale), pady=int(8 * scale))
        dsp_box.pack(fill="x", pady=(0, int(10 * scale)))

        tk.Label(
            dsp_box,
            text="Speaker Protection & Clarity Optimization",
            fg="#e2e8f0",
            bg="#161822",
            font=("Segoe UI", 8, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, int(4 * scale)))

        self.smart_var = tk.BooleanVar(value=True)
        self.harsh_var = tk.BooleanVar(value=True)
        self.bass_var = tk.BooleanVar(value=True)
        self.topmost_var = tk.BooleanVar(value=False)

        checks = [
            ("Smart Dialogue Lift (AGC)", self.smart_var, 1, 0),
            ("Anti-Harsh EQ (3.4 kHz)", self.harsh_var, 1, 1),
            ("Sub-Bass Guard (65 Hz HPF)", self.bass_var, 2, 0),
        ]
        for label_txt, var, r, c in checks:
            tk.Checkbutton(
                dsp_box,
                text=label_txt,
                variable=var,
                onvalue=True,
                offvalue=False,
                command=self.on_dsp_options_changed,
                bg="#161822",
                fg="#94a3b8",
                activebackground="#161822",
                activeforeground="#e2e8f0",
                selectcolor="#1e2230",
                font=("Segoe UI", 8),
            ).grid(row=r, column=c, sticky="w", padx=(0, int(10 * scale)))

        tk.Checkbutton(
            dsp_box,
            text="Keep window on top",
            variable=self.topmost_var,
            onvalue=True,
            offvalue=False,
            command=self.toggle_topmost,
            bg="#161822",
            fg="#94a3b8",
            activebackground="#161822",
            activeforeground="#e2e8f0",
            selectcolor="#1e2230",
            font=("Segoe UI", 8),
        ).grid(row=2, column=1, sticky="w")

        # Limiter ceiling selector
        ceil_row = tk.Frame(dsp_box, bg="#161822")
        ceil_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(int(6 * scale), 0))
        tk.Label(
            ceil_row,
            text="Limiter Ceiling:",
            fg="#94a3b8",
            bg="#161822",
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, int(8 * scale)))

        self.ceiling_var = tk.StringVar(value="0.80")
        ceilings = [
            ("Gentle (-1.5 dBFS)", "0.60"),
            ("Safe (-1.0 dBFS)", "0.80"),
            ("Loud (-0.5 dBFS)", "1.00"),
        ]
        for lbl, norm_val in ceilings:
            tk.Radiobutton(
                ceil_row,
                text=lbl,
                variable=self.ceiling_var,
                value=norm_val,
                command=self.on_dsp_options_changed,
                bg="#161822",
                fg="#cbd5e1",
                activebackground="#161822",
                activeforeground="#ffffff",
                selectcolor="#1e2230",
                font=("Segoe UI", 8),
            ).pack(side="left", padx=(0, int(6 * scale)))

        # Hotkey hint line
        self.hotkey_label = tk.Label(
            body,
            text="Global Hotkeys: Ctrl+Alt+ +/- (±10%) • Ctrl+Alt+U (Show/Hide) • Ctrl+Alt+Bksp (100%)",
            fg="#64748b",
            bg="#121318",
            font=("Segoe UI", 7),
        )
        self.hotkey_label.pack(anchor="w", pady=(0, int(8 * scale)))

        # Footer
        footer = tk.Frame(body, bg="#121318")
        footer.pack(fill="x", side="bottom")

        tk.Button(
            footer,
            text="Minimize to Taskbar",
            font=("Segoe UI", 9),
            fg="#e2e8f0",
            bg="#262b3d",
            activebackground="#38bdf8",
            activeforeground="#ffffff",
            bd=0,
            pady=int(7 * scale),
            cursor="hand2",
            command=self.root.iconify,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))

        tk.Button(
            footer,
            text="Reset & Exit",
            font=("Segoe UI", 9, "bold"),
            fg="#f87171",
            bg="#262b3d",
            activebackground="#ef4444",
            activeforeground="#ffffff",
            bd=0,
            pady=int(7 * scale),
            padx=int(14 * scale),
            cursor="hand2",
            command=self.on_close,
        ).pack(side="right", padx=(4, 0))

        self.root.update_idletasks()
        final_w = max(win_w, self.root.winfo_reqwidth())
        final_h = max(win_h, self.root.winfo_reqheight() + int(8 * scale))
        self.root.geometry(f"{final_w}x{final_h}")
        self.root.minsize(final_w, final_h)

    def _update_badge(self, pct: int, state: BoostState | None = None) -> None:
        if pct <= 100:
            fg = "#38bdf8"
            txt = f"{pct}%"
            slider_color = "#38bdf8"
        elif pct <= 150:
            fg = "#f59e0b"
            db = state.boost_db if state else 0.0
            txt = f"{pct}% (+{db:.1f} dB)"
            slider_color = "#f59e0b"
        else:
            fg = "#10b981"
            db = state.boost_db if state else 0.0
            txt = f"{pct}% (+{db:.1f} dB)"
            slider_color = "#10b981"

        self.val_badge.config(text=txt, fg=fg)
        self.slider.config(activebackground=slider_color)

    def _apply_ui_state(self, state: BoostState, sync_slider: bool = False) -> None:
        self.current_percent = state.percent
        self._latest_status = state.apo_status

        if sync_slider:
            self._suppress_slider_cb = True
            self.slider.set(state.percent)
            self._suppress_slider_cb = False

        self._update_badge(state.percent, state)

        st = state.apo_status
        self.device_label.config(text=f"Output: {st.device_name}")

        if st.overdrive_ready:
            ceil_db = ceiling_norm_to_db(self.engine.settings.ceiling_norm)
            self.status_label.config(
                text=f"Speaker-Safe DSP Active • Limiter ({ceil_db:.1f} dBFS)",
                fg="#34d399",
            )
            self.action_btn.pack_forget()
        elif not st.apo_installed:
            self.status_label.config(
                text="0–100% active • Run setup to unlock 200% + Limiter",
                fg="#fbbf24",
            )
            self.action_btn.config(text="Enable 200% Engine", bg="#38bdf8")
            self.action_btn.pack(side="right", padx=(8, 0))
        elif st.enhancements_disabled:
            self.status_label.config(
                text="Windows 'Disable all enhancements' is ON",
                fg="#f87171",
            )
            self.action_btn.config(text="Sound Settings", bg="#f87171")
            self.action_btn.pack(side="right", padx=(8, 0))
        elif not st.device_hooked:
            self.status_label.config(
                text="Select Speakers in APO DeviceSelector & OK",
                fg="#fbbf24",
            )
            self.action_btn.config(text="Open Device Selector", bg="#f59e0b")
            self.action_btn.pack(side="right", padx=(8, 0))
        elif not st.vst_installed:
            self.status_label.config(
                text="Fallback Preamp active • Install DSP for Limiter",
                fg="#fbbf24",
            )
            self.action_btn.config(text="Install Limiter DSP", bg="#38bdf8")
            self.action_btn.pack(side="right", padx=(8, 0))
        else:
            self.status_label.config(
                text="APO config permission needed — repair setup",
                fg="#fbbf24",
            )
            self.action_btn.config(text="Repair Setup", bg="#38bdf8")
            self.action_btn.pack(side="right", padx=(8, 0))

    def on_slider_moved(self, val: str) -> None:
        if self._suppress_slider_cb:
            return
        pct = self.engine.clamp_percent(int(float(val)))
        self._last_user_action_ts = time.monotonic()

        # Apply Core Audio 0..100% instantaneously; debounce Equalizer APO file writes cleanly
        state = self.engine.set_level(pct, apply_apo=False)
        self._update_badge(pct, state)

        if self._apo_write_after_id is not None:
            self.root.after_cancel(self._apo_write_after_id)
        self._apo_write_after_id = self.root.after(70, self._flush_apo_now)

    def _flush_apo_now(self) -> None:
        if self._apo_write_after_id is not None:
            try:
                self.root.after_cancel(self._apo_write_after_id)
            except Exception:
                pass
            self._apo_write_after_id = None
        state = self.engine.set_level(self.current_percent, apply_apo=True)
        self._apply_ui_state(state, sync_slider=False)

    def set_volume_level(self, val: int) -> None:
        pct = self.engine.clamp_percent(val)
        self._last_user_action_ts = time.monotonic()
        if self._apo_write_after_id is not None:
            self.root.after_cancel(self._apo_write_after_id)
            self._apo_write_after_id = None
        self._suppress_slider_cb = True
        self.slider.set(pct)
        self._suppress_slider_cb = False
        state = self.engine.set_level(pct, apply_apo=True)
        self._apply_ui_state(state, sync_slider=False)

    def adjust_step(self, delta: int) -> None:
        self.set_volume_level(self.current_percent + delta)

    def on_dsp_options_changed(self) -> None:
        self.engine.settings.smart_agc = bool(self.smart_var.get())
        self.engine.settings.anti_harsh = bool(self.harsh_var.get())
        self.engine.settings.bass_guard = bool(self.bass_var.get())
        try:
            self.engine.settings.ceiling_norm = float(self.ceiling_var.get())
        except ValueError:
            self.engine.settings.ceiling_norm = 0.80
        state = self.engine.apply_dsp_only()
        self._apply_ui_state(state, sync_slider=False)

    def toggle_topmost(self) -> None:
        self.keep_on_top = bool(self.topmost_var.get())
        self.root.attributes("-topmost", self.keep_on_top)

    def open_device_selector(self) -> None:
        """Open Equalizer APO Device Selector (or setup if APO is not installed yet)."""
        st = self._latest_status
        if st.apo_installed and st.device_selector_path and os.path.isfile(st.device_selector_path):
            shell32.ShellExecuteW(
                None, "runas", st.device_selector_path, None, os.path.dirname(st.device_selector_path), SW_SHOWNORMAL
            )
            return

        if os.path.isfile(SETUP_APO_SCRIPT):
            args = f'-NoProfile -ExecutionPolicy Bypass -File "{SETUP_APO_SCRIPT}"'
            shell32.ShellExecuteW(
                None, "runas", "powershell.exe", args, REPO_ROOT, SW_SHOWNORMAL
            )

    def on_engine_action(self) -> None:
        st = self._latest_status
        if st.enhancements_disabled:
            try:
                subprocess.Popen(["control.exe", "mmsys.cpl,,0"])
            except Exception:
                pass
            return

        if st.apo_installed and not st.device_hooked and st.device_selector_path and st.vst_installed:
            self.open_device_selector()
            return

        if os.path.isfile(SETUP_APO_SCRIPT):
            args = f'-NoProfile -ExecutionPolicy Bypass -File "{SETUP_APO_SCRIPT}"'
            shell32.ShellExecuteW(
                None, "runas", "powershell.exe", args, REPO_ROOT, SW_SHOWNORMAL
            )

    def schedule_hotkey_poll(self) -> None:
        """Drain Win32 global hotkeys safely on the main Tkinter UI thread."""
        if self.is_closing:
            return
        while True:
            try:
                hk_id = self._hotkey_queue.get_nowait()
            except queue.Empty:
                break
            if hk_id == 1:
                self.adjust_step(-10)
            elif hk_id == 2:
                self.adjust_step(10)
            elif hk_id == 3:
                self.toggle_window_visibility()
            elif hk_id == 4:
                self.set_volume_level(100)
        self.root.after(40, self.schedule_hotkey_poll)

    def schedule_monitor_check(self) -> None:
        """Keep slider synced with hardware Fn volume keys and refresh APO readiness."""
        if self.is_closing:
            return
        try:
            if time.monotonic() - self._last_user_action_ts > 0.45:
                win_pct, muted, status = self.engine.refresh_status()
                if self.current_percent > 100 and win_pct < 99:
                    # User lowered hardware Windows volume key -> drop overdrive immediately
                    state = self.engine.set_level(win_pct, apply_apo=True)
                    self._apply_ui_state(state, sync_slider=True)
                elif self.current_percent <= 100 and win_pct != self.current_percent:
                    self.current_percent = win_pct
                    state = self.engine.build_state(win_pct, win_pct, muted, status)
                    self._apply_ui_state(state, sync_slider=True)
                else:
                    self._latest_status = status
                    self._apply_ui_state(
                        self.engine.build_state(self.current_percent, win_pct, muted, status),
                        sync_slider=False,
                    )
        except Exception:
            pass
        self.root.after(1500, self.schedule_monitor_check)

    def listen_hotkeys(self) -> None:
        self.hotkey_thread_id = kernel32.GetCurrentThreadId()
        regs = [
            (1, MOD_CONTROL | MOD_ALT, VK_OEM_MINUS),
            (2, MOD_CONTROL | MOD_ALT, VK_OEM_PLUS),
            (3, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_U),
            (4, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_BACK),
        ]
        all_ok = True
        for hk_id, mods, vk in regs:
            if not user32.RegisterHotKey(None, hk_id, mods, vk):
                all_ok = False
        self._hotkeys_active = all_ok
        self.hotkey_ready.set()

        msg = wintypes.MSG()
        while not self.is_closing:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_HOTKEY:
                self._hotkey_queue.put(int(msg.wParam))

        for hk_id in (1, 2, 3, 4):
            user32.UnregisterHotKey(None, hk_id)

    def toggle_window_visibility(self) -> None:
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        if user32.IsIconic(hwnd) or not self.root.winfo_viewable():
            self.root.deiconify()
            user32.ShowWindow(hwnd, SW_RESTORE)
            self.root.lift()
            user32.SetForegroundWindow(hwnd)
        else:
            self.root.iconify()

    def cleanup(self) -> None:
        if self.is_closing:
            return
        self.is_closing = True
        if self.hotkey_thread_id:
            try:
                user32.PostThreadMessageW(self.hotkey_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        try:
            self.engine.restore_and_close()
        except Exception:
            pass

    def on_close(self) -> None:
        self.cleanup()
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    mutex_handle = ensure_single_instance()
    app = UltraBoostApp(mutex_handle)
    app.run()
