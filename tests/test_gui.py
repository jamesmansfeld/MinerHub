from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel

from minerhub import pools as pools_module
from minerhub import updater as updater_module
from minerhub import wallet_creation
from minerhub.config import CoinConfig, load_coins, load_settings
from minerhub.gpu import GpuError, GpuStats
from minerhub.gui.main_window import MainWindow
from minerhub.gui.pages import wallets as wallets_page
from minerhub.gui.pages.coins import CoinDialog
from minerhub.gui.pages.wallets import CreateWalletDialog
from minerhub.manager import CoinStatus, StatusReport
from minerhub.power import PowerError
from minerhub.vault import VaultError
from minerhub.theme import ACCENT, BACKGROUND, HIGHLIGHT, TEXT, apply_theme, build_stylesheet
from minerhub.wallet import WalletValue
from minerhub.walletcheck import validate_wallet_value
from tests.conftest import DENDRA_WALLET, coin_data, make_dendra_kit, write_config


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    yield app


class FakeGpuReader:
    def __init__(self, stats: GpuStats | None = None, error: str | None = None) -> None:
        self.stats = stats or GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=42,
            memory_used_mb=1024,
            memory_total_mb=8192,
            temperature_c=50,
        )
        self.error = error
        self.calls = 0

    def __call__(self) -> GpuStats:
        self.calls += 1
        if self.error:
            raise GpuError(self.error)
        return self.stats


class FakePowerSampler:
    def __init__(self, power_w: float = 100.0, duration_s: float = 2.4, error: str | None = None) -> None:
        self.power_w = power_w
        self.duration_s = duration_s
        self.error = error
        self.calls = 0

    def __call__(self) -> tuple[float, float]:
        self.calls += 1
        if self.error:
            raise PowerError(self.error)
        return self.power_w, self.duration_s


class FakePoolEvaluator:
    def __init__(self, recommended_id: str | None = "herominers") -> None:
        self.recommended_id = recommended_id
        self.calls = 0

    def __call__(self, coins):
        self.calls += 1
        results = {}
        now = time.time()
        for coin_id, coin in coins.items():
            catalog = pools_module.coin_pools(coin)
            if not catalog:
                continue
            returns = {}
            for pool in catalog:
                if pool.id == "herominers":
                    returns[pool.id] = pools_module.PoolReturn(
                        pool.id,
                        Decimal("9.900"),
                        "4.58 EH/s",
                        "PPS+ expected net after 1% fee",
                        None,
                        now,
                    )
                elif pool.id == "2miners":
                    returns[pool.id] = pools_module.PoolReturn(
                        pool.id,
                        Decimal("9.900"),
                        "57.64 PH/s",
                        "PPLNS expected net after 1% fee; recent luck 39%",
                        None,
                        now,
                    )
                elif pool.id == "pearlfortune":
                    returns[pool.id] = pools_module.PoolReturn(
                        pool.id,
                        Decimal("7.590"),
                        "6.55 EH/s",
                        "24h realized PPLNS yield",
                        None,
                        now,
                    )
                else:
                    returns[pool.id] = pools_module.PoolReturn(
                        pool.id,
                        None,
                        "137.20 TH/s",
                        "No yield or block history published; excluded from auto-select",
                        None,
                        now,
                    )
            auto = coin.options.get("auto_pool", True)
            if not isinstance(auto, bool):
                auto = True
            recommended = None
            if self.recommended_id and any(pool.id == self.recommended_id for pool in catalog):
                recommended = self.recommended_id
            results[coin_id] = pools_module.PoolEvaluation(
                coin_id=coin_id,
                pools=catalog,
                returns=returns,
                recommended_id=recommended,
                selected_id=pools_module.configured_pool_id(coin, catalog),
                auto=auto,
                updated_at=now,
            )
        return results


class FakeVaultClient:
    def __init__(self, mode: str | None = "pkexec", exists: bool = False, vault_password: str | None = None) -> None:
        self.mode = mode
        self.present = exists
        self.vault_password = vault_password or "Correct-Horse-Battery-9!"
        self.payload = None
        self.created: list[tuple[str, dict, str | None]] = []
        self.updated: list[tuple[str, dict, str | None]] = []
        self.sent: list[tuple[str, str, str, str, str | None]] = []
        self.sent_dendra: list[tuple[str, str, str, str, str | None]] = []
        self.unlocked_calls = 0

    def exists(self) -> bool:
        return self.present

    def elevation_mode(self):
        return self.mode

    def create(self, password, payload, admin_password=None):
        if self.present:
            raise VaultError("Vault already exists")
        if self.mode == "sudo" and not admin_password:
            raise VaultError("Administrator password is required for sudo access.")
        self.present = True
        self.vault_password = password
        self.payload = payload
        self.created.append((password, payload, admin_password))
        return {"ok": True}

    def unlock(self, password, admin_password=None):
        if not self.present:
            raise VaultError("Vault does not exist")
        if self.mode == "sudo" and not admin_password:
            raise VaultError("Administrator password is required for sudo access.")
        if password != self.vault_password:
            raise VaultError("Invalid vault password or corrupted vault")
        self.unlocked_calls += 1
        return {"ok": True, "payload": self.payload}

    def update(self, password, payload, admin_password=None):
        if not self.present:
            raise VaultError("Vault does not exist")
        if self.mode == "sudo" and not admin_password:
            raise VaultError("Administrator password is required for sudo access.")
        if password != self.vault_password:
            raise VaultError("Invalid vault password or corrupted vault")
        self.payload = payload
        self.updated.append((password, payload, admin_password))
        return {"ok": True}

    def send_etc(self, vault_password, coin_id, to_address, amount_wei, admin_password=None):
        if self.mode == "sudo" and not admin_password:
            raise VaultError("Administrator password is required for sudo access.")
        if vault_password != self.vault_password:
            raise VaultError("Invalid vault password or corrupted vault")
        self.sent.append((vault_password, coin_id, to_address, str(amount_wei), admin_password))
        return {
            "ok": True,
            "action": "send_etc",
            "tx_hash": "0x" + "ab" * 32,
            "status": "confirmed",
            "to": to_address,
            "amount_wei": str(amount_wei),
        }

    def send_dendra(self, vault_password, coin_id, to_address, amount_udndr, admin_password=None):
        if self.mode == "sudo" and not admin_password:
            raise VaultError("Administrator password is required for sudo access.")
        if vault_password != self.vault_password:
            raise VaultError("Invalid vault password or corrupted vault")
        self.sent_dendra.append(
            (vault_password, coin_id, to_address, str(amount_udndr), admin_password)
        )
        return {
            "ok": True,
            "action": "send_dendra",
            "tx_hash": "A" * 64,
            "status": "confirmed",
            "to": to_address,
            "amount_udndr": str(amount_udndr),
        }


class FakeWalletService:
    def __init__(self, values: dict[str, WalletValue] | None = None) -> None:
        self.values = values or {}
        self.calls: list[list[str]] = []

    def fetch_all(self, coins):
        self.calls.append(sorted(coins))
        result: dict[str, WalletValue] = {}
        for coin_id, coin in coins.items():
            if coin_id in self.values:
                result[coin_id] = self.values[coin_id]
            else:
                result[coin_id] = WalletValue(
                    coin_id=coin_id,
                    address=coin.wallet,
                    balance=Decimal("10"),
                    price_aud=Decimal("2"),
                    value_aud=Decimal("20"),
                    price_source="test",
                    fx_source="test FX",
                    updated_at=time.time(),
                )
        return result


