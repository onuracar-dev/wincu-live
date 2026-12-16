# wincu-live

**Open-source, low-latency Windows 11 live voice + vision computer-use engine** — inspired by OpenAI Skydive, built for real Windows desktops using **DXGI Desktop Duplication**, **raw Win32 `SendInput`**, **bidirectional Gemini Live audio/video**, a **local Vulkan `Holo-3.1-0.8B` visual sniper**, and a **closed-loop multi-step vision verifier**.

> **Zero hype, real logs only:** Every millisecond number below comes directly from actual runs on a single Windows 11 PC (1920×1080, AMD Radeon RX 6700 XT 12 GB, Vulkan `llama.cpp`) — including honest limitations at the bottom.
>
> Türkçe kurulum ve kısayol kılavuzu için: [KULLANIM_KILAVUZU.md](KULLANIM_KILAVUZU.md)

<p align="center">
  <img src="assets/dock_preview.png" alt="wincu-live floating obsidian glass dock" width="820" />
</p>

---

## Architecture: Conditional 3-Layer Hybrid (Zero-Overhead Fast Path)

Instead of forcing every click through a slow chain of models, `wincu-live` routes each request to the fastest layer that can reliably finish it:

```mermaid
flowchart LR
    U["User Voice (16 kHz WASAPI)<br/>+ Live DXGI Video (2 FPS)"] --> L1["Layer 1: Gemini Live<br/>(gemini-4-live WebSocket)<br/>~350-550 ms voice-to-action"]

    L1 -->|"~75% simple OS cmds (+0 ms)<br/>open_app / close_window / hotkeys"| OS["Raw Win32 SendInput + OS<br/>1.7 - 55 ms"]

    L1 -->|"Precise small button<br/>smart_click(target)"| L2["Layer 2: 3-Tier Sniper<br/>1) UIA/CDP (~20 ms, 0 px)<br/>2) Local Holo-3.1-0.8B (~440 ms, 6 px)<br/>3) Cloud Haiku fallback (~1.0 s, 1 px)"]
    L2 --> OS

    L1 -->|"2-15 step workflows & pro apps<br/>run_task(goal)"| L3["Layer 3: Closed-Loop Verifier<br/>claude-haiku-5-5 / gpt-6-luna<br/>~0.8-1.4 s/turn · 1.0 px · checks every frame"]
    L3 --> OS
```

### Why this split works
1. **Layer 1 — Real-Time Voice & Reflex (`gemini-4-live`):** Streams raw 16 kHz WASAPI PCM audio (zero Whisper STT latency!) and continuous 2.0 FPS DXGI desktop frames (`960×540`) over a persistent WebSocket with voice barge-in and Turkish/English support. Simple OS actions (`open_app`, `open_url`, `close_window`, `press_key`, `hotkey`, `scroll`) execute directly with **+0 ms** extra model hops.
2. **Layer 2 — Local GPU Visual Sniper (`smart_click`):** Real-time audio/video models have coarse coordinate grounding (~50–200 px drift on small buttons). When `smart_click(target)` is called:
   - **Tier 1 (Win32 UIA / Chrome CDP):** Deterministic `0.0 px` hit in `~15–40 ms` (skips slow UIA on OpenGL/GPU apps like Blender and browsers without CDP).
   - **Tier 2 (Local Vulkan `Holo-3.1-0.8B Q8_0`):** Stays warm in the background on your GPU (`~1 GB VRAM`, `ctx=2048`), locates buttons at `1024×576` in **`~440–462 ms`** with **`~6 px`** measured error (or `1280×720` `high_res=True` at `5.1 px`).
   - **Tier 3 (Cloud Fallback):** Falls back to `claude-haiku-5-5` (`1.0 px`) only if the local Vulkan server is offline or still booting.
3. **Layer 3 — Closed-Loop Multi-Step Executor (`run_task`):** Real-time voice models lose track on 3–10 step chains or complex apps (e.g. YouTube Music timestamp seeking, Blender scene edits). `run_task` runs asynchronously without blocking the Gemini Live WebSocket keepalive, takes a fresh DXGI frame after **every single turn**, verifies visual state before declaring `done`, and stops immediately on `2× Esc`, physical mouse takeover, or spoken `"dur / stop"`.

