# wincu-live

[![Platform: Windows 11](https://img.shields.io/badge/platform-Windows%2011-0078D4?logo=windows11&logoColor=white)](#quick-start-zero-key-demo-in-60-seconds)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](#quick-start-zero-key-demo-in-60-seconds)
[![Unit Tests: 21 passing](https://img.shields.io/badge/tests-21%20passing-18C98C)](#benchmarks--tests)
[![License: MIT](https://img.shields.io/badge/license-MIT-18C98C)](LICENSE)

**Windows 11-native, open-source, low-latency live voice + vision computer-use engine** — built for real Windows desktops with **DXGI Desktop Duplication**, **raw Win32 `SendInput`**, a **0-API instant command fast-path (`<15 ms`)**, **bidirectional Gemini Live audio/video** (with `SlidingWindow` context compression, `SessionResumption`, and change-gated video streaming), a **local Vulkan `Holo-3.1-0.8B` GPU visual sniper (`~440 ms`)**, **Guide Mode visual coaching**, **Windows DPAPI encrypted keys**, **pre-JPEG password-manager blackout**, and **Universal BYOM across 8+ providers**.

> **Zero hype, real logs only:** Every millisecond number below comes directly from actual runs on a single Windows 11 PC (1920×1080, AMD Radeon RX 6700 XT 12 GB, Vulkan `llama.cpp`) — including honest limitations at the bottom.
>
> Türkçe kurulum, ayarlar ve kısayol kılavuzu için: [KULLANIM_KILAVUZU.md](KULLANIM_KILAVUZU.md)

<p align="center">
  <img src="assets/dock_preview.png" alt="wincu-live v2.0 floating obsidian glass dock states" width="860" />
</p>

<p align="center">
  <img src="assets/guide_preview.png" alt="wincu-live v2.0 Guide Mode visual ink, Virtual AI Cursor, and DPAPI BYOM Settings" width="860" />
</p>

---

## What's New in v2.0

Built after auditing every major Dec 2026 open-source Skydive alternative (`freefall`, `MiniSkydive`, `ZeroDrag`, `OpenSkydive`, `StarDive`) to close every Windows usability, privacy, safety, and multi-provider gap:

- **Layer 0 — Zero-API Instant Commands (`<15 ms`, `$0` cost):** Bilingual **Turkish + English** deterministic grammar (`scroll`, `"biraz daha / again"`, volume/media VKs, browser tabs/zoom, YouTube/Google searches, minimize/maximize/snap/close, copy/paste/undo/save) runs locally in `<15 ms` with zero model calls — while automatically routing chained multi-step instructions (`"ve"`, `"sonra"`, `"and"`, `"then"`) to the AI planner.
- **3 Operating Modes (`DRIVE` / `GUIDE` / `DRY`):** Switch live on the dock between full desktop control (`DRIVE`), **non-destructive visual coaching (`GUIDE` — draws glowing arrows, pulsing circles, and callouts without sending a single real click)**, and `DRY` target previews.
- **Gliding Virtual AI Cursor (`↖ AI`) & `WDA_EXCLUDEFROMCAPTURE`:** See where the agent is moving in real time while the floating dock and overlay stay **100% invisible to AI screenshots and screen sharing**.
- **Pre-JPEG Privacy Blackout + Private Single-App Mode:** Password managers (`1Password`, `Bitwarden`, `KeePass`, `Windows Security`, `LastPass`) and your custom excluded apps are blacked out to `#000000` in RAM **before JPEG encoding** (`<2 ms`). Or lock vision to a single app (`private_app`) and mask the rest of the desktop black.
- **Windows DPAPI Encrypted Key Vault + In-App Settings (`⚙`):** Click `⚙` on the dock to configure providers, modes, privacy rules, and per-app notes — keys are encrypted with native Win32 `CryptProtectData` (never stored in plaintext or logged; automatic secret scrubbing on logs & telemetry).
- **4-Tier Risk Gate + Inline Dock Confirmation:** `SAFE / AUTO / TURBO` safety profiles classify actions into 4 risk tiers (`READ`, `NORMAL`, `CAUTION`, `CRITICAL`) and pop an inline thread-safe **`✓ İzin Ver (15s) / ✕ İptal`** confirmation bar right inside the dock (fail-closed on timeout).
- **Universal BYOM (8+ Providers + Local):** Use **Google Gemini** (`gemini-3.1-flash-lite` / `G-LIVE`), **OpenCode Go** (`claude-haiku-5-5` / `gpt-6-luna`), **OpenAI**, **Anthropic** (native `/v1/messages`), **OpenRouter**, **DeepSeek**, **Ollama**, **LM Studio**, or any OpenAI-compatible endpoint.
- **Long-Session Live Stability:** Gemini Live now enables **`ContextWindowCompression` (`SlidingWindow`)**, **`SessionResumption`** (reuses handle across reconnects), and **change-gated DXGI video streaming** (skips idle duplicate frames with a 4 s heartbeat).
- **Zero-Key `--demo`, `doctor`, Six-Clock `replay`, Scoped Per-App Notes & Saved Routines:** Try the full dock + Guide overlay + 0-API commands immediately with `skydive.cmd --demo`, diagnose hardware/keys with `turbo.cmd doctor [--ping]`, inspect p50/p95 six-clock latency with `turbo.cmd replay`, and attach app-specific rules injected **only** when that window is active.

---

## Architecture: 4-Layer Conditional Hybrid (Fastest Reliable Path)

```mermaid
flowchart LR
    U["Voice (16 kHz WASAPI)<br/>or Text / Routine"] --> L0["Layer 0: 0-API Instant Grammar<br/>TR + EN deterministic commands<br/>~1 - 15 ms · $0 cost"]
    L0 -->|"Simple OS / browser / scroll / media"| GATE["4-Tier Risk Gate<br/>DRIVE / GUIDE / DRY<br/>+ Inline Confirmation"]
    GATE --> OS["Raw Win32 SendInput + OS<br/>1.7 - 55 ms"]

    L0 -->|"Conversational / multi-step / visual"| PG["Pre-JPEG Privacy Guard (<2 ms)<br/>Password Blackout (#000000)<br/>+ WDA_EXCLUDEFROMCAPTURE"]
    PG --> L1["Layer 1: Gemini Live WebSocket<br/>SlidingWindow + SessionResumption<br/>Change-Gated DXGI · 23 Tools"]

    L1 -->|"Direct OS tool / Guide ink"| GATE
    L1 -->|"Precise small button<br/>smart_click(target)"| L2["Layer 2: 3-Tier Visual Sniper<br/>1) UIA/CDP (~20 ms, 0 px)<br/>2) Local Vulkan 0.8B (~440 ms, 6 px)<br/>3) BYOM Vision fallback (~0.8-1.0 s, 1 px)"]
    L2 --> GATE

    L1 -->|"2-15 step workflows & pro apps<br/>run_task(goal) + Scoped App Notes"| L3["Layer 3: Universal BYOM Verifier<br/>Gemini / Haiku / OpenAI / Anthropic /<br/>OpenRouter / Ollama / LM Studio"]
    L3 --> GATE
```

---

## Honest Comparison vs Dec 2026 Ecosystem

| Feature | OpenAI Skydive | Freefall (macOS-first) | MiniSkydive | ZeroDrag | **`wincu-live v2.0`** |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Native Windows 11 Engine** | No (macOS) | Preview | No (macOS) | Yes | **Yes (DXGI + Raw `SendInput` + Per-Monitor v2 DPI)** |
| **0-API Instant Commands** | — | Yes (~23 ms) | No | Yes | **Yes — Bilingual TR + EN (`<15 ms`)** |
| **Live Full-Duplex Voice + Video** | Yes (WebRTC) | Local STT | Yes (Gemini Live) | Local STT | **Yes (Gemini Live + `SlidingWindow` + `SessionResumption` + Change-Gated DXGI)** |
| **Local GPU Visual Sniper** | Proprietary | No | No | No | **Yes — Vulkan `Holo-3.1-0.8B` (`~440 ms`, AMD/NVIDIA/Intel)** |
| **Guide Mode (Visual Arrows / No Clicks)** | No | Yes | No | No | **Yes (`DRIVE` / `GUIDE` / `DRY` + `↖ AI` Virtual Cursor)** |
| **Pre-JPEG Password Blackout + Hidden HUD** | Cloud | macOS mask | No | Yes | **Yes (`#000000` RAM redaction + Private App + `WDA_EXCLUDEFROMCAPTURE`)** |
| **Encrypted Local Key Vault + In-App UI** | Managed | Local | `.env` | DPAPI | **Yes (Win32 DPAPI `CryptProtectData` + Dark Obsidian `⚙` Settings)** |
| **4-Tier Risk Gate + Inline Confirm** | Basic | Basic | No | Basic | **Yes (`SAFE / AUTO / TURBO` + Fail-Closed 15s Dock Bar)** |
| **Universal BYOM + Zero-Key `--demo`** | Closed | Yes | Gemini only | Multi | **Yes (8+ Cloud/Local Providers + `--demo` + `doctor` + `replay`)** |
| **MCP Server Built-In** | No | No | No | No | **Yes (`mcp_server.py` — 6 thin WinCU + Turbo tools)** |

---

## Real Measured Benchmarks (No Cherry-Picked Estimates)

Measured on **Windows 11 · 1920×1080 · AMD Radeon RX 6700 XT (12 GB VRAM, Vulkan `llama.cpp b13355`) · Bluetooth Headset (WASAPI 16 kHz)**.

### 1. Capture, Privacy Guard, UIA & Raw Win32 Input (`turbo.cmd probe` & live session logs)

| Subsystem | Measured Latency | Notes |
| :--- | :---: | :--- |
| **Layer 0: 0-API Instant Command** (`scroll`, `open youtube`, `mute`) | **`< 15 ms`** (`0.01 ms` match + Win32) | Zero LLM calls, `$0` token cost, TR + EN grammar |
| **Pre-JPEG Privacy Blackout** (`redact_frame`, 1920×1080) | **`< 2 ms`** | Blacks out password managers / excluded apps in RAM before JPEG |
| **DXGI Desktop Duplication** (`1920×1080`) | **`11.2 – 19.3 ms`** median | Pure `ctypes` COM `IDXGIOutputDuplication` + hardware `GetFrameDirtyRects` |
| **In-RAM JPEG Encode** (`960×540` / `1280×720`) | **`11.1 ms`** / **`13.7 ms`** | 37–49 KB (`960×540`) · 64–84 KB (`1280×720`), zero disk writes |
| **Shallow UIA Snapshot** (cold / cached) | `79.6 ms` / **`0.24 ms`** | TTL-cached shallow tree with visual-only process skip |
| `close_window` (`WM_CLOSE` / `force=True` `TerminateProcess`) | **`1.7 – 2.7 ms`** | Tested live on Chrome & Blender unsaved dialogs |
| `press_key` (single tap / `count=4`) | **`16.2 ms`** / `153.7 ms` | Hardware scancodes + VK-only media keys (`0xAD..0xB3`) |
| `open_app` / `open_url` | **`25.5 – 86.7 ms`** | Fuzzy Program Files + `.lnk` launcher (`Blender 5.3`, Chrome, VS Code) |
| `click` (`SendInput` Win11-safe timing) | **`39.0 – 48.6 ms`** | `MOVE → 12 ms → DOWN → 16 ms → UP` (prevents Win11 XAML/Chrome drops) |
| `hotkey` (`Ctrl+L`, `Shift+A`, `Alt+F4`) | **`34.7 – 54.9 ms`** | Reliable modifier hold + reverse release |

### 2. Model Inference & End-to-End Speed (Cold New Frames — Zero KV Image Cache Cheats)

| Component / Mode | Resolution | Measured Latency | Grounding Error | VRAM |
| :--- | :---: | :---: | :---: | :---: |
| **`gemini-4-live` WebSocket** (23-tool handshake) | `960×540` @ 2 FPS (change-gated) | `622.8 ms` connect · **`~350–550 ms`** voice-to-OS-tool | Coarse (~50–200 px) | `0 GB` |
| **Local `Holo-3.1-0.8B Q8_0`** (RX 6700 XT Vulkan sniper) | `1024×576` | **`440 – 462 ms`** warm (`681 ms` 1st cold frame) | **`6.1 – 6.4 px`** | `~1.1 GB` |
| **Local `Holo-3.1-0.8B Q8_0`** (`high_res=True`) | `1280×720` | **`681 ms`** | **`5.1 px`** | `~1.1 GB` |
| **Local `Holo-3.1-4B Q4_K_M`** (RX 6700 XT Vulkan offline) | `640×360` / `1280×720` | `551 ms` / `1,985 ms` (`74–77 tok/s` decode) | `10.2 px` / `3.6 px` | `~3.8 GB` |
| **Cloud `claude-haiku-5-5`** (`reasoning_effort="none"`) | `960×540` | **`~710 – 1,420 ms`** / verified turn | **`1.0 px`** | `0 GB` |
| **Cloud `gpt-6-luna`** (fallback verifier) | `800×450` | **`~989 – 1,076 ms`** / turn | **`1.0 – 1.4 px`** | `0 GB` |

---

## Quick Start (Zero-Key Demo in 60 Seconds)

### 1. Clone & Install

```powershell
git clone https://github.com/onuracar-dev/wincu-live.git
cd wincu-live
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Try Immediately — Zero API Keys Required!

```powershell
# Launch in Zero-Key Demo Mode (0-API instant commands + Guide overlay showcase + Settings ⚙)
.\skydive.cmd --demo
```

Click the dots (or type `demo` in `Ctrl+Shift+Space`) to watch the **Guide Mode** arrows/circles, try instant TR/EN commands (`aşağı kaydır`, `open youtube`, `sesi kapat`), or click **`⚙`** on the dock to paste any API key into the **Windows DPAPI encrypted vault**.

### 3. Add Your Own Model (In-App `⚙` Settings or CLI)

- **Recommended fast setup:** Paste a free-tier **Google AI Studio (`GEMINI_API_KEY`)** in **`⚙ → Modeller & Key`** — powers both **`G-LIVE`** (live voice + 2 FPS video) AND **`BYOM` (`gemini-3.1-flash-lite`)** out of the box.
- **Any other provider:** Pick `OpenCode Go`, `OpenAI`, `Anthropic`, `OpenRouter`, `DeepSeek`, `Ollama`, `LM Studio`, or `Custom` in `⚙` (or keep legacy `.cu_state/gemini.env` & `.cu_state/opencode.env` — fully backward-compatible).
- **Optional Local GPU Sniper (`~440 ms`, AMD/NVIDIA/Intel Vulkan, `~1.1 GB`):**
  ```powershell
  .\.venv\Scripts\python.exe setup_models.py
  # Optional offline 4B mode (~3.3 GB):
  # .\.venv\Scripts\python.exe setup_models.py --with-4b
  ```

### 4. Ready-Made Launch Presets & Diagnostics

```powershell
.\skydive.cmd --preset hybrid       # Gemini Live + local RX/Vulkan 0.8B sniper (~440ms) + Gemini Vision run_task
.\skydive.cmd --preset live         # Cloud-only Gemini Live (0 GB VRAM)
.\skydive.cmd --preset fast         # Gemini Flash direct multi-step visual agent (text/PTT)
.\skydive.cmd --preset guide        # Visual-coaching Guide mode (glowing arrows/circles, 0 real clicks)
.\skydive.cmd --preset local        # 100% local offline Holo-3.1-0.8B (0 API, 0 internet)
.\turbo.cmd doctor --ping           # Verify DXGI, WASAPI mic, local 0.8B, Ollama/CDP & live API ping
.\turbo.cmd replay --limit 20       # Six-clock latency table (capture / redact / infer / safety / dispatch / total + p50/p95)
.\turbo.cmd notes add Blender "Use F3 search for operators; confirm with Delete"
.\turbo.cmd instant "aşağı kaydır"  # Test 0-API instant grammar directly from CLI
```

---

## Controls, Modes & Safety Boundaries

| Control / Safety Mechanism | Behavior |
| :--- | :--- |
| `Ctrl + Space` / click dots | Toggle live microphone (or PTT utterance in non-live modes) |
| `Ctrl + Shift + Space` / `✎` | Open inline frosted command drawer (0-API instant commands, saved routines, or 2–10 step chains) |
| `DRIVE / GUIDE / DRY` badge | Cycle live between real input, non-destructive Guide visual ink, and Dry-Run preview |
| `⚙` button | Open Obsidian Settings (DPAPI encrypted keys, BYOM provider, Privacy blackout, Private App, Per-App Notes) |
| `2× Esc` | Instant emergency stop (cancels active `run_task` & flushes voice) |
| **Physical Mouse Takeover** | Moving your real mouse `>55 px` immediately aborts active automation |
| **Corner Failsafe `(0, 0)`** | Moving cursor to top-left corner blocks all Win32 input |
| **4-Tier Risk Gate** | `SAFE / AUTO / TURBO` — pauses on risky actions (e.g., `force_close`, `Alt+F4`, `rm -rf`, payments/send) for 15s fail-closed inline approval |
| **Pre-JPEG Password Blackout** | Masks `1Password`, `Bitwarden`, `KeePass`, `Windows Security`, and custom excluded apps to `#000000` before JPEG encode |
| **`WDA_EXCLUDEFROMCAPTURE`** | Dock & overlay are invisible to DXGI/BitBlt captures and screen-sharing apps |
| **UAC / UIPI Respect** | Never bypasses Windows Secure Desktop or elevated Admin windows (`SECURE_DESKTOP_OR_UAC`, `TARGET_ELEVATED_UIPI`) |

---

## Benchmarks & Tests

```powershell
# Measure DXGI capture ms, RAM JPEG encode ms, and UIA cache ms on your own PC:
.\turbo.cmd probe

# Run all 21 unit tests (DPAPI, Privacy blackout, TR+EN instant commands, SafetyGate, telemetry, BYOM, doctor, DXGI diff, Live 23-tool schema, WinCU core):
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Run local GPU resolution & grounding accuracy benchmark (requires --with-4b):
.\.venv\Scripts\python.exe bench_holo.py
```

---

## Honest Known Limitations (Where It Still Struggles)

Being transparent so contributors know exactly where to push this next:

1. **Not built for real-time 3D action games (Minecraft PvP, FPS, LoL):** Desktop turn-based verification runs at `~0.7–1.2 turns/sec` and lacks continuous parallel motor policies (`mouse_hold` + simultaneous `WASD` + `relative_move` at 10–20 Hz). Fast 3D games need a dedicated local fine-tuned game reflex model, not a cloud desktop verifier.
2. **Dense custom OpenGL / non-UIA menus (Blender, Unreal, CAD):** `F3` operator search with layout-aware Win32 VK typing + 150 ms pre-Enter settle + scoped Per-App Notes dramatically improves reliability, though complex multi-object 3D viewport manipulation still occasionally takes extra verification turns.
3. **Browser DOM fast-path (`CDP`) is opt-in:** Without launching Chrome with `--remote-debugging-port=9222`, browser clicks route through the local `0.8B` visual sniper (`~440 ms`) instead of `~15 ms` direct DOM clicks.
4. **Bluetooth SCO echo on turn 1:** On Bluetooth headsets (HFP/SCO), loud speaker playback can occasionally trigger voice barge-in; use the dock's `SPK / MUTE` pill if you prefer silent visual feedback.
5. **Offline `0.8B` / `4B` reasoning vs cloud BYOM:** Fully local `0.8B` / `4B` (or Ollama / LM Studio) modes work without internet, but out-of-the-box multi-step reasoning on small local models is weaker than cloud `Gemini` / `Claude` / `GPT` models until fine-tuned.

---

## Roadmap & Ideas for Contributors

- **Fine-tuning local `Holo-3.1-0.8B` & `4B` (QLoRA):** Record successful `smart_click` + `run_task` trajectories (`.cu_state/dataset/`) to train a `~2–3 px` local sniper and a `~550 ms/turn` local multi-step planner.
- **Auto-attached Chrome CDP helper** for sub-20 ms zero-pixel browser control.
- **Signed standalone Windows installer / tray binary** (`PyInstaller` / `Nuitka`).

---

## License

MIT License — see [LICENSE](LICENSE). Built on top of the `wincu` Win32/DXGI/MCP core (`mcp_server.py` + `cu.cmd` CLI remain included and intact).
