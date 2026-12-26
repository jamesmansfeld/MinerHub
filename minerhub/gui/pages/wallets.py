from __future__ import annotations

import html
import time
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ... import wallet_creation
from ...config import ConfigError, update_coin_wallet
from ...theme import ACCENT
from ...wallet import WalletValue, crypto_decimals, format_aud, format_crypto
from ...walletcheck import validate_wallet_value
from ..common import Card, PageHeading, label


def open_wallet_url(url: str) -> bool:
    if QDesktopServices.openUrl(QUrl(url)):
        return True
    try:
        wallet_creation.open_host_url(url)
        return True
    except wallet_creation.WalletCreationError:
        return False


class CreateWalletDialog(QDialog):
    def __init__(self, main_window, coin, guide: wallet_creation.CreationGuide, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.main = main_window
        self.coin = coin
        self.guide = guide
        self.saved_address: str | None = None
        self.setWindowTitle(guide.title)
        self.setModal(True)
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        title = label(guide.title, "CoinName")
        title.setStyleSheet("font-size: 20px;")
        root.addWidget(title)

        instructions = label(guide.instructions, "MutedText")
        instructions.setWordWrap(True)
        instructions.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(instructions)

        self.link_label: QLabel | None = None
        if guide.url:
            self.link_label = QLabel(
                f'<a href="{html.escape(guide.url)}" style="color:{ACCENT};">{html.escape(guide.url)}</a>'
            )
            self.link_label.setTextFormat(Qt.TextFormat.RichText)
            self.link_label.setOpenExternalLinks(True)
            self.link_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            root.addWidget(self.link_label)
            reopen = QPushButton("Open wallet page again")
            reopen.clicked.connect(self._reopen_url)
            root.addWidget(reopen, 0, Qt.AlignmentFlag.AlignLeft)

        input_label = label("New public address", "CardLabel")
        root.addWidget(input_label)
        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText("Public address only — never a seed phrase or private key")
        root.addWidget(self.address_edit)
        hint = label(
            "MinerHub never asks for, reads, logs or stores seed phrases, private keys or passphrases.",
            "Hint",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.error_label = label("", "ErrorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save address")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._save)
        buttons.addWidget(close_btn)
        buttons.addWidget(save_btn)
        root.addLayout(buttons)

    def _reopen_url(self) -> None:
        if self.guide.url and not open_wallet_url(self.guide.url):
            self._show_error(f"Could not open the browser. Open {self.guide.url} manually.")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _save(self) -> None:
        try:
            address = validate_wallet_value(self.coin.runner, self.address_edit.text())
        except ValueError as exc:
            self._show_error(str(exc))
            return
        try:
            update_coin_wallet(self.main.config_dir, self.coin.id, address)
        except ConfigError as exc:
            self._show_error(str(exc))
            return
        error = self.main.reload_config()
        if error:
            self._show_error(error)
            return
        self.saved_address = address
        self.accept()


class WalletSettingsPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self._rows: dict[str, dict[str, Any]] = {}
        self.wallet_values: dict[str, WalletValue] = {}
        self._busy = False
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        header = QHBoxLayout()
        header.addWidget(
            PageHeading(
                "Wallet settings",
                "One public address per coin, with its on-chain balance and AUD worth. Used as <address>.<worker> for Pearl and passed as --wallet to the Dendra installer.",
            ),
            1,
        )
        self.refresh_btn = QPushButton("Refresh balances")
        self.refresh_btn.clicked.connect(lambda: self.main.refresh_wallets(force=True))
        header.addWidget(self.refresh_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        notice = Card("NoticeCard")
        notice_title = label("PUBLIC ADDRESSES ONLY", "CardLabel")
        notice_title.setStyleSheet("color: #F2C86B;")
        notice.layout.addWidget(notice_title)
        notice_text = label(
            "MinerHub never asks for, reads, stores or logs seed phrases or private keys. "
            "Paste only the public wallet address. The official miner validates the full address when it starts.",
            "MutedText",
        )
        notice_text.setWordWrap(True)
        notice.layout.addWidget(notice_text)
        root.addWidget(notice)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        self.rows_layout = QVBoxLayout(container)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(12)
        self.rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for row in self._rows.values():
            row["input"].setEnabled(not busy)
            row["button"].setEnabled(not busy)
            row["create"].setEnabled(not busy)

    def reload(self) -> None:
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows.clear()
        for coin in self.main.manager.coins.values():
            card = Card()
            header = QHBoxLayout()
            name = label(coin.name, "CoinName")
            name.setStyleSheet("font-size: 18px;")
            header.addWidget(name)
            header.addWidget(label(f"· {coin.ticker}", "Ticker"), 0, Qt.AlignmentFlag.AlignVCenter)
            header.addStretch(1)
            create_btn = QPushButton("Create wallet")
            create_btn.setToolTip(
                "Open the official wallet creator in a terminal or browser. "
                "MinerHub never sees seed phrases or keys."
            )
            create_btn.setStyleSheet("padding: 6px 12px; font-size: 12px;")
            create_btn.clicked.connect(lambda checked=False, cid=coin.id: self._create_wallet(cid))
            header.addWidget(create_btn)
            card.layout.addLayout(header)

            if coin.runner == "dendra":
                hint_text = (
                    "Dendra payout address (starts with dendra1). MinerHub never creates wallets "
                    "or shows 24-word recovery phrases."
                )
            elif coin.id == "pearl":
                hint_text = (
                    "Pool wallet address. Pearl is started with --wallet <address>.<worker>. "
                    "Balance from the official Pearl Blockbook indexer."
                )
            else:
                hint_text = (
                    f"Public {coin.name} ({coin.ticker}) wallet address. Used as the pool username "
                    f"(<address>.<worker>) when mining {coin.name}. "
                    "Balance from public explorer APIs; price from CoinGecko."
                )
            hint = label(hint_text, "Hint")
            hint.setWordWrap(True)
            card.layout.addWidget(hint)

            row_layout = QHBoxLayout()
            row_layout.setSpacing(10)
            wallet_input = QLineEdit()
            wallet_input.setPlaceholderText("Enter public wallet address")
            if coin.wallet and coin.wallet.lower() != "new":
                wallet_input.setText(coin.wallet)
            save_btn = QPushButton("Save address")
            save_btn.setObjectName("PrimaryButton")
            save_btn.clicked.connect(lambda checked=False, cid=coin.id: self._save(cid))
            row_layout.addWidget(wallet_input, 1)
            row_layout.addWidget(save_btn)
            card.layout.addLayout(row_layout)

            stats_row = QHBoxLayout()
            stats_row.setSpacing(18)
            balance_label = label("Balance: —", "BalanceText")
            worth_label = label("Worth: —", "MutedText")
            stats_row.addWidget(balance_label)
            stats_row.addWidget(worth_label)
            stats_row.addStretch(1)
            card.layout.addLayout(stats_row)

            meta_label = label("", "Hint")
            meta_label.setWordWrap(True)
            card.layout.addWidget(meta_label)

            status = label("", "Hint")
            status.setWordWrap(True)
            status.setVisible(False)
            card.layout.addWidget(status)

            self.rows_layout.addWidget(card)
            self._rows[coin.id] = {
                "input": wallet_input,
                "button": save_btn,
                "create": create_btn,
                "status": status,
                "balance": balance_label,
                "worth": worth_label,
                "meta": meta_label,
                "name": coin.name,
            }
        self._apply_wallet_values()
        self.set_busy(self._busy)

    def _set_status(self, coin_id: str, text: str, kind: str) -> None:
        row = self._rows.get(coin_id)
        if row is None:
            return
        status: QLabel = row["status"]
        status.setObjectName(kind)
        status.setText(text)
        status.setVisible(bool(text))

    def _create_wallet(self, coin_id: str) -> None:
        coin = self.main.manager.coins.get(coin_id)
        if coin is None:
            return
        guide = wallet_creation.create_guide(coin, self.main.manager.settings)
        if guide.error:
            QMessageBox.warning(self, guide.title, guide.error)
            self._set_status(coin_id, guide.error, "ErrorText")
            return
        try:
            if guide.url:
                if not open_wallet_url(guide.url):
                    raise wallet_creation.WalletCreationError(
                        f"Could not open the browser. Open {guide.url} manually."
                    )
            elif guide.argv:
                wallet_creation.launch_terminal(guide.argv, guide.cwd)
        except wallet_creation.WalletCreationError as exc:
            QMessageBox.warning(self, guide.title, str(exc))
            self._set_status(coin_id, str(exc), "ErrorText")
            return
        dialog = CreateWalletDialog(self.main, coin, guide, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved_address:
            self._set_status(coin_id, f"Saved public address for {coin.name}.", "SuccessText")

    def _save(self, coin_id: str) -> None:
        row = self._rows.get(coin_id)
        coin = self.main.manager.coins.get(coin_id)
        if row is None or coin is None:
            return
        try:
            address = validate_wallet_value(coin.runner, row["input"].text())
        except ValueError as exc:
            self._set_status(coin_id, str(exc), "ErrorText")
            return
        try:
            update_coin_wallet(self.main.config_dir, coin_id, address)
        except ConfigError as exc:
            self._set_status(coin_id, str(exc), "ErrorText")
            return
        error = self.main.reload_config()
        if error:
            self._set_status(coin_id, error, "ErrorText")
            return
        self._set_status(coin_id, f"Saved public address for {coin.name}.", "SuccessText")

    def update_wallets(self, values: dict[str, WalletValue]) -> None:
        self.wallet_values = dict(values)
        self._apply_wallet_values()

    def _apply_wallet_values(self) -> None:
        for coin_id, row in self._rows.items():
            coin = self.main.manager.coins.get(coin_id)
            if coin is None:
                continue
            value = self.wallet_values.get(coin_id)
            if value is None:
                row["balance"].setText("Balance: —")
                row["worth"].setText("Worth: —")
                row["meta"].setText("")
                continue
            if value.balance is not None:
                decimals = crypto_decimals(coin)
                row["balance"].setText(
                    f"Balance: {format_crypto(value.balance, decimals)} {coin.ticker}"
                )
            else:
                row["balance"].setText("Balance: —")
            if value.value_aud is not None:
                row["worth"].setText(f"Worth: {format_aud(value.value_aud)}")
            else:
                row["worth"].setText("Worth: —")
            parts: list[str] = []
            if value.balance_error:
                parts.append(value.balance_error)
            if value.price_error:
                parts.append(value.price_error)
            elif value.price_aud is not None:
                price_text = f"{format_aud(value.price_aud)} per {coin.ticker} · {value.price_source}"
                if value.fx_source:
                    price_text += f" · FX {value.fx_source}"
                parts.append(price_text)
            if value.updated_at:
                parts.append("updated " + time.strftime("%H:%M:%S", time.localtime(value.updated_at)))
            row["meta"].setText(" · ".join(parts))

    def update_status(self, report) -> None:
        pass