---

## Real Measured Benchmarks (No Cherry-Picked Estimates)

Measured on **Windows 11 · 1920×1080 · AMD Radeon RX 6700 XT (12 GB VRAM, Vulkan `llama.cpp b13355`) · Bluetooth Headset (WASAPI 16 kHz)**.

### 1. Capture, UIA & Raw Win32 Input (`turbo.cmd probe` & live session logs)

| Subsystem | Measured Latency | Notes |
| :--- | :---: | :--- |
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
| **`gemini-4-live` WebSocket** (20-tool handshake) | `960×540` @ 2 FPS | `622.8 ms` connect · **`~350–550 ms`** voice-to-OS-tool | Coarse (~50–200 px) | `0 GB` |
| **Local `Holo-3.1-0.8B Q8_0`** (RX 6700 XT Vulkan sniper) | `1024×576` | **`440 – 462 ms`** warm (`681 ms` 1st cold frame) | **`6.1 – 6.4 px`** | `~1.1 GB` |
| **Local `Holo-3.1-0.8B Q8_0`** (`high_res=True`) | `1280×720` | **`681 ms`** | **`5.1 px`** | `~1.1 GB` |
| **Local `Holo-3.1-4B Q4_K_M`** (RX 6700 XT Vulkan offline) | `640×360` / `1280×720` | `551 ms` / `1,985 ms` (`74–77 tok/s` decode) | `10.2 px` / `3.6 px` | `~3.8 GB` |
| **Cloud `claude-haiku-5-5`** (`reasoning_effort="none"`) | `960×540` | **`~710 – 1,420 ms`** / verified turn | **`1.0 px`** | `0 GB` |
| **Cloud `gpt-6-luna`** (fallback verifier) | `800×450` | **`~989 – 1,076 ms`** / turn | **`1.0 – 1.4 px`** | `0 GB` |

### 3. Honest Comparison vs OpenAI Skydive

| Dimension | OpenAI Skydive (Dec 2026) | `wincu-live` (This Repo) |
| :--- | :--- | :--- |
| **Platform** | macOS only | **Windows 11** (AMD / NVIDIA / Intel via Vulkan) |
| **Architecture** | Single unified proprietary model (`GPT-6.1 Terra`) over WebRTC | Open 3-layer hybrid (`Gemini Live` + local `0.8B` Vulkan + `Haiku/Luna` verifier) |
| **Simple Desktop Latency** | `~180 ms` (Fastest) / `~265 ms` (Default) | **`~350–550 ms`** fast path · **`+440 ms`** local sniper |
| **Multi-Step Pro-App Speed** | Unified high-FPS control | `~0.8–1.4 s` per visually verified turn |
| **Cost & Openness** | Closed, ChatGPT Pro tier | **MIT Open Source**, BYO API keys + optional 100% local offline modes (`0.8B` / `4B`) |

---

## Quick Start (Windows 11)

### 1. Clone & Install Python Dependencies

