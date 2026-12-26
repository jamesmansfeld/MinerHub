from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ... import wallet_creation
from ...config import has_wallet_address
from ...walletcheck import DENDRA_ADDRESS_RE
from ..common import Card, PageHeading, label, repolish
from .wallets import open_wallet_url

SUPPORTED_SEND_COINS = {"ethereum-classic", "dendra"}
ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
ZERO_ADDRESS = "0x" + "0" * 40
WEI_PER_ETC = Decimal(10) ** 18
UDNDR_PER_DNDR = Decimal(10) ** 6


class SendPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self._busy = False
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        root.addWidget(
            PageHeading(
                "Send",
                "Send cryptocurrency from your vault. Sending uses the stored recovery phrase inside the "
                "root vault helper and requires both the vault password and administrator authorisation.",
            )
        )

        notice = Card("NoticeCard")
        notice_title = label("SENDING ENABLED FOR ETHEREUM CLASSIC (ETC) AND DENDRA (DNDR)", "CardLabel")
        notice_title.setStyleSheet("color: #F2C86B;")
        notice.layout.addWidget(notice_title)
        notice_text = label(
            "Transactions are derived from the stored 12/15/24-word recovery phrase (ETC m/44'/61'/0'/0/0, "
            "Dendra m/44'/118'/0'/0/0), signed inside the privileged vault helper, and broadcast through the "
            "official ETC RPC or Dendra REST endpoints. Every send requires your vault password and administrator "
            "approval (pkexec dialog or sudo password). Other coins still need their per-chain signing SDKs — "
            "use their official wallet until then.",
            "MutedText",
        )
        notice_text.setWordWrap(True)
        notice.layout.addWidget(notice_text)
        root.addWidget(notice)

        form_card = Card()
        form_card.layout.addWidget(label("SEND TRANSACTION", "CardLabel"))
        form = QFormLayout()
        form.setSpacing(10)

        self.coin_combo = QComboBox()
        self.coin_combo.setMinimumWidth(200)
        self.coin_combo.currentIndexChanged.connect(self._coin_changed)
        form.addRow("Coin", self.coin_combo)

        self.from_edit = QLineEdit()
        self.from_edit.setReadOnly(True)
        self.from_edit.setPlaceholderText("No receiving address selected")
        form.addRow("From address", self.from_edit)

        self.recipient_edit = QLineEdit()
        self.recipient_edit.setPlaceholderText("Recipient public address")
        form.addRow("Recipient", self.recipient_edit)

        amount_row = QHBoxLayout()
        amount_row.setSpacing(8)
        self.amount_edit = QLineEdit()
        self.amount_edit.setPlaceholderText("0.00000000")
        self.ticker_label = label("", "MutedText")
        amount_row.addWidget(self.amount_edit, 1)
        amount_row.addWidget(self.ticker_label)
        form.addRow("Amount", amount_row)

        self.fee_label = label("—", "MutedText")
        form.addRow("Network fee", self.fee_label)

        self.vault_password_edit = QLineEdit()
        self.vault_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.vault_password_edit.setPlaceholderText("Vault password (required to decrypt the signing secret)")
        form.addRow("Vault password", self.vault_password_edit)

        self.admin_mode_label = label("", "Hint")
        self.admin_mode_label.setWordWrap(True)
        form.addRow("Administrator access", self.admin_mode_label)
        self.admin_password_edit = QLineEdit()
        self.admin_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.admin_password_edit.setPlaceholderText("Sudo password (for administrator authentication)")
        form.addRow("Sudo password", self.admin_password_edit)
        form_card.layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.open_wallet_btn = QPushButton("Open official wallet")
        self.open_wallet_btn.clicked.connect(self._open_official_wallet)
        self.settings_btn = QPushButton("Wallet settings")
        self.settings_btn.clicked.connect(lambda: self.main.open_wallets_page())
        buttons.addWidget(self.open_wallet_btn)
        buttons.addWidget(self.settings_btn)
        buttons.addStretch(1)
        self.send_btn = QPushButton("Send ETC")
        self.send_btn.setObjectName("PrimaryButton")
        self.send_btn.clicked.connect(self._send)
        self.send_btn.setEnabled(False)
        buttons.addWidget(self.send_btn)
        form_card.layout.addLayout(buttons)

        self.status_label = label("", "Hint")
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form_card.layout.addWidget(self.status_label)
        root.addWidget(form_card)
        root.addStretch(1)
        self._render_admin()
        self._update_buttons()

    def _set_status(self, text: str, kind: str = "Hint") -> None:
        self.status_label.setObjectName(kind)
        self.status_label.setText(text)
        repolish(self.status_label)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_buttons()

    def update_status(self, report) -> None:
        pass

    def reload(self) -> None:
        current = self.coin_combo.currentData()
        self.coin_combo.blockSignals(True)
        self.coin_combo.clear()
        for coin in self.main.manager.coins.values():
            if has_wallet_address(coin):
                self.coin_combo.addItem(f"{coin.name} ({coin.ticker})", coin.id)
        index = self.coin_combo.findData(current) if current else -1
        if index < 0 and self.coin_combo.count():
            index = 0
        if index >= 0:
            self.coin_combo.setCurrentIndex(index)
        self.coin_combo.blockSignals(False)
        self._render_admin()
        self._coin_changed()

    def _selected_coin(self):
        coin_id = self.coin_combo.currentData()
        if not coin_id:
            return None
        return self.main.manager.coins.get(coin_id)

    def _render_admin(self) -> None:
        mode = self.main.vault_client.elevation_mode()
        if mode == "admin":
            self.admin_password_edit.setVisible(False)
            self.admin_mode_label.setText(
                "Administrator access: MinerHub is running elevated as Administrator."
            )
        elif mode == "pkexec":
            self.admin_password_edit.setVisible(False)
            self.admin_mode_label.setText(
                "Administrator authorisation: the system pkexec dialog will request it when you send."
            )
        elif mode == "sudo":
            self.admin_password_edit.setVisible(True)
            self.admin_mode_label.setText(
                "Administrator access uses sudo; enter your sudo password below (kept only for this action)."
            )
        else:
            self.admin_password_edit.setVisible(False)
            if os.name == "nt":
                self.admin_mode_label.setText(
                    "Administrator access unavailable: restart MinerHub with 'Run as administrator'."
                )
            else:
                self.admin_mode_label.setText(
                    "Administrator access unavailable: install pkexec/polkit or sudo to send."
                )

    def _coin_changed(self) -> None:
        coin = self._selected_coin()
        self.recipient_edit.clear()
        self.amount_edit.clear()
        self.vault_password_edit.clear()
        self.admin_password_edit.clear()
        self._set_status("")
        if coin is None or not has_wallet_address(coin):
            self.from_edit.setText("")
            self.ticker_label.setText("")
            self.fee_label.setText("—")
            self._update_buttons()
            return
        self.from_edit.setText(coin.wallet)
        self.ticker_label.setText(coin.ticker)
        if coin.id == "ethereum-classic":
            self.fee_label.setText("Fetched from ETC RPC at send time")
            tooltip = (
                "Signs and broadcasts an ETC transfer from the stored vault recovery phrase. "
                "Requires the vault password and administrator approval."
            )
        elif coin.id == "dendra":
            self.fee_label.setText("0.0005 DNDR (500 udndr network fee, 200,000 gas)")
            tooltip = (
                "Signs and broadcasts a DNDR transfer from the stored vault recovery phrase. "
                "Requires the vault password and administrator approval."
            )
        else:
            self.fee_label.setText("— (sending not enabled for this coin)")
            tooltip = (
                "In-app sending is only enabled for Ethereum Classic (ETC) in this build; "
                "use the official wallet for this coin."
            )
            self._set_status(tooltip, "Hint")
        self.send_btn.setToolTip(tooltip)
        self._update_buttons()

    def _update_buttons(self) -> None:
        coin = self._selected_coin()
        mode = self.main.vault_client.elevation_mode()
        ready = coin is not None and has_wallet_address(coin) and not self._busy
        self.open_wallet_btn.setEnabled(ready)
        self.settings_btn.setEnabled(not self._busy)
        supported = coin is not None and coin.id in SUPPORTED_SEND_COINS
        if coin is not None and coin.id == "ethereum-classic":
            self.send_btn.setText("Send ETC")
        elif coin is not None and coin.id == "dendra":
            self.send_btn.setText("Send DNDR")
        else:
            self.send_btn.setText("Send (not enabled)")
        self.send_btn.setEnabled(ready and supported and mode is not None)

    def _open_official_wallet(self) -> None:
        coin = self._selected_coin()
        if coin is None:
            return
        guide = wallet_creation.create_guide(coin, self.main.manager.settings)
        if guide.error:
            self._set_status(guide.error, "ErrorText")
            return
        try:
            if guide.url:
                if not open_wallet_url(guide.url):
                    raise wallet_creation.WalletCreationError(
                        f"Could not open the browser. Open {guide.url} manually."
                    )
                self._set_status(f"Opened the official {coin.name} wallet page in your browser.")
            elif guide.argv:
                wallet_creation.launch_terminal(guide.argv, guide.cwd)
                self._set_status(f"Opened the official {coin.name} wallet in a terminal window.")
            else:
                self._set_status("No official wallet launcher is configured for this coin.", "ErrorText")
        except wallet_creation.WalletCreationError as exc:
            self._set_status(str(exc), "ErrorText")

    def _parse_amount_units(self, decimals: int, unit_name: str) -> tuple[int | None, str | None]:
        text = self.amount_edit.text().strip()
        if not text:
            return None, "Enter an amount to send."
        try:
            amount = Decimal(text)
        except InvalidOperation:
            return None, "Invalid amount."
        if not amount.is_finite() or amount <= 0:
            return None, "Amount must be greater than zero."
        atomic_decimal = amount * (Decimal(10) ** decimals)
        if atomic_decimal != atomic_decimal.to_integral_value():
            return None, f"Amount supports at most {decimals} decimal places for {unit_name}."
        atomic = int(atomic_decimal)
        if atomic <= 0:
            return None, "Amount is too small."
        return atomic, None

    def _send(self) -> None:
        if self._busy:
            return
        coin = self._selected_coin()
        if coin is None or not has_wallet_address(coin):
            self._set_status("Select a wallet with a receiving address.", "ErrorText")
            return
        if coin.id not in SUPPORTED_SEND_COINS:
            self._set_status(
                "In-app sending is only enabled for Ethereum Classic (ETC) and Dendra (DNDR) in this build. "
                "Use the official wallet for this coin.",
                "ErrorText",
            )
            return
        to_address = self.recipient_edit.text().strip()
        amount_atomic: int | None = None
        if coin.id == "ethereum-classic":
            if not ADDRESS_RE.fullmatch(to_address):
                self._set_status(
                    "Enter a valid ETC recipient address (0x followed by 40 hex characters).", "ErrorText"
                )
                return
            if to_address.lower() == ZERO_ADDRESS:
                self._set_status("Refusing to send to the zero address.", "ErrorText")
                return
            amount_atomic, amount_error = self._parse_amount_units(18, "ETC")
            send_action = "send_etc"
        elif coin.id == "dendra":
            recipient = to_address.lower()
            if not DENDRA_ADDRESS_RE.fullmatch(recipient):
                self._set_status(
                    "Enter a valid Dendra recipient address (dendra1 followed by 38 to 90 bech32 characters).",
                    "ErrorText",
                )
                return
            if recipient == coin.wallet.lower():
                self._set_status("Recipient must be a different Dendra address.", "ErrorText")
                return
            to_address = recipient
            amount_atomic, amount_error = self._parse_amount_units(6, "DNDR")
            send_action = "send_dendra"
        else:
            self._set_status("Sending is not enabled for this coin in this build.", "ErrorText")
            return
        if amount_error:
            self._set_status(amount_error, "ErrorText")
            return
        assert amount_atomic is not None
        vault_password = self.vault_password_edit.text()
        if not vault_password:
            self._set_status("Enter your vault password to authorize signing.", "ErrorText")
            return
        mode = self.main.vault_client.elevation_mode()
        if mode is None:
            self._set_status(
                "Administrator access is unavailable."
                + (
                    " Restart MinerHub with 'Run as administrator'."
                    if os.name == "nt"
                    else " Install pkexec/polkit or sudo."
                ),
                "ErrorText",
            )
            return
        admin_password = self.admin_password_edit.text() if mode == "sudo" else None
        if mode == "sudo" and not admin_password:
            self._set_status("Enter your sudo password to authorize the transaction.", "ErrorText")
            return
        self._busy = True
        self._update_buttons()
        self._set_status(
            "Verifying vault password, waiting for administrator authorisation, signing and broadcasting…",
            "Hint",
        )
        self.vault_password_edit.clear()
        self.admin_password_edit.clear()

        def done(response) -> None:
            self._busy = False
            tx_hash = response.get("tx_hash", "?") if isinstance(response, dict) else "?"
            status = response.get("status", "pending") if isinstance(response, dict) else "pending"
            if status == "failed":
                self._set_status(f"Transaction failed on-chain: {tx_hash}", "ErrorText")
            else:
                self._set_status(
                    f"Transaction broadcast: {tx_hash} ({status}).", "SuccessText"
                )
            self.recipient_edit.clear()
            self.amount_edit.clear()
            self._update_buttons()

        def failed(message: str) -> None:
            self._busy = False
            self._set_status(message, "ErrorText")
            self._update_buttons()

        if send_action == "send_etc":
            worker = lambda: self.main.vault_client.send_etc(
                vault_password, coin.id, to_address, str(amount_atomic), admin_password
            )
        else:
            worker = lambda: self.main.vault_client.send_dendra(
                vault_password, coin.id, to_address, str(amount_atomic), admin_password
            )
        self.main.run_background(worker, done, failed)
