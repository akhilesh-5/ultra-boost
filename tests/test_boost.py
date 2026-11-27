"""Unit, Win32 COM prototype, and native C++ DSP verification tests for Ultra Boost."""

import ctypes
import math
import os
import py_compile
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from audio_engine import (  # noqa: E402
    DspSettings,
    EqualizerApoBridge,
    GUID,
    UltraBoostEngine,
    boost_percent_to_db,
    boost_percent_to_multiplier,
    boost_percent_to_param,
    ceiling_norm_to_db,
    clamp_percent,
    kernel32,
    ole32,
    shell32,
    user32,
)

# VST2 opcodes and constants verified against native/vst2_abi.h
KEFFECT_MAGIC = 0x56737450
EFF_OPEN = 0
EFF_CLOSE = 1
EFF_GET_PARAM_NAME = 8
EFF_SET_SAMPLE_RATE = 10
EFF_SET_BLOCK_SIZE = 11
EFF_MAINS_CHANGED = 12
EFF_GET_EFFECT_NAME = 45
EFF_GET_VST_VERSION = 58
EFF_START_PROCESS = 71
EFF_STOP_PROCESS = 72


class AEffectCtypes(ctypes.Structure):
    """Mirror of 64-bit VST 2.x AEffect layout for live native DSP testing."""

    _pack_ = 8
    _fields_ = [
        ("magic", ctypes.c_int32),
        ("dispatcher", ctypes.c_void_p),
        ("process", ctypes.c_void_p),
        ("setParameter", ctypes.c_void_p),
        ("getParameter", ctypes.c_void_p),
        ("numPrograms", ctypes.c_int32),
        ("numParams", ctypes.c_int32),
        ("numInputs", ctypes.c_int32),
        ("numOutputs", ctypes.c_int32),
        ("flags", ctypes.c_int32),
        ("resvd1", ctypes.c_void_p),
        ("resvd2", ctypes.c_void_p),
        ("initialDelay", ctypes.c_int32),
        ("realQualities", ctypes.c_int32),
        ("offQualities", ctypes.c_int32),
        ("ioRatio", ctypes.c_float),
        ("object", ctypes.c_void_p),
        ("user", ctypes.c_void_p),
        ("uniqueID", ctypes.c_int32),
        ("version", ctypes.c_int32),
        ("processReplacing", ctypes.c_void_p),
        ("processDoubleReplacing", ctypes.c_void_p),
        ("future", ctypes.c_char * 56),
    ]


HOST_CB_TYPE = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.POINTER(AEffectCtypes),
    ctypes.c_int32,
    ctypes.c_int32,
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_float,
)
DISPATCH_TYPE = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.POINTER(AEffectCtypes),
    ctypes.c_int32,
    ctypes.c_int32,
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_float,
)
SET_PARAM_TYPE = ctypes.CFUNCTYPE(None, ctypes.POINTER(AEffectCtypes), ctypes.c_int32, ctypes.c_float)
GET_PARAM_TYPE = ctypes.CFUNCTYPE(ctypes.c_float, ctypes.POINTER(AEffectCtypes), ctypes.c_int32)
PROCESS_FLOAT_TYPE = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(AEffectCtypes),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.c_int32,
)
PROCESS_DOUBLE_TYPE = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(AEffectCtypes),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_double)),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_double)),
    ctypes.c_int32,
)


