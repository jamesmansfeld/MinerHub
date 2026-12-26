from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...autostart import apply_autostart
from ...config import ConfigError, save_settings
from ..common import Card, PageHeading, label


class SettingsPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self._busy = False
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)
        root.addWidget(
            PageHeading(
                "Settings",
                "Miner paths, worker name, temperature limit, dry-run and autostart. Dry-run is on by default.",
            )
        )

        paths_card = Card()
        paths_card.layout.addWidget(label("MINER PATHS", "CardLabel"))
        paths_form = QFormLayout()
        paths_form.setSpacing(10)

        self.srbminer_edit = QLineEdit()
        self.srbminer_edit.setPlaceholderText("path to SRBMiner-MULTI")
        srb_browse = QPushButton("Browse")
        srb_browse.clicked.connect(self._browse_srbminer)
        srb_row = QHBoxLayout()
        srb_row.setSpacing(8)
        srb_row.addWidget(self.srbminer_edit, 1)
        srb_row.addWidget(srb_browse)
        paths_form.addRow("SRBMiner-MULTI", srb_row)

        self.dendra_edit = QLineEdit()
        self.dendra_edit.setPlaceholderText("path to dendra-network clone")
        dendra_browse = QPushButton("Browse")
        dendra_browse.clicked.connect(self._browse_dendra)
        dendra_row = QHBoxLayout()
        dendra_row.setSpacing(8)
        dendra_row.addWidget(self.dendra_edit, 1)
        dendra_row.addWidget(dendra_browse)
        paths_form.addRow("Dendra kit directory", dendra_row)

        self.oystercli_edit = QLineEdit()
        self.oystercli_edit.setPlaceholderText("oystercli (on PATH) or full path")
        oyster_browse = QPushButton("Browse")
        oyster_browse.clicked.connect(self._browse_oystercli)
        oyster_row = QHBoxLayout()
        oyster_row.setSpacing(8)
        oyster_row.addWidget(self.oystercli_edit, 1)
        oyster_row.addWidget(oyster_browse)
        paths_form.addRow("Pearl oystercli", oyster_row)
        oyster_hint = label(
            "Official interactive Pearl wallet tool. Create wallet opens it in an external terminal.",
            "Hint",
        )
        oyster_hint.setWordWrap(True)
        paths_form.addRow("", oyster_hint)
        paths_card.layout.addLayout(paths_form)
        root.addWidget(paths_card)

        prefs_card = Card()
        prefs_card.layout.addWidget(label("MINING PREFERENCES", "CardLabel"))
        prefs_form = QFormLayout()
        prefs_form.setSpacing(10)
        self.worker_edit = QLineEdit()
        self.worker_edit.setPlaceholderText("rig")
        worker_hint = label("Pearl passes the wallet as <address>.<worker>.", "Hint")
        prefs_form.addRow("Worker name", self.worker_edit)
        prefs_form.addRow("", worker_hint)
        self.temp_spin = QSpinBox()
        self.temp_spin.setRange(1, 120)
        self.temp_spin.setSuffix(" °C")
        prefs_form.addRow("Temperature limit", self.temp_spin)
        temp_hint = label("Used for the 80 °C auto-stop when monitoring is added.", "Hint")
        prefs_form.addRow("", temp_hint)
        prefs_card.layout.addLayout(prefs_form)

        self.dry_run_check = QCheckBox(
            "Dry-run mode — show commands without starting or stopping miners"
        )
        prefs_card.layout.addWidget(self.dry_run_check)
        self.autostart_check = QCheckBox("Start MinerHub at login (off by default)")
        prefs_card.layout.addWidget(self.autostart_check)
        root.addWidget(prefs_card)

        save_row = QHBoxLayout()
        save_row.setSpacing(12)
        self.save_btn = QPushButton("Save settings")
        self.save_btn.setObjectName("PrimaryButton")
        self.save_btn.clicked.connect(self._save)
        self.status_label = label("", "Hint")
        self.status_label.setWordWrap(True)
        save_row.addWidget(self.save_btn)
        save_row.addWidget(self.status_label, 1)
        root.addLayout(save_row)
        root.addStretch(1)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.save_btn.setEnabled(not busy)

    def reload(self) -> None:
        settings = self.main.manager.settings
        self.srbminer_edit.setText(settings.miner_paths.get("srbminer", ""))
        self.dendra_edit.setText(settings.miner_paths.get("dendra_kit", ""))
        self.oystercli_edit.setText(settings.miner_paths.get("oystercli", "oystercli") or "oystercli")
        self.worker_edit.setText(settings.worker_name)
        self.temp_spin.setValue(int(settings.temp_limit_c))
        self.dry_run_check.setChecked(settings.dry_run)
        self.autostart_check.setChecked(settings.autostart)
        self.set_busy(self._busy)

    def _browse_srbminer(self) -> None:
        current = self.srbminer_edit.text().strip()
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select SRBMiner-MULTI", current, "Executables (*)"
        )
        if selected:
            self.srbminer_edit.setText(selected)

    def _browse_dendra(self) -> None:
        current = self.dendra_edit.text().strip()
        selected = QFileDialog.getExistingDirectory(self, "Select dendra-network directory", current)
        if selected:
            self.dendra_edit.setText(selected)

    def _browse_oystercli(self) -> None:
        current = self.oystercli_edit.text().strip()
        selected, _ = QFileDialog.getOpenFileName(self, "Select oystercli", current, "Executables (*)")
        if selected:
            self.oystercli_edit.setText(selected)

    def _show_status(self, message: str, kind: str) -> None:
        self.status_label.setObjectName(kind)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        style = self.status_label.style()
        style.unpolish(self.status_label)
        style.polish(self.status_label)

    def _save(self) -> None:
        srbminer = self.srbminer_edit.text().strip()
        dendra = self.dendra_edit.text().strip()
        worker = self.worker_edit.text().strip()
        if not srbminer:
            self._show_status("SRBMiner-MULTI path is required.", "ErrorText")
            return
        if not dendra:
            self._show_status("Dendra kit directory is required.", "ErrorText")
            return
        if not worker:
            self._show_status("Worker name is required.", "ErrorText")
            return
        oystercli = self.oystercli_edit.text().strip() or "oystercli"
        current = self.main.manager.settings
        miner_paths = dict(current.miner_paths)
        miner_paths["srbminer"] = srbminer
        miner_paths["dendra_kit"] = dendra
        miner_paths["oystercli"] = oystercli
        updated = replace(
            current,
            dry_run=self.dry_run_check.isChecked(),
            worker_name=worker,
            temp_limit_c=int(self.temp_spin.value()),
            autostart=self.autostart_check.isChecked(),
            miner_paths=miner_paths,
        )
        try:
            apply_autostart(updated.autostart)
        except OSError as exc:
            self._show_status(f"Could not update autostart: {exc}", "ErrorText")
            return
        try:
            save_settings(self.main.config_dir, updated)
        except ConfigError as exc:
            self._show_status(str(exc), "ErrorText")
            return
        error = self.main.reload_config()
        if error:
            self._show_status(error, "ErrorText")
            return
        self._show_status("Settings saved.", "SuccessText")

    def update_status(self, report) -> None:
        pass
