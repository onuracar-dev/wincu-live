# wincu-live — Türkçe Hızlı Kullanım Kılavuzu

`wincu-live`, Windows 11 için geliştirilmiş **canlı ses + DXGI video + lokal GPU görsel sniper + kapalı-döngü çok adımlı yürütücü** içeren açık kaynak masaüstü computer-use motorudur.

## 1. Hızlı Kurulum

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe setup_models.py
```

- `setup_models.py` otomatik olarak:
  - `runtime/llama-vulkan/llama-server.exe` (AMD / NVIDIA / Intel Vulkan GPU destekli)
  - `models/Holo-3.1-0.8B/` (~1.1 GB lokal görsel sniper, ~440 ms)
  - `.cu_state/gemini.env` ve `.cu_state/opencode.env` şablonlarını kurar.
- Çevrimdışı lokal 4B modu da istersen: `.\.venv\Scripts\python.exe setup_models.py --with-4b`

## 2. API Anahtarları (Lokal, Git'e Gitmez)

1. `.cu_state/gemini.env` içine Google AI Studio `GEMINI_API_KEY` değerini yapıştır (canlı 16 kHz ses + 2 FPS video refleks katmanı).
2. Çok adımlı kapalı-döngü görevler (`run_task`) için `.cu_state/opencode.env` içine OpenAI-uyumlu vision API anahtarını ekle (`claude-haiku-5-5` / `gpt-6-luna` veya kendi endpoint'in).

## 3. Çalıştırma & Kısayollar

```powershell
.\skydive.cmd
```

| Kısayol / Kontrol | İşlev |
| :--- | :--- |
| `Ctrl+Space` veya noktalara tık | Mikrofonu aç / kapat |
| `Ctrl+Shift+Space` veya `✎` | Yazılı komut çubuğunu aç (tek seferde 2–10 adım verebilirsin) |
| `2× Esc` veya fareyi oynatma | Anında acil durdurma (ajan kontrolü bırakır) |
| İmleç `(0, 0)` sol-üst köşe | Donanım failsafe iptali |
| Dock üstü `G-LIVE / HAIKU / LUNA / 0.8B / 4B` | Modlar arasında canlı geçiş |
| `SPK / MUTE` | Sesli yanıtı aç / sustur |
| `LIVE / DRY` | Gerçek kontrol ↔ sadece hedef halkası önizleme |

## 4. Donanım & Gecikme Ölçümü (Kendi PC'nde)

```powershell
.\turbo.cmd probe
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