def wait_for(app, condition, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(condition())


@pytest.fixture
def windows(qapp):
    created: list[MainWindow] = []

    def factory(
        tmp_path: Path,
        *,
        dry_run: bool = True,
        coins: dict | None = None,
        wallet_service: FakeWalletService | None = None,
        settings: dict | None = None,
        gpu_reader: FakeGpuReader | None = None,
        power_sampler: FakePowerSampler | None = None,
        pool_evaluator: FakePoolEvaluator | None = None,
        vault_client: FakeVaultClient | None = None,
    ) -> MainWindow:
        tmp_path.mkdir(parents=True, exist_ok=True)
        if coins is None:
            coins = {"pearl": coin_data("pearl")}
        config = write_config(tmp_path, dry_run=dry_run, coins=coins, settings=settings)
        service = wallet_service or FakeWalletService()
        gpu = gpu_reader or FakeGpuReader()
        sampler = power_sampler or FakePowerSampler(error="nvidia-smi unavailable")
        evaluator = pool_evaluator or FakePoolEvaluator()
        vault = vault_client or FakeVaultClient()
        pause_calls: list[int] = []
        resume_calls: list[int] = []
        window = MainWindow(
            config,
            wallet_service=service,
            gpu_reader=gpu,
            pause_process=pause_calls.append,
            resume_process=resume_calls.append,
            power_sampler=sampler,
            pool_evaluator=evaluator,
            vault_client=vault,
        )
        window.fake_wallet_service = service
        window.fake_gpu_reader = gpu
        window.fake_power_sampler = sampler
        window.fake_pool_evaluator = evaluator
        window.fake_vault_client = vault
        window.pause_calls = pause_calls
        window.resume_calls = resume_calls
        window.show()
        created.append(window)
        return window

    yield factory

    for window in created:
        window._status_timer.stop()
        window._wallet_timer.stop()
        window._gpu_timer.stop()
        window._thermal_timer.stop()
        window._power_timer.stop()
        window._pools_timer.stop()
        window.close()
        window.deleteLater()
    for _ in range(5):
        qapp.processEvents()
        time.sleep(0.01)


def test_theme_colors_match_logo():
    assert BACKGROUND == "#10233F"
    assert ACCENT == "#5FD3C6"
    assert HIGHLIGHT == "#F2C86B"
    assert TEXT == "#F4F7FB"
    stylesheet = build_stylesheet()
    for color in (BACKGROUND, ACCENT, HIGHLIGHT, TEXT):
        assert color in stylesheet
    assert "QFrame#Card" in stylesheet
    assert "QPushButton#PrimaryButton" in stylesheet


def test_theme_registers_bundled_fonts(qapp):
    families = set(qapp.font().families())
    assert "Arimo" in families
    assert "DejaVu Sans" in families
    for filename in (
        "Arimo-Regular.ttf",
        "Arimo-Bold.ttf",
        "DejaVuSans.ttf",
        "DejaVuSans-Bold.ttf",
        "DejaVuSansMono.ttf",
        "DejaVuSansMono-Bold.ttf",
    ):
        assert (Path(__file__).resolve().parents[1] / "assets" / "fonts" / filename).is_file()


def test_window_header_sidebar_and_pages(qapp, windows, tmp_path):
    window = windows(tmp_path)
    assert window.windowTitle() == "MinerHub"
    assert not window.windowIcon().isNull()
    logo = window.findChild(QLabel, "Logo")
    assert logo is not None
    assert logo.pixmap() is not None and not logo.pixmap().isNull()
    sidebar = window.findChild(QFrame, "Sidebar")
    assert sidebar is not None
    qapp.processEvents()
    assert sidebar.width() == 205
    assert set(window.nav_buttons) == {
        "dashboard",
        "coins",
        "pools",
        "portfolio",
        "send",
        "vault",
        "wallets",
        "settings",
    }
    assert window.nav_buttons["portfolio"].text() == "Portfolio"
    assert window.nav_buttons["send"].text() == "Send"
    assert window.nav_buttons["vault"].text() == "Vault"
    mapping = [
        ("coins", window.coins),
        ("pools", window.pools_page),
        ("portfolio", window.portfolio),
        ("send", window.send_page),
        ("vault", window.vault_page),
        ("wallets", window.wallets),
        ("settings", window.settings),
        ("dashboard", window.dashboard),
    ]
    for key, page in mapping:
        window.nav_buttons[key].click()
        qapp.processEvents()
        assert window.stack.currentWidget() is page
    assert window.mode_badge.objectName() == "BadgeDryRun"
    assert window.mode_badge.text() == "DRY-RUN"


def test_dashboard_is_scrollable_when_window_is_small(qapp, windows, tmp_path):
    from PySide6.QtWidgets import QScrollArea

    window = windows(tmp_path)
    window.resize(960, 640)
    window.show()
    qapp.processEvents()
    scroll = window.dashboard.scroll_area
    assert isinstance(scroll, QScrollArea)
    assert scroll.widgetResizable() is True
    assert window.dashboard.layout().count() == 1
    assert scroll.verticalScrollBar().maximum() > 0
    window.close()


def test_live_mode_hides_badge(qapp, windows, tmp_path):
    window = windows(tmp_path)
    window._apply_mode(False)
    assert window.mode_badge.isHidden()
    assert window.mode_badge.text() != "LIVE"
    window._apply_mode(True)
    assert not window.mode_badge.isHidden()
    assert window.mode_badge.text() == "DRY-RUN"


def test_dashboard_shows_copyable_miner_id_when_available(qapp, windows, tmp_path):
    window = windows(tmp_path)
    dashboard = window.dashboard
    window._status_timer.stop()
    started = time.time() - 5.0
    report = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=123,
                started_at=started,
                uptime_s=5.0,
                miner_id="dm1c0py4ble",
            )
        ],
    )
    window.report = report
    dashboard.update_status(report)
    assert dashboard.miner_id_row.isHidden() is False
    assert dashboard.miner_id_label.text() == "Miner ID: dm1c0py4ble"
    assert (
        dashboard.miner_id_label.textInteractionFlags()
        & Qt.TextInteractionFlag.TextSelectableByMouse
    )
    dashboard._copy_miner_id()
    assert QApplication.clipboard().text() == "dm1c0py4ble"
    assert dashboard.miner_id_copy_btn.text() == "Copied"

    stopped = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=123,
                started_at=started,
                uptime_s=5.0,
                miner_id=None,
            )
        ],
    )
    dashboard.update_status(stopped)
    assert dashboard.miner_id_row.isHidden() is True


def test_dashboard_mined_this_session_counter_and_pid(qapp, windows, tmp_path):
    from decimal import Decimal

    window = windows(tmp_path)
    dashboard = window.dashboard
    window._status_timer.stop()
    started = time.time() - 5.0
    report = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=424242,
                started_at=started,
                uptime_s=5.0,
            )
        ],
    )
    window.report = report
    window.wallet_values = {
        "pearl": WalletValue(
            coin_id="pearl",
            address=window.manager.coins["pearl"].wallet,
            balance=Decimal("10"),
        )
    }
    dashboard.update_status(report)
    dashboard.update_wallets(window.wallet_values)
    window._refresh_session_mined()
    assert "PID: 424242" in dashboard.status_line.text()
    assert "Mined this session: 0.00000000 PRL" in dashboard.status_line.text()

    window.wallet_values = {
        "pearl": WalletValue(
            coin_id="pearl",
            address=window.manager.coins["pearl"].wallet,
            balance=Decimal("12.5"),
        )
    }
    dashboard.update_wallets(window.wallet_values)
    window._refresh_session_mined()
    assert "Mined this session: 2.50000000 PRL" in dashboard.status_line.text()
    assert "Uptime:" in dashboard.status_line.text()


def test_update_button_detects_release_and_auto_installs(qapp, windows, tmp_path):
    window = windows(tmp_path)
    window._can_install_updates = True
    window._auto_restart_updates = False
    data = b"new appimage"
    asset = updater_module.ReleaseAsset(
        "MinerHub-1.2.0-x86_64.AppImage",
        "https://example.test/MinerHub-1.2.0-x86_64.AppImage",
        len(data),
        None,
    )
    release = updater_module.ReleaseInfo(
        "v1.2.0",
        "1.2.0",
        (1, 2, 0),
        "MinerHub v1.2.0",
        "Release notes",
        "https://example.test/release",
        "2026-12-26T10:00:00Z",
        (asset,),
    )
    plan = updater_module.UpdatePlan("1.0.0", release, asset)
    target = tmp_path / "MinerHub.AppImage"
    window.update_checker = lambda: plan
    window.update_installer = lambda selected: updater_module.UpdateResult(
        "appimage", "1.2.0", target=target, message="Update installed"
    )
    window.update_btn.click()
    assert wait_for(qapp, lambda: window._update_state == "ready")
    assert window.update_btn.text() == "Restart to update v1.2.0"
    assert "Update installed" in window.update_btn.toolTip()

    window._update_state = "idle"
    window._update_result = None
    window.update_checker = lambda: None
    window.update_btn.click()
    assert wait_for(qapp, lambda: window._update_state == "latest")
    assert window.update_btn.text() == "Up to date"


def test_update_installs_in_background_and_auto_restarts(qapp, windows, tmp_path, monkeypatch):
    window = windows(tmp_path)
    window._can_install_updates = True
    window._auto_restart_updates = True
    data = b"new appimage"
    asset = updater_module.ReleaseAsset(
        "MinerHub-1.3.0-x86_64.AppImage",
        "https://example.test/MinerHub-1.3.0-x86_64.AppImage",
        len(data),
        None,
    )
    release = updater_module.ReleaseInfo(
        "v1.3.0-linux",
        "1.3.0",
        (1, 3, 0),
        "MinerHub v1.3.0",
        "Release notes",
        "https://example.test/release",
        "2026-12-26T10:00:00Z",
        (asset,),
    )
    plan = updater_module.UpdatePlan("1.2.0", release, asset)
    target = tmp_path / "MinerHub.AppImage"
    restart_calls = []
    window.update_checker = lambda: plan
    window.update_installer = lambda selected: updater_module.UpdateResult(
        "appimage", "1.3.0", target=target, message="Update installed"
    )
    monkeypatch.setattr(window, "_restart_for_update", lambda: restart_calls.append(True))
    window.update_btn.click()
    assert wait_for(qapp, lambda: restart_calls == [True])
    assert window._update_state == "ready"


