from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...config import has_wallet_address
from ...gpu import GpuStats, format_fans, format_gpu_memory
from ...manager import ActionResult, StatusReport
from ...wallet import WalletValue, crypto_decimals, format_aud, format_crypto
from ..common import (
    ActionOutput,
    Badge,
    Card,
    PageHeading,
    format_uptime,
    label,
    read_log_tail,
    repolish,
)


class DashboardPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main = main_window
        self.report: StatusReport | None = None
        self.wallet_values: dict[str, WalletValue] = {}
        self._last_active: str | None = None
        self._last_log_text: str | None = None
        self._busy = False
        self._gpu_error: str | None = None
        self._thermal_throttled = False
        self._gpu_stats: GpuStats | None = None
        self.gpu_power_w: float | None = None
        self.energy_values: dict[str, float] = {}
        self.session_mined_values: dict[str, object] = {}
        self._build()
        self.log_timer = QTimer(self)
        self.log_timer.setInterval(500)
        self.log_timer.timeout.connect(self._refresh_log)
        self.log_timer.start()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("PageScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("DashboardContent")
        root = QVBoxLayout(content)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)
        root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        outer.addWidget(self.scroll_area)
        root.addWidget(
            PageHeading(
                "Dashboard",
                "Active coin, GPU lock, uptime and live miner output. Only one coin can use the GPU.",
            )
        )

        hero = Card()
        hero_row = QHBoxLayout()
        hero_row.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(label("ACTIVE COIN", "CardLabel"))
        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        self.coin_name = label("No coin selected", "CoinName")
        self.coin_ticker = label("", "Ticker")
        self.state_badge = Badge("STOPPED", "stopped")
        name_row.addWidget(self.coin_name)
        name_row.addWidget(self.coin_ticker, 0, Qt.AlignmentFlag.AlignBottom)
        name_row.addWidget(self.state_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        name_row.addStretch(1)
        left.addLayout(name_row)
        self.status_line = label(
            "State: stopped    PID: —    Uptime: —    Mined this session: —", "MutedText"
        )
        self.status_line.setToolTip(
            "Mined this session is the observed increase in the configured wallet balance "
            "since the current miner session started."
        )
        left.addWidget(self.status_line)
        self.log_path_label = label("Log: —", "Hint")
        self.log_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        left.addWidget(self.log_path_label)
        self._current_miner_id: str | None = None
        self.miner_id_row = QWidget()
        miner_id_layout = QHBoxLayout(self.miner_id_row)
        miner_id_layout.setContentsMargins(0, 0, 0, 0)
        miner_id_layout.setSpacing(8)
        self.miner_id_label = label("", "MutedText")
        self.miner_id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.miner_id_copy_btn = QPushButton("Copy")
        self.miner_id_copy_btn.setObjectName("PillButton")
        self.miner_id_copy_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.miner_id_copy_btn.clicked.connect(self._copy_miner_id)
        miner_id_layout.addWidget(self.miner_id_label)
        miner_id_layout.addWidget(self.miner_id_copy_btn)
        miner_id_layout.addStretch(1)
        self.miner_id_row.setVisible(False)
        left.addWidget(self.miner_id_row)
        hero_row.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(label("COIN", "CardLabel"), 0, Qt.AlignmentFlag.AlignRight)
        self.coin_combo = QComboBox()
        self.coin_combo.setMinimumWidth(200)
        self.coin_combo.currentIndexChanged.connect(self._selection_changed)
        right.addWidget(self.coin_combo)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("DangerButton")
        self.stop_btn.clicked.connect(self._stop)
        buttons.addWidget(self.start_btn)
        buttons.addWidget(self.stop_btn)
        right.addLayout(buttons)
        hero_row.addLayout(right, 0)
        hero.layout.addLayout(hero_row)
        root.addWidget(hero)

        cards = QHBoxLayout()
        cards.setSpacing(16)
        wallet_card = Card()
        wallet_header = QHBoxLayout()
        wallet_header.addWidget(label("WALLET", "CardLabel"))
        wallet_header.addStretch(1)
        self.wallet_refresh_btn = QPushButton("Refresh")
        self.wallet_refresh_btn.setStyleSheet("padding: 4px 10px; font-size: 12px;")
        self.wallet_refresh_btn.clicked.connect(lambda: self.main.refresh_wallets(force=True))
        wallet_header.addWidget(self.wallet_refresh_btn)
        wallet_card.layout.addLayout(wallet_header)
        self.wallet_worth_label = label("—", "BigValue")
        wallet_card.layout.addWidget(self.wallet_worth_label)
        self.wallet_balance_label = label("Balance: —", "BalanceText")
        wallet_card.layout.addWidget(self.wallet_balance_label)
        self.wallet_hint_label = label("", "Hint")
        self.wallet_hint_label.setWordWrap(True)
        wallet_card.layout.addWidget(self.wallet_hint_label)
        cards.addWidget(wallet_card, 1)

        gpu_card = Card()
        gpu_header = QHBoxLayout()
        gpu_header.addWidget(label("GPU USAGE", "CardLabel"))
        gpu_header.addStretch(1)
        self.gpu_name_label = label("", "Hint")
        gpu_header.addWidget(self.gpu_name_label)
        gpu_card.layout.addLayout(gpu_header)
        self.gpu_util_label = label("—", "BigValue")
        gpu_card.layout.addWidget(self.gpu_util_label)
        self.gpu_detail_label = label("", "BalanceText")
        gpu_card.layout.addWidget(self.gpu_detail_label)
        self.gpu_energy_label = label("Energy this session: —", "MutedText")
        self.gpu_energy_label.setToolTip(
            "Energy integrated while the current miner session is running; resets when a new session starts."
        )
        gpu_card.layout.addWidget(self.gpu_energy_label)
        self.gpu_hint_label = label("Waiting for GPU stats…", "Hint")
        self.gpu_hint_label.setWordWrap(True)
        gpu_card.layout.addWidget(self.gpu_hint_label)
        cards.addWidget(gpu_card, 1)
        root.addLayout(cards)

        self.action_output = ActionOutput()
        root.addWidget(self.action_output)

        log_card = Card()
        log_card.layout.setSpacing(8)
        log_header = QHBoxLayout()
        log_header.addWidget(label("LIVE LOG", "CardLabel"))
        self.log_coin_label = label("", "Hint")
        log_header.addWidget(self.log_coin_label)
        log_header.addStretch(1)
        log_header.addWidget(label("auto-refresh 0.5 s", "Hint"))
        log_card.layout.addLayout(log_header)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(180)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_view.setPlaceholderText("Miner output will appear here once a coin is started.")
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        log_card.layout.addWidget(self.log_view, 1)
        root.addWidget(log_card, 1)
        self.scroll_area.setWidget(content)

    def reload(self) -> None:
        self._last_log_text = None
        self._update_display()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_controls()

    def _selected_coin(self):
        coin_id = self.coin_combo.currentData()
        if not coin_id:
            return None
        return self.main.manager.coins.get(coin_id)

    def _selected_status(self):
        coin = self._selected_coin()
        if coin is None or self.report is None:
            return None
        return next((item for item in self.report.coins if item.id == coin.id), None)

    def _sync_combo(self, report: StatusReport) -> None:
        selectable = []
        for status in report.coins:
            coin = self.main.manager.coins.get(status.id)
            if coin is not None and has_wallet_address(coin):
                selectable.append(status)
        ids = [status.id for status in selectable]
        existing = [self.coin_combo.itemData(i) for i in range(self.coin_combo.count())]
        current = self.coin_combo.currentData()
        if existing != ids:
            self.coin_combo.blockSignals(True)
            self.coin_combo.clear()
            for status in selectable:
                self.coin_combo.addItem(f"{status.name} ({status.ticker})", status.id)
            self.coin_combo.blockSignals(False)
        desired = current if current in ids else None
        if report.active_coin in ids and report.active_coin != self._last_active:
            desired = report.active_coin
        if desired is None:
            eligible = [status.id for status in selectable if status.enabled]
            if report.active_coin in ids:
                desired = report.active_coin
            elif eligible:
                desired = eligible[0]
            elif ids:
                desired = ids[0]
        index = self.coin_combo.findData(desired)
        if index >= 0 and index != self.coin_combo.currentIndex():
            self.coin_combo.blockSignals(True)
            self.coin_combo.setCurrentIndex(index)
            self.coin_combo.blockSignals(False)
        self._last_active = report.active_coin

    def update_wallets(self, values: dict[str, WalletValue]) -> None:
        self.wallet_values = values
        self._update_wallet_card()

    def update_gpu(self, stats: GpuStats) -> None:
        self.gpu_util_label.setText(f"{stats.utilization}%")
        self.gpu_name_label.setText(stats.name)
        self._gpu_stats = stats
        self._render_gpu_detail()
        self._gpu_error = None
        self._render_gpu_hint()

    def update_power(self, power_w: float | None) -> None:
        self.gpu_power_w = power_w
        self._render_gpu_detail()

    def _render_gpu_detail(self) -> None:
        stats = self._gpu_stats
        if stats is None:
            return
        parts = [f"{format_gpu_memory(stats.memory_used_mb, stats.memory_total_mb)} VRAM"]
        if stats.temperature_c is not None:
            parts.append(f"{stats.temperature_c} °C")
        fan_text = format_fans(stats.fans)
        if fan_text:
            parts.append(fan_text)
        power = self.gpu_power_w if self.gpu_power_w is not None else stats.power_w
        if power is not None:
            parts.append(f"{power:.0f} W")
        self.gpu_detail_label.setText(" | ".join(parts))

    def update_gpu_error(self, message: str) -> None:
        self._gpu_stats = None
        self.gpu_util_label.setText("—")
        self.gpu_name_label.setText("")
        self.gpu_detail_label.setText("")
        self._gpu_error = message
        self._render_gpu_hint()

    def update_energy(self, values: dict[str, float]) -> None:
        self.energy_values = dict(values)
        self._update_energy_label()

    def update_session_mined(self, values: dict[str, object]) -> None:
        self.session_mined_values = dict(values)
        self._update_display()

    def _session_mined_text(self, coin) -> str:
        value = self.session_mined_values.get(coin.id)
        if value is None:
            return "—"
        return f"{format_crypto(value, crypto_decimals(coin))} {coin.ticker}"

    def _update_energy_label(self) -> None:
        coin = self._selected_coin()
        if coin is None:
            self.gpu_energy_label.setText("Energy this session: —")
            return
        kwh = self.energy_values.get(coin.id)
        if kwh is None:
            self.gpu_energy_label.setText("Energy this session: —")
            return
        self.gpu_energy_label.setText(f"{coin.name} energy this session: {kwh:,.4f} kWh")

    def set_thermal_throttled(self, active: bool) -> None:
        self._thermal_throttled = active
        self._render_gpu_hint()

    def _render_gpu_hint(self) -> None:
        if self._thermal_throttled:
            self.gpu_hint_label.setObjectName("HighlightText")
            self.gpu_hint_label.setText(
                "Thermal throttle active — slowing GPU until it drops below 60 °C"
            )
        elif self._gpu_error:
            self.gpu_hint_label.setObjectName("Hint")
            self.gpu_hint_label.setText(self._gpu_error)
        else:
            self.gpu_hint_label.setObjectName("Hint")
            self.gpu_hint_label.setText("")
        repolish(self.gpu_hint_label)

    def update_status(self, report: StatusReport) -> None:
        self.report = report
        self._sync_combo(report)
        self._update_display()

    def _update_display(self) -> None:
        coin = self._selected_coin()
        status = self._selected_status()
        if coin is None or status is None:
            self.coin_name.setText("No coin ready")
            self.coin_ticker.setText("")
            self.state_badge.set_state("stopped", "STOPPED")
            self.status_line.setText("Add a receiving address in Wallet settings to enable mining.")
            self.log_path_label.setText("Log: —")
            self._current_miner_id = None
            self.miner_id_row.setVisible(False)
            self.miner_id_copy_btn.setText("Copy")
            self.log_coin_label.setText("")
            self._update_wallet_card()
            self._update_energy_label()
            self._update_controls()
            return
        self.coin_name.setText(coin.name)
        self.coin_ticker.setText(f"· {coin.ticker}")
        if not coin.enabled:
            self.state_badge.set_state("warn", "DISABLED")
        elif status.running:
            self.state_badge.set_state("running", "RUNNING")
        elif status.state == "unknown":
            self.state_badge.set_state("warn", "UNKNOWN")
        else:
            self.state_badge.set_state("stopped", "STOPPED")
        pid = str(status.pid) if status.pid else "—"
        mined = self._session_mined_text(coin)
        self.status_line.setText(
            f"State: {status.state}    PID: {pid}    Uptime: {format_uptime(status.uptime_s)}"
            f"    Mined this session: {mined}"
        )
        log_path = self.main.manager.settings.log_dir / f"{coin.id}.log"
        self.log_path_label.setText(f"Log: {log_path}")
        miner_id = status.miner_id.strip() if isinstance(status.miner_id, str) else ""
        self._current_miner_id = miner_id or None
        if miner_id:
            self.miner_id_label.setText(f"Miner ID: {miner_id}")
            self.miner_id_copy_btn.setText("Copy")
            self.miner_id_row.setVisible(True)
        else:
            self.miner_id_row.setVisible(False)
        self.log_coin_label.setText(f"· {coin.name} ({coin.ticker})")
        self._update_wallet_card()
        self._update_energy_label()
        self._update_controls()

    def _update_wallet_card(self) -> None:
        coin = self._selected_coin()
        if coin is None:
            self.wallet_worth_label.setText("—")
            self.wallet_balance_label.setText("Balance: —")
            self.wallet_hint_label.setText("")
            return
        value = self.wallet_values.get(coin.id)
        if value is None:
            self.wallet_worth_label.setText("—")
            self.wallet_balance_label.setText("Balance: —")
            self.wallet_hint_label.setText("Balance loads automatically when a public wallet address is set.")
            return
        if value.balance is not None:
            decimals = crypto_decimals(coin)
            self.wallet_balance_label.setText(
                f"Balance: {format_crypto(value.balance, decimals)} {coin.ticker}"
            )
        else:
            self.wallet_balance_label.setText("Balance: —")
        if value.value_aud is not None:
            self.wallet_worth_label.setText(format_aud(value.value_aud))
        else:
            self.wallet_worth_label.setText("—")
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
        self.wallet_hint_label.setText(" · ".join(parts))

    def _copy_miner_id(self) -> None:
        if not self._current_miner_id:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._current_miner_id)
        self.miner_id_copy_btn.setText("Copied")
        QTimer.singleShot(1500, self._reset_miner_id_copy_button)

    def _reset_miner_id_copy_button(self) -> None:
        self.miner_id_copy_btn.setText("Copy")

    def _update_controls(self) -> None:
        coin = self._selected_coin()
        status = self._selected_status()
        can_start = (
            not self._busy
            and coin is not None
            and status is not None
            and coin.enabled
            and not status.running
        )
        can_stop = (
            not self._busy
            and coin is not None
            and status is not None
            and (status.running or status.recorded or status.state == "unknown")
        )
        self.start_btn.setEnabled(bool(can_start))
        self.stop_btn.setEnabled(bool(can_stop))

    def _selection_changed(self) -> None:
        self._last_log_text = None
        self._update_display()
        self._refresh_log()

    def _run_action(self, action: str) -> None:
        coin = self._selected_coin()
        if coin is None:
            return
        self.action_output.setVisible(False)
        self.main.run_action(action, coin.id, self._on_action)

    def _start(self) -> None:
        self._run_action("start")

    def _stop(self) -> None:
        self._run_action("stop")

    def _on_action(self, result: ActionResult) -> None:
        self.action_output.show_result(result)
        self.main.refresh_wallets(force=True)

    def show_status_error(self, message: str) -> None:
        self.action_output.show_error(message)

    def _refresh_log(self) -> None:
        coin = self._selected_coin()
        report = self.report
        if coin is None:
            if self._last_log_text != "":
                self._last_log_text = ""
                self.log_view.setPlainText("")
            return
        path = self.main.manager.settings.log_dir / f"{coin.id}.log"
        text = read_log_tail(path)
        if text == self._last_log_text:
            return
        self._last_log_text = text
        if not text:
            self.log_view.setPlaceholderText(
                f"No log output for {coin.name} yet. Start it to see miner output here."
            )
            self.log_view.setPlainText("")
            return
        bar = self.log_view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        self.log_view.setPlainText(text)
        if at_bottom:
            bar.setValue(bar.maximum())
