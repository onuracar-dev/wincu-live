param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PassThruArgs
)

$ErrorActionPreference = 'Continue'
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
$env:PYTHONUTF8 = '1'
$Root = $PSScriptRoot
$Py = Join-Path $Root '.venv\Scripts\python.exe'
$Skydive = Join-Path $Root 'skydive.py'
$Turbo = Join-Path $Root 'turbo.py'

if ($PassThruArgs -and $PassThruArgs.Count -gt 0) {
    $Host.UI.RawUI.WindowTitle = 'wincu-live v2.0'
    & $Py $Skydive @PassThruArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host ("Hata kodu: " + $LASTEXITCODE) -ForegroundColor Red
        Read-Host 'Kapatmak icin Enter'
    }
    exit $LASTEXITCODE
}

$Host.UI.RawUI.WindowTitle = 'wincu-live v2.0 - Hazir Modlar'
Clear-Host
Write-Host '============================================================================' -ForegroundColor Cyan
Write-Host '  wincu-live v2.0 - Hazir Modlar (DeepSeek v4.1 Flash + Lokal RX 6700 XT)' -ForegroundColor Cyan
Write-Host '============================================================================' -ForegroundColor Cyan
Write-Host ''
Write-Host '  --- GEMINI YOK (Sessiz | Ekranda Skydive Metin Yanit Balonu | 0 Yanki) ---' -ForegroundColor Green
Write-Host '  [1] DS-4.1         : %100 deepseek-v4.1-flash (1280x720, 1-px, 0 VRAM) [Onerilen]'
Write-Host '  [2] DS+0.8B        : deepseek-v4.1-flash + Lokal RX 6700 XT 0.8B Hi-Res Sniper'
Write-Host '  [3] LOKAL 0.8B     : %100 Lokal RX 6700 XT (1440x810, min 1024 token, 0 API)'
Write-Host '  [4] GUIDE (DS-4.1) : Tiklamadan Sadece Ok/Cember + Ekranda Aciklama Kocu'
Write-Host ''
Write-Host '  --- OPSIYONEL CANLI SESLI (Gemini Live) ---' -ForegroundColor Yellow
Write-Host '  [5] G-LIVE + DS4.1 : Canli Sesli Konusma + deepseek-v4.1-flash (0 VRAM)'
Write-Host '  [6] HYBRID         : Canli Sesli Konusma + deepseek-v4.1-flash + Lokal 0.8B'
Write-Host ''
Write-Host '  [7] DEMO           : Sifir-Key 0-API Anlik Komut + Guide Onizleme'
Write-Host '  [8] DOCTOR         : Sistem / Mikrofon / Lokal 0.8B / DeepSeek v4.1 Ping'
Write-Host ''
Write-Host '  Kisayollar: Ctrl+Shift+Space (Yazi) | Ctrl+Space (TR Ses PTT) | 2x Esc (Dur)' -ForegroundColor DarkGray
Write-Host '============================================================================' -ForegroundColor Cyan
Write-Host ''

$pick = (Read-Host 'Mod sec [1-8, Enter=1 DS-4.1]').Trim()
if (-not $pick) { $pick = '1' }

if ($pick -eq '8') {
    $Host.UI.RawUI.WindowTitle = 'wincu-live doctor'
    & $Py $Turbo doctor --ping
    Read-Host 'Kapatmak icin Enter'
    exit 0
}

$presetMap = @{
    '1' = 'ds41'
    '2' = 'ds-local'
    '3' = 'local'
    '4' = 'guide'
    '5' = 'live'
    '6' = 'hybrid'
    '7' = 'demo'
}
$preset = if ($presetMap.ContainsKey($pick)) { $presetMap[$pick] } else { 'ds41' }

$Host.UI.RawUI.WindowTitle = "wincu-live v2.0 ($preset)"
Write-Host "Baslatiliyor: --preset $preset ..." -ForegroundColor Cyan
& $Py $Skydive --preset $preset
if ($LASTEXITCODE -ne 0) {
    Write-Host ("Hata kodu: " + $LASTEXITCODE) -ForegroundColor Red
    Read-Host 'Kapatmak icin Enter'
}
exit $LASTEXITCODE