def test_dashboard_dry_run_start_action(qapp, windows, tmp_path):
    window = windows(tmp_path, dry_run=True)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.report is not None)
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "Pearl")
    assert dashboard.start_btn.isEnabled()
    assert not dashboard.stop_btn.isEnabled()
    dashboard.start_btn.click()
    assert wait_for(qapp, lambda: "--disable-cpu" in dashboard.action_output.toPlainText())
    output = dashboard.action_output.toPlainText()
    assert "DRY RUN" in output
    assert "--wallet" in output
    assert f"{coin_data('pearl')['wallet']}.rig" in output
    assert not (tmp_path / "state").exists()
    assert wait_for(qapp, lambda: not dashboard._busy)
    assert "stopped" in dashboard.status_line.text()


def test_wallet_settings_rejects_seed_and_saves_address(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.wallets
    row = page._rows["pearl"]
    row["input"].setText("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu")
    row["button"].click()
    qapp.processEvents()
    assert "never accepts seed phrases" in row["status"].text()
    assert load_coins(window.config_dir)["pearl"].wallet == coin_data("pearl")["wallet"]

    row = page._rows["pearl"]
    row["input"].setText("prl1validpublicaddress")
    row["button"].click()
    assert wait_for(
        qapp, lambda: load_coins(window.config_dir)["pearl"].wallet == "prl1validpublicaddress"
    )
    assert wait_for(qapp, lambda: "Saved public address" in page._rows["pearl"]["status"].text())
    assert window.manager.coins["pearl"].wallet == "prl1validpublicaddress"


def test_wallet_validation_rules():
    with pytest.raises(ValueError, match="never creates wallets"):
        validate_wallet_value("dendra", "new")
    with pytest.raises(ValueError, match="seed phrases or private keys"):
        validate_wallet_value("pearl", "one two three four five six seven eight nine ten eleven twelve")
    with pytest.raises(ValueError, match="private key"):
        validate_wallet_value("pearl", "ab" * 32)
    with pytest.raises(ValueError, match="start with dendra1"):
        validate_wallet_value("dendra", "cosmos1abc")
    with pytest.raises(ValueError, match="38 to 90"):
        validate_wallet_value("dendra", "dendra1short")
    assert validate_wallet_value("dendra", DENDRA_WALLET) == DENDRA_WALLET
    assert validate_wallet_value("pearl", "prl1abc") == "prl1abc"


def test_settings_page_saves(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.settings
    page.worker_edit.setText("worker2")
    page.temp_spin.setValue(82)
    assert page.dry_run_check.isChecked()
    assert not page.autostart_check.isChecked()
    page.save_btn.click()
    assert wait_for(qapp, lambda: load_settings(window.config_dir).worker_name == "worker2")
    settings = load_settings(window.config_dir)
    assert settings.temp_limit_c == 82
    assert settings.dry_run is True
    assert settings.autostart is False
    assert settings.miner_paths["oystercli"] == "oystercli"
    assert page.oystercli_edit.text() == "oystercli"
    assert wait_for(qapp, lambda: "Settings saved." in page.status_label.text())
    assert page.worker_edit.text() == "worker2"


def test_settings_autostart_file(qapp, windows, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    window = windows(tmp_path)
    page = window.settings
    page.autostart_check.setChecked(True)
    page.save_btn.click()
    assert wait_for(qapp, lambda: load_settings(window.config_dir).autostart is True)
    autostart = tmp_path / "xdg" / "autostart" / "minerhub.desktop"
    assert wait_for(qapp, autostart.exists)
    text = autostart.read_text(encoding="utf-8")
    assert "Name=MinerHub" in text
    assert "Exec=" in text
    assert "X-GNOME-Autostart-enabled=true" in text
    assert wait_for(qapp, lambda: page.autostart_check.isChecked())

    page.autostart_check.setChecked(False)
    page.save_btn.click()
    assert wait_for(qapp, lambda: load_settings(window.config_dir).autostart is False)
    assert wait_for(qapp, lambda: not autostart.exists())


def test_coin_dialog_add_edit_and_validation(qapp, tmp_path):
    config = write_config(tmp_path, dry_run=True)
    dialog = CoinDialog(config, None)
    dialog.id_edit.setText("pearl")
    dialog.name_edit.setText("Duplicate")
    dialog.ticker_edit.setText("DUP")
    dialog.pool_edit.setText("pool:1")
    dialog._on_accept()
    assert dialog.saved_coin is None
    assert "already exists" in dialog.error_label.text()

    dialog = CoinDialog(config, None)
    dialog.id_edit.setText("testcoin")
    dialog.name_edit.setText("Test Coin")
    dialog.ticker_edit.setText("TST")
    dialog.algorithm_edit.setText("pearlhash")
    dialog.pool_edit.setText("pool.example:1234")
    dialog.wallet_edit.setText("one two three four five six seven eight nine ten eleven twelve")
    dialog._on_accept()
    assert dialog.saved_coin is None
    assert "seed phrases" in dialog.error_label.text()

    dialog.wallet_edit.setText("tst1address")
    dialog._on_accept()
    assert dialog.saved_coin is not None
    assert dialog.saved_coin.id == "testcoin"
    coins = load_coins(config)
    assert "testcoin" in coins
    assert coins["testcoin"].wallet == "tst1address"
    assert coins["testcoin"].options["pool"] == "pool.example:1234"

    existing = coins["testcoin"]
    edit = CoinDialog(config, existing)
    assert not edit.id_edit.isEnabled()
    assert not edit.runner_combo.isEnabled()
    edit.name_edit.setText("Test Coin Two")
    edit._on_accept()
    assert edit.saved_coin is not None
    assert load_coins(config)["testcoin"].name == "Test Coin Two"


def test_coin_dialog_dendra_defaults(qapp, tmp_path):
    config = write_config(tmp_path, dry_run=True)
    dialog = CoinDialog(config, None)
    dialog.id_edit.setText("dendra2")
    dialog.name_edit.setText("Dendra Two")
    dialog.ticker_edit.setText("DNDR")
    dialog.runner_combo.setCurrentIndex(dialog.runner_combo.findData("dendra"))
    dialog.network_edit.setText("mainnet")
    dialog.model_edit.setText("text-8gb")
    dialog.project_edit.setText("dendra-miner-mainnet")
    dialog.install_script_edit.setText("deploy/mainnet-miner/install.sh")
    dialog._on_accept()
    assert dialog.saved_coin is not None
    coin = load_coins(config)["dendra2"]
    assert coin.runner == "dendra"
    assert coin.options["judge"] == "off"


def test_coins_page_dry_run_switch_action(qapp, windows, tmp_path):
    window = windows(tmp_path, dry_run=True)
    page = window.coins
    assert wait_for(qapp, lambda: page.report is not None)
    assert page.list.count() == 1
    assert page.list.item(0).data(0x0100) == "pearl"
    assert "Pearl" in page.list.item(0).text()
    assert wait_for(qapp, lambda: page.switch_btn.isEnabled())
    page.switch_btn.click()
    assert wait_for(qapp, lambda: "--disable-cpu" in page.action_output.toPlainText())
    output = page.action_output.toPlainText()
    assert "DRY RUN" in output
    assert "Would start Pearl" in output


def test_dashboard_wallet_card_shows_balance_and_worth(qapp, windows, tmp_path):
    price_aud = Decimal("2.255715")
    value = WalletValue(
        coin_id="pearl",
        address=coin_data("pearl")["wallet"],
        balance=Decimal("123.45"),
        price_aud=price_aud,
        value_aud=Decimal("123.45") * price_aud,
        price_source="kraken (Pearl Fortune)",
        fx_rate=Decimal("1.5345"),
        fx_source="Frankfurter",
        updated_at=time.time(),
    )
    window = windows(tmp_path, wallet_service=FakeWalletService({"pearl": value}))
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "Pearl")
    assert wait_for(qapp, lambda: dashboard.wallet_worth_label.text() == "A$278.468")
    assert dashboard.wallet_balance_label.text() == "Balance: 123.45000000 PRL"
    hint = dashboard.wallet_hint_label.text()
    assert "A$2.256 per PRL" in hint
    assert "kraken (Pearl Fortune)" in hint
    assert "FX Frankfurter" in hint
    assert "USD" not in hint and "$1.47" not in hint
    assert "updated" in hint
    before = len(window.fake_wallet_service.calls)
    dashboard.wallet_refresh_btn.click()
    assert wait_for(qapp, lambda: len(window.fake_wallet_service.calls) > before)


def test_wallet_page_shows_balance_worth_and_refresh(qapp, windows, tmp_path):
    price_aud = Decimal("2.255715")
    value = WalletValue(
        coin_id="pearl",
        address=coin_data("pearl")["wallet"],
        balance=Decimal("123.45"),
        price_aud=price_aud,
        value_aud=Decimal("123.45") * price_aud,
        price_source="kraken (Pearl Fortune)",
        fx_rate=Decimal("1.5345"),
        fx_source="Frankfurter",
        updated_at=time.time(),
    )
    window = windows(tmp_path, wallet_service=FakeWalletService({"pearl": value}))
    page = window.wallets
    row = page._rows["pearl"]
    assert wait_for(qapp, lambda: row["balance"].text() == "Balance: 123.45000000 PRL")
    assert row["worth"].text() == "Worth: A$278.468"
    assert "A$2.256 per PRL" in row["meta"].text()
    assert "kraken (Pearl Fortune)" in row["meta"].text()
    assert "FX Frankfurter" in row["meta"].text()
    assert "USD" not in row["meta"].text()
    before = len(window.fake_wallet_service.calls)
    page.refresh_btn.click()
    assert wait_for(qapp, lambda: len(window.fake_wallet_service.calls) > before)


def test_wallet_page_dendra_balance_without_price(qapp, windows, tmp_path):
    value = WalletValue(
        coin_id="dendra",
        address=DENDRA_WALLET,
        balance=Decimal("1234.56789"),
        price_error="No documented DNDR price source yet.",
        updated_at=time.time(),
    )
    window = windows(
        tmp_path,
        coins={"dendra": coin_data("dendra")},
        wallet_service=FakeWalletService({"dendra": value}),
    )
    page = window.wallets
    row = page._rows["dendra"]
    assert wait_for(qapp, lambda: "1,234.567890 DNDR" in row["balance"].text())
    assert row["worth"].text() == "Worth: —"
    assert "No documented DNDR price source yet." in row["meta"].text()


def test_dashboard_wallet_not_set_message(qapp, windows, tmp_path):
    value = WalletValue(
        coin_id="pearl",
        address="",
        balance_error="Wallet not set — add a public address in Wallet settings.",
        updated_at=time.time(),
    )
    window = windows(tmp_path, wallet_service=FakeWalletService({"pearl": value}))
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "Pearl")
    assert wait_for(qapp, lambda: "Wallet not set" in dashboard.wallet_hint_label.text())
    assert dashboard.wallet_worth_label.text() == "—"
    assert dashboard.wallet_balance_label.text() == "Balance: —"


def test_wallet_page_shows_lookup_error(qapp, windows, tmp_path):
    value = WalletValue(
        coin_id="pearl",
        address=coin_data("pearl")["wallet"],
        balance_error="Balance unavailable: HTTP 500 from blockbook.pearlnetwork.net",
        price_error="Price unavailable: offline",
        updated_at=time.time(),
    )
    window = windows(tmp_path, wallet_service=FakeWalletService({"pearl": value}))
    row = window.wallets._rows["pearl"]
    assert wait_for(qapp, lambda: "Balance unavailable" in row["meta"].text())
    assert row["balance"].text() == "Balance: —"
    assert row["worth"].text() == "Worth: —"
    assert "Price unavailable: offline" in row["meta"].text()


def test_wallet_page_has_create_wallet_buttons(qapp, windows, tmp_path):
    window = windows(tmp_path)
    row = window.wallets._rows["pearl"]
    assert row["create"].text() == "Create wallet"
    assert row["create"].isEnabled()


def test_dendra_create_wallet_opens_official_url(qapp, windows, tmp_path, monkeypatch):
    opened: list[str] = []
    guides = []

    monkeypatch.setattr(wallets_page, "open_wallet_url", lambda url: opened.append(url) or True)

    class DummyDialog:
        def __init__(self, main, coin, guide, parent=None):
            guides.append(guide)
            self.saved_address = DENDRA_WALLET

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(wallets_page, "CreateWalletDialog", DummyDialog)
    window = windows(tmp_path, coins={"dendra": coin_data("dendra")})
    page = window.wallets
    page._rows["dendra"]["create"].click()
    assert opened == [wallet_creation.DENDRA_WALLET_URL]
    assert guides and guides[0].url == wallet_creation.DENDRA_WALLET_URL
    assert "Saved public address" in page._rows["dendra"]["status"].text()


def test_pearl_create_wallet_launches_external_terminal(qapp, windows, tmp_path, monkeypatch):
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    tool = tool_dir / "oystercli"
    tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    tool.chmod(0o755)
    settings = {
        "miner_paths": {
            "srbminer": str(tmp_path / "SRBMiner-MULTI"),
            "dendra_kit": str(tmp_path / "dendra-network"),
            "oystercli": str(tool),
        }
    }
    launched = []
    guides = []
    monkeypatch.setattr(
        wallet_creation,
        "launch_terminal",
        lambda argv, cwd=None: launched.append((argv, cwd)),
    )

    class DummyDialog:
        def __init__(self, main, coin, guide, parent=None):
            guides.append(guide)
            self.saved_address = "prl1createdaddress"

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(wallets_page, "CreateWalletDialog", DummyDialog)
    window = windows(tmp_path, settings=settings)
    page = window.wallets
    page._rows["pearl"]["create"].click()
    assert launched == [([str(tool.resolve())], tool.resolve().parent)]
    assert guides and guides[0].argv == [str(tool.resolve())]
    assert "Saved public address" in page._rows["pearl"]["status"].text()


def test_create_wallet_missing_tool_shows_guidance(qapp, windows, tmp_path, monkeypatch):
    warnings = []

    class DummyMessageBox:
        @staticmethod
        def warning(parent, title, text):
            warnings.append((title, text))
            return None

    monkeypatch.setattr(wallets_page, "QMessageBox", DummyMessageBox)

    def fail_dialog(*args, **kwargs):
        raise AssertionError("dialog should not open when the tool is missing")

    monkeypatch.setattr(wallets_page, "CreateWalletDialog", fail_dialog)
    settings = {
        "miner_paths": {
            "srbminer": str(tmp_path / "SRBMiner-MULTI"),
            "dendra_kit": str(tmp_path / "dendra-network"),
            "oystercli": str(tmp_path / "missing-oystercli"),
        }
    }
    window = windows(tmp_path, settings=settings)
    page = window.wallets
    page._rows["pearl"]["create"].click()
    assert warnings
    assert "oystercli not found" in warnings[0][1]
    assert "oystercli" in page._rows["pearl"]["status"].text()


def test_create_wallet_dialog_validates_and_saves(qapp, windows, tmp_path):
    window = windows(tmp_path)
    coin = window.manager.coins["pearl"]
    guide = wallet_creation.pearl_creation_guide(window.manager.settings)
    dialog = CreateWalletDialog(window, coin, guide, window)
    dialog.address_edit.setText("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu")
    dialog._save()
    assert dialog.saved_address is None
    assert "seed phrases" in dialog.error_label.text()
    assert load_coins(window.config_dir)["pearl"].wallet == coin_data("pearl")["wallet"]

    dialog.address_edit.setText("prl1createdwallet")
    dialog._save()
    assert dialog.saved_address == "prl1createdwallet"
    assert load_coins(window.config_dir)["pearl"].wallet == "prl1createdwallet"
    assert window.manager.coins["pearl"].wallet == "prl1createdwallet"


def test_dendra_create_dialog_has_official_link(qapp, windows, tmp_path):
    window = windows(tmp_path, coins={"dendra": coin_data("dendra")})
    coin = window.manager.coins["dendra"]
    guide = wallet_creation.dendra_creation_guide()
    dialog = CreateWalletDialog(window, coin, guide, window)
    assert dialog.link_label is not None
    assert wallet_creation.DENDRA_WALLET_URL in dialog.link_label.text()


def test_dashboard_gpu_card_shows_usage(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=87,
            memory_used_mb=1536,
            memory_total_mb=8192,
            temperature_c=57,
            power_w=None,
        )
    )
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.gpu_util_label.text() == "87%")
    assert dashboard.gpu_name_label.text() == "NVIDIA GeForce RTX 4060"
    assert dashboard.gpu_detail_label.text() == "1.5 GB / 8.0 GB VRAM | 57 °C"
    assert dashboard.gpu_hint_label.text() == ""
    assert reader.calls >= 1


