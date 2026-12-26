from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...config import CoinConfig, ConfigError, has_wallet_address, save_coin
from ...manager import ActionResult, StatusReport
from ...walletcheck import validate_wallet_value
from ..common import ActionOutput, Badge, Card, PageHeading, format_uptime, label, repolish

OPTION_LABELS = {
    "algorithm": "Algorithm",
    "pool": "Pool",
    "network": "Network",
    "model": "Model",
    "judge": "Judge",
    "project": "Compose project",
    "install_script": "Install script",
}


class CoinDialog(QDialog):
    def __init__(
        self,
        config_dir: Path,
        existing: CoinConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config_dir = config_dir
        self.existing = existing
        self.saved_coin: CoinConfig | None = None
        self.setWindowTitle("Edit coin" if existing else "Add coin")
        self.setModal(True)
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("lowercase id, e.g. pearl")
        self.name_edit = QLineEdit()
        self.ticker_edit = QLineEdit()
        self.runner_combo = QComboBox()
        self.runner_combo.addItem("Pearl — SRBMiner-Multi", "srbminer")
        self.runner_combo.addItem("Dendra — official docker kit", "dendra")
        self.enabled_check = QCheckBox("Enabled")
        self.enabled_check.setChecked(True)
        self.wallet_edit = QLineEdit()
        self.wallet_edit.setPlaceholderText("Optional — set in Wallet settings")
        form.addRow("Coin ID", self.id_edit)
        form.addRow("Name", self.name_edit)
        form.addRow("Ticker", self.ticker_edit)
        form.addRow("Runner", self.runner_combo)
        form.addRow("", self.enabled_check)
        form.addRow("Wallet", self.wallet_edit)
        wallet_hint = label("Public address only. Never paste a seed phrase or private key.", "Hint")
        wallet_hint.setWordWrap(True)
        form.addRow("", wallet_hint)
        root.addLayout(form)

        separator = QFrame()
        separator.setObjectName("Separator")
        root.addWidget(separator)

        self.stack = QStackedWidget()
        pearl_page = QWidget()
        pearl_form = QFormLayout(pearl_page)
        pearl_form.setContentsMargins(0, 0, 0, 0)
        pearl_form.setSpacing(8)
        self.algorithm_edit = QLineEdit()
        self.pool_edit = QLineEdit()
        pearl_form.addRow("Algorithm", self.algorithm_edit)
        pearl_form.addRow("Pool", self.pool_edit)
        self.stack.addWidget(pearl_page)

        dendra_page = QWidget()
        dendra_form = QFormLayout(dendra_page)
        dendra_form.setContentsMargins(0, 0, 0, 0)
        dendra_form.setSpacing(8)
        self.network_edit = QLineEdit("mainnet")
        self.model_edit = QLineEdit("text-8gb")
        self.judge_combo = QComboBox()
        self.judge_combo.addItem("off", "off")
        self.judge_combo.addItem("on", "on")
        self.judge_combo.addItem("auto", "auto")
        self.project_edit = QLineEdit("dendra-miner-mainnet")
        self.install_script_edit = QLineEdit("deploy/mainnet-miner/install.sh")
        dendra_form.addRow("Network", self.network_edit)
        dendra_form.addRow("Model", self.model_edit)
        dendra_form.addRow("Judge", self.judge_combo)
        dendra_form.addRow("Compose project", self.project_edit)
        dendra_form.addRow("Install script", self.install_script_edit)
        self.stack.addWidget(dendra_page)
        root.addWidget(self.stack)

        self.error_label = label("", "ErrorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Save coin")
        ok_button.setObjectName("PrimaryButton")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        if existing is not None:
            self.id_edit.setText(existing.id)
            self.id_edit.setEnabled(False)
            self.name_edit.setText(existing.name)
            self.ticker_edit.setText(existing.ticker)
            index = self.runner_combo.findData(existing.runner)
            self.runner_combo.setCurrentIndex(max(0, index))
            self.runner_combo.setEnabled(False)
            self.enabled_check.setChecked(existing.enabled)
            self.wallet_edit.setText(existing.wallet)
            options = existing.options
            self.algorithm_edit.setText(str(options.get("algorithm", "")))
            self.pool_edit.setText(str(options.get("pool", "")))
            self.network_edit.setText(str(options.get("network", "")))
            self.model_edit.setText(str(options.get("model", "")))
            judge_index = self.judge_combo.findData(str(options.get("judge", "off")))
            self.judge_combo.setCurrentIndex(max(0, judge_index))
            self.project_edit.setText(str(options.get("project", "")))
            self.install_script_edit.setText(str(options.get("install_script", "")))
            self.stack.setCurrentIndex(max(0, index))
        else:
            self.algorithm_edit.setText("pearlhash")
            self.stack.setCurrentIndex(0)
            self.runner_combo.currentIndexChanged.connect(self.stack.setCurrentIndex)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _build_data(self) -> dict:
        runner = self.runner_combo.currentData()
        data: dict = {
            "id": self.id_edit.text().strip(),
            "name": self.name_edit.text().strip(),
            "ticker": self.ticker_edit.text().strip(),
            "runner": runner,
            "enabled": self.enabled_check.isChecked(),
            "wallet": self.wallet_edit.text().strip(),
        }
        if runner == "srbminer":
            data["algorithm"] = self.algorithm_edit.text().strip()
            data["pool"] = self.pool_edit.text().strip()
            if self.existing is not None:
                for key in ("pool_id", "auto_pool"):
                    if key in self.existing.options:
                        data[key] = self.existing.options[key]
        else:
            data["network"] = self.network_edit.text().strip()
            data["model"] = self.model_edit.text().strip()
            data["judge"] = self.judge_combo.currentData()
            data["project"] = self.project_edit.text().strip()
            data["install_script"] = self.install_script_edit.text().strip()
        if data["wallet"]:
            data["wallet"] = validate_wallet_value(runner, data["wallet"])
        return data

    def _on_accept(self) -> None:
        try:
            data = self._build_data()
        except ValueError as exc:
            self._show_error(str(exc))
            return
        coin_id = data["id"]
        if self.existing is None and coin_id:
            if (self.config_dir / "coins" / f"{coin_id}.yaml").exists():
                self._show_error(f"Coin id {coin_id!r} already exists.")
                return
        try:
            self.saved_coin = save_coin(self.config_dir, data)
        except ConfigError as exc:
            self._show_error(str(exc))
            return
        self.accept()


class CoinsPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self.report: StatusReport | None = None
        self._busy = False
        self._status_value_label: QLabel | None = None
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        header = QHBoxLayout()
        header.addWidget(
            PageHeading(
                "Coins",
                "Select a coin, then start, stop or switch. Switching confirms the current coin is stopped before starting another.",
            ),
            1,
        )
        self.add_btn = QPushButton("Add coin")
        self.add_btn.clicked.connect(self._add_coin)
        header.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)

        self.list = QListWidget()
        self.list.setObjectName("CoinList")
        self.list.setFixedWidth(250)
        self.list.currentRowChanged.connect(self._selection_changed)
        body.addWidget(self.list)

        right = QVBoxLayout()
        right.setSpacing(12)
        self.detail_card = Card()
        detail_header = QHBoxLayout()
        self.detail_title = label("No coin selected", "CoinName")
        self.detail_badge = Badge("", "stopped")
        self.detail_badge.setVisible(False)
        self.edit_btn = QPushButton("Edit coin")
        self.edit_btn.clicked.connect(self._edit_coin)
        detail_header.addWidget(self.detail_title)
        detail_header.addWidget(self.detail_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        detail_header.addStretch(1)
        detail_header.addWidget(self.edit_btn)
        self.detail_card.layout.addLayout(detail_header)

        separator = QFrame()
        separator.setObjectName("Separator")
        self.detail_card.layout.addWidget(separator)
        self.form = QFormLayout()
        self.form.setSpacing(8)
        self.detail_card.layout.addLayout(self.form)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.clicked.connect(lambda: self._run_action("start"))
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("DangerButton")
        self.stop_btn.clicked.connect(lambda: self._run_action("stop"))
        self.switch_btn = QPushButton("Switch to this coin")
        self.switch_btn.clicked.connect(lambda: self._run_action("switch"))
        button_row.addWidget(self.start_btn)
        button_row.addWidget(self.stop_btn)
        button_row.addWidget(self.switch_btn)
        button_row.addStretch(1)
        self.detail_card.layout.addLayout(button_row)
        right.addWidget(self.detail_card)

        self.action_output = ActionOutput()
        right.addWidget(self.action_output)
        right.addStretch(1)
        body.addLayout(right, 1)
        root.addLayout(body, 1)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_controls()

    def reload(self) -> None:
        selected = self._selected_coin_id()
        self.list.blockSignals(True)
        self.list.clear()
        for coin in self.main.manager.coins.values():
            if not has_wallet_address(coin):
                continue
            item = QListWidgetItem(f"{coin.name} ({coin.ticker})")
            item.setData(Qt.ItemDataRole.UserRole, coin.id)
            self.list.addItem(item)
        if self.list.count():
            index = 0
            if selected:
                for row in range(self.list.count()):
                    if self.list.item(row).data(Qt.ItemDataRole.UserRole) == selected:
                        index = row
                        break
            self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self._selection_changed()

    def select_coin(self, coin_id: str) -> None:
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole) == coin_id:
                self.list.setCurrentRow(row)
                return

    def update_status(self, report: StatusReport) -> None:
        self.report = report
        statuses = {item.id: item for item in report.coins}
        for row in range(self.list.count()):
            item = self.list.item(row)
            coin_id = item.data(Qt.ItemDataRole.UserRole)
            coin = self.main.manager.coins.get(coin_id)
            status = statuses.get(coin_id)
            if coin is None:
                continue
            state = status.state.upper() if status else "?"
            item.setText(f"{coin.name} ({coin.ticker})\n{state}")
        self._update_detail_status()
        self._update_controls()

    def _selected_coin_id(self) -> str | None:
        item = self.list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _selected_coin(self) -> CoinConfig | None:
        return self.main.manager.coins.get(self._selected_coin_id())

    def _selected_status(self):
        coin = self._selected_coin()
        if coin is None or self.report is None:
            return None
        return next((item for item in self.report.coins if item.id == coin.id), None)

    def _clear_form(self) -> None:
        while self.form.count():
            item = self.form.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._status_value_label = None
        self._miner_id_key_label = None
        self._miner_id_value_label = None

    def _add_row(self, key: str, value: str):
        key_label = label(key, "MutedText")
        value_label = label(value, "MutedText")
        value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        value_label.setWordWrap(True)
        self.form.addRow(key_label, value_label)
        return value_label

    def _selection_changed(self) -> None:
        coin = self._selected_coin()
        self._clear_form()
        if coin is None:
            self.detail_title.setText("No coin with a receiving address")
            self.detail_badge.setVisible(False)
            self.edit_btn.setEnabled(False)
            self.action_output.setVisible(False)
            self._add_row("Wallet", "Add a receiving address in Wallet settings to enable mining.")
            self._update_controls()
            return
        self.detail_title.setText(f"{coin.name} ({coin.ticker})")
        self.detail_badge.setVisible(True)
        self.edit_btn.setEnabled(not self._busy)
        self._add_row("Coin ID", coin.id)
        runner_name = "SRBMiner-Multi" if coin.runner == "srbminer" else "Dendra docker kit"
        self._add_row("Runner", runner_name)
        self._add_row("Wallet", coin.wallet or "Not set — open Wallet settings")
        self._add_row("Enabled", "Yes" if coin.enabled else "No")
        for key, value in coin.options.items():
            title = OPTION_LABELS.get(key, key.replace("_", " ").title())
            self._add_row(title, str(value))
        self._status_value_label = self._add_row("Status", "—")
        self._miner_id_key_label = label("Miner ID", "MutedText")
        self._miner_id_value_label = label("", "MutedText")
        self._miner_id_value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._miner_id_value_label.setWordWrap(True)
        self._miner_id_key_label.setVisible(False)
        self._miner_id_value_label.setVisible(False)
        self.form.addRow(self._miner_id_key_label, self._miner_id_value_label)
        self._update_detail_status()
        self._update_controls()

    def _update_detail_status(self) -> None:
        if self._status_value_label is None:
            return
        coin = self._selected_coin()
        status = self._selected_status()
        if coin is None or status is None:
            self._status_value_label.setText("—")
            if self._miner_id_key_label is not None:
                self._miner_id_key_label.setVisible(False)
                self._miner_id_value_label.setVisible(False)
            return
        if self._miner_id_key_label is not None:
            miner_id = status.miner_id.strip() if isinstance(status.miner_id, str) else ""
            if miner_id:
                self._miner_id_value_label.setText(miner_id)
                self._miner_id_key_label.setVisible(True)
                self._miner_id_value_label.setVisible(True)
            else:
                self._miner_id_key_label.setVisible(False)
                self._miner_id_value_label.setVisible(False)
        parts = [status.state]
        if status.pid:
            parts.append(f"PID {status.pid}")
        if status.uptime_s is not None:
            parts.append(f"uptime {format_uptime(status.uptime_s)}")
        if status.error:
            parts.append(status.error)
        self._status_value_label.setText("  ·  ".join(parts))
        if status.running:
            self._status_value_label.setObjectName("AccentText")
            self.detail_badge.set_state("running", "RUNNING")
        elif status.state == "unknown":
            self._status_value_label.setObjectName("HighlightText")
            self.detail_badge.set_state("warn", "UNKNOWN")
        elif not coin.enabled:
            self._status_value_label.setObjectName("MutedText")
            self.detail_badge.set_state("warn", "DISABLED")
        else:
            self._status_value_label.setObjectName("MutedText")
            self.detail_badge.set_state("stopped", "STOPPED")
        repolish(self._status_value_label)

    def _update_controls(self) -> None:
        coin = self._selected_coin()
        status = self._selected_status()
        if coin is None or status is None:
            for button in (self.start_btn, self.stop_btn, self.switch_btn, self.edit_btn):
                button.setEnabled(False)
            return
        self.start_btn.setEnabled(not self._busy and coin.enabled and not status.running)
        self.stop_btn.setEnabled(
            not self._busy and (status.running or status.recorded or status.state == "unknown")
        )
        self.switch_btn.setEnabled(not self._busy and coin.enabled)
        self.edit_btn.setEnabled(not self._busy)
        self.add_btn.setEnabled(not self._busy)

    def _run_action(self, action: str) -> None:
        coin = self._selected_coin()
        if coin is None:
            return
        self.action_output.setVisible(False)
        self.main.run_action(action, coin.id, self._on_action)

    def _on_action(self, result: ActionResult) -> None:
        self.action_output.show_result(result)

    def _add_coin(self) -> None:
        dialog = CoinDialog(self.main.config_dir, None, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved_coin is not None:
            coin_id = dialog.saved_coin.id
            error = self.main.reload_config(select_coin=coin_id)
            if error:
                self.action_output.show_error(error)
            else:
                self.action_output.show_message(f"Saved coin {coin_id}.")

    def _edit_coin(self) -> None:
        coin = self._selected_coin()
        if coin is None:
            return
        dialog = CoinDialog(self.main.config_dir, coin, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved_coin is not None:
            error = self.main.reload_config(select_coin=coin.id)
            if error:
                self.action_output.show_error(error)
            else:
                self.action_output.show_message(f"Saved changes to {coin.id}.")
