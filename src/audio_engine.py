"""Windows Core Audio COM and Equalizer APO DSP engine for Ultra Boost."""

from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import math
import os
import uuid
import winreg

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

MIN_PERCENT = 0
NORMAL_PERCENT = 100
MAX_PERCENT = 200

S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = 0x80010106
COINIT_APARTMENTTHREADED = 0x2
CLSCTX_ALL = 23
ERENDER = 0
EMULTIMEDIA = 1

MMDEVICES_RENDER_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
APO_REGISTRY_KEY = r"SOFTWARE\Classes\AudioEngine\AudioProcessingObjects"
EQUALIZER_APO_KEY = r"SOFTWARE\EqualizerAPO"
INCLUDE_FILENAME = "ultra_boost.txt"
DSP_DLL_NAME = "ultra_boost_dsp.dll"
INCLUDE_DIRECTIVE = f"Include: {INCLUDE_FILENAME}"

FX_GUID_VALUE_NAMES = (
    "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},1",  # LFX
    "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},2",  # GFX
    "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5",  # SFX
    "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6",  # MFX
    "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},7",  # EFX
)
DISABLE_ENHANCEMENTS_VALUE = "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5"


class GUID(ctypes.Structure):
    """Windows COM GUID structure initialized in little-endian byte order."""

    _fields_ = [("raw", ctypes.c_ubyte * 16)]

    @classmethod
    def from_str(cls, guid_str: str) -> "GUID":
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(guid_str).bytes_le))


CLSID_MMDeviceEnumerator = GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDeviceEnumerator = GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IAudioEndpointVolume = GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")