def test_dashboard_gpu_card_shows_power(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=100,
            memory_used_mb=1691,
            memory_total_mb=8188,
            temperature_c=57,
            power_w=52.0,
            power_limit_w=115.0,
        )
    )
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.gpu_util_label.text() == "100%")
    assert dashboard.gpu_detail_label.text() == "1.7 GB / 8.0 GB VRAM | 57 °C | 52 W"


def test_dashboard_gpu_card_shows_fan(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=100,
            memory_used_mb=1712,
            memory_total_mb=8188,
            temperature_c=57,
            fans=(96,),
        )
    )
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.gpu_util_label.text() == "100%")
    assert dashboard.gpu_detail_label.text() == "1.7 GB / 8.0 GB VRAM | 57 °C | Fan 96%"


def test_thermal_throttle_start_and_resume(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=100,
            memory_used_mb=1024,
            memory_total_mb=8192,
            temperature_c=72,
            fans=(95,),
        )
    )
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(
        qapp,
        lambda: dashboard.gpu_util_label.text() == "100%"
        and window.report is not None
        and not window._status_busy
        and not window._gpu_busy,
    )
    window._status_timer.stop()
    window.thermal.pause_s = 5.0
    window.thermal.active_s = 0.01
    window.report = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=424242,
                uptime_s=1.0,
            )
        ],
    )
    window.refresh_gpu()
    assert wait_for(qapp, lambda: window.thermal.throttled)
    assert wait_for(qapp, lambda: window.pause_calls == [424242])
    assert wait_for(
        qapp, lambda: "Thermal throttle active" in dashboard.gpu_hint_label.text()
    )
    assert dashboard.gpu_hint_label.objectName() == "HighlightText"

    reader.stats = GpuStats(
        index=0,
        name="NVIDIA GeForce RTX 4060",
        utilization=40,
        memory_used_mb=1024,
        memory_total_mb=8192,
        temperature_c=59,
        fans=(80,),
    )
    window.refresh_gpu()
    assert wait_for(qapp, lambda: not window.thermal.throttled)
    assert 424242 in window.resume_calls
    assert wait_for(qapp, lambda: dashboard.gpu_util_label.text() == "40%")
    assert dashboard.gpu_hint_label.text() == ""
    assert "Fan 80%" in dashboard.gpu_detail_label.text()


