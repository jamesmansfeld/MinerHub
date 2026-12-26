from __future__ import annotations

from pathlib import Path

import pytest

from minerhub.config import CoinConfig, Settings
from minerhub.manager import ManagerError, MiningManager
from minerhub.state import load_state, save_state
from tests.conftest import (
    DENDRA_PROJECT,
    DENDRA_WALLET,
    PEARL_WALLET,
    FakeExecutor,
    coin_data,
    make_dendra_kit,
    write_config,
)


def make_manager(
    tmp_path: Path,
    *,
    dry_run: bool = False,
    pearl: dict | None = None,
    dendra: dict | None = None,
    executor: FakeExecutor | None = None,
    settings: dict | None = None,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    binary = tmp_path / "SRBMiner-MULTI"
    if not binary.exists():
        binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        binary.chmod(0o755)
    kit = make_dendra_kit(tmp_path)
    config = write_config(
        tmp_path,
        dry_run=dry_run,
        coins={
            "pearl": coin_data("pearl") if pearl is None else pearl,
            "dendra": coin_data("dendra") if dendra is None else dendra,
        },
        settings=settings,
        srbminer=binary,
        dendra_kit=kit,
    )
    ex = executor or FakeExecutor()
    manager = MiningManager.from_config_dir(config, ex)
    return manager, ex, binary, kit


def spawn_calls(ex: FakeExecutor):
    return [call for call in ex.calls if call[0] == "spawn"]


def run_argv(ex: FakeExecutor):
    return [call[1] for call in ex.calls if call[0] == "run"]


def run_calls(ex: FakeExecutor):
    return [call for call in ex.calls if call[0] == "run"]


def terminate_calls(ex: FakeExecutor):
    return [call for call in ex.calls if call[0] == "terminate"]


def test_pearl_command_matches_plan(tmp_path):
    manager, _, binary, _ = make_manager(tmp_path)
    runner = manager.runners["pearl"]
    planned = runner.plan_start()
    assert len(planned) == 1
    assert planned[0].argv == [
        str(binary),
        "--disable-cpu",
        "--algorithm",
        "pearlhash",
        "--pool",
        "global.pearlfortune.org:8888",
        "--wallet",
        f"{PEARL_WALLET}.rig",
        "--log-file",
        str(manager.settings.log_dir / "pearl.log"),
    ]
    assert planned[0].cwd == binary.parent


def test_pearl_start_status_stop(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    result = manager.start("pearl")
    assert result.ok, result.messages
    assert result.dry_run is False
    assert len(spawn_calls(ex)) == 1
    spawn_argv = spawn_calls(ex)[0][1]
    assert spawn_argv[spawn_argv.index("--wallet") + 1] == f"{PEARL_WALLET}.rig"
    assert spawn_argv[spawn_argv.index("--log-file") + 1] == str(
        manager.settings.log_dir / "pearl.log"
    )

    state = load_state(manager.settings.state_file)
    assert state["active_coin"] == "pearl"
    pid = state["coins"]["pearl"]["pid"]

    report = manager.status()
    assert report.active_coin == "pearl"
    pearl_status = next(coin for coin in report.coins if coin.id == "pearl")
    assert pearl_status.running is True
    assert pearl_status.pid == pid
    assert pearl_status.state == "running"
    assert pearl_status.active is True
    dendra_status = next(coin for coin in report.coins if coin.id == "dendra")
    assert dendra_status.running is False
    assert dendra_status.state == "stopped"

    again = manager.start("pearl")
    assert again.ok
    assert "already running" in again.messages[0]
    assert len(spawn_calls(ex)) == 1

    stopped = manager.stop("pearl")
    assert stopped.ok, stopped.messages
    state = load_state(manager.settings.state_file)
    assert state == {"active_coin": None, "coins": {}}
    assert len(terminate_calls(ex)) == 1
    pearl_status = next(coin for coin in manager.status().coins if coin.id == "pearl")
    assert pearl_status.running is False
    assert pearl_status.state == "stopped"


def test_start_refuses_when_other_coin_running_and_switch_stops_first(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    started = manager.start("pearl")
    assert started.ok
    ex.calls.clear()

    refused = manager.start("dendra")
    assert refused.ok is False
    assert "Cannot start Dendra" in refused.messages[0]
    assert "switch dendra" in refused.messages[0]
    assert not any("install.sh" in " ".join(argv) for argv in run_argv(ex))
    assert len(spawn_calls(ex)) == 0
    ex.calls.clear()

    switched = manager.switch("dendra")
    assert switched.ok, switched.messages
    assert "Stopped and confirmed stopped: pearl" in switched.messages
    calls = ex.calls
    terminate_index = next(i for i, call in enumerate(calls) if call[0] == "terminate")
    install_index = next(
        i for i, call in enumerate(calls) if call[0] == "run" and "install.sh" in " ".join(call[1])
    )
    assert terminate_index < install_index
    between = [call for call in calls[terminate_index + 1 : install_index] if call[0] == "run"]
    assert any("ps" in call[1] for call in between)
    state = load_state(manager.settings.state_file)
    assert state["active_coin"] == "dendra"
    assert set(state["coins"]) == {"dendra"}
    assert ex.docker_running is True
    assert manager.runners["pearl"].is_running({"pid": 4000, "start_ticks": 5000}) is False


def test_switch_aborts_if_pearl_stop_not_confirmed(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("pearl").ok
    pid = load_state(manager.settings.state_file)["coins"]["pearl"]["pid"]
    ex.fail_stop_pids.add(pid)
    ex.calls.clear()

    result = manager.switch("dendra")
    assert result.ok is False
    assert "Could not stop Pearl" in result.messages[0]
    assert "Dendra was not started" in result.messages[0]
    assert not any("install.sh" in " ".join(argv) for argv in run_argv(ex))
    assert ex.alive(pid) is True
    assert ex.docker_running is False
    assert load_state(manager.settings.state_file)["active_coin"] == "pearl"


def test_switch_aborts_if_container_still_running_after_stop(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("dendra").ok
    ex.stop_leaves_running = True
    ex.calls.clear()

    result = manager.switch("pearl")
    assert result.ok is False
    assert "Could not stop Dendra" in result.messages[0]
    assert "Pearl was not started" in result.messages[0]
    assert "still running" in result.messages[0]
    assert spawn_calls(ex) == []
    assert ex.docker_running is True
    assert load_state(manager.settings.state_file)["active_coin"] == "dendra"


def test_dendra_start_and_stop_commands(tmp_path):
    manager, ex, _, kit = make_manager(tmp_path)
    result = manager.start("dendra")
    assert result.ok, result.messages
    args = run_argv(ex)
    install = next(argv for argv in args if "install.sh" in " ".join(argv))
    assert install == [
        "bash",
        "deploy/mainnet-miner/install.sh",
        "--network",
        "mainnet",
        "--model",
        "text-8gb",
        "--judge",
        "off",
        "--wallet",
        DENDRA_WALLET,
        "--no-auto-stake",
        "--yes",
    ]
    install_call = next(
        call for call in run_calls(ex) if call[0] == "run" and "install.sh" in " ".join(call[1])
    )
    assert install_call[2] == str(kit)
    state = load_state(manager.settings.state_file)
    assert state["active_coin"] == "dendra"
    assert state["coins"]["dendra"]["mode"] == "docker"

    report = manager.status()
    dendra_status = next(coin for coin in report.coins if coin.id == "dendra")
    assert dendra_status.running is True
    assert dendra_status.detail == {"ok": True}

    stopped = manager.stop("dendra")
    assert stopped.ok, stopped.messages
    stop_calls = [call for call in run_calls(ex) if "stop" in call[1]]
    assert stop_calls
    assert stop_calls[0][1] == ["docker", "compose", "-p", DENDRA_PROJECT, "stop"]
    assert stop_calls[0][2] == str(kit / "deploy" / "mainnet-miner")
    assert ex.docker_running is False
    assert load_state(manager.settings.state_file) == {"active_coin": None, "coins": {}}


def test_dendra_wallet_must_exist_and_never_new(tmp_path):
    for wallet in ("", "new"):
        manager, ex, _, _ = make_manager(
            tmp_path / f"case-{wallet or 'empty'}", dendra=coin_data("dendra", wallet=wallet)
        )
        result = manager.start("dendra")
        assert result.ok is False
        assert "never creates wallets or handles seed phrases" in result.messages[0]
        assert not any("install.sh" in " ".join(argv) for argv in run_argv(ex))
        assert spawn_calls(ex) == []
        assert load_state(manager.settings.state_file) == {"active_coin": None, "coins": {}}


def test_dry_run_shows_placeholder_wallet(tmp_path):
    manager, ex, _, _ = make_manager(
        tmp_path, dry_run=True, dendra=coin_data("dendra", wallet="")
    )
    result = manager.start("dendra")
    assert result.ok
    assert result.dry_run is True
    assert "--wallet" in result.commands[0].argv
    assert result.commands[0].argv[result.commands[0].argv.index("--wallet") + 1] == "<ADDRESS>"
    assert ex.calls == []


def test_dendra_install_failure_is_reported(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.install_exit = 2
    result = manager.start("dendra")
    assert result.ok is False
    assert "Dendra installer failed (exit 2)" in result.messages[0]
    assert "installer refused" in result.messages[0]
    assert load_state(manager.settings.state_file) == {"active_coin": None, "coins": {}}


def test_dendra_start_not_confirmed(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.install_starts_docker = False
    runner = manager.runners["dendra"]
    runner.start_confirm_timeout_s = 0.05
    runner.poll_interval_s = 0.01
    result = manager.start("dendra")
    assert result.ok is False
    assert "not confirmed running" in result.messages[0]
    assert run_calls(ex)


def test_dendra_status_reports_container_pid_and_start_time(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.docker_pid = 7500
    assert manager.start("dendra").ok
    report = manager.status()
    status = next(coin for coin in report.coins if coin.id == "dendra")
    assert status.running is True
    assert status.pid == 7500
    assert status.started_at is not None
    assert status.uptime_s is not None and status.uptime_s >= 0
    ex.docker_pid = 7600
    report = manager.status()
    status = next(coin for coin in report.coins if coin.id == "dendra")
    assert status.pid == 7600


def test_dendra_status_extracts_miner_id(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.docker_status_json = '{"blocks": {"identity": {"id": "dm1testidentity"}}}'
    assert manager.start("dendra").ok
    report = manager.status()
    status = next(coin for coin in report.coins if coin.id == "dendra")
    assert status.miner_id == "dm1testidentity"
    payload = report.to_dict()
    dendra_payload = next(row for row in payload["coins"] if row["id"] == "dendra")
    assert dendra_payload["miner_id"] == "dm1testidentity"


def test_dry_run_has_no_side_effects(tmp_path):
    manager, ex, binary, _ = make_manager(tmp_path, dry_run=True)
    result = manager.start("pearl")
    assert result.ok
    assert result.dry_run is True
    assert result.commands[0].argv == [
        str(binary),
        "--disable-cpu",
        "--algorithm",
        "pearlhash",
        "--pool",
        "global.pearlfortune.org:8888",
        "--wallet",
        f"{PEARL_WALLET}.rig",
        "--log-file",
        str(manager.settings.log_dir / "pearl.log"),
    ]
    assert ex.calls == []
    assert not manager.settings.state_file.exists()
    assert not manager.settings.log_dir.exists()

    dnode = manager.start("dendra")
    assert dnode.ok
    assert dnode.commands[0].argv[-1] == "--yes"
    assert ex.calls == []

    stop = manager.stop("dendra")
    assert stop.ok
    assert stop.commands[0].argv == ["docker", "compose", "-p", DENDRA_PROJECT, "stop"]
    assert ex.calls == []

    switch = manager.switch("dendra")
    assert switch.ok
    assert ex.calls == []


def test_dry_run_switch_uses_recorded_state_without_touching_it(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("pearl").ok
    before = load_state(manager.settings.state_file)
    ex.calls.clear()

    result = manager.switch("dendra", dry_run=True)
    assert result.ok
    assert result.dry_run is True
    assert ex.calls == []
    displays = [command.display() for command in result.commands]
    assert any("kill -TERM" in display for display in displays)
    assert any("install.sh" in display for display in displays)
    assert "DRY RUN" in result.messages[0]
    assert load_state(manager.settings.state_file) == before

    dry_start = manager.start("dendra", dry_run=True)
    assert dry_start.ok is False
    assert "recorded as running" in dry_start.messages[0]
    assert ex.calls == []


def test_docker_unavailable_blocks_safety_checks(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.ps_error = "Cannot connect to the Docker daemon"
    result = manager.start("pearl")
    assert result.ok is False
    assert "Cannot confirm miner state" in result.messages[0]
    assert spawn_calls(ex) == []

    report = manager.status()
    dendra_status = next(coin for coin in report.coins if coin.id == "dendra")
    assert dendra_status.state == "unknown"
    assert "cannot confirm Dendra container state" in dendra_status.error
    pearl_status = next(coin for coin in report.coins if coin.id == "pearl")
    assert pearl_status.state == "stopped"

    switched = manager.switch("dendra")
    assert switched.ok is False
    assert "Cannot confirm miner state" in switched.messages[0]


def test_disabled_coin_cannot_start_or_switch(tmp_path):
    manager, _, _, _ = make_manager(
        tmp_path, pearl=coin_data("pearl", enabled=False)
    )
    with pytest.raises(ManagerError, match="disabled"):
        manager.start("pearl")
    with pytest.raises(ManagerError, match="disabled"):
        manager.switch("pearl")
    stopped = manager.stop("pearl")
    assert stopped.ok
    assert "already stopped" in stopped.messages[0]


def test_unknown_coin_raises(tmp_path):
    manager, _, _, _ = make_manager(tmp_path)
    with pytest.raises(ManagerError, match="unknown coin"):
        manager.start("dogecoin")


def test_state_persists_between_manager_instances(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("pearl").ok
    second = MiningManager.from_config_dir(manager.settings.config_dir, ex)
    report = second.status()
    assert report.active_coin == "pearl"
    pearl_status = next(coin for coin in report.coins if coin.id == "pearl")
    assert pearl_status.running is True
    assert second.stop("pearl").ok
    assert second.status().active_coin is None


def test_pearl_exited_immediately_reports_log(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    ex.spawn_exits_immediately = True
    result = manager.start("pearl")
    assert result.ok is False
    assert "exited right after start" in result.messages[0]
    assert "fake miner exited" in result.messages[0]
    state = load_state(manager.settings.state_file)
    assert state["coins"] == {}
    assert state["active_coin"] is None


def test_stale_state_is_pruned(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("pearl").ok
    pid = load_state(manager.settings.state_file)["coins"]["pearl"]["pid"]
    ex.processes.pop(pid)
    result = manager.start("dendra")
    assert result.ok, result.messages
    state = load_state(manager.settings.state_file)
    assert state["active_coin"] == "dendra"
    assert set(state["coins"]) == {"dendra"}


def test_corrupt_state_raises_manager_error(tmp_path):
    manager, _, _, _ = make_manager(tmp_path)
    manager.settings.state_file.parent.mkdir(parents=True, exist_ok=True)
    manager.settings.state_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManagerError, match="not valid JSON"):
        manager.status()


def test_manual_state_without_active_coin_reports_running(tmp_path):
    manager, ex, _, _ = make_manager(tmp_path)
    assert manager.start("dendra").ok
    state = load_state(manager.settings.state_file)
    state["active_coin"] = None
    save_state(manager.settings.state_file, state)
    report = manager.status()
    assert report.active_coin == "dendra"
    dendra_status = next(coin for coin in report.coins if coin.id == "dendra")
    assert dendra_status.running is True


def test_settings_objects_can_be_constructed_directly(tmp_path):
    settings = Settings(dry_run=True, config_dir=tmp_path)
    assert settings.resolved_state_dir == (tmp_path.parent / "state").resolve()
    coin = CoinConfig(
        id="pearl",
        name="Pearl",
        ticker="PRL",
        runner="srbminer",
        options={"algorithm": "pearlhash", "pool": "x:1"},
    )
    assert coin.enabled is True