def configure_win32_environment(app_user_model_id: str = "UltraBoost.App.1") -> None:
    """Enable Per-Monitor DPI awareness and assign a dedicated Taskbar identity."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_user_model_id)
    except Exception:
        pass


def setup_prototypes() -> None:
    """Declare explicit 64-bit safe argtypes/restype for all Win32 and COM calls."""
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND

    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL

    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = wintypes.UINT

    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND

    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long

    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowLongW.restype = ctypes.c_long

    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL

    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL

    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int

    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL

    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL

    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long

    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None

    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = wintypes.HINSTANCE


setup_prototypes()


def clamp_percent(percent: int) -> int:
    """Clamp target volume percentage within [0, 200]."""
    return max(MIN_PERCENT, min(MAX_PERCENT, int(percent)))


def boost_percent_to_multiplier(percent: int) -> float:
    """Compute VLC-style cubic digital amplification factor for percentages > 100%."""
    pct = clamp_percent(percent)
    if pct <= NORMAL_PERCENT:
        return 1.0
    ratio = pct / 100.0
    return ratio * ratio * ratio


def boost_percent_to_db(percent: int) -> float:
    """Compute boost gain in dB for percentages above 100% (up to +18.06 dB at 200%)."""
    mult = boost_percent_to_multiplier(percent)
    if mult <= 1.0:
        return 0.0
    return 20.0 * math.log10(mult)


def boost_percent_to_param(percent: int) -> float:
    """Map [100%, 200%] into VST2 Boost parameter range [0.0, 1.0]."""
    pct = clamp_percent(percent)
    if pct <= NORMAL_PERCENT:
        return 0.0
    return max(0.0, min(1.0, (pct - NORMAL_PERCENT) / float(MAX_PERCENT - NORMAL_PERCENT)))


def ceiling_norm_to_db(ceiling_norm: float) -> float:
    """Map limiter ceiling [0.0, 1.0] to [-3.0 dBFS, -0.5 dBFS]."""
    c = max(0.0, min(1.0, float(ceiling_norm)))
    return -3.0 + 2.5 * c


@dataclass
class DspSettings:
    """User-configurable speaker safety and psychoacoustic optimization switches."""

    smart_agc: bool = True
    anti_harsh: bool = True
    bass_guard: bool = True
    ceiling_norm: float = 0.80  # -1.0 dBFS true-peak ceiling
    dsp_enabled: bool = True    # Enables speaker safety even at <= 100%


@dataclass
class ApoStatus:
    """Runtime status of Equalizer APO system engine and custom DSP plugin."""

    apo_installed: bool = False
    install_path: str = ""
    config_path: str = ""
    device_guid: str = ""
    device_name: str = "Default Speakers"
    device_hooked: bool = False
    enhancements_disabled: bool = False
    vst_installed: bool = False
    config_writable: bool = False
    include_linked: bool = False
    device_selector_path: str = ""

    @property
    def overdrive_ready(self) -> bool:
        """True when system-wide >100% boost + speaker-safe DSP can run in audiodg.exe."""
        return (
            self.apo_installed
            and self.device_hooked
            and not self.enhancements_disabled
            and self.config_writable
            and self.include_linked
            and self.vst_installed
        )

    @property
    def fallback_ready(self) -> bool:
        """True if Equalizer APO is hooked and writable even without the VST2 DLL copied yet."""
        return (
            self.apo_installed
            and self.device_hooked
            and not self.enhancements_disabled
            and self.config_writable
            and self.include_linked
        )


@dataclass
class BoostState:
    """Snapshot of currently applied master volume, DSP boost, and engine status."""

    percent: int
    windows_percent: int
    boost_db: float
    gain_multiplier: float
    muted: bool
    ceiling_db: float
    apo_status: ApoStatus


def _vtable_fn(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


class CoreAudioEndpoint:
    """Pure-ctypes Windows Core Audio wrapper for the active default playback endpoint."""

    def _with_endpoint(self, fn):
        hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        should_uninit = hr_init in (S_OK, S_FALSE)
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        vol_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(CLSID_MMDeviceEnumerator),
                None,
                CLSCTX_ALL,
                ctypes.byref(IID_IMMDeviceEnumerator),
                ctypes.byref(enum_ptr),
            )
            if hr != 0 or not enum_ptr.value:
                return None

            hr = _vtable_fn(
                enum_ptr, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(enum_ptr, ERENDER, EMULTIMEDIA, ctypes.byref(dev_ptr))
            if hr != 0 or not dev_ptr.value:
                return None

            hr = _vtable_fn(
                dev_ptr,
                3,
                ctypes.c_long,
                ctypes.POINTER(GUID),
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(dev_ptr, ctypes.byref(IID_IAudioEndpointVolume), CLSCTX_ALL, None, ctypes.byref(vol_ptr))
            if hr != 0 or not vol_ptr.value:
                return None

            return fn(dev_ptr, vol_ptr)
        finally:
            for ptr in (vol_ptr, dev_ptr, enum_ptr):
                if ptr and ptr.value:
                    try:
                        _vtable_fn(ptr, 2, wintypes.ULONG)(ptr)
                    except Exception:
                        pass
            if should_uninit:
                ole32.CoUninitialize()

    def get_snapshot(self) -> tuple[int, bool, str, str]:
        """Return (master_percent [0..100], is_muted, endpoint_guid, friendly_name)."""

        def _read(dev_ptr: ctypes.c_void_p, vol_ptr: ctypes.c_void_p):
            scalar = ctypes.c_float(0.0)
            _vtable_fn(vol_ptr, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(
                vol_ptr, ctypes.byref(scalar)
            )
            muted = wintypes.BOOL(0)
            _vtable_fn(vol_ptr, 15, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(
                vol_ptr, ctypes.byref(muted)
            )

            guid = ""
            dev_id = wintypes.LPWSTR()
            hr = _vtable_fn(dev_ptr, 5, ctypes.c_long, ctypes.POINTER(wintypes.LPWSTR))(
                dev_ptr, ctypes.byref(dev_id)
            )
            if hr == 0 and dev_id.value:
                raw_id = dev_id.value
                ole32.CoTaskMemFree(dev_id)
                if "." in raw_id:
                    guid = raw_id.rsplit(".", 1)[-1]
                else:
                    guid = raw_id
            pct = max(0, min(100, int(round(scalar.value * 100.0))))
            return pct, bool(muted.value), guid

        res = self._with_endpoint(_read)
        if res is None:
            return 100, False, "", "No Active Playback Device"
        pct, muted, guid = res
        friendly = self._lookup_friendly_name(guid)
        return pct, muted, guid, friendly

    @staticmethod
    def _lookup_friendly_name(guid: str) -> str:
        if not guid:
            return "Default Audio Output"
        prop_path = f"{MMDEVICES_RENDER_KEY}\\{guid}\\Properties"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, prop_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                short_name = ""
                adapter_name = ""
                try:
                    short_name = str(winreg.QueryValueEx(key, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")[0])
                except OSError:
                    pass
                try:
                    adapter_name = str(winreg.QueryValueEx(key, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")[0])
                except OSError:
                    pass
                if short_name and adapter_name:
                    return f"{short_name} ({adapter_name})"
                return short_name or adapter_name or "Default Audio Output"
        except OSError:
            return "Default Audio Output"

    def set_master_percent(self, percent: int, unmute_if_positive: bool = True) -> int:
        """Set Windows master endpoint scalar volume in [0, 100]."""
        clamped = max(0, min(100, int(percent)))
        scalar = ctypes.c_float(clamped / 100.0)

        def _write(_dev_ptr: ctypes.c_void_p, vol_ptr: ctypes.c_void_p) -> int:
            _vtable_fn(
                vol_ptr, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p
            )(vol_ptr, scalar, None)
            if unmute_if_positive and clamped > 0:
                muted = wintypes.BOOL(0)
                _vtable_fn(vol_ptr, 15, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(
                    vol_ptr, ctypes.byref(muted)
                )
                if muted.value:
                    _vtable_fn(
                        vol_ptr, 14, ctypes.c_long, wintypes.BOOL, ctypes.c_void_p
                    )(vol_ptr, wintypes.BOOL(0), None)
            return clamped

        res = self._with_endpoint(_write)
        return clamped if res is None else res


class EqualizerApoBridge:
    """Manages Equalizer APO status detection and atomic DSP config synchronization."""

    def __init__(self, local_dsp_dll: str | None = None) -> None:
        self.local_dsp_dll = local_dsp_dll or ""
        self._last_written_text: str | None = None

    @staticmethod
    def _find_equalizer_apo_clsids() -> set[str]:
        """Find registered Equalizer APO CLSID strings from AudioProcessingObjects."""
        clsids: set[str] = set()
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, APO_REGISTRY_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as root:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(root, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, sub_name, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as sub:
                            friendly = ""
                            try:
                                friendly = str(winreg.QueryValueEx(sub, "FriendlyName")[0])
                            except OSError:
                                pass
                            if "equalizer apo" in friendly.lower() or "equalizerapo" in friendly.lower():
                                clsids.add(sub_name.upper())
                    except OSError:
                        continue
        except OSError:
            pass
        return clsids

    def inspect_status(self, endpoint_guid: str, endpoint_name: str) -> ApoStatus:
        """Inspect installation, hook state, permissions, and plugin availability."""
        install_path = ""
        config_path = ""

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, EQUALIZER_APO_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                try:
                    install_path = str(winreg.QueryValueEx(key, "InstallPath")[0])
                except OSError:
                    pass
                try:
                    config_path = str(winreg.QueryValueEx(key, "ConfigPath")[0])
                except OSError:
                    pass
        except OSError:
            pass

        if not install_path:
            default_dir = r"C:\Program Files\EqualizerAPO"
            if os.path.isdir(default_dir):
                install_path = default_dir
        if install_path and not config_path:
            config_path = os.path.join(install_path, "config")

        apo_dll = os.path.join(install_path, "EqualizerAPO.dll") if install_path else ""
        apo_installed = bool(apo_dll and os.path.isfile(apo_dll))

        device_selector = ""
        if install_path:
            for candidate in ("DeviceSelector.exe", "Configurator.exe"):
                p = os.path.join(install_path, candidate)
                if os.path.isfile(p):
                    device_selector = p
                    break

        vst_installed = False
        if install_path:
            installed_vst = os.path.join(install_path, "VSTPlugins", DSP_DLL_NAME)
            if os.path.isfile(installed_vst) and os.path.getsize(installed_vst) > 4096:
                vst_installed = True

        device_hooked = False
        enhancements_disabled = False
        if apo_installed and endpoint_guid:
            child_key_path = f"{EQUALIZER_APO_KEY}\\Child APOs\\{endpoint_guid}"
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, child_key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
                    device_hooked = True
            except OSError:
                pass

            apo_clsids = self._find_equalizer_apo_clsids()
            fx_path = f"{MMDEVICES_RENDER_KEY}\\{endpoint_guid}\\FxProperties"
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, fx_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as fx:
                    try:
                        dis_val = winreg.QueryValueEx(fx, DISABLE_ENHANCEMENTS_VALUE)[0]
                        if int(dis_val) == 1:
                            enhancements_disabled = True
                    except (OSError, ValueError, TypeError):
                        pass

                    if not device_hooked and apo_clsids:
                        for vname in FX_GUID_VALUE_NAMES:
                            try:
                                val = str(winreg.QueryValueEx(fx, vname)[0]).upper()
                                if any(c in val for c in apo_clsids):
                                    device_hooked = True
                                    break
                            except OSError:
                                pass
            except OSError:
                pass

        config_writable = False
        include_linked = False
        if apo_installed and config_path and os.path.isdir(config_path):
            config_txt = os.path.join(config_path, "config.txt")
            if os.path.isfile(config_txt):
                try:
                    with open(config_txt, "r", encoding="utf-8", errors="replace") as f:
                        for raw_line in f:
                            line = raw_line.strip()
                            if not line or line.startswith("#"):
                                continue
                            if line.lower().replace(" ", "") == f"include:{INCLUDE_FILENAME}".lower():
                                include_linked = True
                                break
                except OSError:
                    pass

            probe = os.path.join(config_path, f".ub_write_probe_{os.getpid()}")
            try:
                with open(probe, "w", encoding="utf-8") as f:
                    f.write("")
                os.remove(probe)
                config_writable = True
            except OSError:
                config_writable = False

        return ApoStatus(
            apo_installed=apo_installed,
            install_path=install_path,
            config_path=config_path,
            device_guid=endpoint_guid,
            device_name=endpoint_name,
            device_hooked=device_hooked,
            enhancements_disabled=enhancements_disabled,
            vst_installed=vst_installed,
            config_writable=config_writable,
            include_linked=include_linked,
            device_selector_path=device_selector,
        )

    @staticmethod
    def build_dsp_config_text(percent: int, settings: DspSettings, use_vst: bool) -> str:
        """Render the ultra_boost.txt Equalizer APO filter file."""
        pct = clamp_percent(percent)
        boost_param = boost_percent_to_param(pct)
        gain_db = boost_percent_to_db(pct)

        if use_vst:
            bypass = not settings.dsp_enabled and pct <= NORMAL_PERCENT
            lines = [
                "# Managed automatically by Ultra Boost — do not edit manually",
                f"# Level: {pct}% (+{gain_db:.2f} dB) | Ceiling: {ceiling_norm_to_db(settings.ceiling_norm):.1f} dBFS",
                (
                    f'VSTPlugin: Library "{DSP_DLL_NAME}" '
                    f"Boost {boost_param:.4f} "
                    f"Smart {1.0 if settings.smart_agc else 0.0:.4f} "
                    f"SafeEQ {1.0 if settings.anti_harsh else 0.0:.4f} "
                    f"BassGrd {1.0 if settings.bass_guard else 0.0:.4f} "
                    f"Ceiling {max(0.0, min(1.0, settings.ceiling_norm)):.4f} "
                    f"Bypass {1.0 if bypass else 0.0:.4f}"
                ),
            ]
            return "\n".join(lines) + "\n"

        # Built-in fallback when native VST2 DLL hasn't been copied into VSTPlugins yet
        safe_fallback_db = min(12.0, gain_db)
        lines = [
            "# Managed automatically by Ultra Boost (fallback mode: copy native DLL for lookahead limiting)",
        ]
        if settings.bass_guard and (pct > NORMAL_PERCENT or settings.dsp_enabled):
            lines.append("Filter: ON HP Fc 65 Hz")
        if safe_fallback_db > 0.01:
            lines.append(f"Preamp: +{safe_fallback_db:.2f} dB")
        else:
            lines.append("Preamp: 0 dB")
        return "\n".join(lines) + "\n"

    @staticmethod
    def neutralize_stock_preamp_lines(config_text: str) -> tuple[str, bool]:
        """Comment out Equalizer APO's default -6 dB stock preamp if present."""
        changed = False
        out_lines: list[str] = []
        for raw in config_text.splitlines():
            stripped = raw.strip()
            if stripped.lower() == "preamp: -6 db":
                out_lines.append("# Preamp: -6 dB  # neutralized by Ultra Boost so 100% stays true 0 dB")
                changed = True
            else:
                out_lines.append(raw)
        result = "\n".join(out_lines)
        if config_text.endswith("\n") or changed:
            result += "\n"
        return result, changed

    def ensure_config_included(self, status: ApoStatus) -> bool:
        """Append `Include: ultra_boost.txt` to config.txt and clear stock -6 dB cut if present."""
        if not status.apo_installed or not status.config_writable or not status.config_path:
            return False

        config_txt = os.path.join(status.config_path, "config.txt")
        try:
            existing = ""
            if os.path.isfile(config_txt):
                with open(config_txt, "r", encoding="utf-8", errors="replace") as f:
                    existing = f.read()

            updated, changed = self.neutralize_stock_preamp_lines(existing)

            has_include = any(
                raw.strip().lower().replace(" ", "") == f"include:{INCLUDE_FILENAME}".lower()
                for raw in updated.splitlines()
            )
            if not has_include:
                sep = "\n" if (updated and not updated.endswith("\n")) else ""
                updated = f"{updated}{sep}\n# Ultra Boost Speaker-Safe Audio Engine\n{INCLUDE_DIRECTIVE}\n"
                changed = True

            if not changed:
                return True

            tmp_path = f"{config_txt}.tmp.{os.getpid()}"
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(updated)
            os.replace(tmp_path, config_txt)
            return True
        except OSError:
            return False

    def write_dsp_config(self, status: ApoStatus, percent: int, settings: DspSettings) -> bool:
        """Atomically update ultra_boost.txt inside Equalizer APO config directory."""
        if not status.apo_installed or not status.config_writable or not status.config_path:
            return False

        self.ensure_config_included(status)
        content = self.build_dsp_config_text(percent, settings, use_vst=status.vst_installed)
        if content == self._last_written_text:
            return True

        target = os.path.join(status.config_path, INCLUDE_FILENAME)
        tmp = os.path.join(status.config_path, f".{INCLUDE_FILENAME}.tmp.{os.getpid()}")
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
            os.replace(tmp, target)
            self._last_written_text = content
            return True
        except OSError:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False