def test_dashboard_no_wattage_when_power_unavailable(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=100,
            memory_used_mb=1536,
            memory_total_mb=8192,
            temperature_c=57,
            fans=(96,),
            power_w=None,
        )
    )
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(
        qapp,
        lambda: dashboard.gpu_detail_label.text()
        == "1.5 GB / 8.0 GB VRAM | 57 °C | Fan 96%",
    )
    assert " W" not in dashboard.gpu_detail_label.text()


def test_dashboard_shows_wattage_and_energy_used(qapp, windows, tmp_path):
    reader = FakeGpuReader(
        GpuStats(
            index=0,
            name="NVIDIA GeForce RTX 4060",
            utilization=100,
            memory_used_mb=1024,
            memory_total_mb=8192,
            temperature_c=57,
            fans=(95,),
            power_w=None,
        )
    )
    sampler = FakePowerSampler(power_w=100.0, duration_s=2.4)
    window = windows(tmp_path, gpu_reader=reader, power_sampler=sampler)
    dashboard = window.dashboard
    assert wait_for(
        qapp,
        lambda: dashboard.gpu_util_label.text() == "100%"
        and window.report is not None
        and not window._status_busy
        and not window._gpu_busy
        and not window._power_busy,
    )
    window._status_timer.stop()
    window.report = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=424242,
                started_at=1000.0,
                uptime_s=1.0,
            )
        ],
    )
    window._refresh_session_energy()
    window._last_power_ts = time.monotonic() - 36.0
    window.refresh_power()
    assert wait_for(
        qapp, lambda: "Pearl energy this session: 0.0010 kWh" in dashboard.gpu_energy_label.text()
    )
    assert dashboard.gpu_detail_label.text() == "1.0 GB / 8.0 GB VRAM | 57 °C | Fan 95% | 100 W"
    assert 0.0009 < window.energy_store.get("pearl", "424242:1000.000") < 0.0012
    window.energy_store.flush(force=True)
    energy_file = tmp_path / "state" / "energy.json"
    assert energy_file.exists()
    data = json.loads(energy_file.read_text(encoding="utf-8"))
    assert data["coins"]["pearl"]["kwh"] == pytest.approx(0.001, abs=0.0002)
    assert data["coins"]["pearl"]["session_key"] == "424242:1000.000"


def test_dashboard_shows_persisted_session_energy_and_resets_on_new_session(qapp, windows, tmp_path):
    from minerhub.power import EnergyStore

    window = windows(tmp_path)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "Pearl")
    window._status_timer.stop()
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "energy.json").write_text(
        json.dumps(
            {
                "coins": {
                    "pearl": {"session_key": "515151:1000.000", "kwh": 0.0123}
                }
            }
        ),
        encoding="utf-8",
    )
    window.energy_store = EnergyStore(state_dir / "energy.json")
    report = StatusReport(
        dry_run=False,
        active_coin="pearl",
        coins=[
            CoinStatus(
                id="pearl",
                name="Pearl",
                ticker="PRL",
                runner="srbminer",
                enabled=True,
                running=True,
                recorded=True,
                active=True,
                pid=515151,
                started_at=1000.0,
                uptime_s=5.0,
            )
        ],
    )
    window.report = report
    dashboard.update_status(report)
    window._refresh_session_energy()
    assert "Pearl energy this session: 0.0123 kWh" in dashboard.gpu_energy_label.text()

    report.coins[0].started_at = 2000.0
    window._refresh_session_energy()
    assert "Pearl energy this session: 0.0000 kWh" in dashboard.gpu_energy_label.text()


def test_dashboard_gpu_card_shows_error(qapp, windows, tmp_path):
    reader = FakeGpuReader(error="NVIDIA NVML library is not available")
    window = windows(tmp_path, gpu_reader=reader)
    dashboard = window.dashboard
    assert wait_for(
        qapp, lambda: "GPU stats unavailable" in dashboard.gpu_hint_label.text()
    )
    assert "NVIDIA NVML library is not available" in dashboard.gpu_hint_label.text()
    assert dashboard.gpu_util_label.text() == "—"
    assert dashboard.gpu_detail_label.text() == ""


def test_pools_page_lists_pools_and_recommends_best(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.pools_page
    assert wait_for(qapp, lambda: page.pool_list.count() == 4 and bool(page.evaluations))
    texts = [page.pool_list.item(index).text() for index in range(page.pool_list.count())]
    hero = texts[0]
    assert "HeroMiners" in hero
    assert "PPS+" in hero
    assert "fee 1%" in hero
    assert "BEST KNOWN RETURN" in hero
    assert "9.900 PRL/PH/s/day" in hero
    assert "4.58 EH/s" in hero
    assert "7.590 PRL/PH/s/day" in texts[2]
    assert "AethelBlock" in texts[3]
    assert "Returns unknown" in texts[3]
    assert "excluded from auto-select" in texts[3]
    assert page.auto_check.isChecked()
    assert page.pool_list.currentRow() == 0
    detail = page.detail_label.text()
    assert "Auto-selected: HeroMiners" in detail
    assert "Auto recommendation: HeroMiners (applied before mining)" in detail
    assert "Pool changes apply the next time mining starts." in detail


def test_pools_page_manual_selection_and_auto_toggle(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.pools_page
    assert wait_for(qapp, lambda: page.pool_list.count() == 4 and bool(page.evaluations))

    page.pool_list.setCurrentRow(1)
    assert wait_for(
        qapp,
        lambda: load_coins(window.config_dir)["pearl"].options["pool"]
        == "prl.2miners.com:1818",
    )
    coin = load_coins(window.config_dir)["pearl"]
    assert coin.options["pool_id"] == "2miners"
    assert coin.options["auto_pool"] is False
    assert wait_for(qapp, lambda: not page.auto_check.isChecked())
    assert wait_for(qapp, lambda: "Selected: 2Miners" in page.detail_label.text())
    assert "manual selection is currently active" in page.detail_label.text()
    assert "Selected 2Miners" in page.status_label.text()

    page.auto_check.setChecked(True)
    assert wait_for(
        qapp,
        lambda: load_coins(window.config_dir)["pearl"].options["pool_id"] == "herominers",
    )
    coin = load_coins(window.config_dir)["pearl"]
    assert coin.options["auto_pool"] is True
    assert coin.options["pool"] == "pearl.herominers.com:1200"
    assert wait_for(qapp, lambda: page.auto_check.isChecked())
    assert wait_for(qapp, lambda: "Auto-selected: HeroMiners" in page.detail_label.text())
    assert "Auto-select on" in page.status_label.text()


def test_start_auto_selects_best_pool_before_mining(qapp, windows, tmp_path):
    window = windows(tmp_path, dry_run=True)
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "Pearl")
    assert wait_for(qapp, lambda: dashboard.start_btn.isEnabled())
    dashboard.start_btn.click()
    assert wait_for(qapp, lambda: "--disable-cpu" in dashboard.action_output.toPlainText())
    output = dashboard.action_output.toPlainText()
    assert "--pool pearl.herominers.com:1200" in output
    coin = load_coins(window.config_dir)["pearl"]
    assert coin.options["pool"] == "pearl.herominers.com:1200"
    assert coin.options["pool_id"] == "herominers"
    assert coin.options["auto_pool"] is True
    assert window.manager.coins["pearl"].options["pool"] == "pearl.herominers.com:1200"


def test_pools_page_shows_daily_estimate(qapp, windows, tmp_path):
    log_dir = tmp_path / "state" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "pearl.log").write_text(
        "[2026-12-26 13:30:39] Average hashrate: 1m 56.10 TH/s | 15m 61.69 TH/s | 1h 62.00 TH/s | 6h 62.00 TH/s\n",
        encoding="utf-8",
    )
    window = windows(tmp_path)
    page = window.pools_page
    assert wait_for(
        qapp,
        lambda: page.pool_list.count() == 4
        and bool(page.evaluations)
        and "≈ A$1.228/day" in page.pool_list.item(0).text(),
    )
    hero = page.pool_list.item(0).text()
    assert "est. 0.6138 PRL/day" in hero
    assert "≈ A$1.228/day" in hero
    detail = page.detail_label.text()
    assert "Your hashrate (1h avg): 62.00 TH/s" in detail
    assert "estimated 0.6138 PRL/day ≈ A$1.228/day" in detail