class VstTestHarness:
    """In-process Python host harness for driving native/ultra_boost_dsp.dll."""

    def __init__(self, dll_path: str, sample_rate: float = 48000.0, block_size: int = 512) -> None:
        self.lib = ctypes.CDLL(dll_path)

        @HOST_CB_TYPE
        def _host_cb(_eff, opcode, _idx, _val, _ptr, _opt):
            if opcode == 1:  # audioMasterVersion
                return 2400
            return 0

        self._host_cb = _host_cb
        vst_main = self.lib.VSTPluginMain
        vst_main.argtypes = [HOST_CB_TYPE]
        vst_main.restype = ctypes.POINTER(AEffectCtypes)

        self.eff_ptr = vst_main(self._host_cb)
        if not self.eff_ptr:
            raise RuntimeError("VSTPluginMain returned NULL")
        self.eff = self.eff_ptr.contents

        self.dispatch = DISPATCH_TYPE(self.eff.dispatcher)
        self.set_param = SET_PARAM_TYPE(self.eff.setParameter)
        self.get_param = GET_PARAM_TYPE(self.eff.getParameter)
        self.proc_float = PROCESS_FLOAT_TYPE(self.eff.processReplacing)
        self.proc_double = PROCESS_DOUBLE_TYPE(self.eff.processDoubleReplacing)

        self.dispatch(self.eff_ptr, EFF_OPEN, 0, 0, None, 0.0)
        self.dispatch(self.eff_ptr, EFF_SET_SAMPLE_RATE, 0, 0, None, sample_rate)
        self.dispatch(self.eff_ptr, EFF_SET_BLOCK_SIZE, 0, block_size, None, 0.0)
        self.dispatch(self.eff_ptr, EFF_MAINS_CHANGED, 0, 1, None, 0.0)
        self.dispatch(self.eff_ptr, EFF_START_PROCESS, 0, 0, None, 0.0)

    def get_param_name(self, idx: int) -> str:
        buf = ctypes.create_string_buffer(64)
        self.dispatch(self.eff_ptr, EFF_GET_PARAM_NAME, idx, 0, buf, 0.0)
        return buf.value.decode("ascii")

    def process_stereo_blocks(self, left: list[float], right: list[float], block_size: int = 512):
        n = len(left)
        out_l: list[float] = []
        out_r: list[float] = []
        for start in range(0, n, block_size):
            end = min(n, start + block_size)
            m = end - start
            in_l_arr = (ctypes.c_float * m)(*left[start:end])
            in_r_arr = (ctypes.c_float * m)(*right[start:end])
            out_l_arr = (ctypes.c_float * m)()
            out_r_arr = (ctypes.c_float * m)()
            in_ptrs = (ctypes.POINTER(ctypes.c_float) * 2)(in_l_arr, in_r_arr)
            out_ptrs = (ctypes.POINTER(ctypes.c_float) * 2)(out_l_arr, out_r_arr)
            self.proc_float(self.eff_ptr, in_ptrs, out_ptrs, m)
            out_l.extend(out_l_arr[:m])
            out_r.extend(out_r_arr[:m])
        return out_l, out_r

    def close(self) -> None:
        if self.eff_ptr:
            self.dispatch(self.eff_ptr, EFF_STOP_PROCESS, 0, 0, None, 0.0)
            self.dispatch(self.eff_ptr, EFF_MAINS_CHANGED, 0, 0, None, 0.0)
            self.dispatch(self.eff_ptr, EFF_CLOSE, 0, 0, None, 0.0)
            self.eff_ptr = None