class UltraBoostEngine:
    """Unified 0%-200% Windows audio booster combining Core Audio and Speaker-Safe APO DSP."""

    MIN_PERCENT = MIN_PERCENT
    NORMAL_PERCENT = NORMAL_PERCENT
    MAX_PERCENT = MAX_PERCENT

    def __init__(self, local_dsp_dll: str | None = None) -> None:
        self.endpoint = CoreAudioEndpoint()
        self.apo = EqualizerApoBridge(local_dsp_dll=local_dsp_dll)
        self.settings = DspSettings()
        self.current_percent = self.NORMAL_PERCENT
        self._cached_status: ApoStatus | None = None

    @classmethod
    def clamp_percent(cls, percent: int) -> int:
        """Clamp target volume percentage within [0, 200]."""
        return clamp_percent(percent)

    def refresh_status(self) -> tuple[int, bool, ApoStatus]:
        """Poll current Windows master volume, mute state, and Equalizer APO health."""
        win_pct, muted, guid, name = self.endpoint.get_snapshot()
        status = self.apo.inspect_status(guid, name)
        self._cached_status = status
        return win_pct, muted, status

    def build_state(self, percent: int, win_pct: int, muted: bool, status: ApoStatus) -> BoostState:
        """Construct a BoostState snapshot using current DSP ceiling settings."""
        return BoostState(
            percent=percent,
            windows_percent=win_pct,
            boost_db=boost_percent_to_db(percent),
            gain_multiplier=boost_percent_to_multiplier(percent),
            muted=muted,
            ceiling_db=ceiling_norm_to_db(self.settings.ceiling_norm),
            apo_status=status,
        )

    def sync_initial_level(self) -> BoostState:
        """Initialize UI level safely from actual Windows system volume without volume spikes."""
        win_pct, muted, status = self.refresh_status()
        self.current_percent = win_pct
        if status.apo_installed and status.config_writable:
            self.apo.write_dsp_config(status, self.current_percent, self.settings)
        return self.build_state(self.current_percent, win_pct, muted, status)

    def set_level(self, percent: int, apply_apo: bool = True) -> BoostState:
        """Apply target volume [0..200]%: 0..100 native Windows, 101..200 APO + limiter."""
        target = clamp_percent(percent)
        self.current_percent = target

        win_target = min(NORMAL_PERCENT, target)
        win_pct = self.endpoint.set_master_percent(win_target, unmute_if_positive=(target > 0))

        status = self._cached_status
        if status is None:
            _, _, status = self.refresh_status()

        if apply_apo and status.apo_installed and status.config_writable:
            self.apo.write_dsp_config(status, target, self.settings)

        return self.build_state(target, win_pct, False if target > 0 else True, status)

    def apply_dsp_only(self) -> BoostState:
        """Write updated DSP safety parameters without touching Windows master volume."""
        win_pct, muted, status = self.refresh_status()
        if status.apo_installed and status.config_writable:
            self.apo.write_dsp_config(status, self.current_percent, self.settings)
        return self.build_state(self.current_percent, win_pct, muted, status)

    def restore_and_close(self) -> None:
        """Reset digital pre-amp boost cleanly back to 0 dB while preserving safe Windows volume."""
        try:
            win_pct, _, status = self.refresh_status()
            if status.apo_installed and status.config_writable:
                bypass_settings = DspSettings(
                    smart_agc=self.settings.smart_agc,
                    anti_harsh=self.settings.anti_harsh,
                    bass_guard=self.settings.bass_guard,
                    ceiling_norm=self.settings.ceiling_norm,
                    dsp_enabled=False,
                )
                self.apo.write_dsp_config(status, min(NORMAL_PERCENT, win_pct), bypass_settings)
        except Exception:
            pass