def test_pools_page_handles_new_coins_with_own_ticker(qapp, windows, tmp_path):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "xel1testwallet",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    window = windows(tmp_path, coins={"pearl": coin_data("pearl"), "xelis": xelis})
    page = window.pools_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 2 and bool(page.evaluations))
    index = page.coin_combo.findData("xelis")
    assert index >= 0
    page.coin_combo.setCurrentIndex(index)
    assert wait_for(qapp, lambda: "XEL/PH/s/day" in page.pool_list.item(0).text())
    assert "Auto-selected: HeroMiners" in page.detail_label.text()
    assert "xelis.herominers.com:1225" in page.detail_label.text()


def test_new_coin_create_wallet_uses_official_page(qapp, windows, tmp_path, monkeypatch):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    opened: list[str] = []
    monkeypatch.setattr(wallets_page, "open_wallet_url", lambda url: opened.append(url) or True)

    class DummyDialog:
        def __init__(self, main, coin, guide, parent=None):
            self.saved_address = None

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(wallets_page, "CreateWalletDialog", DummyDialog)
    window = windows(tmp_path, coins={"xelis": xelis})
    page = window.wallets
    assert "XEL" in page._rows["xelis"]["meta"].text() or page._rows["xelis"]["input"].text() == ""
    page._rows["xelis"]["create"].click()
    assert opened == ["https://docs.xelis.io/getting-started/guides/wallet-cli"]


def test_mining_selection_only_shows_coins_with_wallet(qapp, windows, tmp_path):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    window = windows(tmp_path, coins={"pearl": coin_data("pearl"), "xelis": xelis})
    dashboard = window.dashboard
    assert wait_for(
        qapp,
        lambda: dashboard.report is not None
        and dashboard.coin_combo.count() == 1
        and dashboard.coin_name.text() == "Pearl",
    )
    assert dashboard.coin_combo.findData("xelis") == -1
    assert window.coins.list.count() == 1
    assert window.coins.list.item(0).data(Qt.ItemDataRole.UserRole) == "pearl"
    assert wait_for(
        qapp, lambda: window.pools_page.coin_combo.count() == 1 and bool(window.pools_page.evaluations)
    )
    assert window.pools_page.coin_combo.findData("xelis") == -1
    assert set(window.wallets._rows) == {"pearl", "xelis"}


def test_no_wallet_coins_shows_empty_selection(qapp, windows, tmp_path):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    window = windows(
        tmp_path,
        coins={"pearl": coin_data("pearl", wallet=""), "xelis": xelis},
    )
    dashboard = window.dashboard
    assert wait_for(qapp, lambda: dashboard.coin_name.text() == "No coin ready")
    assert dashboard.coin_combo.count() == 0
    assert not dashboard.start_btn.isEnabled()
    assert not dashboard.stop_btn.isEnabled()
    assert window.coins.list.count() == 0
    assert "No coin with a receiving address" in window.coins.detail_title.text()
    assert wait_for(qapp, lambda: bool(window.pools_page.evaluations))
    assert window.pools_page.coin_combo.count() == 0
    assert "No coin with a receiving address" in window.pools_page.detail_label.text()
    assert set(window.wallets._rows) == {"pearl", "xelis"}


def test_adding_wallet_address_makes_coin_selectable(qapp, windows, tmp_path):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    window = windows(
        tmp_path,
        coins={"pearl": coin_data("pearl", wallet=""), "xelis": xelis},
    )
    assert wait_for(qapp, lambda: window.dashboard.coin_name.text() == "No coin ready")
    row = window.wallets._rows["pearl"]
    row["input"].setText("prl1validpublicaddress")
    row["button"].click()
    assert wait_for(
        qapp,
        lambda: load_coins(window.config_dir)["pearl"].wallet == "prl1validpublicaddress",
    )
    assert wait_for(
        qapp,
        lambda: window.dashboard.coin_combo.count() == 1
        and window.dashboard.coin_combo.findData("pearl") >= 0,
    )
    assert wait_for(qapp, lambda: window.coins.list.count() == 1)
    assert wait_for(qapp, lambda: window.pools_page.coin_combo.count() == 1)
    assert wait_for(qapp, lambda: window.dashboard.coin_name.text() == "Pearl")
    assert set(window.wallets._rows) == {"pearl", "xelis"}


