from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from minerhub import dendra_logs
from minerhub.executor import CommandResult
from minerhub.manager import MiningManager
from minerhub.state import load_state, save_state
from tests.conftest import (
    DENDRA_PROJECT,
    FakeExecutor,
    coin_data,
    make_dendra_kit,
    write_config,
)


def test_strip_ansi_and_split_compose_lines():
    raw = "\x1b[36mnode-1\x1b[0m  | 2026-12-26T09:00:00Z \x1b[32mINF\x1b[0m Ensure peers module=pex\n"
    assert "\x1b" not in dendra_logs.strip_ansi(raw)
    service, content = dendra_logs.split_compose_line(raw)
    assert service == "node"
    assert "Ensure peers module=pex" in content
    warn = 'time="2026-12-26T20:00:00+11:00" level=warning msg="no logs"\n'
    service, content = dendra_logs.split_compose_line(warn)
    assert service is None
    assert "no logs" in content


def test_log_filter_keeps_connections_and_usage_only():
    log_filter = dendra_logs.LogFilter()
    assert log_filter.keep("miner", "relay poll failed") is True
    assert log_filter.keep("node", "vote extensions: decentralized VRF seed height=10 module=baseapp") is False
    assert log_filter.keep("node", "Ensure peers module=pex numOutPeers=2") is True
    assert log_filter.keep("node", "Dialing peer 1.2.3.4:26656") is True
    assert log_filter.keep("ollama", '[GIN] 2026/12/26 - 09:00:00 | 200 | 1.2ms | 172.21.0.3 | POST "/api/generate"') is True
    assert log_filter.keep("ollama", "slot print_timing: id 0 | n_gen = 100, tg = 64.0 t/s") is True
    assert log_filter.keep("ollama", "slot operator: loading") is False
    assert log_filter.keep("upnp", "[upnp] candidate 125.253.12.84:26656") is True
    assert log_filter.keep("upnp", "[upnp] candidate 125.253.12.84:26656") is False
    assert log_filter.keep("upnp", "[upnp] candidate 125.253.12.85:26656") is True
    assert log_filter.keep("node-observer", "telemetry delivery pending") is True
    assert log_filter.keep("compose", "warning once") is True
    assert log_filter.keep("compose", "warning once") is False


def test_status_entries_cover_connections_and_usage():
    status = {
        "schema": 1,
        "tasks": [],
        "blocks": {
            "capacity": {"outcome": "sent"},
            "identity": {"active_node": "https://api.dendranetwork.com/rpc"},
            "p2p": {"incoming": 0, "outgoing": 2},
            "registration": {"state": "registered"},
            "telemetry": {"miner-heartbeat": {"state": "acknowledged"}},
            "jobs": {"relay_poll": {"requests": 28}, "unread": "not published yet"},
            "models": {"state": "agreed"},
            "engine": {"unread": "not published yet"},
            "hardware": {"cards": 1},
            "presence": {"result": "proven"},
            "disk": [{"state": "ko"}],
            "judge": {"role": "off"},
            "reveal": {"jobs": []},
            "settings": {"wallet": "private-ish"},
        },
    }
    entries = dict(dendra_logs.status_entries(status))
    assert entries["connection:capacity"].startswith("[minerhub] connection capacity ")
    assert entries["connection:identity"].startswith("[minerhub] connection identity ")
    assert entries["connection:p2p"].startswith("[minerhub] connection p2p ")
    assert entries["connection:registration"].startswith("[minerhub] connection registration ")
    assert entries["connection:telemetry"].startswith("[minerhub] connection telemetry ")
    assert entries["connection:relay_poll"].startswith("[minerhub] connection relay_poll ")
    assert entries["usage:models"].startswith("[minerhub] usage models ")
    assert entries["usage:engine"].startswith("[minerhub] usage engine ")
    assert entries["usage:hardware"].startswith("[minerhub] usage hardware ")
    assert entries["usage:presence"].startswith("[minerhub] usage presence ")
    assert entries["usage:disk"].startswith("[minerhub] usage disk ")
    assert entries["usage:judge"].startswith("[minerhub] usage judge ")
    assert entries["usage:reveal"].startswith("[minerhub] usage reveal ")
    assert entries["usage:jobs"].startswith("[minerhub] usage jobs ")
    assert all("settings" not in key for key in entries)
    lines = dendra_logs.format_status_lines(status, now=dt.datetime(2026, 12, 26, 9, 0, tzinfo=dt.timezone.utc))
    assert all(line.startswith("2026-12-26T09:00:00Z [minerhub] ") for line in lines)


def test_dendra_start_launches_and_stops_log_follower(tmp_path):
    binary = tmp_path / "SRBMiner-MULTI"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    kit = make_dendra_kit(tmp_path)
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"dendra": coin_data("dendra")},
        srbminer=binary,
        dendra_kit=kit,
    )
    ex = FakeExecutor()
    manager = MiningManager.from_config_dir(config, ex)
    started = manager.start("dendra")
    assert started.ok, started.messages
    state = load_state(manager.settings.state_file)
    entry = state["coins"]["dendra"]
    assert entry["mode"] == "docker"
    assert entry["log_follower_pid"]
    follower_spawns = [call for call in ex.calls if call[0] == "spawn"]
    assert len(follower_spawns) == 1
    argv = follower_spawns[0][1]
    assert any("dendra_logs.py" in item or item == "--dendra-log-follower" for item in argv)
    assert argv[argv.index("--log-path") + 1] == str(manager.settings.log_dir / "dendra.log")
    assert argv[argv.index("--project") + 1] == DENDRA_PROJECT
    assert argv[argv.index("--cwd") + 1] == str(kit / "deploy" / "mainnet-miner")

    stopped = manager.stop("dendra")
    assert stopped.ok, stopped.messages
    terminated = [call[1] for call in ex.calls if call[0] == "terminate"]
    assert entry["log_follower_pid"] in terminated
    assert load_state(manager.settings.state_file) == {"active_coin": None, "coins": {}}


def test_status_attaches_follower_to_legacy_running_dendra_state(tmp_path):
    binary = tmp_path / "SRBMiner-MULTI"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    kit = make_dendra_kit(tmp_path)
    config = write_config(
        tmp_path,
        dry_run=False,
        coins={"dendra": coin_data("dendra")},
        srbminer=binary,
        dendra_kit=kit,
    )
    ex = FakeExecutor()
    manager = MiningManager.from_config_dir(config, ex)
    assert manager.start("dendra").ok
    state = load_state(manager.settings.state_file)
    old_pid = state["coins"]["dendra"].pop("log_follower_pid")
    state["coins"]["dendra"].pop("log_follower_start_ticks", None)
    save_state(manager.settings.state_file, state)
    ex.processes.pop(old_pid, None)
    ex.calls.clear()

    report = manager.status()
    dendra_status = next(coin for coin in report.coins if coin.id == "dendra")
    assert dendra_status.running is True
    updated = load_state(manager.settings.state_file)["coins"]["dendra"]
    assert updated["log_follower_pid"] != old_pid
    spawns = [call for call in ex.calls if call[0] == "spawn"]
    assert len(spawns) == 1
