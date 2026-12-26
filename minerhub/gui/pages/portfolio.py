from __future__ import annotations

import time
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...config import has_wallet_address
from ...theme import ACCENT, DANGER, HIGHLIGHT, TEXT_MUTED
from ...wallet import WalletValue, crypto_decimals, format_aud, format_crypto
from ..common import Card, PageHeading, label

COLUMNS = ["Coin", "Receiving address", "Balance", "Price (AUD)", "Worth (AUD)", "Status"]


class PortfolioPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self.wallet_values: dict[str, WalletValue] = {}
        self._coin_ids: list[str] = []
        self._busy = False
        self._updating = False
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(
            PageHeading(
                "Portfolio",
                "All your wallets in one dashboard: public receiving address, exact on-chain balance and AUD worth. "
                "Watch-only — MinerHub only stores public addresses here, never private keys or seed phrases.",
            ),
            1,
        )
        self.refresh_btn = QPushButton("Refresh balances")
        self.refresh_btn.clicked.connect(lambda: self.main.refresh_wallets(force=True))
        header.addWidget(self.refresh_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        total_card = Card()
        total_header = QHBoxLayout()
        total_header.addWidget(label("TOTAL PORTFOLIO VALUE", "CardLabel"))
        total_header.addStretch(1)
        self.updated_label = label("", "Hint")
        total_header.addWidget(self.updated_label)
        total_card.layout.addLayout(total_header)
        self.total_label = label("—", "BigValue")
        total_card.layout.addWidget(self.total_label)
        self.total_note = label("", "Hint")
        self.total_note.setWordWrap(True)
        total_card.layout.addWidget(self.total_note)
        root.addWidget(total_card)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("PortfolioTable")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setMinimumHeight(280)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_detail)
        root.addWidget(self.table, 1)

        detail_card = Card()
        detail_header = QHBoxLayout()
        detail_header.setSpacing(8)
        detail_header.addWidget(label("SELECTED COIN DETAILS", "CardLabel"))
        detail_header.addStretch(1)
        self.copy_btn = QPushButton("Copy address")
        self.copy_btn.clicked.connect(self._copy_address)
        self.copy_btn.setEnabled(False)
        detail_header.addWidget(self.copy_btn)
        self.settings_btn = QPushButton("Wallet settings")
        self.settings_btn.clicked.connect(lambda: self.main.open_wallets_page())
        detail_header.addWidget(self.settings_btn)
        detail_card.layout.addLayout(detail_header)
        self.detail_label = label("Select a coin to see its address, balance source and price details.", "MutedText")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_card.layout.addWidget(self.detail_label)
        root.addWidget(detail_card)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.refresh_btn.setEnabled(not busy)

    def update_status(self, report) -> None:
        pass

    def update_wallets(self, values: dict[str, WalletValue]) -> None:
        self.wallet_values = dict(values)
        self._render()

    def reload(self) -> None:
        self._updating = True
        try:
            coins = list(self.main.manager.coins.values())
            self._coin_ids = [coin.id for coin in coins]
            self.table.setRowCount(len(coins))
            for row, coin in enumerate(coins):
                coin_item = QTableWidgetItem(f"{coin.name} ({coin.ticker})")
                self.table.setItem(row, 0, coin_item)
                for column in range(1, len(COLUMNS)):
                    self.table.setItem(row, column, QTableWidgetItem("—"))
            if coins:
                self.table.selectRow(0)
        finally:
            self._updating = False
        self._render()

    def _set_item(self, row: int, column: int, text: str, tooltip: str = "", color: str | None = None) -> None:
        item = self.table.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, column, item)
        item.setText(text)
        item.setToolTip(tooltip or text)
        if color is not None:
            item.setForeground(QColor(color))

    def _status_for(self, coin, value: WalletValue | None) -> tuple[str, str]:
        if not has_wallet_address(coin):
            return "No receiving address", ""
        if value is None:
            return "Loading…", ""
        errors = " · ".join(part for part in (value.balance_error, value.price_error) if part)
        if value.balance_error and value.price_error:
            return "Balance & price unavailable", errors
        if value.balance_error:
            return "Balance unavailable", errors
        if value.price_error:
            return "Price unavailable", errors
        if value.value_aud is not None:
            return "OK", ""
        if value.balance is not None:
            return "Worth unavailable", errors
        return "No data", errors

    def _render(self) -> None:
        total = Decimal(0)
        counted = 0
        latest_updated: float | None = None
        coins = [self.main.manager.coins.get(coin_id) for coin_id in self._coin_ids]
        for row, coin in enumerate(coins):
            if coin is None:
                continue
            value = self.wallet_values.get(coin.id)
            has_address = has_wallet_address(coin)
            address_text = coin.wallet if has_address else "Not set"
            self._set_item(row, 0, f"{coin.name} ({coin.ticker})")
            self._set_item(row, 1, address_text, coin.wallet if has_address else "No receiving address configured")

            balance_text = "—"
            price_text = "—"
            worth_text = "—"
            if has_address and value is not None:
                if value.balance is not None:
                    balance_text = f"{format_crypto(value.balance, crypto_decimals(coin))} {coin.ticker}"
                if value.price_aud is not None:
                    price_text = format_aud(value.price_aud)
                if value.value_aud is not None:
                    worth_text = format_aud(value.value_aud)
                    total += value.value_aud
                    counted += 1
                if value.updated_at:
                    latest_updated = value.updated_at if latest_updated is None else max(latest_updated, value.updated_at)

            status_text, status_tooltip = self._status_for(coin, value)
            if status_text == "OK":
                color = ACCENT
            elif status_text in ("No receiving address", "Loading…"):
                color = TEXT_MUTED
            elif status_text == "Price unavailable" or status_text == "Worth unavailable":
                color = HIGHLIGHT
            else:
                color = DANGER if has_address else TEXT_MUTED

            self._set_item(row, 2, balance_text)
            self._set_item(row, 3, price_text)
            self._set_item(row, 4, worth_text)
            self._set_item(row, 5, status_text, status_tooltip or status_text, color)

        if counted:
            self.total_label.setText(format_aud(total))
            note = f"From {counted} coin{'s' if counted != 1 else ''} with a known balance"
            self.total_note.setText(note)
        else:
            self.total_label.setText("—")
            self.total_note.setText(
                "No coin balances available yet. Add receiving addresses in Wallet settings to see your portfolio."
            )
        if latest_updated is not None:
            self.updated_label.setText("updated " + time.strftime("%H:%M:%S", time.localtime(latest_updated)))
        else:
            self.updated_label.setText("")
        self._update_detail()

    def _copy_address(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._coin_ids):
            return
        coin = self.main.manager.coins.get(self._coin_ids[row])
        if coin is None or not has_wallet_address(coin):
            return
        QApplication.clipboard().setText(coin.wallet)
        self.copy_btn.setText("Copied")
        from PySide6.QtCore import QTimer

        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy address"))

    def _update_detail(self) -> None:
        if self._updating:
            return
        row = self.table.currentRow()
        if row < 0 or row >= len(self._coin_ids):
            self.detail_label.setText("Select a coin to see its address, balance source and price details.")
            self.copy_btn.setEnabled(False)
            return
        coin = self.main.manager.coins.get(self._coin_ids[row])
        if coin is None:
            self.detail_label.setText("Select a coin to see its address, balance source and price details.")
            self.copy_btn.setEnabled(False)
            return
        self.copy_btn.setEnabled(has_wallet_address(coin))
        value = self.wallet_values.get(coin.id)
        lines = [f"{coin.name} ({coin.ticker}) — {coin.wallet if has_wallet_address(coin) else 'No receiving address set'}"]
        if not has_wallet_address(coin):
            lines.append("Add a public receiving address in Wallet settings to track this coin.")
        elif value is None:
            lines.append("Balance and price are loading…")
        else:
            if value.balance is not None:
                lines.append(
                    f"Balance: {format_crypto(value.balance, crypto_decimals(coin))} {coin.ticker} (public explorer lookup)"
                )
            elif value.balance_error:
                lines.append(f"Balance: {value.balance_error}")
            if value.price_aud is not None:
                price_line = f"Price: {format_aud(value.price_aud)} · {value.price_source}"
                if value.fx_source:
                    price_line += f" · FX {value.fx_source}"
                if value.fx_rate is not None:
                    price_line += f" ({value.fx_rate:.4f} USD/AUD)"
                lines.append(price_line)
            elif value.price_error:
                lines.append(f"Price: {value.price_error}")
            if value.value_aud is not None:
                lines.append(f"Worth: {format_aud(value.value_aud)}")
            if value.updated_at:
                lines.append("Updated: " + time.strftime("%H:%M:%S", time.localtime(value.updated_at)))
        self.detail_label.setText("\n".join(lines))