def test_portfolio_page_lists_all_coins_and_total(qapp, windows, tmp_path):
    xelis = {
        "id": "xelis",
        "name": "Xelis",
        "ticker": "XEL",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "xel1testwallet",
        "algorithm": "xelishashv3",
        "pool": "xelis.herominers.com:1225",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    ergo = {
        "id": "ergo",
        "name": "Ergo",
        "ticker": "ERG",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "",
        "algorithm": "autolykos2",
        "pool": "ergo.herominers.com:1180",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    pearl_value = WalletValue(
        coin_id="pearl",
        address=coin_data("pearl")["wallet"],
        balance=Decimal("2"),
        price_aud=Decimal("10"),
        value_aud=Decimal("20"),
        price_source="test",
        fx_rate=Decimal("1.5345"),
        fx_source="Frankfurter",
        updated_at=time.time(),
    )
    xelis_value = WalletValue(
        coin_id="xelis",
        address="xel1testwallet",
        balance=Decimal("100"),
        price_aud=Decimal("0.5"),
        value_aud=Decimal("50"),
        price_source="CoinGecko",
        fx_rate=Decimal("1.5345"),
        fx_source="Frankfurter",
        updated_at=time.time(),
    )
    window = windows(
        tmp_path,
        coins={"pearl": coin_data("pearl"), "xelis": xelis, "ergo": ergo},
        wallet_service=FakeWalletService({"pearl": pearl_value, "xelis": xelis_value}),
    )
    page = window.portfolio
    assert wait_for(
        qapp,
        lambda: len(page.wallet_values) == 3 and page.table.rowCount() == 3,
    )
    assert page.total_label.text() == "A$70.00"
    assert "From 2 coins with a known balance" in page.total_note.text()
    rows = {
        page.table.item(row, 0).text(): row
        for row in range(page.table.rowCount())
    }
    pearl_row = rows["Pearl (PRL)"]
    assert page.table.item(pearl_row, 1).text() == coin_data("pearl")["wallet"]
    assert page.table.item(pearl_row, 2).text() == "2.00000000 PRL"
    assert page.table.item(pearl_row, 3).text() == "A$10.00"
    assert page.table.item(pearl_row, 4).text() == "A$20.00"
    assert page.table.item(pearl_row, 5).text() == "OK"

    xelis_row = rows["Xelis (XEL)"]
    assert page.table.item(xelis_row, 2).text() == "100.00000000 XEL"
    assert page.table.item(xelis_row, 4).text() == "A$50.00"

    ergo_row = rows["Ergo (ERG)"]
    assert page.table.item(ergo_row, 1).text() == "Not set"
    assert page.table.item(ergo_row, 2).text() == "—"
    assert page.table.item(ergo_row, 5).text() == "No receiving address"

    page.table.selectRow(xelis_row)
    qapp.processEvents()
    detail = page.detail_label.text()
    assert "Xelis (XEL) — xel1testwallet" in detail
    assert "Balance: 100.00000000 XEL" in detail
    assert "Worth: A$50.00" in detail

    before = len(window.fake_wallet_service.calls)
    page.refresh_btn.click()
    assert wait_for(qapp, lambda: len(window.fake_wallet_service.calls) > before)


def test_wallet_page_copy_address_and_settings_navigation(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.wallet
    assert wait_for(qapp, lambda: page.table.rowCount() >= 1 and bool(page.wallet_values))
    page.table.selectRow(0)
    qapp.processEvents()
    assert page.copy_btn.isEnabled()
    page.copy_btn.click()
    qapp.processEvents()
    assert QApplication.clipboard().text() == coin_data("pearl")["wallet"]
    page.settings_btn.click()
    qapp.processEvents()
    assert window.stack.currentWidget() is window.wallets


def test_send_page_shows_wallet_and_opens_official_wallet(qapp, windows, tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(
        wallet_creation,
        "launch_terminal",
        lambda argv, cwd=None: launched.append((argv, cwd)),
    )
    window = windows(tmp_path)
    page = window.send_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 1)
    assert page.coin_combo.currentData() == "pearl"
    assert page.from_edit.text() == coin_data("pearl")["wallet"]
    assert page.ticker_label.text() == "PRL"
    assert not page.send_btn.isEnabled()
    assert page.open_wallet_btn.isEnabled()
    page.open_wallet_btn.click()
    qapp.processEvents()
    assert launched
    assert "terminal window" in page.status_label.text()

    page.settings_btn.click()
    qapp.processEvents()
    assert window.stack.currentWidget() is window.wallets


def etc_coin_data(**overrides):
    data = {
        "id": "ethereum-classic",
        "name": "Ethereum Classic",
        "ticker": "ETC",
        "runner": "srbminer",
        "enabled": True,
        "wallet": "0x91f81bacC4E8DC5d909993d86460B328cBa7e1A4",
        "algorithm": "etchash",
        "pool": "etc.herominers.com:1150",
        "pool_id": "herominers",
        "auto_pool": True,
    }
    data.update(overrides)
    return data


def test_send_etc_requires_vault_password_and_sends(qapp, windows, tmp_path):
    password = "Correct-Horse-Battery-9!"
    client = FakeVaultClient(exists=True, vault_password=password)
    window = windows(tmp_path, coins={"ethereum-classic": etc_coin_data()}, vault_client=client)
    page = window.send_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 1)
    assert page.coin_combo.currentData() == "ethereum-classic"
    assert page.send_btn.isEnabled()
    assert page.send_btn.text() == "Send ETC"
    recipient = "0x000000000000000000000000000000000000dEaD"
    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("1.5")
    page.send_btn.click()
    qapp.processEvents()
    assert "vault password" in page.status_label.text()
    assert client.sent == []

    page.vault_password_edit.setText("WrongPassword!1")
    page.send_btn.click()
    assert wait_for(qapp, lambda: "Invalid vault password" in page.status_label.text())
    assert client.sent == []

    page.vault_password_edit.setText(password)
    page.send_btn.click()
    assert wait_for(qapp, lambda: "Transaction broadcast" in page.status_label.text())
    assert "0x" + "ab" * 32 in page.status_label.text()
    assert client.sent == [(password, "ethereum-classic", recipient, "1500000000000000000", None)]
    assert page.recipient_edit.text() == ""
    assert page.amount_edit.text() == ""
    assert page.vault_password_edit.text() == ""


def test_send_etc_validation_and_sudo_admin_password(qapp, windows, tmp_path):
    password = "Correct-Horse-Battery-9!"
    client = FakeVaultClient(mode="sudo", exists=True, vault_password=password)
    window = windows(tmp_path, coins={"ethereum-classic": etc_coin_data()}, vault_client=client)
    page = window.send_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 1)
    assert not page.admin_password_edit.isHidden()
    recipient = "0x000000000000000000000000000000000000dEaD"

    page.recipient_edit.setText("not-an-address")
    page.amount_edit.setText("1")
    page.vault_password_edit.setText(password)
    page.send_btn.click()
    qapp.processEvents()
    assert "valid ETC recipient" in page.status_label.text()
    assert client.sent == []

    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("0")
    page.send_btn.click()
    qapp.processEvents()
    assert "greater than zero" in page.status_label.text()

    page.recipient_edit.setText("0x" + "0" * 40)
    page.amount_edit.setText("1")
    page.send_btn.click()
    qapp.processEvents()
    assert "zero address" in page.status_label.text()

    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("1.0000000000000000001")
    page.send_btn.click()
    qapp.processEvents()
    assert "18 decimal places" in page.status_label.text()
    assert client.sent == []

    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("1")
    page.vault_password_edit.setText(password)
    page.send_btn.click()
    qapp.processEvents()
    assert "sudo password" in page.status_label.text()
    assert client.sent == []

    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("1")
    page.vault_password_edit.setText(password)
    page.admin_password_edit.setText("admin-secret")
    page.send_btn.click()
    assert wait_for(qapp, lambda: "Transaction broadcast" in page.status_label.text())
    assert client.sent == [(password, "ethereum-classic", recipient, "1000000000000000000", "admin-secret")]
    assert page.admin_password_edit.text() == ""


def dendra_coin_data(**overrides):
    data = coin_data("dendra")
    data.update(overrides)
    return data


def test_send_dendra_requires_vault_password_and_sends(qapp, windows, tmp_path):
    password = "Correct-Horse-Battery-9!"
    client = FakeVaultClient(exists=True, vault_password=password)
    window = windows(tmp_path, coins={"dendra": dendra_coin_data()}, vault_client=client)
    page = window.send_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 1)
    assert page.coin_combo.currentData() == "dendra"
    assert page.send_btn.isEnabled()
    assert page.send_btn.text() == "Send DNDR"
    assert "0.0005 DNDR" in page.fee_label.text()
    recipient = "dendra1vf0hp4rwrzyey2rwe2xl4muqgy8f0zzcrrxm7n"
    page.recipient_edit.setText(recipient)
    page.amount_edit.setText("1.25")
    page.send_btn.click()
    qapp.processEvents()
    assert "vault password" in page.status_label.text()
    assert client.sent_dendra == []

    page.vault_password_edit.setText("WrongPassword!1")
    page.send_btn.click()
    assert wait_for(qapp, lambda: "Invalid vault password" in page.status_label.text())
    assert client.sent_dendra == []

    page.vault_password_edit.setText(password)
    page.send_btn.click()
    assert wait_for(qapp, lambda: "Transaction broadcast" in page.status_label.text())
    assert "A" * 64 in page.status_label.text()
    assert client.sent_dendra == [(password, "dendra", recipient, "1250000", None)]
    assert page.recipient_edit.text() == ""
    assert page.amount_edit.text() == ""


def test_send_dendra_validation(qapp, windows, tmp_path):
    password = "Correct-Horse-Battery-9!"
    client = FakeVaultClient(exists=True, vault_password=password)
    window = windows(tmp_path, coins={"dendra": dendra_coin_data()}, vault_client=client)
    page = window.send_page
    assert wait_for(qapp, lambda: page.coin_combo.count() == 1)
    page.recipient_edit.setText("not-a-dendra-address")
    page.amount_edit.setText("1")
    page.vault_password_edit.setText(password)
    page.send_btn.click()
    qapp.processEvents()
    assert "valid Dendra recipient" in page.status_label.text()
    assert client.sent_dendra == []

    page.recipient_edit.setText(dendra_coin_data()["wallet"])
    page.send_btn.click()
    qapp.processEvents()
    assert "different Dendra address" in page.status_label.text()

    page.recipient_edit.setText("dendra1vf0hp4rwrzyey2rwe2xl4muqgy8f0zzcrrxm7n")
    page.amount_edit.setText("1.0000001")
    page.send_btn.click()
    qapp.processEvents()
    assert "6 decimal places" in page.status_label.text()
    assert client.sent_dendra == []


def test_send_page_hides_coins_without_wallet(qapp, windows, tmp_path):
    window = windows(tmp_path, coins={"pearl": coin_data("pearl", wallet="")})
    page = window.send_page
    assert page.coin_combo.count() == 0
    assert not page.open_wallet_btn.isEnabled()
    assert not page.send_btn.isEnabled()
    assert page.from_edit.text() == ""


def test_portfolio_empty_total_without_addresses(qapp, windows, tmp_path):
    window = windows(
        tmp_path,
        coins={"pearl": coin_data("pearl", wallet="")},
        wallet_service=FakeWalletService(
            {
                "pearl": WalletValue(
                    coin_id="pearl",
                    address="",
                    balance_error="Wallet not set — add a public address in Wallet settings.",
                    updated_at=time.time(),
                )
            }
        ),
    )
    page = window.portfolio
    assert wait_for(qapp, lambda: page.table.rowCount() == 1 and bool(page.wallet_values))
    assert page.total_label.text() == "—"
    assert "No coin balances available yet" in page.total_note.text()
    assert page.table.item(0, 5).text() == "No receiving address"


