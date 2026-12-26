from __future__ import annotations

import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import ConfigError
from .. import pools
from .. import updater as updater_module
from ..updater import UpdatePlan, UpdateResult
from ..gpu import GpuStats, read_gpu_stats
from ..manager import ActionResult, ManagerError, MiningManager, StatusReport
from ..power import EnergyStore, sample_nvidia_smi_power
from ..session import SessionMinedStore
from ..thermal import ThermalThrottle, pause_process_group, resume_process_group
from ..theme import app_icon, svg_pixmap
from ..vault import VaultClient
from ..wallet import WalletService, WalletValue
from .common import BackgroundTask, Badge, label
from .pages.coins import CoinsPage
from .pages.dashboard import DashboardPage
from .pages.pools import PoolsPage
from .pages.portfolio import PortfolioPage
from .pages.send import SendPage
from .pages.settings import SettingsPage
from .pages.vault import VaultPage
from .pages.wallets import WalletSettingsPage


class MainWindow(QMainWindow):
    wallet_refresh_interval_s = 20.0
    update_check_interval_ms = 6 * 60 * 60 * 1000

    def __init__(
        self,
        config_dir: Path,
        wallet_service: WalletService | None = None,
        gpu_reader: Callable[[], GpuStats] | None = None,
        pause_process: Callable[[int], None] | None = None,
        resume_process: Callable[[int], None] | None = None,
        power_sampler: Callable[[], tuple[float, float]] | None = None,
        pool_evaluator: Callable[[dict], dict] | None = None,
        vault_client: VaultClient | None = None,
        update_checker: Callable[[], UpdatePlan | None] | None = None,
        update_installer: Callable[[UpdatePlan], UpdateResult] | None = None,
        auto_update: bool | None = None,
        auto_restart_updates: bool = True,
    ) -> None:
        super().__init__()
        self.config_dir = Path(config_dir).expanduser()
        self.manager = MiningManager.from_config_dir(self.config_dir)
        self.vault_client = vault_client or VaultClient()
        self.wallet_service = wallet_service or WalletService()
        self.gpu_reader = gpu_reader or read_gpu_stats
        self.power_sampler = power_sampler or sample_nvidia_smi_power
        self.pool_evaluator = pool_evaluator or pools.evaluate_pools
        self.update_checker = update_checker or updater_module.check_for_update
        self.update_installer = update_installer
        self._auto_update_enabled = (
            updater_module.auto_update_supported() if auto_update is None else bool(auto_update)
        )
        self._auto_restart_updates = bool(auto_restart_updates)
        self._can_install_updates = updater_module.auto_update_supported() or update_installer is not None
        self._update_plan: UpdatePlan | None = None
        self._update_result: UpdateResult | None = None
        self._update_state = "idle"
        self._update_busy = False
        self._update_tooltip = "Check GitHub Releases for a newer EXE or AppImage."
        self.pool_evaluations: dict[str, pools.PoolEvaluation] = {}
        self._pools_busy = False
        self.energy_store = EnergyStore(self.manager.settings.resolved_state_dir / "energy.json")
        self.session_mined = SessionMinedStore(
            self.manager.settings.resolved_state_dir / "session_mined.json"
        )
        self.session_mined_values: dict[str, Any] = {}
        self.thermal = ThermalThrottle(
            pause_fn=pause_process or pause_process_group,
            resume_fn=resume_process or resume_process_group,
        )
        self.report: StatusReport | None = None
        self.wallet_values: dict[str, WalletValue] = {}
        self.gpu_stats: GpuStats | None = None
        self.gpu_power_w: float | None = None
        self._power_busy = False
        self._last_power_ts = 0.0
        self._action_busy = False
        self._status_busy = False
        self._wallet_busy = False
        self._wallet_refresh_pending = False
        self._wallet_last_attempt = 0.0
        self._gpu_busy = False
        self._tasks: set[BackgroundTask] = set()
        self._callbacks: dict[str, tuple[Callable[[Any], None], Callable[[str], None]]] = {}

        self.setWindowTitle("MinerHub")
        self.resize(1180, 760)
        self.setMinimumSize(960, 640)
        self.setWindowIcon(app_icon())
        self._build_ui()
        for page in self.pages:
            page.reload()
        self._apply_mode(self.manager.settings.dry_run)
        self.set_page(0)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self.refresh_status)
        self._status_timer.start()
        self.refresh_status()

        self._wallet_timer = QTimer(self)
        self._wallet_timer.setInterval(int(self.wallet_refresh_interval_s * 1000))
        self._wallet_timer.timeout.connect(self.refresh_wallets)
        self._wallet_timer.start()
        self.refresh_wallets(force=True)

        self._gpu_timer = QTimer(self)
        self._gpu_timer.setInterval(1000)
        self._gpu_timer.timeout.connect(self.refresh_gpu)
        self._gpu_timer.start()
        self.refresh_gpu()

        self._thermal_timer = QTimer(self)
        self._thermal_timer.setInterval(100)
        self._thermal_timer.timeout.connect(self._thermal_tick)
        self._thermal_timer.start()

        self._refresh_session_energy()
        self._power_timer = QTimer(self)
        self._power_timer.setInterval(4000)
        self._power_timer.timeout.connect(self.refresh_power)
        self._power_timer.start()
        self.refresh_power()

        self._pools_timer = QTimer(self)
        self._pools_timer.setInterval(60000)
        self._pools_timer.timeout.connect(self.refresh_pools)
        self._pools_timer.start()
        self.refresh_pools()

        self._update_timer = QTimer(self)
        self._update_timer.setInterval(self.update_check_interval_ms)
        self._update_timer.timeout.connect(lambda: self.check_for_updates(auto=True))
        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.setInterval(2000)
        self._startup_update_timer.timeout.connect(lambda: self.check_for_updates(auto=True))
        self._render_update_button()
        if self._auto_update_enabled:
            self._update_timer.start()
            self._startup_update_timer.start()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("Central")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(72)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 8, 20, 8)
        header_layout.setSpacing(12)
        logo = QLabel()
        logo.setObjectName("Logo")
        logo.setPixmap(svg_pixmap("minerhub-header.svg", 52))
        logo.setAccessibleName("MinerHub logo")
        header_layout.addWidget(logo)
        header_layout.addStretch(1)
        self.mode_badge = Badge("DRY-RUN", "dry")
        header_layout.addWidget(self.mode_badge)
        self.update_btn = QPushButton("Check updates")
        self.update_btn.setObjectName("PillButton")
        self.update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.update_btn.clicked.connect(self._on_update_button_clicked)
        header_layout.addWidget(self.update_btn)
        header_layout.addWidget(label(f"v{__version__}", "VersionTag"))
        root.addWidget(header)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(205)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(0, 18, 0, 14)
        side_layout.setSpacing(4)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        nav_items = [
            ("dashboard", "Dashboard"),
            ("coins", "Coins"),
            ("pools", "Pools"),
            ("portfolio", "Portfolio"),
            ("send", "Send"),
            ("vault", "Vault"),
            ("wallets", "Wallet settings"),
            ("settings", "Settings"),
        ]
        for index, (key, text) in enumerate(nav_items):
            button = QPushButton(text)
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(46)
            button.clicked.connect(lambda checked=False, i=index: self.set_page(i))
            self._nav_group.addButton(button, index)
            self.nav_buttons[key] = button
            side_layout.addWidget(button)
        side_layout.addStretch(1)
        footer = label("One coin on the GPU\nat a time.", "MutedText")
        footer.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        footer.setContentsMargins(12, 0, 12, 6)
        side_layout.addWidget(footer)
        version = label(f"MinerHub v{__version__}", "VersionTag")
        version.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        version.setContentsMargins(12, 0, 12, 0)
        side_layout.addWidget(version)
        body_layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.dashboard = DashboardPage(self)
        self.coins = CoinsPage(self)
        self.pools_page = PoolsPage(self)
        self.portfolio = PortfolioPage(self)
        self.wallet = self.portfolio
        self.send_page = SendPage(self)
        self.vault_page = VaultPage(self)
        self.wallets = WalletSettingsPage(self)
        self.settings = SettingsPage(self)
        self.pages = [
            self.dashboard,
            self.coins,
            self.pools_page,
            self.portfolio,
            self.send_page,
            self.vault_page,
            self.wallets,
            self.settings,
        ]
        self.pages_by_key = {
            "dashboard": self.dashboard,
            "coins": self.coins,
            "pools": self.pools_page,
            "portfolio": self.portfolio,
            "send": self.send_page,
            "vault": self.vault_page,
            "wallets": self.wallets,
            "settings": self.settings,
        }
        for page in self.pages:
            self.stack.addWidget(page)
        body_layout.addWidget(self.stack, 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

    def set_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        button = self._nav_group.button(index)
        if button is not None:
            button.setChecked(True)

    def open_wallets_page(self) -> None:
        self.set_page(self.pages.index(self.wallets))

    def run_background(
        self,
        fn: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[str], None],
    ) -> None:
        self._start_task(fn, on_success, on_error)

    def _apply_mode(self, dry_run: bool) -> None:
        if dry_run:
            self.mode_badge.set_state("dry", "DRY-RUN")
            self.mode_badge.setToolTip("Dry-run: commands are shown without changing miners.")
            self.mode_badge.setVisible(True)
        else:
            self.mode_badge.set_state("dry", "DRY-RUN")
            self.mode_badge.setVisible(False)

    def _render_update_button(self) -> None:
        plan = self._update_plan
        version = plan.version_text if plan is not None else ""
        self.update_btn.setToolTip(self._update_tooltip)
        if self._update_busy:
            self.update_btn.setEnabled(False)
            if self._update_state == "downloading":
                self.update_btn.setText(f"Downloading v{version}…")
            else:
                self.update_btn.setText("Checking…")
            return
        if self._update_state == "latest":
            self.update_btn.setText("Up to date")
        elif self._update_state == "available":
            self.update_btn.setText(f"Update v{version} available")
        elif self._update_state == "ready":
            self.update_btn.setText(f"Restart to update v{version}")
        elif self._update_state == "error" and plan is not None and plan.asset is not None and self._can_install_updates:
            self.update_btn.setText(f"Retry update v{version}")
        else:
            self.update_btn.setText("Check updates")
        self.update_btn.setEnabled(True)

    def _reset_latest_update_button(self) -> None:
        if self._update_state == "latest":
            self._update_state = "idle"
            self._render_update_button()

    def check_for_updates(self, auto: bool = False) -> None:
        if self._update_busy:
            return
        if auto and self._update_state in ("ready", "downloading"):
            return
        self._update_busy = True
        self._update_state = "checking"
        self._update_tooltip = "Checking GitHub Releases for updates…"
        self._render_update_button()
        checker = self.update_checker

        def done(plan: UpdatePlan | None) -> None:
            self._update_busy = False
            self._update_plan = plan
            if plan is None:
                self._update_state = "latest"
                self._update_tooltip = f"MinerHub v{__version__} is up to date."
                self._render_update_button()
                QTimer.singleShot(4000, self._reset_latest_update_button)
                return
            if plan.asset is None:
                self._update_state = "available"
                self._update_tooltip = (
                    f"MinerHub v{plan.version_text} is available, but this release has no package "
                    "for this platform yet."
                )
                self._render_update_button()
                return
            self._update_tooltip = (
                f"MinerHub v{plan.version_text} is available. "
                + (
                    "Downloading and installing automatically."
                    if self._can_install_updates
                    else "Click to open the release page."
                )
            )
            if self._can_install_updates:
                self._download_and_install_update(plan, manual=not auto)
            else:
                self._update_state = "available"
                self._render_update_button()

        def failed(message: str) -> None:
            self._update_busy = False
            self._update_state = "error"
            self._update_tooltip = f"Update check failed: {message}"
            self._render_update_button()
            if not auto:
                QMessageBox.warning(self, "Update check failed", message)

        self._start_task(checker, done, failed)

    def _download_and_install_update(self, plan: UpdatePlan, manual: bool = False) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        self._update_state = "downloading"
        self._update_tooltip = f"Downloading and installing MinerHub v{plan.version_text}…"
        self._render_update_button()
        installer = self.update_installer

        def done(result: UpdateResult) -> None:
            self._update_busy = False
            self._update_result = result
            self._update_state = "ready"
            self._update_tooltip = result.message or (
                f"MinerHub v{plan.version_text} is ready. Restart to use it."
            )
            self._render_update_button()
            if self._auto_restart_updates:
                self._restart_for_update()

        def failed(message: str) -> None:
            self._update_busy = False
            self._update_state = "error"
            self._update_tooltip = f"Update install failed: {message}"
            self._render_update_button()
            if manual:
                QMessageBox.warning(self, "Update failed", message)

        def install() -> UpdateResult:
            if installer is not None:
                return installer(plan)
            return updater_module.perform_update(plan, relaunch_args=list(sys.argv[1:]))

        self._start_task(install, done, failed)

    def _on_update_button_clicked(self) -> None:
        if self._update_busy:
            return
        plan = self._update_plan
        if self._update_state == "ready":
            self._restart_for_update()
            return
        if (
            self._update_state == "error"
            and plan is not None
            and plan.asset is not None
            and self._can_install_updates
        ):
            self._download_and_install_update(plan, manual=True)
            return
        if plan is not None and (
            self._update_state == "available"
            or (self._update_plan is not None and not self._can_install_updates)
        ):
            self._open_release_page(plan.release.html_url)
            return
        self.check_for_updates(auto=False)

    def _open_release_page(self, url: str) -> None:
        if not QDesktopServices.openUrl(QUrl(url)):
            self._update_tooltip = f"Open the release page manually: {url}"
            self._render_update_button()

    def _restart_for_update(self) -> None:
        result = self._update_result
        if result is None:
            return
        if result.kind == "appimage":
            if result.target is None:
                return
            args = [arg for arg in sys.argv[1:] if not arg.startswith("--appimage-")]
            try:
                subprocess.Popen(
                    [str(result.target), *args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
            except OSError as exc:
                self._update_tooltip = (
                    f"Could not restart automatically: {exc}. Close and reopen MinerHub."
                )
                self._render_update_button()
                return
            self._close_for_update()
        elif result.kind == "windows":
            if result.relaunch_flag is not None:
                try:
                    result.relaunch_flag.parent.mkdir(parents=True, exist_ok=True)
                    result.relaunch_flag.write_text("relaunch\n", encoding="utf-8")
                except OSError as exc:
                    self._update_tooltip = f"Could not request restart: {exc}"
                    self._render_update_button()
                    return
            self._close_for_update()

    def _close_for_update(self) -> None:
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _start_task(
        self,
        fn: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[str], None],
    ) -> None:
        token = uuid.uuid4().hex
        self._callbacks[token] = (on_success, on_error)
        task = BackgroundTask(token, fn, self)
        self._tasks.add(task)
        task.succeeded.connect(self._task_succeeded)
        task.failed.connect(self._task_failed)
        task.finished.connect(self._task_finished)
        task.start()

    def _task_succeeded(self, token: str, result: Any) -> None:
        callback = self._callbacks.pop(token, None)
        if callback is not None:
            callback[0](result)

    def _task_failed(self, token: str, message: str) -> None:
        callback = self._callbacks.pop(token, None)
        if callback is not None:
            callback[1](message)

    def _task_finished(self) -> None:
        sender = self.sender()
        if isinstance(sender, BackgroundTask):
            self._tasks.discard(sender)
            sender.deleteLater()

    def refresh_status(self) -> None:
        if self._status_busy or self._action_busy:
            return
        self._status_busy = True
        manager = self.manager
        self._start_task(manager.status, self._status_ready, self._status_failed)

    def _status_ready(self, report: StatusReport) -> None:
        self._status_busy = False
        self.report = report
        self._apply_mode(report.dry_run)
        for page in self.pages:
            page.update_status(report)
        self._refresh_session_mined()
        self._refresh_session_energy()

    def _status_failed(self, message: str) -> None:
        self._status_busy = False
        self.dashboard.show_status_error(f"Status error: {message}")

    def _session_key(self, status) -> str | None:
        if status is None or status.pid is None:
            return None
        started = status.started_at
        if started is None and status.uptime_s is not None:
            started = time.time() - status.uptime_s
        if started is None:
            return None
        return f"{status.pid}:{float(started):.3f}"

    def _refresh_session_mined(self) -> None:
        values: dict[str, Any] = {}
        keep: set[str] = set()
        if self.report is not None:
            for status in self.report.coins:
                if not status.running:
                    continue
                keep.add(status.id)
                session_key = self._session_key(status)
                if session_key is None:
                    continue
                wallet = self.wallet_values.get(status.id)
                balance = wallet.balance if wallet is not None else None
                mined = self.session_mined.sync(status.id, session_key, balance)
                if mined is not None:
                    values[status.id] = mined
        self.session_mined.prune(keep)
        self.session_mined_values = values
        self.dashboard.update_session_mined(values)

    def _refresh_session_energy(self) -> None:
        values: dict[str, float] = {}
        keep: set[str] = set()
        if self.report is not None:
            for status in self.report.coins:
                if not status.running:
                    continue
                keep.add(status.id)
                session_key = self._session_key(status)
                if session_key is None:
                    continue
                values[status.id] = self.energy_store.sync(status.id, session_key)
        self.energy_store.prune(keep)
        self.dashboard.update_energy(values)

    def _set_busy(self, busy: bool) -> None:
        for page in self.pages:
            page.set_busy(busy)

    def refresh_wallets(self, force: bool = False) -> None:
        if self._wallet_busy:
            if force:
                self._wallet_refresh_pending = True
            return
        now = time.monotonic()
        if not force and (now - self._wallet_last_attempt) < self.wallet_refresh_interval_s:
            return
        self._wallet_busy = True
        self._wallet_refresh_pending = False
        self._wallet_last_attempt = now
        coins = dict(self.manager.coins)
        service = self.wallet_service
        self._start_task(lambda: service.fetch_all(coins), self._wallets_ready, self._wallets_failed)

    def _wallets_ready(self, values: dict[str, WalletValue]) -> None:
        self._wallet_busy = False
        self.wallet_values = values
        self._notify_wallets()
        self._refresh_session_mined()
        if self._wallet_refresh_pending:
            self._wallet_refresh_pending = False
            self.refresh_wallets(force=True)

    def _wallets_failed(self, message: str) -> None:
        self._wallet_busy = False
        values: dict[str, WalletValue] = {}
        for coin_id, coin in self.manager.coins.items():
            values[coin_id] = WalletValue(
                coin_id=coin_id,
                address=coin.wallet,
                balance_error=f"Balance lookup failed: {message}",
                updated_at=time.time(),
            )
        self.wallet_values = values
        self._notify_wallets()
        self._refresh_session_mined()
        if self._wallet_refresh_pending:
            self._wallet_refresh_pending = False
            self.refresh_wallets(force=True)

    def _notify_wallets(self) -> None:
        for page in self.pages:
            update = getattr(page, "update_wallets", None)
            if update is not None:
                update(self.wallet_values)

    def refresh_pools(self, force: bool = False) -> None:
        if self._pools_busy:
            return
        self._pools_busy = True
        coins = dict(self.manager.coins)
        evaluator = self.pool_evaluator
        self._start_task(lambda: evaluator(coins), self._pools_ready, self._pools_failed)

    def _pools_ready(self, evaluations: dict[str, pools.PoolEvaluation]) -> None:
        self._pools_busy = False
        self.pool_evaluations = evaluations
        self._notify_pools()

    def _pools_failed(self, message: str) -> None:
        self._pools_busy = False

    def _notify_pools(self) -> None:
        for page in self.pages:
            update = getattr(page, "update_pools", None)
            if update is not None:
                update(self.pool_evaluations)

    def refresh_gpu(self) -> None:
        if self._gpu_busy:
            return
        self._gpu_busy = True
        reader = self.gpu_reader
        self._start_task(reader, self._gpu_ready, self._gpu_failed)

    def _gpu_ready(self, stats: GpuStats) -> None:
        self._gpu_busy = False
        self.gpu_stats = stats
        self.dashboard.update_gpu(stats)
        throttled = self.thermal.update(stats.temperature_c, self._active_process_pid())
        self.dashboard.set_thermal_throttled(throttled)

    def _gpu_failed(self, message: str) -> None:
        self._gpu_busy = False
        self.gpu_stats = None
        self.thermal.release()
        self.dashboard.set_thermal_throttled(False)
        self.dashboard.update_gpu_error(f"GPU stats unavailable: {message}")

    def _active_process_pid(self) -> int | None:
        if self.report is None:
            return None
        running = [coin for coin in self.report.coins if coin.running and coin.pid]
        if not running:
            return None
        active = next(
            (coin for coin in running if coin.id == self.report.active_coin),
            running[0],
        )
        return int(active.pid)

    def _thermal_tick(self) -> None:
        self.thermal.tick()

    def refresh_power(self) -> None:
        if self._power_busy:
            return
        self._power_busy = True
        sampler = self.power_sampler
        self._start_task(sampler, self._power_ready, self._power_failed)

    def _active_running_coin_id(self) -> str | None:
        if self.report is None:
            return None
        running = [coin for coin in self.report.coins if coin.running]
        if not running:
            return None
        active = next(
            (coin for coin in running if coin.id == self.report.active_coin),
            running[0],
        )
        return active.id

    def _power_ready(self, sample) -> None:
        self._power_busy = False
        try:
            power_w, duration_s = sample
            power_w = float(power_w)
            duration_s = float(duration_s)
        except (TypeError, ValueError):
            return
        now = time.monotonic()
        elapsed = now - self._last_power_ts if self._last_power_ts else duration_s
        self._last_power_ts = now
        elapsed = max(0.0, min(elapsed, 60.0))
        self.gpu_power_w = power_w
        self.dashboard.update_power(power_w)
        coin_id = self._active_running_coin_id()
        if coin_id is not None and power_w > 0 and elapsed > 0:
            status = None
            if self.report is not None:
                status = next((item for item in self.report.coins if item.id == coin_id), None)
            session_key = self._session_key(status)
            if session_key is not None:
                self.energy_store.add(
                    coin_id,
                    power_w * elapsed / 3_600_000.0,
                    session_key=session_key,
                )
                self._refresh_session_energy()

    def _power_failed(self, message: str) -> None:
        self._power_busy = False
        if self.gpu_power_w is None:
            self.dashboard.update_power(None)

    def run_action(
        self,
        action: str,
        coin_id: str,
        callback: Callable[[ActionResult], None],
    ) -> None:
        if self._action_busy:
            return
        if action in ("stop", "switch"):
            self.thermal.release()
            self.dashboard.set_thermal_throttled(False)
        self._action_busy = True
        self._set_busy(True)
        manager = self.manager
        config_dir = self.config_dir
        evaluator = self.pool_evaluator
        cached_evaluation = self.pool_evaluations.get(coin_id)

        def work():
            new_manager: MiningManager | None = None
            evaluation: pools.PoolEvaluation | None = None
            coin = manager.coins.get(coin_id)
            if action in ("start", "switch") and coin is not None and pools.coin_pools(coin):
                if (
                    cached_evaluation is not None
                    and (time.time() - cached_evaluation.updated_at) < 120
                ):
                    evaluation = cached_evaluation
                else:
                    try:
                        evaluation = evaluator(dict(manager.coins)).get(coin_id)
                    except Exception:
                        evaluation = None
                if evaluation is not None and evaluation.auto and evaluation.recommended_id:
                    try:
                        report = manager.status()
                        target_running = any(
                            item.id == coin_id and item.running for item in report.coins
                        )
                    except Exception:
                        target_running = False
                    if not target_running:
                        try:
                            updated = pools.auto_apply_pool(config_dir, coin, evaluation)
                            if updated is not None:
                                new_manager = MiningManager.from_config_dir(
                                    config_dir, manager.executor
                                )
                        except (ConfigError, ManagerError):
                            new_manager = None
            target = new_manager or manager
            result = getattr(target, action)(coin_id)
            return result, new_manager, evaluation

        def success(payload) -> None:
            result, new_manager, evaluation = payload
            self._action_busy = False
            self._set_busy(False)
            if evaluation is not None:
                self.pool_evaluations[coin_id] = evaluation
            if new_manager is not None:
                self._adopt_manager(new_manager, select_coin=coin_id)
            self._notify_pools()
            self.energy_store.flush(force=True)
            callback(result)
            self.refresh_status()

        def failure(message: str) -> None:
            self._action_busy = False
            self._set_busy(False)
            result = ActionResult(
                False,
                action,
                coin_id,
                manager.settings.dry_run,
                [f"Error: {message}"],
            )
            callback(result)
            self.refresh_status()

        self._start_task(work, success, failure)

    def _adopt_manager(self, manager: MiningManager, select_coin: str | None = None) -> None:
        self.manager = manager
        new_energy_path = manager.settings.resolved_state_dir / "energy.json"
        if new_energy_path != self.energy_store.path:
            self.energy_store.flush(force=True)
            self.energy_store = EnergyStore(new_energy_path)
            self._refresh_session_energy()
        self.wallet_values = {}
        for page in self.pages:
            page.reload()
            update = getattr(page, "update_wallets", None)
            if update is not None:
                update({})
        if select_coin:
            self.coins.select_coin(select_coin)
            pool_index = self.pools_page.coin_combo.findData(select_coin)
            if pool_index >= 0:
                self.pools_page.coin_combo.setCurrentIndex(pool_index)
        self._apply_mode(manager.settings.dry_run)
        self.refresh_status()

    def reload_config(self, select_coin: str | None = None) -> str | None:
        try:
            manager = MiningManager.from_config_dir(self.config_dir)
        except (ConfigError, ManagerError) as exc:
            return str(exc)
        self._adopt_manager(manager, select_coin=select_coin)
        self._notify_pools()
        self.refresh_wallets(force=True)
        self.refresh_pools(force=True)
        return None

    def closeEvent(self, event) -> None:
        self._power_timer.stop()
        self._pools_timer.stop()
        update_timer = getattr(self, "_update_timer", None)
        if update_timer is not None:
            update_timer.stop()
        startup_update_timer = getattr(self, "_startup_update_timer", None)
        if startup_update_timer is not None:
            startup_update_timer.stop()
        self.energy_store.flush(force=True)
        self.thermal.release()
        super().closeEvent(event)
