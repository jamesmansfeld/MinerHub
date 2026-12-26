from __future__ import annotations

import time
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ... import pools
from ...config import ConfigError, has_wallet_address
from ...pools import PoolDef, PoolEvaluation, PoolReturn
from ...wallet import format_aud
from ..common import Card, PageHeading, label


def _fee_text(pool: PoolDef) -> str:
    return f"{pool.fee_percent.normalize():f}%"


class PoolsPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self.evaluations: dict[str, PoolEvaluation] = {}
        self._updating = False
        self._busy = False
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(
            PageHeading(
                "Pools",
                "Choose the pool used before mining. Auto-select picks the pool with the highest known net return for the active coin and applies it before Start/Switch.",
            ),
            1,
        )
        self.refresh_btn = QPushButton("Refresh returns")
        self.refresh_btn.clicked.connect(lambda: self.main.refresh_pools(force=True))
        header.addWidget(self.refresh_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        controls = Card()
        controls_row = QHBoxLayout()
        controls_row.setSpacing(12)
        controls_row.addWidget(label("COIN", "CardLabel"))
        self.coin_combo = QComboBox()
        self.coin_combo.setMinimumWidth(180)
        self.coin_combo.currentIndexChanged.connect(self._coin_changed)
        controls_row.addWidget(self.coin_combo)
        controls_row.addStretch(1)
        self.auto_check = QCheckBox("Auto-select pool with highest known returns")
        self.auto_check.toggled.connect(self._auto_toggled)
        controls_row.addWidget(self.auto_check)
        controls.layout.addLayout(controls_row)
        controls.layout.addWidget(
            label(
                "Returns are estimated from public pool APIs in coin units per PH/s per day and converted to AUD with the live coin price. Pools without published returns are listed for manual selection but skipped by auto-select.",
                "Hint",
            )
        )
        root.addWidget(controls)

        self.pool_list = QListWidget()
        self.pool_list.setObjectName("CoinList")
        self.pool_list.setMinimumHeight(230)
        self.pool_list.itemSelectionChanged.connect(self._pool_selected)
        root.addWidget(self.pool_list, 1)

        self.detail_label = label("", "MutedText")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.detail_label)

        self.status_label = label("", "Hint")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.refresh_btn.setEnabled(not busy)
        self.auto_check.setEnabled(not busy)
        self.pool_list.setEnabled(not busy)

    def update_status(self, report) -> None:
        pass

    def update_wallets(self, values) -> None:
        self._render()

    def update_pools(self, evaluations: dict[str, PoolEvaluation]) -> None:
        self.evaluations = dict(evaluations)
        self._render()

    def reload(self) -> None:
        self._updating = True
        current = self.coin_combo.currentData()
        self.coin_combo.blockSignals(True)
        self.coin_combo.clear()
        for coin in self.main.manager.coins.values():
            if pools.coin_pools(coin) and has_wallet_address(coin):
                self.coin_combo.addItem(f"{coin.name} ({coin.ticker})", coin.id)
        index = self.coin_combo.findData(current) if current else -1
        if index < 0 and self.coin_combo.count():
            index = 0
        if index >= 0:
            self.coin_combo.setCurrentIndex(index)
        self.coin_combo.blockSignals(False)
        self._updating = False
        self._render()

    def _current_coin(self):
        coin_id = self.coin_combo.currentData()
        if not coin_id:
            return None
        return self.main.manager.coins.get(coin_id)

    def _current_evaluation(self) -> PoolEvaluation | None:
        coin = self._current_coin()
        if coin is None:
            return None
        return self.evaluations.get(coin.id)

    def _coin_changed(self) -> None:
        if self._updating:
            return
        self.status_label.setText("")
        self._render()

    def _pool_for_item(self, item: QListWidgetItem | None) -> PoolDef | None:
        if item is None:
            return None
        coin = self._current_coin()
        if coin is None:
            return None
        pool_id = str(item.data(Qt.ItemDataRole.UserRole))
        return next((pool for pool in pools.coin_pools(coin) if pool.id == pool_id), None)

    def _render(self) -> None:
        coin = self._current_coin()
        evaluation = self._current_evaluation()
        self._updating = True
        self.pool_list.blockSignals(True)
        self.auto_check.blockSignals(True)
        try:
            if coin is None:
                self.pool_list.clear()
                self.auto_check.setChecked(False)
                self.auto_check.setEnabled(False)
                self.pool_list.setEnabled(False)
                self.detail_label.setText(
                    "No coin with a receiving address and selectable pools is configured. "
                    "Add a receiving address in Wallet settings."
                )
                return
            catalog = pools.coin_pools(coin)
            configured_auto = coin.options.get("auto_pool", True)
            auto = configured_auto if isinstance(configured_auto, bool) else True
            configured_id = pools.configured_pool_id(coin, catalog)
            recommended_id = evaluation.recommended_id if evaluation else None
            effective_id = recommended_id if (auto and recommended_id) else configured_id

            log_path = self.main.manager.settings.log_dir / f"{coin.id}.log"
            hashrate_ph = pools.latest_hashrate_ph(log_path)
            wallet = self.main.wallet_values.get(coin.id)
            price_aud = wallet.price_aud if wallet is not None else None

            self.auto_check.setEnabled(not self._busy)
            self.auto_check.setChecked(auto)
            self.pool_list.setEnabled(not self._busy)
            self.pool_list.clear()
            selected_row = 0
            for row, pool in enumerate(catalog):
                ret = evaluation.returns.get(pool.id) if evaluation else None
                recommended = recommended_id == pool.id
                title = (
                    f"{pool.name}  ·  {pool.scheme}  ·  fee {_fee_text(pool)}  ·  min payout {pool.min_payout}"
                )
                if recommended:
                    title += "   ★ BEST KNOWN RETURN"
                lines = [title]
                if ret is None:
                    lines.append("Returns loading…" if evaluation is None else "No return data")
                elif ret.net_prl_per_ph_day is not None:
                    parts = [pools.format_pool_yield(ret.net_prl_per_ph_day, coin.ticker)]
                    estimated_day = None
                    if hashrate_ph is not None:
                        estimated_day = ret.net_prl_per_ph_day * hashrate_ph
                        parts.append(f"est. {estimated_day:,.4f} {coin.ticker}/day")
                        if price_aud is not None:
                            parts.append(f"≈ {format_aud(estimated_day * price_aud)}/day")
                    if ret.pool_hashrate and ret.pool_hashrate != "—":
                        parts.append(f"pool {ret.pool_hashrate}")
                    lines.append(" · ".join(parts))
                    if ret.note:
                        lines.append(ret.note)
                elif ret.error:
                    lines.append(f"Returns unavailable: {ret.error}")
                    if ret.pool_hashrate and ret.pool_hashrate != "—":
                        lines.append(f"pool {ret.pool_hashrate}")
                else:
                    detail = "Returns unknown"
                    if ret.pool_hashrate and ret.pool_hashrate != "—":
                        detail += f" · pool {ret.pool_hashrate}"
                    lines.append(detail)
                    if ret.note:
                        lines.append(ret.note)
                item = QListWidgetItem("\n".join(lines))
                item.setData(Qt.ItemDataRole.UserRole, pool.id)
                item.setToolTip(f"{pool.url}\n{pool.notes}")
                self.pool_list.addItem(item)
                if pool.id == effective_id:
                    selected_row = row
            if self.pool_list.count():
                self.pool_list.setCurrentRow(selected_row)

            effective_pool = next((p for p in catalog if p.id == effective_id), catalog[0])
            ret = evaluation.returns.get(effective_pool.id) if evaluation else None
            detail_lines: list[str] = []
            mode = "Auto-selected" if (auto and recommended_id) else "Selected"
            detail_lines.append(
                f"{mode}: {effective_pool.name} ({effective_pool.endpoint}) · {effective_pool.scheme} · "
                f"fee {_fee_text(effective_pool)} · min payout {effective_pool.min_payout}"
            )
            if ret is not None and ret.net_prl_per_ph_day is not None:
                detail_lines.append(
                    f"Known net return: {pools.format_pool_yield(ret.net_prl_per_ph_day, coin.ticker)} — {ret.note}"
                )
                if hashrate_ph is not None:
                    estimated_day = ret.net_prl_per_ph_day * hashrate_ph
                    line = (
                        f"Your hashrate (1h avg): {pools.format_hashrate(hashrate_ph * Decimal(10) ** 15)}; "
                        f"estimated {estimated_day:,.4f} {coin.ticker}/day"
                    )
                    if price_aud is not None:
                        line += f" ≈ {format_aud(estimated_day * price_aud)}/day"
                    detail_lines.append(line)
                else:
                    detail_lines.append(
                        "Start mining once to measure your hashrate for the daily estimate."
                    )
            elif ret is not None and ret.error:
                detail_lines.append(f"Return lookup failed: {ret.error}")
            elif ret is not None and ret.note:
                detail_lines.append(ret.note)
            if effective_pool.notes:
                detail_lines.append(effective_pool.notes)
            if recommended_id:
                recommended_pool = next((p for p in catalog if p.id == recommended_id), None)
                if recommended_pool is not None:
                    if auto:
                        detail_lines.append(f"Auto recommendation: {recommended_pool.name} (applied before mining)")
                    else:
                        detail_lines.append(
                            f"Auto recommendation: {recommended_pool.name} — manual selection is currently active"
                        )
            else:
                detail_lines.append("Auto recommendation: none (no pool has published returns)")
            detail_lines.append("Pool changes apply the next time mining starts.")
            self.detail_label.setText("\n".join(detail_lines))
        finally:
            self.pool_list.blockSignals(False)
            self.auto_check.blockSignals(False)
            self._updating = False

    def _pool_selected(self) -> None:
        if self._updating or self._busy:
            return
        coin = self._current_coin()
        if coin is None:
            return
        pool = self._pool_for_item(self.pool_list.currentItem())
        if pool is None:
            return
        evaluation = self._current_evaluation()
        configured_auto = coin.options.get("auto_pool", True)
        auto = configured_auto if isinstance(configured_auto, bool) else True
        recommended = evaluation.recommended_id if evaluation else None
        if auto and evaluation is not None and pool.id == recommended:
            return
        if coin.options.get("pool_id") == pool.id and coin.options.get("auto_pool") is False:
            return
        try:
            pools.apply_pool_choice(self.main.config_dir, coin, pool.id, auto=False)
        except ConfigError as exc:
            self.status_label.setText(str(exc))
            return
        error = self.main.reload_config()
        if error:
            self.status_label.setText(error)
            return
        self.status_label.setText(f"Selected {pool.name}; auto-select is off.")

    def _auto_toggled(self, checked: bool) -> None:
        if self._updating or self._busy:
            return
        coin = self._current_coin()
        if coin is None:
            return
        evaluation = self._current_evaluation()
        catalog = pools.coin_pools(coin)
        configured_id = pools.configured_pool_id(coin, catalog)
        recommended = evaluation.recommended_id if evaluation else None
        target_id = recommended if (checked and recommended) else configured_id
        try:
            pools.apply_pool_choice(self.main.config_dir, coin, target_id, auto=checked)
        except ConfigError as exc:
            self.status_label.setText(str(exc))
            return
        error = self.main.reload_config()
        if error:
            self.status_label.setText(error)
            return
        target_pool = next((p for p in catalog if p.id == target_id), None)
        name = target_pool.name if target_pool else target_id
        if checked:
            if recommended:
                self.status_label.setText(
                    f"Auto-select on: {name} has the highest known net return."
                )
            else:
                self.status_label.setText(
                    "Auto-select on, but no pool has published returns; keeping the current pool."
                )
        else:
            self.status_label.setText(f"Auto-select off; manual pool: {name}.")