```powershell
git clone https://github.com/onuracar-dev/wincu-live.git
cd wincu-live
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Download Local Vulkan Runtime + `Holo-3.1-0.8B` Sniper (~1.1 GB)

```powershell
.\.venv\Scripts\python.exe setup_models.py
# Optional: also download Holo-3.1-4B (~3.3 GB) for offline local mode:
# .\.venv\Scripts\python.exe setup_models.py --with-4b
```

### 3. Configure Local API Keys (Gitignored in `.cu_state/`)

- **`.cu_state/gemini.env`** — Required for `G-LIVE` live voice + 2 FPS video mode:
  ```env
  GEMINI_API_KEY=your_google_ai_studio_key
  ```
- **`.cu_state/opencode.env`** — Optional (recommended) for `run_task` closed-loop multi-step execution & `HAIKU` / `LUNA` modes (works with any OpenAI-compatible vision endpoint):
  ```env
  OPENCODE_API_KEY=your_api_key
  OPENCODE_BASE_URL=https://opencode.ai/zen/go/v1
  OPENCODE_MODEL=claude-haiku-5-5
  ```

### 4. Launch the Floating Dock

```powershell
.\skydive.cmd
```

Switch modes live from the hover dock: **`G-LIVE` → `HAIKU` → `LUNA` → `0.8B` → `4B`**.

---

## Controls & Safety Boundaries

| Control / Safety Mechanism | Behavior |
| :--- | :--- |
| `Ctrl + Space` / click dots | Toggle live microphone (or PTT utterance in non-live modes) |
| `Ctrl + Shift + Space` / `✎` | Open inline frosted command drawer (supports chained 2–10 step instructions) |
| `2× Esc` | Instant emergency stop (cancels active `run_task` & flushes voice) |
| **Physical Mouse Takeover** | Moving your real mouse `>55 px` immediately aborts active automation |
| **Corner Failsafe `(0, 0)`** | Moving cursor to top-left corner blocks all Win32 input |
| **UAC / UIPI Respect** | Never bypasses Windows Secure Desktop or elevated Admin windows (`SECURE_DESKTOP_OR_UAC`, `TARGET_ELEVATED_UIPI`) |
| **Protected Windows** | `close_window` refuses to kill `wincu-live` itself, its console, `explorer.exe`, `llama-server.exe`, or `Antigravity` (unless explicitly named) |
| `LIVE / DRY` toggle | `DRY` draws emerald/amber click-through target rings on screen without sending real clicks |

---

## Benchmarks & Tests

```powershell
# Measure DXGI capture ms, RAM JPEG encode ms, and UIA cache ms on your own PC:
.\turbo.cmd probe

# Run all 16 unit tests (DXGI diff, DSL/JSON parser, VK mapping, UIA matcher, Live tool schema, WinCU core):
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Run local GPU resolution & grounding accuracy benchmark (requires --with-4b):
.\.venv\Scripts\python.exe bench_holo.py
```

---

## Honest Known Limitations (Where It Still Struggles)

Being transparent so contributors know exactly where to push this next:

1. **Not built for real-time 3D action games (Minecraft PvP, FPS, LoL):** Desktop turn-based verification runs at `~0.7–1.2 turns/sec` and lacks continuous parallel motor policies (`mouse_hold` + simultaneous `WASD` + `relative_move` at 10–20 Hz). Playing fast 3D games requires a dedicated local fine-tuned game reflex model, not a cloud desktop verifier.
2. **Dense custom OpenGL / non-UIA menus (Blender, Unreal, CAD):** `F3` operator search with layout-aware Win32 VK typing + 150 ms pre-Enter settle works much better than fragile hover submenus, but complex multi-object 3D viewport manipulation still occasionally takes extra verification turns.
3. **Browser DOM fast-path (`CDP`) is opt-in:** Without launching Chrome with `--remote-debugging-port=9222`, browser clicks route through the local `0.8B` visual sniper (`~440 ms`) instead of `~15 ms` direct DOM clicks.
4. **Bluetooth SCO echo on turn 1:** On Bluetooth headsets (HFP/SCO), loud speaker playback can occasionally trigger voice barge-in; use the dock's `SPK / MUTE` pill if you prefer silent visual feedback.
5. **Cloud API dependency for `G-LIVE` & `run_task`:** Fully offline `0.8B` / `4B` modes are included, but their out-of-the-box multi-step reasoning is significantly weaker than `Haiku` / `Luna` until fine-tuned.

---

## Roadmap & Ideas for Contributors

- **Fine-tuning local `Holo-3.1-0.8B` & `4B` (QLoRA):** Record successful `smart_click` + `run_task` trajectories (`.cu_state/dataset/`) to train a `~2–3 px` local sniper and a `~550 ms/turn` local multi-step planner (distilling `Haiku` → local `4B`).
- **Auto-attached Chrome CDP helper** for sub-20 ms zero-pixel browser control.
- **Persistent task state & checkpointing** for 20+ step desktop workflows.
- **Standalone PyInstaller / Windows tray installer.**

---

## License

MIT License — see [LICENSE](LICENSE). Built on top of the `wincu` Win32/DXGI/MCP core (`mcp_server.py` + `cu.cmd` CLI remain included and intact).
