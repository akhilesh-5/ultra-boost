# Ultra Boost

System-wide **0% – 200%** Windows 10/11 volume booster and speaker-protection DSP controller, built to mirror **Ultra Dimmer**’s lightweight desktop ergonomics while adding VLC-style digital overdrive (**up to +18.06 dB**) with zero clipping distortion or speaker fatigue.

---

## Architecture & How It Works

### Why Naive Volume Boosters Crack or Damage Laptop Speakers
1. **Simple Software Pre-Amp Alone (`Preamp: +12 dB`)**:
   * Quiet dialogue gets louder, **but** any sudden explosion, kick drum, or already-loud YouTube video shoots past `0 dBFS` (`±1.0`). Windows’ mixer hard-clips those peaks into square waves, generating piercing odd-order harmonics (harshness) and high continuous thermal stress on tiny laptop voice coils.
2. **Windows Core Audio API Limit (`IAudioEndpointVolume`)**:
   * Native Windows system volume is clamped at `1.0` (`0.00 dB`). No pure user-mode API can push audio played by other apps above 100%.

### The Ultra Boost Solution: Core Audio (`0–100%`) + Custom Native C++ APO DSP (`101–200%`)

```text
[ All Apps: PotPlayer, Brave, Chrome, VLC, Spotify, Games ]
                         │
                         ▼
         0–100%: Windows Core Audio Endpoint (IAudioEndpointVolume)
                         │
                         ▼
  101–200%: Equalizer APO ─► ultra_boost_dsp.dll (64-bit C++ VST2 Engine)
       ├── 1. 10 Hz DC Blocker (eliminates voice-coil DC offset heating)
       ├── 2. 65 Hz Sub-Bass Excursion Guard (stops mechanical cone rattling)
       ├── 3. VLC-Style Cubic Boost (+18.06 dB) + Smart Dialogue AGC
       ├── 4. Psychoacoustic Anti-Harsh EQ (-2.5 dB @ 3.4 kHz + warm top)
       ├── 5. Soft Analog Saturation Knee + Thermal Long-Term RMS Guard
       └── 6. 3 ms Lookahead Brickwall Limiter (Ceiling: -1.0 dBFS, ZERO clipping)
```

* **True VLC-Style Range (`0% → 200%`)**: Uses VLC’s perceptual cubic amplification curve (`(pct / 100)³`, giving `+10.6 dB` at `150%` and `+18.06 dB` at `200%`) cleanly across **all** applications on Windows.
* **Speaker-Safe by Physics**: Every single output sample passes through a statically pre-allocated `O(1)` 3 ms lookahead brickwall limiter + `-1.0 dBFS` true-peak ceiling guard + sub-bass excursion filter + 2.5 s thermal RMS guard. Loud peaks **never** clip.
* **Smart Dialogue Boost**: Quiet speech and whispers receive full `+18 dB` elevation while already-loud music or action scenes automatically ease back cleanly instead of crushing dynamics.
* **Normal Desktop Window**: Per-Monitor DPI aware, `AppUserModelID`, `WS_EX_APPWINDOW` for clean Taskbar & `Alt+Tab` behavior, single-instance Win32 mutex, and **hardware `Fn` key sync**.

---

## Repository Structure

```text
ultra-boost/
├── native/
│   ├── vst2_abi.h              # Clean-room 64-bit VST 2.x ABI header
│   ├── ultra_boost_dsp.cpp     # Custom speaker-safe lookahead DSP VST2 plugin
│   ├── ultra_boost_dsp.dll     # Compiled statically linked x64 DSP plugin
│   └── build.ps1               # Reproducible MinGW-W64 g++ build script
├── src/
│   ├── audio_engine.py         # Core Audio COM wrapper & Equalizer APO bridge
│   └── ultra_boost.pyw         # DPI-aware Tkinter UI, DSP toggles, & hotkeys
├── assets/
│   ├── generate_icon.py        # Reproducible Pillow multi-size icon generator
│   └── ultra_boost.ico         # Custom speaker + protection badge icon
├── tests/
│   └── test_boost.py           # Math, COM prototype, and live DSP audio verification
├── setup_apo.ps1               # SHA-256 verified Equalizer APO setup + DSP deploy
├── install.ps1 / .bat          # Creates Desktop & Start Menu shortcuts (no Startup run)
├── uninstall.ps1 / .bat        # Stops app, cleans APO config, removes shortcuts
├── requirements.txt            # Zero runtime pip dependencies (Python 3.10+ stdlib)
└── LICENSE                     # MIT License
```

---

## Installation & One-Time System DSP Setup (Windows 10 / 11)

1. Double-click **`install.bat`** (or run in PowerShell):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
   Creates **Desktop** and **Start Menu** shortcuts for `Ultra Boost`.
   *Note: Ultra Boost is **not** added to Windows Startup—it runs only when launched.*
2. Enable system-wide **200% + Lookahead Limiter** across all apps (one-time elevated step):
   * Click **`Enable 200% Engine`** directly inside Ultra Boost, **OR** run:
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\setup_apo.ps1
     ```
   * This downloads official `EqualizerAPO-x64-1.4.2.exe` (verified against its exact SHA-256 hash), deploys `ultra_boost_dsp.dll` into `C:\Program Files\EqualizerAPO\VSTPlugins\`, opens **Device Selector** so you can check your active speakers (`Speakers (Realtek(R) Audio)`), and links `Include: ultra_boost.txt`.

---

## Controls & Global Hotkeys

*Designed not to collide with Ultra Dimmer (`Ctrl+Alt+Up/Down/D/0`).*

| Shortcut | Action |
| :--- | :--- |
| `Ctrl + Alt + =` (`+`) | Increase volume / boost by `10%` |
| `Ctrl + Alt + -` (`-`) | Decrease volume / boost by `10%` |
| `Ctrl + Alt + U` | Toggle window visibility (Show / Minimize) |
| `Ctrl + Alt + Backspace` | Reset immediately to `100% Normal` |
| `Up / Down / Esc` *(focused)* | Fine step (`±5%`) / Minimize to Taskbar |

Click **`Audio Devices...`** inside the app banner anytime to launch Equalizer APO’s Device Selector and enable/disable Ultra Boost for additional speakers or Bluetooth/wired headphones.

---

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