class TestAudioEngine(unittest.TestCase):
    """Validate boost curve math, ctypes prototypes, config serialization, and assets."""

    def test_clamp_and_vlc_curve_math(self) -> None:
        self.assertEqual(clamp_percent(-10), 0)
        self.assertEqual(clamp_percent(0), 0)
        self.assertEqual(clamp_percent(50), 50)
        self.assertEqual(clamp_percent(100), 100)
        self.assertEqual(clamp_percent(260), 100)
        self.assertEqual(UltraBoostEngine.clamp_percent(150), 100)

        self.assertAlmostEqual(boost_percent_to_multiplier(0), 1.0, places=5)
        self.assertAlmostEqual(boost_percent_to_multiplier(50), 3.375, places=4)
        self.assertAlmostEqual(boost_percent_to_multiplier(100), 8.0, places=4)

        self.assertAlmostEqual(boost_percent_to_db(0), 0.0, places=5)
        self.assertAlmostEqual(boost_percent_to_db(100), 20.0 * math.log10(8.0), places=3)
        self.assertAlmostEqual(boost_percent_to_param(0), 0.0, places=5)
        self.assertAlmostEqual(boost_percent_to_param(50), 0.5, places=5)
        self.assertAlmostEqual(boost_percent_to_param(100), 1.0, places=5)
        self.assertAlmostEqual(ceiling_norm_to_db(0.80), -1.0, places=4)

    def test_independent_from_windows_master_volume(self) -> None:
        engine = UltraBoostEngine()
        called = False

        def _forbid(*_args, **_kwargs):
            nonlocal called
            called = True
            raise AssertionError("UltraBoostEngine must not alter Windows master volume")

        engine.endpoint.set_master_percent = _forbid  # type: ignore[method-assign]
        init_state = engine.sync_initial_level()
        self.assertEqual(init_state.percent, 0)
        state_full = engine.set_level(100, apply_apo=False)
        self.assertEqual(state_full.percent, 100)
        self.assertAlmostEqual(state_full.gain_multiplier, 8.0, places=4)
        self.assertFalse(called)

    def test_ctypes_prototypes_and_guid_size(self) -> None:
        self.assertEqual(ctypes.sizeof(GUID), 16)
        self.assertEqual(ctypes.sizeof(AEffectCtypes), 192)
        self.assertIsNotNone(ole32.CoCreateInstance.argtypes)
        self.assertIsNotNone(ole32.CoInitializeEx.argtypes)
        self.assertIsNotNone(shell32.ShellExecuteW.argtypes)
        self.assertIsNotNone(user32.RegisterHotKey.argtypes)
        self.assertIsNotNone(kernel32.CreateMutexW.argtypes)

    def test_apo_config_rendering(self) -> None:
        settings = DspSettings(smart_agc=True, anti_harsh=True, bass_guard=True, ceiling_norm=0.80)
        vst_txt = EqualizerApoBridge.build_dsp_config_text(100, settings, use_vst=True)
        self.assertIn('VSTPlugin: Library "ultra_boost_dsp.dll"', vst_txt)
        self.assertIn("Boost 1.0000", vst_txt)
        self.assertIn("Ceiling 0.8000", vst_txt)
        self.assertIn("Bypass 0.0000", vst_txt)

        fallback_txt = EqualizerApoBridge.build_dsp_config_text(100, settings, use_vst=False)
        self.assertIn("Filter: ON HP Fc 65 Hz", fallback_txt)
        self.assertIn("Preamp: +12.00 dB", fallback_txt)

        raw_cfg = "Preamp: -6 dB\nInclude: example.txt\nFilter: ON PK Fc 1000 Hz Gain 2 dB\n"
        cleaned_cfg, changed = EqualizerApoBridge.neutralize_stock_preamp_lines(raw_cfg)
        self.assertTrue(changed)
        self.assertIn("# Preamp: -6 dB", cleaned_cfg)
        self.assertIn("Filter: ON PK Fc 1000 Hz Gain 2 dB", cleaned_cfg)

    def test_assets_and_source_compile(self) -> None:
        ico_path = os.path.join(REPO_ROOT, "assets", "ultra_boost.ico")
        dll_path = os.path.join(REPO_ROOT, "native", "ultra_boost_dsp.dll")
        self.assertTrue(os.path.isfile(ico_path), "Missing assets/ultra_boost.ico")
        self.assertGreater(os.path.getsize(ico_path), 1000)
        self.assertTrue(os.path.isfile(dll_path), "Missing native/ultra_boost_dsp.dll")

        for rel in (
            os.path.join("src", "audio_engine.py"),
            os.path.join("src", "ultra_boost.pyw"),
            os.path.join("assets", "generate_icon.py"),
        ):
            py_compile.compile(os.path.join(REPO_ROOT, rel), doraise=True)


