# wincu-live v2.0 — Türkçe Hızlı Kullanım Kılavuzu

`wincu-live`, Windows 11 için geliştirilmiş **0-API anlık komut katmanı (`<15 ms`)**, **canlı ses + DXGI video**, **lokal Vulkan GPU görsel sniper (`~440 ms`)**, **Guide Modu (görsel ok/çember koçluğu)**, **DPAPI şifreli anahtar kasası** ve **8+ sağlayıcılı Universal BYOM** içeren açık kaynak masaüstü computer-use motorudur.

## 1. 60 Saniyede Sıfır-Key Demo Kurulumu

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# Hiç API anahtarı olmadan hemen dene (0-API komutlar + Guide önizleme + ⚙ Ayarlar):
.\skydive.cmd --demo
```

## 2. API Anahtarı Ekleme (Dosya Düzenlemeye Gerek Yok!)

Dock üzerindeki **`⚙` (Ayarlar)** butonuna tıkla:
- **Modeller & Key:** Gemini (`G-LIVE` + `gemini-3.1-flash-lite`), OpenCode Go (`claude-haiku-5-5` / `gpt-6-luna`), OpenAI, Anthropic, OpenRouter, DeepSeek, Ollama, LM Studio veya özel OpenAI-uyumlu endpoint seçip anahtarını yapıştır.
- Tüm anahtarlar **Windows DPAPI (`CryptProtectData`)** ile yalnızca senin Windows kullanıcı profiline şifrelenerek `.cu_state/secrets.dpapi.json` içinde saklanır (düz metin saklanmaz, loglara asla yazılmaz).
- *(İsteğe bağlı — eski `.cu_state/gemini.env` ve `.cu_state/opencode.env` dosyaları da hâlâ desteklenir.)*

## 3. İsteğe Bağlı Lokal Vulkan 0.8B Sniper Kurulumu (~1.1 GB)

RX 6700 XT / NVIDIA / Intel GPU'nda ~440 ms görsel hedefleme için:

```powershell
.\.venv\Scripts\python.exe setup_models.py
# Çevrimdışı lokal 4B modu da istersen:
# .\.venv\Scripts\python.exe setup_models.py --with-4b
```

## 4. Hazır Modlar, Kısayollar & Gizlilik

```powershell
.\skydive.cmd --preset hybrid  # Gemini Live + Lokal 0.8B GPU Sniper + Gemini Vision run_task (Önerilen)
.\skydive.cmd --preset live    # Sadece Bulut Gemini Live (0 GB VRAM)
.\skydive.cmd --preset fast    # Gemini Flash direkt görsel planlayıcı (Yazı / PTT)
.\skydive.cmd --preset guide   # Tıklamadan sadece ok/çember gösteren Guide modu
.\skydive.cmd --preset local   # %100 Lokal RX 6700 XT 0.8B (İnternetsiz / 0 API)
```

| Kısayol / Kontrol | İşlev |
| :--- | :--- |
| `Ctrl+Space` veya noktalara tık | Mikrofonu aç / kapat (DEMO modunda Guide önizlemesini tetikler) |
| `Ctrl+Shift+Space` veya `✎` | Yazılı komut çubuğu (`aşağı kaydır`, `youtube aç`, kayıtlı rutinler veya 2–10 adımlık görevler) |
| `DRIVE / GUIDE / DRY` | **DRIVE** (gerçek kontrol) → **GUIDE** (sadece ok/çember, 0 tık) → **DRY** (önizleme) |
| `⚙` | Ayarlar: BYOM sağlayıcılar, DPAPI anahtarlar, Şifre karartma, Private Tek Uygulama, Uygulama Notları |
| `2× Esc` veya fareyi oynatma | Anında acil durdurma (ajan kontrolü bırakır) |
| İmleç `(0, 0)` sol-üst köşe | Donanım failsafe iptali |
| `SPK / MUTE` | Sesli yanıtı aç / sustur |

### Güvenlik & Gizlilik Özellikleri
- **4 Seviyeli Risk Kapısı (`SAFE / AUTO / TURBO`):** Kritik aksiyonlarda (`force_close`, `Alt+F4`, yıkıcı terminal komutları, ödeme/gönderim) dock içinde 15 saniyelik **`✓ İzin Ver / ✕ İptal`** onay çubuğu açar (süre dolarsa otomatik iptal).
- **JPEG Öncesi Şifre Karartma (`#000000`):** 1Password, Bitwarden, KeePass, Windows Security ve hariç tuttuğun uygulamalar görüntü JPEG'e çevrilmeden RAM'de siyaha boyanır (`<2 ms`).
- **Görünmez HUD (`WDA_EXCLUDEFROMCAPTURE`):** Dock ve hedef halkaları AI ekran görüntülerinde ve ekran paylaşımında görünmez.

## 5. Tanılama, Telemetri & Uygulama Notları (CLI)

```powershell
.\turbo.cmd doctor --ping          # DXGI, mikrofon, lokal 0.8B, Ollama/CDP ve canlı API ping kontrolü
.\turbo.cmd replay --limit 20      # 6 saatli gecikme tablosu (capture / redact / infer / safety / dispatch / total + p50/p95)
.\turbo.cmd instant "aşağı kaydır" # 0-API anlık komut testi
.\turbo.cmd notes add Blender "Obje eklerken Shift+A, operatör aramada F3 kullan"
.\turbo.cmd probe                  # Gerçek PC DXGI + RAM JPEG + UIA hız ölçümü
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
