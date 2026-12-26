from __future__ import annotations

import copy
import os
import re
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...config import has_wallet_address
from ...vault import (
    VAULT_PATH,
    VaultClient,
    build_initial_payload,
    password_problem,
)
from ..common import Badge, Card, PageHeading, label

WORD_RE = re.compile(r"^[a-z]+$")


class WordEdit(QLineEdit):
    words_pasted = Signal(list)

    def insertFromMimeData(self, source) -> None:
        text = source.text().strip()
        parts = text.split()
        if len(parts) > 1:
            self.words_pasted.emit(parts)
            return
        super().insertFromMimeData(source)


class VaultPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self.client: VaultClient = main_window.vault_client
        self.vault_present = bool(self.client.exists())
        self.unlocked_payload: dict | None = None
        self._busy = False
        self._active_coin_ids: list[str] = []
        self._word_count = 12
        self.word_edits: list[WordEdit] = []
        self.word_cells: list[QWidget] = []
        self._build()

    def _build(self) -> None:
        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        scroll.setWidget(container)
        page_layout.addWidget(scroll)

        root.addWidget(
            PageHeading(
                "Custody vault",
                "Encrypted vault for wallet key tables. Every create, unlock or update operation requires "
                + (
                    "Administrator access (run MinerHub as Administrator)."
                    if os.name == "nt"
                    else "administrator (root) authorisation through pkexec or sudo."
                ),
            )
        )

        notice = Card("NoticeCard")
        notice_title = label("ADMINISTRATOR ACCESS REQUIRED", "CardLabel")
        notice_title.setStyleSheet("color: #F2C86B;")
        notice.layout.addWidget(notice_title)
        if os.name == "nt":
            vault_storage = (
                f"The vault is stored in an Administrator-only location at {VAULT_PATH}. "
                "Run MinerHub as Administrator to create, unlock or save it through the privileged helper. "
                "MinerHub never logs or stores your vault password, administrator password or wallet secrets."
            )
        else:
            vault_storage = (
                "The vault is stored root-only at /var/lib/minerhub/vault.json (directory 0711, file 0600). "
                "Creating, unlocking or saving to it runs a privileged helper; you will be asked for administrator "
                "authentication by the system dialog (pkexec) or via the sudo field below. MinerHub never logs or "
                "stores your vault password, administrator password or wallet secrets."
            )
        notice_text = label(vault_storage, "MutedText")
        notice_text.setWordWrap(True)
        notice.layout.addWidget(notice_text)
        root.addWidget(notice)

        status_card = Card()
        state_row = QHBoxLayout()
        state_row.addWidget(label("VAULT STATUS", "CardLabel"))
        state_row.addStretch(1)
        self.state_badge = Badge("NOT CREATED", "warn")
        state_row.addWidget(self.state_badge)
        status_card.layout.addLayout(state_row)
        self.status_line = label("", "MutedText")
        self.status_line.setWordWrap(True)
        status_card.layout.addWidget(self.status_line)
        encryption_text = label(
            "Encryption: AES-256-GCM authenticated encryption · password KDF: scrypt N=131072, r=8, p=1 "
            "(128 MiB) · random 256-bit master key wrapped under the password key · separate random nonces "
            "for key wrap and payload.",
            "Hint",
        )
        encryption_text.setWordWrap(True)
        status_card.layout.addWidget(encryption_text)
        root.addWidget(status_card)

        access_card = Card()
        access_card.layout.addWidget(label("VAULT ACCESS", "CardLabel"))
        form = QFormLayout()
        form.setSpacing(8)
        self.admin_mode_label = label("", "Hint")
        self.admin_mode_label.setWordWrap(True)
        form.addRow("Administrator access", self.admin_mode_label)
        self.admin_edit = QLineEdit()
        self.admin_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.admin_edit.setPlaceholderText("Sudo password (used only for administrator authentication)")
        form.addRow("Sudo password", self.admin_edit)
        access_card.layout.addLayout(form)

        self.create_section = QWidget()
        create_form = QFormLayout(self.create_section)
        create_form.setContentsMargins(0, 8, 0, 0)
        create_form.setSpacing(8)
        self.new_password_edit = QLineEdit()
        self.new_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_password_edit.setPlaceholderText(
            "Vault password: 12+ chars, 3 of upper/lower/number/symbol"
        )
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_edit.setPlaceholderText("Confirm vault password")
        self.create_btn = QPushButton("Create & activate vault")
        self.create_btn.setObjectName("PrimaryButton")
        self.create_btn.clicked.connect(self._create)
        create_form.addRow("New password", self.new_password_edit)
        create_form.addRow("Confirm", self.confirm_edit)
        create_form.addRow("", self.create_btn)
        access_card.layout.addWidget(self.create_section)

        self.unlock_section = QWidget()
        unlock_form = QFormLayout(self.unlock_section)
        unlock_form.setContentsMargins(0, 8, 0, 0)
        unlock_form.setSpacing(8)
        self.unlock_edit = QLineEdit()
        self.unlock_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.unlock_edit.setPlaceholderText("Vault password")
        self.unlock_btn = QPushButton("Unlock vault")
        self.unlock_btn.setObjectName("PrimaryButton")
        self.unlock_btn.clicked.connect(self._unlock)
        unlock_form.addRow("Vault password", self.unlock_edit)
        unlock_form.addRow("", self.unlock_btn)
        access_card.layout.addWidget(self.unlock_section)

        self.unlocked_section = QWidget()
        unlocked_row = QHBoxLayout(self.unlocked_section)
        unlocked_row.setContentsMargins(0, 8, 0, 0)
        self.lock_btn = QPushButton("Lock vault")
        self.lock_btn.clicked.connect(self._lock)
        unlocked_row.addWidget(self.lock_btn)
        unlocked_row.addStretch(1)
        access_card.layout.addWidget(self.unlocked_section)

        self.message_label = label("", "Hint")
        self.message_label.setWordWrap(True)
        access_card.layout.addWidget(self.message_label)
        root.addWidget(access_card)

        self.tables_card = Card()
        self.tables_card.layout.addWidget(label("VAULT TABLES (DECRYPTED, IN MEMORY ONLY)", "CardLabel"))
        self.tables_label = label("", "MutedText")
        self.tables_label.setWordWrap(True)
        self.tables_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.tables_card.layout.addWidget(self.tables_label)
        root.addWidget(self.tables_card)

        self.secrets_card = Card()
        self.secrets_card.layout.addWidget(label("WALLET SECRETS", "CardLabel"))
        secret_intro = label(
            "Store each active wallet recovery phrase in the encrypted wallet_secrets table. "
            "Secrets are never logged or shown in the tables overview; fields are masked by default.",
            "Hint",
        )
        secret_intro.setWordWrap(True)
        self.secrets_card.layout.addWidget(secret_intro)
        self.secret_overview_label = label("", "MutedText")
        self.secret_overview_label.setWordWrap(True)
        self.secret_overview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.secrets_card.layout.addWidget(self.secret_overview_label)

        secret_form = QFormLayout()
        secret_form.setSpacing(8)
        self.secret_coin_combo = QComboBox()
        self.secret_coin_combo.currentIndexChanged.connect(self._secret_coin_changed)
        secret_form.addRow("Active wallet", self.secret_coin_combo)
        self.secret_status_label = label("", "MutedText")
        self.secret_status_label.setWordWrap(True)
        secret_form.addRow("Secret status", self.secret_status_label)
        self.secrets_card.layout.addLayout(secret_form)

        pill_row = QHBoxLayout()
        pill_row.setSpacing(8)
        pill_row.addWidget(label("Recovery phrase length", "MutedText"))
        self.pill_12 = QPushButton("12 words")
        self.pill_15 = QPushButton("15 words")
        self.pill_24 = QPushButton("24 words")
        self._word_group = QButtonGroup(self)
        self._word_group.setExclusive(True)
        for button in (self.pill_12, self.pill_15, self.pill_24):
            button.setObjectName("PillButton")
            button.setCheckable(True)
            self._word_group.addButton(button)
            pill_row.addWidget(button)
        self.pill_12.setChecked(True)
        self.pill_12.clicked.connect(lambda checked=False: self._set_word_count(12) if checked else None)
        self.pill_15.clicked.connect(lambda checked=False: self._set_word_count(15) if checked else None)
        self.pill_24.clicked.connect(lambda checked=False: self._set_word_count(24) if checked else None)
        pill_row.addSpacing(12)
        self.show_words_btn = QPushButton("Show words")
        self.show_words_btn.setObjectName("PillButton")
        self.show_words_btn.setCheckable(True)
        self.show_words_btn.toggled.connect(self._show_words_toggled)
        pill_row.addWidget(self.show_words_btn)
        pill_row.addStretch(1)
        self.secrets_card.layout.addLayout(pill_row)

        words_grid = QGridLayout()
        words_grid.setHorizontalSpacing(8)
        words_grid.setVerticalSpacing(6)
        self.words_grid = words_grid
        for index in range(24):
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(4)
            number = label(str(index + 1), "Hint")
            number.setFixedWidth(18)
            number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            edit = WordEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText(f"Word {index + 1}")
            edit.words_pasted.connect(self._distribute_words)
            cell_layout.addWidget(number)
            cell_layout.addWidget(edit, 1)
            row = index // 4
            column = index % 4
            words_grid.addWidget(cell, row, column)
            self.word_edits.append(edit)
            self.word_cells.append(cell)
            cell.setVisible(index < 12)
        self.secrets_card.layout.addLayout(words_grid)

        words_hint = label(
            "Paste the full phrase into any word field to fill all fields automatically. Word count and "
            "characters are validated locally; chain-specific checksum and derivation validation will be "
            "added with each signing SDK. Saving requires the vault password and administrator authorisation.",
            "Hint",
        )
        words_hint.setWordWrap(True)
        self.secrets_card.layout.addWidget(words_hint)

        save_form = QFormLayout()
        save_form.setSpacing(8)
        self.secret_vault_password_edit = QLineEdit()
        self.secret_vault_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_vault_password_edit.setPlaceholderText("Vault password to authorize saving this secret")
        save_form.addRow("Vault password", self.secret_vault_password_edit)
        self.save_secret_btn = QPushButton("Save & encrypt secret")
        self.save_secret_btn.setObjectName("PrimaryButton")
        self.save_secret_btn.clicked.connect(self._save_secret)
        save_form.addRow("", self.save_secret_btn)
        self.secrets_card.layout.addLayout(save_form)
        self.secret_message_label = label("", "Hint")
        self.secret_message_label.setWordWrap(True)
        self.secrets_card.layout.addWidget(self.secret_message_label)
        root.addWidget(self.secrets_card)
        root.addStretch(1)
        self._set_word_count(12)
        self._render()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._render()

    def update_status(self, report) -> None:
        pass

    def reload(self) -> None:
        if not self.unlocked_payload:
            self.vault_present = bool(self.client.exists())
        self._render()
        if self.unlocked_payload is not None:
            self._render_secret_panel()

    def _set_message(self, text: str, kind: str = "Hint") -> None:
        self.message_label.setObjectName(kind)
        self.message_label.setText(text)
        style = self.message_label.style()
        style.unpolish(self.message_label)
        style.polish(self.message_label)

    def _set_secret_message(self, text: str, kind: str = "Hint") -> None:
        self.secret_message_label.setObjectName(kind)
        self.secret_message_label.setText(text)
        style = self.secret_message_label.style()
        style.unpolish(self.secret_message_label)
        style.polish(self.secret_message_label)

    def _admin_password(self) -> str | None:
        if self.client.elevation_mode() == "sudo":
            return self.admin_edit.text()
        return None

    def _render(self) -> None:
        mode = self.client.elevation_mode()
        if mode == "admin":
            self.admin_edit.setVisible(False)
            self.admin_mode_label.setText(
                "Administrator access: MinerHub is running elevated as Administrator."
            )
        elif mode == "pkexec":
            self.admin_edit.setVisible(False)
            self.admin_mode_label.setText(
                "Administrator authorisation: the system pkexec dialog will request it when you continue."
            )
        elif mode == "sudo":
            self.admin_edit.setVisible(True)
            self.admin_mode_label.setText(
                "Administrator access uses sudo; enter your sudo password below (kept only for this action)."
            )
        else:
            self.admin_edit.setVisible(False)
            if os.name == "nt":
                self.admin_mode_label.setText(
                    "Administrator access unavailable: restart MinerHub with 'Run as administrator'."
                )
            else:
                self.admin_mode_label.setText(
                    "Administrator access unavailable: install pkexec/polkit or sudo to use the vault."
                )

        if not self.vault_present:
            self.state_badge.set_state("warn", "NOT CREATED")
            self.status_line.setText(
                f"No vault exists at {VAULT_PATH}. Creating it will add all configured coins to an "
                "encrypted coins table; private keys are not generated yet."
            )
            self.create_section.setVisible(True)
            self.unlock_section.setVisible(False)
            self.unlocked_section.setVisible(False)
            self.tables_card.setVisible(False)
            self.secrets_card.setVisible(False)
        elif self.unlocked_payload is None:
            self.state_badge.set_state("stopped", "LOCKED")
            self.status_line.setText(
                f"Vault active at {VAULT_PATH}, currently locked. Unlock it with your vault password "
                "and administrator authorisation."
            )
            self.create_section.setVisible(False)
            self.unlock_section.setVisible(True)
            self.unlocked_section.setVisible(False)
            self.tables_card.setVisible(False)
            self.secrets_card.setVisible(False)
        else:
            self.state_badge.set_state("running", "UNLOCKED / ACTIVE")
            self.status_line.setText(
                f"Vault active and unlocked. Decrypted tables are held in memory only; lock the vault "
                "when you are finished."
            )
            self.create_section.setVisible(False)
            self.unlock_section.setVisible(False)
            self.unlocked_section.setVisible(True)
            self.tables_card.setVisible(True)
            self.secrets_card.setVisible(True)
            self._render_tables()
            self._render_secret_panel()

        enabled = not self._busy and mode is not None
        self.create_btn.setEnabled(enabled)
        self.unlock_btn.setEnabled(enabled)
        self.lock_btn.setEnabled(not self._busy)
        self.save_secret_btn.setEnabled(enabled)
        self.admin_edit.setEnabled(not self._busy)

    def _render_tables(self) -> None:
        payload = self.unlocked_payload or {}
        tables = payload.get("tables") if isinstance(payload, dict) else None
        coins = tables.get("coins") if isinstance(tables, dict) else None
        if not isinstance(coins, dict):
            self.tables_label.setText("Vault payload has no coin table.")
            return
        lines = [f"coins table — {len(coins)} entries"]
        for coin_id, row in coins.items():
            if not isinstance(row, dict):
                continue
            lines.append(
                f"• {row.get('name', coin_id)} ({row.get('ticker', '?')}) · "
                f"address {row.get('address') or 'not set'} · "
                f"keys: {row.get('key_status', 'not_generated')}"
            )
        secrets = tables.get("wallet_secrets") if isinstance(tables, dict) else None
        if isinstance(secrets, dict):
            lines.append(f"wallet_secrets table — {len(secrets)} encrypted secret entries (hidden)")
        else:
            lines.append("wallet_secrets table — 0 encrypted secret entries")
        lines.append(
            "Private key generation and transaction signing are not enabled yet; key slots are placeholders "
            "until per-chain signing SDKs are added."
        )
        self.tables_label.setText("\n".join(lines))

    def _render_secret_panel(self) -> None:
        if self.unlocked_payload is None:
            return
        active = [
            coin
            for coin in self.main.manager.coins.values()
            if has_wallet_address(coin)
        ]
        self._active_coin_ids = [coin.id for coin in active]
        current = self.secret_coin_combo.currentData()
        self.secret_coin_combo.blockSignals(True)
        self.secret_coin_combo.clear()
        for coin in active:
            self.secret_coin_combo.addItem(f"{coin.name} ({coin.ticker})", coin.id)
        index = self.secret_coin_combo.findData(current) if current else -1
        if index < 0 and active:
            index = 0
        if index >= 0:
            self.secret_coin_combo.setCurrentIndex(index)
        self.secret_coin_combo.blockSignals(False)

        tables = self.unlocked_payload.get("tables", {}) if isinstance(self.unlocked_payload, dict) else {}
        secrets = tables.get("wallet_secrets", {}) if isinstance(tables, dict) else {}
        if not isinstance(secrets, dict):
            secrets = {}
        if not active:
            self.secret_overview_label.setText(
                "No active wallets. Add a receiving address in Wallet settings to manage its secret here."
            )
        else:
            lines = []
            for coin in active:
                entry = secrets.get(coin.id)
                if isinstance(entry, dict):
                    count = entry.get("word_count", "?")
                    lines.append(f"• {coin.name} ({coin.ticker}) — secret stored ({count} words, encrypted)")
                else:
                    lines.append(f"• {coin.name} ({coin.ticker}) — secret not stored")
            self.secret_overview_label.setText("\n".join(lines))
        self._update_secret_status()
        has_coin = self.secret_coin_combo.count() > 0
        self.save_secret_btn.setEnabled(has_coin and not self._busy and self.client.elevation_mode() is not None)
        if not has_coin:
            self.secret_status_label.setText("No active wallet selected.")
            self.secret_overview_label.setText(
                "No active wallets. Add a receiving address in Wallet settings to manage its secret here."
            )

    def _selected_secret_coin(self):
        coin_id = self.secret_coin_combo.currentData()
        if not coin_id:
            return None
        return self.main.manager.coins.get(coin_id)

    def _update_secret_status(self) -> None:
        coin = self._selected_secret_coin()
        if coin is None:
            self.secret_status_label.setText("No active wallet selected.")
            return
        tables = self.unlocked_payload.get("tables", {}) if isinstance(self.unlocked_payload, dict) else {}
        secrets = tables.get("wallet_secrets", {}) if isinstance(tables, dict) else {}
        entry = secrets.get(coin.id) if isinstance(secrets, dict) else None
        if isinstance(entry, dict):
            count = entry.get("word_count", "?")
            updated = entry.get("updated_at")
            when = f" · updated {time.strftime('%H:%M:%S', time.localtime(updated))}" if isinstance(updated, (int, float)) else ""
            self.secret_status_label.setText(
                f"Encrypted {count}-word recovery phrase stored for {coin.name}{when}. "
                "Enter a new phrase below to replace it."
            )
        else:
            self.secret_status_label.setText(
                f"No secret stored for {coin.name} ({coin.ticker}) yet. Enter its recovery phrase below."
            )

    def _secret_coin_changed(self) -> None:
        self._clear_secret_fields()
        self._set_secret_message("")
        self._update_secret_status()

    def _clear_secret_fields(self) -> None:
        for edit in self.word_edits:
            edit.clear()
        self.secret_vault_password_edit.clear()

    def _set_word_count(self, count: int) -> None:
        if count not in (12, 15, 24):
            return
        self._word_count = count
        self.pill_12.setChecked(count == 12)
        self.pill_15.setChecked(count == 15)
        self.pill_24.setChecked(count == 24)
        for index, cell in enumerate(self.word_cells):
            cell.setVisible(index < count)
            if index >= count:
                self.word_edits[index].clear()

    def _show_words_toggled(self, checked: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        for edit in self.word_edits:
            edit.setEchoMode(mode)
        self.show_words_btn.setText("Hide words" if checked else "Show words")

    def _distribute_words(self, words: list[str]) -> None:
        cleaned = [str(word).strip().lower() for word in words if str(word).strip()]
        if len(cleaned) not in (12, 15, 24):
            self._set_secret_message(
                f"Pasted {len(cleaned)} words; recovery phrases must be 12, 15 or 24 words.", "ErrorText"
            )
            return
        self._set_word_count(len(cleaned))
        for edit in self.word_edits:
            edit.clear()
        for index, word in enumerate(cleaned):
            self.word_edits[index].setText(word)
        self._set_secret_message(
            f"Filled {len(cleaned)} words. Review the words and save to encrypt them.", "SuccessText"
        )

    def _collect_words(self) -> tuple[list[str] | None, str | None]:
        words = []
        count = self._word_count
        for index in range(count):
            word = self.word_edits[index].text().strip().lower()
            if not word:
                return None, f"Fill all {count} words before saving (word {index + 1} is empty)."
            if not WORD_RE.fullmatch(word):
                return None, f"Word {index + 1} contains invalid characters; use one lowercase word per field."
            words.append(word)
        return words, None

    def _save_secret(self) -> None:
        coin = self._selected_secret_coin()
        if coin is None:
            self._set_secret_message("Select an active wallet first.", "ErrorText")
            return
        words, error = self._collect_words()
        if error:
            self._set_secret_message(error, "ErrorText")
            return
        assert words is not None
        password = self.secret_vault_password_edit.text()
        if not password:
            self._set_secret_message("Enter the vault password to authorize saving this secret.", "ErrorText")
            return
        if self.client.elevation_mode() is None:
            self._set_secret_message("Administrator access is unavailable (pkexec/sudo not found).", "ErrorText")
            return
        admin_password = self._admin_password()
        if self.client.elevation_mode() == "sudo" and not admin_password:
            self._set_secret_message("Enter your sudo password to continue.", "ErrorText")
            return
        count = self._word_count
        payload = copy.deepcopy(self.unlocked_payload or {})
        tables = payload.setdefault("tables", {})
        secrets = tables.setdefault("wallet_secrets", {})
        if not isinstance(secrets, dict):
            secrets = {}
            tables["wallet_secrets"] = secrets
        secrets[coin.id] = {
            "kind": "mnemonic",
            "word_count": count,
            "phrase": " ".join(words),
            "updated_at": time.time(),
        }
        coins_table = tables.setdefault("coins", {})
        if not isinstance(coins_table, dict):
            coins_table = {}
            tables["coins"] = coins_table
        row = coins_table.setdefault(coin.id, {})
        if not isinstance(row, dict):
            row = {}
            coins_table[coin.id] = row
        row.update(
            {
                "name": coin.name,
                "ticker": coin.ticker,
                "address": coin.wallet,
                "key_status": "secret_stored",
                "secret_type": f"mnemonic_{count}",
            }
        )
        self._busy = True
        self._render()
        self._set_secret_message("Waiting for administrator authorisation…")
        self.secret_vault_password_edit.clear()
        self.admin_edit.clear()

        def done(_response) -> None:
            self._busy = False
            self.unlocked_payload = payload
            self._clear_secret_fields()
            self._set_secret_message(
                f"Encrypted {count}-word secret saved for {coin.name}.", "SuccessText"
            )
            self._set_message(
                f"Vault updated: encrypted secret saved for {coin.name}.", "SuccessText"
            )
            self._render()

        def failed(message: str) -> None:
            self._busy = False
            self._set_secret_message(message, "ErrorText")
            self._render()

        self.main.run_background(
            lambda: self.client.update(password, payload, admin_password), done, failed
        )

    def _create(self) -> None:
        password = self.new_password_edit.text()
        confirm = self.confirm_edit.text()
        problem = password_problem(password)
        if problem:
            self._set_message(problem, "ErrorText")
            return
        if password != confirm:
            self._set_message("Password confirmation does not match.", "ErrorText")
            return
        if self.client.elevation_mode() is None:
            self._set_message("Administrator access is unavailable (pkexec/sudo not found).", "ErrorText")
            return
        admin_password = self._admin_password()
        if self.client.elevation_mode() == "sudo" and not admin_password:
            self._set_message("Enter your sudo password to continue.", "ErrorText")
            return
        payload = build_initial_payload(self.main.manager.coins)
        self._busy = True
        self._render()
        self._set_message("Waiting for administrator authorisation…")
        self.new_password_edit.clear()
        self.confirm_edit.clear()
        self.admin_edit.clear()

        def done(response) -> None:
            self._busy = False
            self.vault_present = True
            self.unlocked_payload = payload
            self._set_message(
                "Vault created and activated. Store the vault password safely — it cannot be recovered if lost.",
                "SuccessText",
            )
            self._render()

        def failed(message: str) -> None:
            self._busy = False
            self.vault_present = bool(self.client.exists())
            self._set_message(message, "ErrorText")
            self._render()

        self.main.run_background(lambda: self.client.create(password, payload, admin_password), done, failed)

    def _unlock(self) -> None:
        password = self.unlock_edit.text()
        if not password:
            self._set_message("Enter the vault password.", "ErrorText")
            return
        if self.client.elevation_mode() is None:
            self._set_message("Administrator access is unavailable (pkexec/sudo not found).", "ErrorText")
            return
        admin_password = self._admin_password()
        if self.client.elevation_mode() == "sudo" and not admin_password:
            self._set_message("Enter your sudo password to continue.", "ErrorText")
            return
        self._busy = True
        self._render()
        self._set_message("Waiting for administrator authorisation…")
        self.unlock_edit.clear()
        self.admin_edit.clear()

        def done(response) -> None:
            self._busy = False
            self.unlocked_payload = response.get("payload") if isinstance(response, dict) else None
            if not isinstance(self.unlocked_payload, dict):
                self.unlocked_payload = None
                self._set_message("Vault helper returned no payload.", "ErrorText")
            else:
                self._set_message("Vault unlocked. Decrypted tables are in memory only.", "SuccessText")
            self._render()

        def failed(message: str) -> None:
            self._busy = False
            self._set_message(message, "ErrorText")
            self._render()

        self.main.run_background(lambda: self.client.unlock(password, admin_password), done, failed)

    def _lock(self) -> None:
        self.unlocked_payload = None
        self.new_password_edit.clear()
        self.confirm_edit.clear()
        self.unlock_edit.clear()
        self.admin_edit.clear()
        self._clear_secret_fields()
        self._set_secret_message("")
        self._set_message("Vault locked. Decrypted tables were cleared from memory.")
        self._render()