class TestNativeVstDsp(unittest.TestCase):
    """Run live audio DSP verification against native/ultra_boost_dsp.dll."""

    DLL_PATH = os.path.join(REPO_ROOT, "native", "ultra_boost_dsp.dll")

    def test_vst_metadata_and_param_names(self) -> None:
        host = VstTestHarness(self.DLL_PATH)
        try:
            self.assertEqual(host.eff.magic, KEFFECT_MAGIC)
            self.assertEqual(host.eff.numInputs, 2)
            self.assertEqual(host.eff.numOutputs, 2)
            self.assertEqual(host.eff.numParams, 6)

            names = [host.get_param_name(i) for i in range(6)]
            self.assertEqual(names, ["Boost", "Smart", "SafeEQ", "BassGrd", "Ceiling", "Bypass"])
            for n in names:
                self.assertLessEqual(len(n), 7)

            name_buf = ctypes.create_string_buffer(32)
            host.dispatch(host.eff_ptr, EFF_GET_EFFECT_NAME, 0, 0, name_buf, 0.0)
            self.assertEqual(name_buf.value.decode("ascii"), "Ultra Boost DSP")
            self.assertEqual(host.dispatch(host.eff_ptr, EFF_GET_VST_VERSION, 0, 0, None, 0.0), 2400)
        finally:
            host.close()

    def test_quiet_dialogue_receives_full_boost(self) -> None:
        fs = 48000.0
        host = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            host.set_param(host.eff_ptr, 0, 1.0)  # Boost 200% (+18.06 dB)
            host.set_param(host.eff_ptr, 1, 1.0)  # Smart ON
            host.set_param(host.eff_ptr, 4, 0.8)  # Ceiling -1.0 dBFS

            # Generate 0.6s quiet -30 dBFS (amp 0.0316) 1 kHz dialogue-range sine
            n = int(0.6 * fs)
            amp = 0.0316
            sig = [amp * math.sin(2.0 * math.pi * 1000.0 * i / fs) for i in range(n)]
            out_l, out_r = host.process_stereo_blocks(sig, sig)

            tail_in = sig[-4800:]
            tail_out = out_l[-4800:]
            in_rms = math.sqrt(sum(x * x for x in tail_in) / len(tail_in))
            out_rms = math.sqrt(sum(x * x for x in tail_out) / len(tail_out))
            gain_db = 20.0 * math.log10(out_rms / in_rms)

            self.assertGreater(gain_db, 16.5, f"Expected near +18 dB boost, got {gain_db:.2f} dB")
            self.assertEqual(len(out_l), len(out_r))
        finally:
            host.close()

    def test_zero_overshoot_speaker_protection_on_full_scale_transient(self) -> None:
        fs = 48000.0
        host = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            host.set_param(host.eff_ptr, 0, 1.0)  # Boost 200% (8x!)
            host.set_param(host.eff_ptr, 1, 1.0)  # Smart
            host.set_param(host.eff_ptr, 2, 1.0)  # SafeEQ
            host.set_param(host.eff_ptr, 3, 1.0)  # BassGrd
            host.set_param(host.eff_ptr, 4, 0.8)  # Ceiling -1.0 dBFS (~0.89125)

            # Sudden step/burst from silence to full-scale 0 dBFS 1 kHz wave!
            n_silence = 4800
            n_blast = 4800
            in_l = [0.0] * n_silence + [1.0 * math.sin(2.0 * math.pi * 1000.0 * i / fs) for i in range(n_blast)]
            in_r = list(in_l)
            out_l, out_r = host.process_stereo_blocks(in_l, in_r)

            ceiling_lin = 10.0 ** (-1.0 / 20.0)
            for s in out_l + out_r:
                self.assertTrue(math.isfinite(s), "Non-finite output detected")
                self.assertLessEqual(
                    abs(s),
                    ceiling_lin + 1e-4,
                    f"Brickwall ceiling violated: |{s:.6f}| > {ceiling_lin:.6f}",
                )
        finally:
            host.close()

    def test_subbass_excursion_guard(self) -> None:
        fs = 48000.0
        n = 16000
        rumble = [0.5 * math.sin(2.0 * math.pi * 25.0 * i / fs) for i in range(n)]

        host_off = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        host_on = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            for h, bg in ((host_off, 0.0), (host_on, 1.0)):
                h.set_param(h.eff_ptr, 0, 0.0)   # 100%
                h.set_param(h.eff_ptr, 3, bg)    # BassGrd toggle
            out_off, _ = host_off.process_stereo_blocks(rumble, rumble)
            out_on, _ = host_on.process_stereo_blocks(rumble, rumble)

            rms_off = math.sqrt(sum(x * x for x in out_off[-4000:]) / 4000)
            rms_on = math.sqrt(sum(x * x for x in out_on[-4000:]) / 4000)
            atten_db = 20.0 * math.log10(max(rms_on, 1e-9) / max(rms_off, 1e-9))
            self.assertLess(atten_db, -12.0, f"Expected >12 dB sub-bass cut at 25 Hz, got {atten_db:.2f} dB")
        finally:
            host_off.close()
            host_on.close()

    def test_anti_harshness_eq_and_thermal_guard_and_double_path(self) -> None:
        fs = 48000.0
        # 1. Anti-harshness 3.4 kHz presence tame should gently reduce boosted 3.4 kHz glare
        n_eq = 9600
        sig_3k4 = [0.05 * math.sin(2.0 * math.pi * 3400.0 * i / fs) for i in range(n_eq)]
        h_raw = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        h_safe = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            for h, eq in ((h_raw, 0.0), (h_safe, 1.0)):
                h.set_param(h.eff_ptr, 0, 1.0)  # Boost 200%
                h.set_param(h.eff_ptr, 2, eq)   # SafeEQ toggle
            out_raw, _ = h_raw.process_stereo_blocks(sig_3k4, sig_3k4)
            out_safe, _ = h_safe.process_stereo_blocks(sig_3k4, sig_3k4)
            rms_raw = math.sqrt(sum(x * x for x in out_raw[-4000:]) / 4000)
            rms_safe = math.sqrt(sum(x * x for x in out_safe[-4000:]) / 4000)
            cut_db = 20.0 * math.log10(rms_safe / rms_raw)
            self.assertLess(cut_db, -1.2, f"Expected anti-harsh EQ dip around 3.3 kHz, got {cut_db:.2f} dB")
        finally:
            h_raw.close()
            h_safe.close()

        # 1b. Normal -16 dBFS media at 200% with Smart=1.0 should still receive strong boost (> +8 dB) without wobble
        h_med = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            h_med.set_param(h_med.eff_ptr, 0, 1.0)  # Boost 200%
            h_med.set_param(h_med.eff_ptr, 1, 1.0)  # Smart ON
            h_med.set_param(h_med.eff_ptr, 4, 0.8)  # -1.0 dBFS ceiling
            med_sig = [0.16 * math.sin(2.0 * math.pi * 1000.0 * i / fs) for i in range(4800)]
            out_med, _ = h_med.process_stereo_blocks(med_sig, med_sig)
            in_rms = math.sqrt(sum(x * x for x in med_sig[-2400:]) / 2400)
            out_rms = math.sqrt(sum(x * x for x in out_med[-2400:]) / 2400)
            lift_db = 20.0 * math.log10(out_rms / in_rms)
            self.assertGreater(lift_db, 8.0, f"Expected strong normal-media boost at 200%, got {lift_db:.2f} dB")
        finally:
            h_med.close()

        # 2. Thermal long-term guard + NaN/Inf resilience + processDoubleReplacing
        h_therm = VstTestHarness(self.DLL_PATH, sample_rate=fs)
        try:
            h_therm.set_param(h_therm.eff_ptr, 0, 1.0)  # Boost 200%
            h_therm.set_param(h_therm.eff_ptr, 1, 0.0)  # Disable Smart AGC to stress sustained square blast
            h_therm.set_param(h_therm.eff_ptr, 4, 1.0)  # -0.5 dBFS max ceiling
            block_n = 2048
            early_rms = None
            last_rms = None
            # Sample baseline right after gain glide settles (~0.25s) vs after sustained blast (~4.5s)
            total_blocks = int(4.5 * fs / block_n)
            for blk in range(total_blocks):
                wave = [0.95 * math.sin(2.0 * math.pi * 440.0 * (blk * block_n + i) / fs) for i in range(block_n)]
                if blk == 10:
                    wave[0] = float("nan")
                    wave[1] = float("inf")
                out_l, _ = h_therm.process_stereo_blocks(wave, wave, block_size=block_n)
                self.assertTrue(all(math.isfinite(x) for x in out_l))
                self.assertTrue(all(abs(x) <= 0.946 for x in out_l))
                cur_rms = math.sqrt(sum(x * x for x in out_l) / len(out_l))
                if blk == 4:
                    early_rms = cur_rms
                last_rms = cur_rms
            self.assertIsNotNone(early_rms)
            self.assertIsNotNone(last_rms)
            self.assertLess(last_rms, early_rms * 0.85, "Expected thermal guard to ease sustained full-scale RMS")

            # Verify processDoubleReplacing works cleanly too
            m = 256
            in_d = (ctypes.c_double * m)(*[0.1 * math.sin(2.0 * math.pi * 1000.0 * i / fs) for i in range(m)])
            out_dl = (ctypes.c_double * m)()
            out_dr = (ctypes.c_double * m)()
            in_ptrs = (ctypes.POINTER(ctypes.c_double) * 2)(in_d, in_d)
            out_ptrs = (ctypes.POINTER(ctypes.c_double) * 2)(out_dl, out_dr)
            h_therm.proc_double(h_therm.eff_ptr, in_ptrs, out_ptrs, m)
            self.assertTrue(any(abs(out_dl[i]) > 0.0 for i in range(m)))
            self.assertTrue(all(math.isfinite(out_dl[i]) and abs(out_dl[i]) <= 0.946 for i in range(m)))
        finally:
            h_therm.close()

    def test_live_core_audio_endpoint_query(self) -> None:
        engine = UltraBoostEngine()
        win_pct, muted, status = engine.refresh_status()
        self.assertGreaterEqual(win_pct, 0)
        self.assertLessEqual(win_pct, 100)
        self.assertIsInstance(muted, bool)
        self.assertTrue(len(status.device_name) > 0)


if __name__ == "__main__":
    unittest.main()
