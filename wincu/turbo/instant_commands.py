"""Zero-API Instant Command Grammar (<15 ms, 0 LLM calls) supporting Turkish & English everyday desktop commands."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from typing import Any
from urllib.parse import quote_plus

from .action_dsl import ActionOp


@dataclass
class InstantMatch:
    intent: str
    ops: list[ActionOp]
    reply: str
    metadata: dict[str, Any] = field(default_factory=dict)


# Multi-step connectors: if user chains 2+ commands, ALWAYS defer to AI multi-step planner instead of matching only the first verb!
_CHAIN_RE = re.compile(
    r"(\band\s+then\b|\bthen\b|\bondan\s+sonra\b|\bsonra\b|\bardından\b|\bve\s+(?:orda|orada|oraya|küpü|şarkıyı|ekle|sil|çal|yaz|tıkla|kapat|aç)\b)",
    re.IGNORECASE,
)

_BARE_DOMAIN_RE = re.compile(
    r"^(?:https?://)?([a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.(?:com|org|net|io|dev|ai|app|gg|tv|co|edu|gov|tr|com\.tr|xyz|me|fm|sh|run)(?:/[^\s]*)?)$",
    re.IGNORECASE,
)

_KNOWN_APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "krom": "chrome",
    "kromu": "chrome",
    "tarayıcı": "chrome",
    "tarayıcıyı": "chrome",
    "browser": "chrome",
    "blender": "blender",
    "blenderı": "blender",
    "blender'ı": "blender",
    "notepad": "notepad",
    "not defteri": "notepad",
    "not defterini": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "hesap makinesi": "calc",
    "hesap makinesini": "calc",
    "explorer": "explorer",
    "dosya gezgini": "explorer",
    "dosya gezginini": "explorer",
    "vscode": "vscode",
    "vs code": "vscode",
    "visual studio code": "vscode",
    "steam": "steam",
    "steami": "steam",
    "steam'i": "steam",
    "spotify": "spotify",
    "discord": "discord",
    "cmd": "cmd",
    "powershell": "powershell",
    "terminal": "powershell",
    "task manager": "taskmgr",
    "görev yöneticisi": "taskmgr",
    "görev yöneticisini": "taskmgr",
    "settings": "ms-settings:",
    "ayarlar": "ms-settings:",
    "ayarları": "ms-settings:",
    "bluetooth settings": "ms-settings:bluetooth",
    "bluetooth ayarları": "ms-settings:bluetooth",
    "downloads": "shell:Downloads",
    "indirilenler": "shell:Downloads",
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
}


def _clean_app_token(raw: str) -> str:
    s = raw.strip().strip(".!?,;:\"'")
    # Strip common Turkish accusative suffixes cleanly ("chrome'u", "blender'ı", "steam'i")
    s = re.sub(r"['’](?:[uüıi]|yu|yü|yı|yi|a|e|ya|ye)$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"^(?:the|my|app|uygulama)\s+", "", s, flags=re.IGNORECASE).strip()
    return s


class InstantCommandEngine:
    """Deterministic sub-15 ms command matcher (TR + EN) with 'again' / 'a little more' follow-up memory."""

    def __init__(self) -> None:
        self._last_match: InstantMatch | None = None
        self._last_ts: float = 0.0

    def match(self, raw_text: str) -> InstantMatch | None:
        txt = (raw_text or "").strip()
        if not txt or len(txt) > 120:
            return None
        # Multi-step / complex sentence -> skip instant engine so AI planner handles all steps!
        if _CHAIN_RE.search(txt):
            return None
        if "," in txt and len(txt.split()) >= 6:
            return None

        low = txt.lower().strip(".!?, ")
        now = time.monotonic()

        # 1. Follow-up repeat commands ("again", "tekrar", "a little more", "biraz daha") within 20s
        if self._last_match is not None and (now - self._last_ts) <= 20.0:
            if low in ("again", "repeat", "one more time", "tekrar", "bir daha", "aynısını yap"):
                self._last_ts = now
                return self._last_match
            if low in ("a little more", "bit more", "more", "biraz daha", "az daha") and self._last_match.intent.startswith("scroll"):
                amt = int(self._last_match.ops[0].args.get("amount", -400))
                half_amt = int(amt * 0.6) or amt
                m = InstantMatch(
                    intent=self._last_match.intent,
                    ops=[ActionOp("S", {"amount": half_amt}, raw=f"S {half_amt}")],
                    reply="Biraz daha kaydırdım.",
                )
                self._last_match = m
                self._last_ts = now
                return m

        matched = self._match_core(txt, low)
        if matched is not None:
            self._last_match = matched
            self._last_ts = now
        return matched

    def _match_core(self, txt: str, low: str) -> InstantMatch | None:
        # 2. Scroll commands
        if re.fullmatch(r"(scroll\s+down|aşağı\s*kaydır|aşağı\s*in|asagi\s*kaydir|asagi\s*in)(\s+a\s+bit|\s+biraz)?", low):
            amt = -280 if ("bit" in low or "biraz" in low) else -520
            return InstantMatch("scroll_down", [ActionOp("S", {"amount": amt})], "Aşağı kaydırdım.")
        if re.fullmatch(r"(scroll\s+up|yukarı\s*kaydır|yukarı\s*çık|yukari\s*kaydir|yukari\s*cik)(\s+a\s+bit|\s+biraz)?", low):
            amt = 280 if ("bit" in low or "biraz" in low) else 520
            return InstantMatch("scroll_up", [ActionOp("S", {"amount": amt})], "Yukarı kaydırdım.")
        if low in ("scroll to top", "go to top", "en yukarı çık", "en üste çık"):
            return InstantMatch("scroll_top", [ActionOp("K", {"combo": "ctrl+home"})], "En üste çıktım.")
        if low in ("scroll to bottom", "go to bottom", "en aşağı in", "en alta in"):
            return InstantMatch("scroll_bottom", [ActionOp("K", {"combo": "ctrl+end"})], "En alta indim.")

        # 3. Media & Volume (0-API Win32 hardware VKs)
        if low in (
            "pause", "play", "pause music", "play music", "resume music", "stop music",
            "müziği durdur", "muzigi durdur", "müziği başlat", "müziği devam ettir", "şarkıyı durdur", "şarkıyı başlat", "durdur müziği",
        ):
            return InstantMatch("media_play_pause", [ActionOp("P", {"key": "media_play_pause", "count": 1})], "Tamam.")
        if low in ("next track", "next song", "skip song", "sonraki şarkı", "şarkıyı geç", "sonraki parça"):
            return InstantMatch("media_next", [ActionOp("P", {"key": "media_next", "count": 1})], "Sonraki parça.")
        if low in ("previous track", "previous song", "prev song", "önceki şarkı", "önceki parça"):
            return InstantMatch("media_prev", [ActionOp("P", {"key": "media_prev", "count": 1})], "Önceki parça.")
        if low in ("mute", "unmute", "mute volume", "sesi kapat", "sessize al", "sesi aç kapat"):
            return InstantMatch("volume_mute", [ActionOp("P", {"key": "volume_mute", "count": 1})], "Ses susturuldu.")
        if low in ("volume up", "louder", "turn up volume", "sesi aç", "sesi yükselt", "sesi artır"):
            return InstantMatch("volume_up", [ActionOp("P", {"key": "volume_up", "count": 4})], "Sesi açtım.")
        if low in ("volume down", "quieter", "turn down volume", "sesi kıs", "sesi azalt"):
            return InstantMatch("volume_down", [ActionOp("P", {"key": "volume_down", "count": 4})], "Sesi kıstım.")

        # 4. Browser tabs & navigation
        tab_hotkeys: dict[str, tuple[str, str]] = {
            "new tab": ("ctrl+t", "Yeni sekme."),
            "yeni sekme": ("ctrl+t", "Yeni sekme."),
            "yeni sekme aç": ("ctrl+t", "Yeni sekme."),
            "close tab": ("ctrl+w", "Sekmeyi kapattım."),
            "close this tab": ("ctrl+w", "Sekmeyi kapattım."),
            "sekmeyi kapat": ("ctrl+w", "Sekmeyi kapattım."),
            "bu sekmeyi kapat": ("ctrl+w", "Sekmeyi kapattım."),
            "reopen tab": ("ctrl+shift+t", "Sekmeyi geri açtım."),
            "sekmeyi geri aç": ("ctrl+shift+t", "Sekmeyi geri açtım."),
            "next tab": ("ctrl+tab", "Sonraki sekme."),
            "sonraki sekme": ("ctrl+tab", "Sonraki sekme."),
            "previous tab": ("ctrl+shift+tab", "Önceki sekme."),
            "prev tab": ("ctrl+shift+tab", "Önceki sekme."),
            "önceki sekme": ("ctrl+shift+tab", "Önceki sekme."),
            "refresh": ("f5", "Yeniledim."),
            "reload": ("f5", "Yeniledim."),
            "sayfayı yenile": ("f5", "Yeniledim."),
            "yenile": ("f5", "Yeniledim."),
            "go back": ("alt+left", "Geri gittim."),
            "geri git": ("alt+left", "Geri gittim."),
            "go forward": ("alt+right", "İleri gittim."),
            "ileri git": ("alt+right", "İleri gittim."),
            "zoom in": ("ctrl+=", "Yakınlaştırdım."),
            "yakınlaştır": ("ctrl+=", "Yakınlaştırdım."),
            "zoom out": ("ctrl+-", "Uzaklaştırdım."),
            "uzaklaştır": ("ctrl+-", "Uzaklaştırdım."),
            "reset zoom": ("ctrl+0", "Yakınlaştırma sıfırlandı."),
            "show desktop": ("win+d", "Masaüstü."),
            "masaüstünü göster": ("win+d", "Masaüstü."),
            "minimize all": ("win+m", "Pencereleri küçülttüm."),
            "hepsini küçült": ("win+m", "Pencereleri küçülttüm."),
            "snap left": ("win+left", "Sola yasladım."),
            "sola yasla": ("win+left", "Sola yasladım."),
            "snap right": ("win+right", "Sağa yasladım."),
            "sağa yasla": ("win+right", "Sağa yasladım."),
            "undo": ("ctrl+z", "Geri aldım."),
            "geri al": ("ctrl+z", "Geri aldım."),
            "redo": ("ctrl+y", "İleri aldım."),
            "ileri al": ("ctrl+y", "İleri aldım."),
            "copy": ("ctrl+c", "Kopyaladım."),
            "kopyala": ("ctrl+c", "Kopyaladım."),
            "paste": ("ctrl+v", "Yapıştırdım."),
            "yapıştır": ("ctrl+v", "Yapıştırdım."),
            "cut": ("ctrl+x", "Kestim."),
            "select all": ("ctrl+a", "Hepsini seçtim."),
            "hepsini seç": ("ctrl+a", "Hepsini seçtim."),
            "save": ("ctrl+s", "Kaydettim."),
            "kaydet": ("ctrl+s", "Kaydettim."),
        }
        if low in tab_hotkeys:
            combo, reply = tab_hotkeys[low]
            op = ActionOp("K", {"combo": combo}) if "+" in combo else ActionOp("P", {"key": combo, "count": 1})
            return InstantMatch(f"shortcut:{combo}", [op], reply)

        # 5. Direct web searches ("search youtube for ...", "youtube'da ... ara", "google'da ... ara")
        m_yt = re.match(r"^(?:search\s+youtube\s+for|youtube\s+search)\s+(.+)$", low) or re.match(
            r"^youtube['’]?da\s+(.+?)\s+(?:ara|arat)$", low
        )
        if m_yt:
            q = m_yt.group(1).strip()
            url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
            return InstantMatch("search_youtube", [ActionOp("URL", {"url": url})], f"YouTube'da arıyorum: {q}")

        m_gg = re.match(r"^(?:search\s+google\s+for|google\s+search|google)\s+(.+)$", low) or re.match(
            r"^google['’]?da\s+(.+?)\s+(?:ara|arat)$", low
        )
        if m_gg:
            q = m_gg.group(1).strip()
            url = f"https://www.google.com/search?q={quote_plus(q)}"
            return InstantMatch("search_google", [ActionOp("URL", {"url": url})], f"Google'da arıyorum: {q}")

        # 6. Explicit press / type commands
        m_press = re.match(r"^(?:press|tuşa bas|bas)\s+([a-z0-9_+\-]+)$", low)
        if m_press:
            k = m_press.group(1).strip()
            op = ActionOp("K", {"combo": k}) if ("+" in k and k != "+") else ActionOp("P", {"key": k, "count": 1})
            return InstantMatch(f"press:{k}", [op], f"{k} bastım.")

        m_type = re.match(r'^(?:type|write)\s+"(.+)"$', txt, flags=re.IGNORECASE)
        if m_type:
            val = m_type.group(1)
            return InstantMatch("type_quoted", [ActionOp("T", {"text": val})], "Yazdım.")

        # 7. Minimize / maximize / focus / close window (EN + TR)
        m_min = re.match(r"^(?:minimize|minimise)\s+(.+)$", low) or re.match(r"^(.+?)\s+(?:küçült|kucult|simge durumuna küçült)$", low)
        if m_min:
            target = _clean_app_token(m_min.group(1))
            if target and target not in ("all", "everything", "hepsini"):
                target = _KNOWN_APP_ALIASES.get(target.lower(), target)
                return InstantMatch("minimize_window", [ActionOp("MIN_WIN", {"target": target})], f"{target} küçültüldü.")

        m_max = re.match(r"^(?:maximize|maximise)\s+(.+)$", low) or re.match(r"^(.+?)\s+(?:büyüt|buyut|tam ekran yap)$", low)
        if m_max:
            target = _clean_app_token(m_max.group(1))
            if target:
                target = _KNOWN_APP_ALIASES.get(target.lower(), target)
                return InstantMatch("maximize_window", [ActionOp("MAX_WIN", {"target": target})], f"{target} büyütüldü.")

        m_focus = re.match(r"^(?:focus|switch to|bring up)\s+(.+)$", low) or re.match(r"^(.+?)\s+(?:öne getir|odakla|penceresine geç)$", low)
        if m_focus:
            target = _clean_app_token(m_focus.group(1))
            if target:
                target = _KNOWN_APP_ALIASES.get(target.lower(), target)
                return InstantMatch("focus_window", [ActionOp("FOCUS_WIN", {"target": target})], f"{target} öne getirildi.")

        m_force_close = (
            re.match(r"^(?:force\s+close|kill)\s+(.+)$", low)
            or re.match(r"^(.+?)\s+(?:kaydetmeden\s+kapat|zorla\s+kapat)$", low)
        )
        if m_force_close:
            target = _clean_app_token(m_force_close.group(1))
            if target and target not in ("yourself", "kendini", "self"):
                target = _KNOWN_APP_ALIASES.get(target.lower(), target)
                return InstantMatch("close_window_force", [ActionOp("CLOSE_WIN", {"target": target, "force": True})], f"{target} kapatıldı.")

        m_close = re.match(r"^close\s+(.+)$", low) or re.match(r"^(.+?)\s+(?:kapat|kapatır mısın|kapatir misin)$", low)
        if m_close:
            target = _clean_app_token(m_close.group(1))
            if target and target not in ("yourself", "kendini", "self", "tab", "this tab", "sekme", "sekmeyi", "bu sekmeyi", "sesi"):
                target = _KNOWN_APP_ALIASES.get(target.lower(), target)
                return InstantMatch("close_window", [ActionOp("CLOSE_WIN", {"target": target, "force": False})], f"{target} kapatılıyor.")

        # 8. Open app or bare domain ("open chrome", "chrome aç", "youtube.com", "open github.com")
        m_dom = _BARE_DOMAIN_RE.fullmatch(low)
        if m_dom:
            url = f"https://{m_dom.group(1)}"
            return InstantMatch("open_url", [ActionOp("URL", {"url": url})], f"Açıyorum: {m_dom.group(1)}")

        m_open = (
            re.match(r"^(?:open|launch|start|go to)\s+(.+)$", low)
            or re.match(r"^(.+?)\s+(?:aç|ac|açar mısın|acar misin|başlat|baslat|git)$", low)
        )
        if m_open:
            raw_target = _clean_app_token(m_open.group(1))
            # Avoid stealing complex phrases like "my way kısmını aç" or "ikinci linki aç"
            if raw_target and len(raw_target.split()) <= 3:
                m_dom2 = _BARE_DOMAIN_RE.fullmatch(raw_target.lower())
                if m_dom2:
                    url = f"https://{m_dom2.group(1)}"
                    return InstantMatch("open_url", [ActionOp("URL", {"url": url})], f"Açıyorum: {m_dom2.group(1)}")
                mapped = _KNOWN_APP_ALIASES.get(raw_target.lower())
                if mapped:
                    if mapped.startswith(("http://", "https://", "ms-settings:", "shell:")):
                        return InstantMatch("open_url", [ActionOp("URL", {"url": mapped})], f"Açıyorum: {raw_target}")
                    return InstantMatch("open_app", [ActionOp("OPEN", {"name": mapped})], f"Açıyorum: {raw_target}")

        return None
