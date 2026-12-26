from __future__ import annotations

import os
import signal
import time
from pathlib import Path

from minerhub.manager import MiningManager
from tests.conftest import coin_data, write_config


def make_script(tmp_path: Path, body: str, name: str = "fake-miner") -> Path:
    script = tmp_path / name
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)
    return script


def test_real_process_start_status_stop(tmp_path):
    script = make_script(tmp_path, "#!/bin/sh\nexec sleep 30\n")
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"pearl": coin_data("pearl")},
        srbminer=script,
    )
    manager = MiningManager.from_config_dir(config)
    pid = None
    try:
        result = manager.start("pearl")
        assert result.ok, result.messages
        state = manager.status()
        assert state.active_coin == "pearl"
        pearl = next(coin for coin in state.coins if coin.id == "pearl")
        assert pearl.running is True
        assert pearl.pid and pearl.pid > 1
        pid = pearl.pid
        assert pearl.uptime_s is not None and pearl.uptime_s >= 0
        assert (manager.settings.log_dir / "pearl.console.log").exists()

        again = manager.start("pearl")
        assert again.ok
        assert "already running" in again.messages[0]

        stopped = manager.stop("pearl")
        assert stopped.ok, stopped.messages
        pearl = next(coin for coin in manager.status().coins if coin.id == "pearl")
        assert pearl.running is False
        assert pearl.state == "stopped"
        pid = None
    finally:
        if pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        manager.stop("pearl", dry_run=False)


def test_real_process_detected_dead_after_external_kill(tmp_path):
    script = make_script(tmp_path, "#!/bin/sh\nexec sleep 30\n")
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"pearl": coin_data("pearl")},
        srbminer=script,
    )
    manager = MiningManager.from_config_dir(config)
    pid = None
    try:
        assert manager.start("pearl").ok
        pid = next(coin for coin in manager.status().coins if coin.id == "pearl").pid
        assert pid
        os.killpg(pid, signal.SIGKILL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pearl = next(coin for coin in manager.status().coins if coin.id == "pearl")
            if not pearl.running:
                break
            time.sleep(0.05)
        pearl = next(coin for coin in manager.status().coins if coin.id == "pearl")
        assert pearl.running is False
        assert pearl.state == "stopped"
        pid = None
    finally:
        if pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        manager.stop("pearl", dry_run=False)


def test_real_process_crash_is_reported(tmp_path):
    script = make_script(tmp_path, "#!/bin/sh\necho crash-test >&2\nexit 3\n")
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"pearl": coin_data("pearl")},
        srbminer=script,
    )
    manager = MiningManager.from_config_dir(config)
    result = manager.start("pearl")
    assert result.ok is False
    assert "exited right after start" in result.messages[0]
    assert "crash-test" in result.messages[0]


def test_real_process_requires_executable_binary(tmp_path):
    script = make_script(tmp_path, "#!/bin/sh\nexec sleep 30\n")
    script.chmod(0o644)
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"pearl": coin_data("pearl")},
        srbminer=script,
    )
    manager = MiningManager.from_config_dir(config)
    result = manager.start("pearl")
    assert result.ok is False
    assert "not executable" in result.messages[0]