def test_vault_page_create_lock_unlock(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = window.vault_page
    window.nav_buttons["vault"].click()
    qapp.processEvents()
    client = window.fake_vault_client
    assert page.state_badge.text() == "NOT CREATED"
    assert page.create_section.isVisible()
    assert page.admin_edit.isHidden()

    page.new_password_edit.setText("short")
    page.confirm_edit.setText("short")
    page.create_btn.click()
    qapp.processEvents()
    assert "at least 12" in page.message_label.text()
    assert not client.present

    password = "Correct-Horse-Battery-9!"
    page.new_password_edit.setText(password)
    page.confirm_edit.setText(password)
    page.create_btn.click()
    assert wait_for(qapp, lambda: page.unlocked_payload is not None)
    assert wait_for(qapp, lambda: page.state_badge.text() == "UNLOCKED / ACTIVE")
    assert client.created and client.created[0][0] == password
    assert client.created[0][1]["tables"]["coins"]["pearl"]["ticker"] == "PRL"
    assert "created and activated" in page.message_label.text()
    assert page.new_password_edit.text() == ""
    assert page.tables_card.isVisible()
    assert "Pearl (PRL)" in page.tables_label.text()
    assert "not_generated" in page.tables_label.text()

    page.lock_btn.click()
    qapp.processEvents()
    assert page.unlocked_payload is None
    assert page.state_badge.text() == "LOCKED"
    assert not page.tables_card.isVisible()

    page.unlock_edit.setText("WrongPassword!123")
    page.unlock_btn.click()
    assert wait_for(qapp, lambda: "Invalid vault password" in page.message_label.text())
    assert page.state_badge.text() == "LOCKED"
    assert page.unlocked_payload is None

    page.unlock_edit.setText(password)
    page.unlock_btn.click()
    assert wait_for(qapp, lambda: page.unlocked_payload is not None)
    assert page.state_badge.text() == "UNLOCKED / ACTIVE"
    assert client.unlocked_calls == 1


def _create_test_vault(qapp, window, password="Correct-Horse-Battery-9!"):
    page = window.vault_page
    window.nav_buttons["vault"].click()
    qapp.processEvents()
    page.new_password_edit.setText(password)
    page.confirm_edit.setText(password)
    page.create_btn.click()
    assert wait_for(qapp, lambda: page.unlocked_payload is not None)
    return page


def test_vault_page_wallet_secret_fields_12_24_and_save(qapp, windows, tmp_path):
    window = windows(tmp_path)
    password = "Correct-Horse-Battery-9!"
    page = _create_test_vault(qapp, window, password)
    client = window.fake_vault_client
    assert page.secrets_card.isVisible()
    assert page.secret_coin_combo.count() == 1
    assert page.secret_coin_combo.currentData() == "pearl"
    assert page.pill_12.isChecked()
    assert not page.pill_24.isChecked()
    assert "secret not stored" in page.secret_overview_label.text().lower()
    assert not page.word_cells[11].isHidden()
    assert page.word_cells[12].isHidden()

    page.pill_24.click()
    qapp.processEvents()
    assert page.pill_24.isChecked()
    assert not page.word_cells[23].isHidden()
    words_24 = [f"{'ab'[i % 2]}{chr(97 + i)}" for i in range(24)]
    page._distribute_words(words_24)
    qapp.processEvents()
    assert all(edit.text() == word for edit, word in zip(page.word_edits, words_24))
    assert "Filled 24 words" in page.secret_message_label.text()

    page.pill_12.click()
    qapp.processEvents()
    assert page.word_cells[12].isHidden()
    assert page.word_edits[12].text() == ""
    page._distribute_words(["only", "three", "words"])
    assert "must be 12, 15 or 24 words" in page.secret_message_label.text()

    words_12 = [f"{'cd'[i % 2]}{chr(97 + i)}" for i in range(12)]
    page._distribute_words(words_12)
    page.secret_vault_password_edit.setText("Wrong-Password-123")
    page.save_secret_btn.click()
    assert wait_for(qapp, lambda: "Invalid vault password" in page.secret_message_label.text())
    assert client.updated == []

    page.secret_vault_password_edit.setText(password)
    page.save_secret_btn.click()
    assert wait_for(qapp, lambda: "Encrypted 12-word secret saved" in page.secret_message_label.text())
    assert len(client.updated) == 1
    assert page.secret_vault_password_edit.text() == ""
    assert all(edit.text() == "" for edit in page.word_edits)
    payload = page.unlocked_payload
    secret = payload["tables"]["wallet_secrets"]["pearl"]
    assert secret["word_count"] == 12
    assert secret["phrase"] == " ".join(words_12)
    assert payload["tables"]["coins"]["pearl"]["key_status"] == "secret_stored"
    assert "secret stored (12 words, encrypted)" in page.secret_overview_label.text()
    assert "wallet_secrets table — 1 encrypted secret entries" in page.tables_label.text()
    assert " ".join(words_12) not in page.tables_label.text()
    assert " ".join(words_12) not in page.secret_overview_label.text()

    page.lock_btn.click()
    qapp.processEvents()
    assert page.unlocked_payload is None
    assert page.secrets_card.isHidden()
    page.unlock_edit.setText(password)
    page.unlock_btn.click()
    assert wait_for(qapp, lambda: page.unlocked_payload is not None)
    assert "secret stored (12 words, encrypted)" in page.secret_overview_label.text()
    assert "Encrypted 12-word recovery phrase stored" in page.secret_status_label.text()


def test_vault_page_15_word_option(qapp, windows, tmp_path):
    window = windows(tmp_path)
    password = "Correct-Horse-Battery-9!"
    page = _create_test_vault(qapp, window, password)
    assert page.pill_15.text() == "15 words"
    page.pill_15.click()
    qapp.processEvents()
    assert page.pill_15.isChecked()
    assert not page.pill_12.isChecked() and not page.pill_24.isChecked()
    assert not page.word_cells[14].isHidden()
    assert page.word_cells[15].isHidden()
    words = [f"{'ef'[i % 2]}{chr(97 + i)}" for i in range(15)]
    page._distribute_words(words)
    qapp.processEvents()
    assert all(edit.text() == word for edit, word in zip(page.word_edits, words))
    page.secret_vault_password_edit.setText(password)
    page.save_secret_btn.click()
    assert wait_for(qapp, lambda: "Encrypted 15-word secret saved" in page.secret_message_label.text())
    secret = page.unlocked_payload["tables"]["wallet_secrets"]["pearl"]
    assert secret["word_count"] == 15
    assert secret["phrase"] == " ".join(words)
    assert page.unlocked_payload["tables"]["coins"]["pearl"]["secret_type"] == "mnemonic_15"
    assert "secret stored (15 words, encrypted)" in page.secret_overview_label.text()


def test_vault_page_secret_validation(qapp, windows, tmp_path):
    window = windows(tmp_path)
    page = _create_test_vault(qapp, window)
    page._set_word_count(12)
    page.word_edits[0].setText("not a word")
    for index in range(1, 12):
        page.word_edits[index].setText("validword")
    page.secret_vault_password_edit.setText("Correct-Horse-Battery-9!")
    page.save_secret_btn.click()
    qapp.processEvents()
    assert "invalid characters" in page.secret_message_label.text()
    assert window.fake_vault_client.updated == []

    page._distribute_words(["oneword"] * 12)
    page.word_edits[3].clear()
    page.secret_vault_password_edit.setText("Correct-Horse-Battery-9!")
    page.save_secret_btn.click()
    qapp.processEvents()
    assert "Fill all 12 words" in page.secret_message_label.text()
    assert window.fake_vault_client.updated == []


def test_vault_page_sudo_mode_requires_admin_password(qapp, windows, tmp_path):
    client = FakeVaultClient(mode="sudo")
    window = windows(tmp_path, vault_client=client)
    page = window.vault_page
    assert not page.admin_edit.isHidden()
    password = "Correct-Horse-Battery-9!"
    page.new_password_edit.setText(password)
    page.confirm_edit.setText(password)
    page.create_btn.click()
    qapp.processEvents()
    assert "sudo password" in page.message_label.text()
    assert not client.present

    page.new_password_edit.setText(password)
    page.confirm_edit.setText(password)
    page.admin_edit.setText("admin-secret")
    page.create_btn.click()
    assert wait_for(qapp, lambda: page.unlocked_payload is not None)
    assert client.created[0][2] == "admin-secret"
    assert page.admin_edit.text() == ""


def test_vault_page_requires_elevation_tool(qapp, windows, tmp_path):
    client = FakeVaultClient(mode=None)
    window = windows(tmp_path, vault_client=client)
    page = window.vault_page
    assert not page.create_btn.isEnabled()
    assert not page.unlock_btn.isEnabled()
    assert "Administrator access unavailable" in page.admin_mode_label.text()


def test_coin_dialog_opening_does_not_touch_state(qapp, tmp_path):
    config = write_config(tmp_path, dry_run=True)
    dialog = CoinDialog(config, None)
    assert dialog.wallet_edit.text() == ""
    assert dialog.runner_combo.currentData() == "srbminer"
    assert isinstance(CoinConfig(id="x", name="X", ticker="XX", runner="srbminer"), CoinConfig)
    assert not (tmp_path / "state").exists()
