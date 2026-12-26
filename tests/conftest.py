from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml

from minerhub.executor import CommandResult

PEARL_WALLET = "prl1testwallet"
DENDRA_WALLET = "dendra1" + "q" * 38
DENDRA_PROJECT = "dendra-miner-mainnet"


def coin_data(coin_id: str = "pearl", **overrides):
    base = {
        "pearl": {
            "id": "pearl",
            "name": "Pearl",
            "ticker": "PRL",
            "runner": "srbminer",
            "enabled": True,
            "wallet": PEARL_WALLET,
            "algorithm": "pearlhash",
            "pool": "global.pearlfortune.org:8888",
        },
        "dendra": {
            "id": "dendra",
            "name": "Dendra",
            "ticker": "DNDR",
            "runner": "dendra",
            "enabled": True,
            "wallet": DENDRA_WALLET,
            "network": "mainnet",
            "model": "text-8gb",
            "judge": "off",
            "project": DENDRA_PROJECT,
            "install_script": "deploy/mainnet-miner/install.sh",
        },
    }[coin_id]
    base.update(overrides)
    return base


def write_config(
    root: Path,
    *,
    dry_run: bool = True,
    coins: dict[str, dict] | None = None,
    settings: dict | None = None,
    srbminer: Path | None = None,
    dendra_kit: Path | None = None,
) -> Path:
    config_dir = root / "config"
    (config_dir / "coins").mkdir(parents=True, exist_ok=True)
    if coins is None:
        coins = {"pearl": coin_data("pearl"), "dendra": coin_data("dendra")}
    settings_data = {
        "dry_run": dry_run,
        "worker_name": "rig",
        "temp_limit_c": 80,
        "autostart": False,
        "stop_timeout_s": 5,
        "miner_paths": {
            "srbminer": str(srbminer or (root / "SRBMiner-MULTI")),
            "dendra_kit": str(dendra_kit or (root / "dendra-network")),
            "oystercli": "oystercli",
        },
    }
    if settings:
        settings_data.update(settings)
    (config_dir / "settings.yaml").write_text(yaml.safe_dump(settings_data), encoding="utf-8")
    for coin_id, data in coins.items():
        (config_dir / "coins" / f"{coin_id}.yaml").write_text(
            yaml.safe_dump(data), encoding="utf-8"
        )
    return config_dir


def make_dendra_kit(root: Path) -> Path:
    kit = root / "dendra-network"
    script_dir = kit / "deploy" / "mainnet-miner"
    script_dir.mkdir(parents=True, exist_ok=True)
    (script_dir / "install.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    return kit


class FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.processes: dict[int, int] = {}
        self.next_pid = 4000
        self.docker_running = False
        self.docker_pid = 7500
        self.docker_started_at = "2026-12-26T10:00:00.123456789Z"
        self.docker_status_json = '{"ok": true}'
        self.ps_error: str | None = None
        self.stop_leaves_running = False
        self.fail_stop_pids: set[int] = set()
        self.install_exit = 0
        self.install_starts_docker = True
        self.spawn_exits_immediately = False
        self.run_results: dict[str, CommandResult] = {}

    def spawn(self, argv, cwd=None, log_path=None) -> int:
        self.calls.append(("spawn", list(argv), str(cwd) if cwd is not None else None))
        pid = self.next_pid
        self.next_pid += 1
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            text = "fake miner exited\n" if self.spawn_exits_immediately else "fake miner running\n"
            with open(log_path, "a", encoding="utf-8") as handle:
                handle.write(text)
        if not self.spawn_exits_immediately:
            self.processes[pid] = 1000 + pid
        return pid

    def start_ticks(self, pid: int) -> int | None:
        return self.processes.get(pid)

    def alive(self, pid: int | None, start_ticks=None) -> bool:
        if not pid:
            return False
        ticks = self.processes.get(int(pid))
        if ticks is None:
            return False
        if start_ticks is not None and int(start_ticks) != ticks:
            return False
        return True

    def terminate(self, pid: int, timeout: float, start_ticks=None) -> bool:
        self.calls.append(("terminate", pid))
        if pid in self.fail_stop_pids:
            return False
        self.processes.pop(pid, None)
        return True

    def run(self, argv, cwd=None, timeout=None, env=None) -> CommandResult:
        args = [str(item) for item in argv]
        self.calls.append(("run", args, str(cwd) if cwd is not None else None))
        if args[:2] == ["docker", "inspect"]:
            if self.docker_running:
                return CommandResult(args, 0, f"{self.docker_pid}|{self.docker_started_at}\n", "")
            return CommandResult(args, 1, "", "No such object")
        if args[:2] == ["docker", "compose"]:
            if self.ps_error is not None and "ps" in args:
                return CommandResult(args, 1, "", self.ps_error)
            if "stop" in args:
                if not self.stop_leaves_running:
                    self.docker_running = False
                return CommandResult(args, 0, "", "")
            if "ps" in args:
                return CommandResult(args, 0, "container-1\n" if self.docker_running else "", "")
            if "exec" in args:
                if not self.docker_running:
                    return CommandResult(args, 1, "", "container is not running")
                return CommandResult(args, 0, self.docker_status_json, "")
            return CommandResult(args, 0, "", "")
        if args and args[0] == "bash" and len(args) > 1 and "install.sh" in args[1]:
            if self.install_exit != 0:
                return CommandResult(args, self.install_exit, "", "installer refused")
            if "--yes" in args and self.install_starts_docker:
                self.docker_running = True
            return CommandResult(args, 0, "installer plan/apply ok", "")
        return CommandResult(args, 0, "", "")
