"""Sleek Obsidian Frosted In-App Settings & BYOM Dialog (DPAPI Encrypted Key Vault + Privacy + Safety + Per-App Notes)."""

from __future__ import annotations

from typing import Any, Callable

from PySide6 import QtCore, QtGui, QtWidgets

from . import app_notes, providers, secret_store


class SettingsDialog(QtWidgets.QDialog):
    """Dark obsidian settings dialog for BYOM providers, DPAPI keys, operating modes, privacy, and per-app notes."""

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        on_saved: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_saved = on_saved
        self.setWindowTitle("wincu-live · Ayarlar & BYOM")
        self.setWindowFlags(
            QtCore.Qt.WindowType.Dialog
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumWidth(520)
        self.setStyleSheet(
            """
            QDialog, QWidget {
                background-color: #111319;
                color: #F2F0EC;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
            }
            QTabWidget::pane {
                border: 1px solid rgba(255, 255, 255, 22);
                border-radius: 10px;
                background: #161820;
                padding: 8px;
            }
            QTabBar::tab {
                background: #151720;
                color: #9CA3AF;
                border: 1px solid rgba(255, 255, 255, 14);
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 6px 14px;
                margin-right: 4px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: #1D202B;
                color: #F8FAFC;
                border-color: rgba(245, 166, 35, 120);
            }
            QLabel { color: #D9D7D2; }
            QLineEdit, QComboBox, QTextEdit {
                background: #0D0F14;
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 24);
                border-radius: 8px;
                padding: 5px 9px;
            }
            QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
                border: 1px solid rgba(245, 166, 35, 150);
            }
            QCheckBox { color: #EAE7E1; spacing: 8px; }
            QPushButton {
                background: rgba(255, 255, 255, 14);
                color: #F2F0EC;
                border: 1px solid rgba(255, 255, 255, 24);
                border-radius: 9px;
                padding: 6px 14px;
                font-weight: 600;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 26); }
            QPushButton[primary="true"] {
                background: rgba(24, 201, 140, 42);
                border: 1px solid rgba(24, 201, 140, 140);
                color: #D1FAE5;
            }
            QPushButton[primary="true"]:hover {
                background: rgba(24, 201, 140, 68);
                color: #FFFFFF;
            }
            """
        )

        self._settings = secret_store.load_settings()
        self._build()

    def _build(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        hdr = QtWidgets.QLabel("wincu-live · Model, Güvenlik ve Gizlilik")
        hdr.setStyleSheet("font-size: 14px; font-weight: 700; color: #F8FAFC;")
        root.addWidget(hdr)

        sub = QtWidgets.QLabel("API anahtarları Windows DPAPI ile şifrelenerek yalnızca bu kullanıcı profilinde saklanır.")
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size: 11px; color: #9CA3AF;")
        root.addWidget(sub)

        tabs = QtWidgets.QTabWidget(self)
        root.addWidget(tabs)

        # ---- Tab 1: Models & DPAPI Keys ----
        t_models = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(t_models)
        fl.setSpacing(8)

        self.cmb_provider = QtWidgets.QComboBox()
        self._prov_keys = ["auto", "gemini", "opencode", "openai", "anthropic", "openrouter", "deepseek", "ollama", "lmstudio", "custom"]
        for pk in self._prov_keys:
            lbl = "Auto (ilk kayıtlı anahtar)" if pk == "auto" else providers.PROVIDER_PRESETS[pk]["label"]
            self.cmb_provider.addItem(lbl, pk)
        cur_p = str(self._settings.get("planner_provider", "auto"))
        if cur_p in self._prov_keys:
            self.cmb_provider.setCurrentIndex(self._prov_keys.index(cur_p))
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)
        fl.addRow("Vision Planlayıcı:", self.cmb_provider)

        self.ed_model = QtWidgets.QLineEdit(str(self._settings.get("planner_model", "")))
        self.ed_model.setPlaceholderText("Boş = sağlayıcı varsayılanı (örn. gemini-3.1-flash-lite, claude-haiku-5-5)")
        fl.addRow("Model ID:", self.ed_model)

        self.ed_base_url = QtWidgets.QLineEdit(str(self._settings.get("planner_base_url", "")))
        self.ed_base_url.setPlaceholderText("Boş = varsayılan (Ollama: http://127.0.0.1:11434/v1)")
        fl.addRow("Base URL:", self.ed_base_url)

        self.ed_gemini_key = QtWidgets.QLineEdit()
        self.ed_gemini_key.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        has_gem = bool(secret_store.get_secret("gemini"))
        self.ed_gemini_key.setPlaceholderText("•••••••• (kayıtlı — değiştirmek için yaz)" if has_gem else "AIza... (G-LIVE & Gemini Vision için)")
        fl.addRow("Gemini API Key:", self.ed_gemini_key)

        self.ed_planner_key = QtWidgets.QLineEdit()
        self.ed_planner_key.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self._refresh_planner_key_placeholder()
        fl.addRow("Planlayıcı API Key:", self.ed_planner_key)

        self.chk_warm_sniper = QtWidgets.QCheckBox("G-LIVE açıkken lokal 0.8B sniper'ı hazır tut (~1 GB VRAM)")
        self.chk_warm_sniper.setChecked(bool(self._settings.get("auto_warm_sniper", True)))
        fl.addRow("", self.chk_warm_sniper)

        tabs.addTab(t_models, "Modeller && Key")

        # ---- Tab 2: Mode, Safety & Privacy ----
        t_priv = QtWidgets.QWidget()
        pl = QtWidgets.QFormLayout(t_priv)
        pl.setSpacing(8)

        self.cmb_mode = QtWidgets.QComboBox()
        for code, lbl in [
            ("drive", "DRIVE — Gerçek fare & klavye kontrolü"),
            ("guide", "GUIDE — Sadece ok/çember ile göster (asla tıklamaz)"),
            ("dry_run", "DRY-RUN — Planı önizle, gerçek tık yapma"),
        ]:
            self.cmb_mode.addItem(lbl, code)
        cur_m = str(self._settings.get("operating_mode", "drive"))
        idx_m = ["drive", "guide", "dry_run"].index(cur_m) if cur_m in ("drive", "guide", "dry_run") else 0
        self.cmb_mode.setCurrentIndex(idx_m)
        pl.addRow("Çalışma Modu:", self.cmb_mode)

        self.cmb_safety = QtWidgets.QComboBox()
        for code, lbl in [
            ("safe", "SAFE — Pencere kapatma, Delete ve kritik işlemlerde sor"),
            ("auto", "AUTO — Sadece kritik (ödeme/gönder/zorla kapat) işlemlerde sor"),
            ("turbo", "TURBO — Sadece yıkıcı komut / ödeme / parola işlemlerinde sor"),
        ]:
            self.cmb_safety.addItem(lbl, code)
        cur_s = str(self._settings.get("safety_level", "auto"))
        idx_s = ["safe", "auto", "turbo"].index(cur_s) if cur_s in ("safe", "auto", "turbo") else 1
        self.cmb_safety.setCurrentIndex(idx_s)
        pl.addRow("Güvenlik Kapısı:", self.cmb_safety)

        self.chk_pwd = QtWidgets.QCheckBox("Şifre yöneticilerini (1Password/Bitwarden/KeePass) JPEG öncesi #000000 karart")
        self.chk_pwd.setChecked(bool(self._settings.get("privacy_redact_passwords", True)))
        pl.addRow("", self.chk_pwd)

        self.chk_hud_hide = QtWidgets.QCheckBox("Dock ve overlay'i ekran görüntüsünden gizle (WDA_EXCLUDEFROMCAPTURE)")
        self.chk_hud_hide.setChecked(bool(self._settings.get("exclude_hud_from_capture", True)))
        pl.addRow("", self.chk_hud_hide)

        self.chk_vcursor = QtWidgets.QCheckBox("Süzülen sanal AI imlecini göster (↖ AI)")
        self.chk_vcursor.setChecked(bool(self._settings.get("show_virtual_cursor", True)))
        pl.addRow("", self.chk_vcursor)

        self.ed_private_app = QtWidgets.QLineEdit(str(self._settings.get("private_app", "")))
        self.ed_private_app.setPlaceholderText("Boş = tüm ekran · Örn. 'Chrome' yazarsan kalan her yer siyah maskelenir")
        pl.addRow("Private Tek Uygulama:", self.ed_private_app)

        self.ed_excluded = QtWidgets.QLineEdit(", ".join(self._settings.get("excluded_apps") or []))
        self.ed_excluded.setPlaceholderText("Virgülle ayır: WhatsApp, Telegram, Banka")
        pl.addRow("Hariç Tutulanlar:", self.ed_excluded)

        tabs.addTab(t_priv, "Mod && Gizlilik")

        # ---- Tab 3: Per-App Notes ----
        t_notes = QtWidgets.QWidget()
        nl = QtWidgets.QVBoxLayout(t_notes)
        nl.setSpacing(8)
        nl.addWidget(QtWidgets.QLabel("Uygulamaya özel kurallar — yalnızca o pencere aktifken modele gönderilir:"))

        row_add = QtWidgets.QHBoxLayout()
        self.ed_note_app = QtWidgets.QLineEdit()
        self.ed_note_app.setPlaceholderText("Uygulama (örn. Blender)")
        self.ed_note_app.setMaximumWidth(140)
        self.ed_note_txt = QtWidgets.QLineEdit()
        self.ed_note_txt.setPlaceholderText("Not (örn. Obje silerken Delete kullan)")
        btn_add = QtWidgets.QPushButton("Ekle")
        btn_add.clicked.connect(self._add_note)
        row_add.addWidget(self.ed_note_app)
        row_add.addWidget(self.ed_note_txt)
        row_add.addWidget(btn_add)
        nl.addLayout(row_add)

        self.txt_notes_view = QtWidgets.QTextEdit()
        self.txt_notes_view.setReadOnly(True)
        self.txt_notes_view.setMaximumHeight(130)
        nl.addWidget(self.txt_notes_view)
        self._refresh_notes_view()

        tabs.addTab(t_notes, "Uygulama Notları")

        # ---- Footer Buttons ----
        foot = QtWidgets.QHBoxLayout()
        foot.addStretch(1)
        btn_cancel = QtWidgets.QPushButton("İptal")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QtWidgets.QPushButton("Kaydet ve Uygula")
        btn_save.setProperty("primary", True)
        btn_save.clicked.connect(self._save_and_close)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_save)
        root.addLayout(foot)

    def _refresh_planner_key_placeholder(self) -> None:
        pk = self.cmb_provider.currentData()
        if pk in ("ollama", "lmstudio"):
            self.ed_planner_key.setPlaceholderText("(Lokal sunucu — API anahtarı gerekmez)")
            return
        lookup = "opencode" if pk == "auto" else str(pk)
        has_k = bool(secret_store.get_secret(lookup))
        self.ed_planner_key.setPlaceholderText(
            f"•••••••• ({lookup} kayıtlı — değiştirmek için yaz)" if has_k else f"{lookup.upper()} API Key"
        )

    def _on_provider_changed(self) -> None:
        self._refresh_planner_key_placeholder()

    def _refresh_notes_view(self) -> None:
        notes = app_notes.load_app_notes()
        if not notes:
            self.txt_notes_view.setPlainText("(Henüz uygulama notu yok.)")
            return
        lines = []
        for k, vals in notes.items():
            for v in vals:
                lines.append(f"[{k}] {v}")
        self.txt_notes_view.setPlainText("\n".join(lines))

    def _add_note(self) -> None:
        app_k = self.ed_note_app.text().strip()
        note_v = self.ed_note_txt.text().strip()
        if app_k and note_v:
            app_notes.add_app_note(app_k, note_v)
            self.ed_note_txt.clear()
            self._refresh_notes_view()

    def _save_and_close(self) -> None:
        prov = str(self.cmb_provider.currentData() or "auto")
        if self.ed_gemini_key.text().strip():
            secret_store.save_secret("gemini", self.ed_gemini_key.text().strip())
        if self.ed_planner_key.text().strip():
            target_p = "opencode" if prov == "auto" else prov
            secret_store.save_secret(target_p, self.ed_planner_key.text().strip())

        excluded = [x.strip() for x in self.ed_excluded.text().split(",") if x.strip()]
        updated = secret_store.save_settings(
            {
                "planner_provider": prov,
                "planner_model": self.ed_model.text().strip(),
                "planner_base_url": self.ed_base_url.text().strip(),
                "operating_mode": str(self.cmb_mode.currentData() or "drive"),
                "safety_level": str(self.cmb_safety.currentData() or "auto"),
                "privacy_redact_passwords": self.chk_pwd.isChecked(),
                "exclude_hud_from_capture": self.chk_hud_hide.isChecked(),
                "show_virtual_cursor": self.chk_vcursor.isChecked(),
                "private_app": self.ed_private_app.text().strip(),
                "excluded_apps": excluded,
                "auto_warm_sniper": self.chk_warm_sniper.isChecked(),
            }
        )
        if self._on_saved:
            self._on_saved(updated)
        self.accept()
