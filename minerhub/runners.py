from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import dependencies
from .config import CoinConfig, ConfigError, Settings
from .executor import ExecutorError, SystemExecutor, read_tail


class RunnerError(Exception):
    pass


def _parse_rfc3339(value: str) -> float | None:
    match = re.match(
        r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})$",
        value.strip(),
    )
    if not match:
        return None
    base = match.group(1)
    fraction = (match.group(2) or "")[:7]
    zone = "+00:00" if match.group(3) == "Z" else match.group(3)
    try:
        return dt.datetime.fromisoformat(base + fraction + zone).timestamp()
    except ValueError:
        return None


@dataclass(frozen=True)
class PlannedCommand:
    argv: list[str]
    cwd: Path | None = None

    def display(self) -> str:
        command = shlex.join(self.argv)
        if self.cwd is not None:
            return f"(cd {shlex.quote(str(self.cwd))} && {command})"
        return command


class Runner:
    def __init__(self, coin: CoinConfig, settings: Settings, executor: SystemExecutor) -> None:
        self.coin = coin
        self.settings = settings
        self.executor = executor

    def plan_start(self) -> list[PlannedCommand]:
        raise NotImplementedError

    def plan_stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        raise NotImplementedError

    def start(self) -> dict[str, Any]:
        raise NotImplementedError

    def stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        raise NotImplementedError

    def is_running(self, entry: dict[str, Any] | None) -> bool:
        raise NotImplementedError

    def probe(self) -> dict[str, Any] | None:
        return None

    def ensure_log_follower(self, entry: dict[str, Any] | None) -> dict[str, Any]:
        return {}

    def cleanup(self, entry: dict[str, Any] | None) -> None:
        return None

    def process_info(self, entry: dict[str, Any] | None) -> tuple[int | None, float | None]:
        if not entry:
            return None, None
        pid = entry.get("pid")
        started = entry.get("started_at")
        pid_value = None
        if pid is not None:
            try:
                pid_value = int(pid)
            except (TypeError, ValueError):
                pid_value = None
        started_value = float(started) if isinstance(started, (int, float)) else None
        return pid_value, started_value

    @property
    def log_path(self) -> Path:
        return self.settings.log_dir / f"{self.coin.id}.log"


class PearlRunner(Runner):
    settle_s = 0.15

    def _binary(self) -> Path:
        try:
            binary = self.settings.path("srbminer")
        except ConfigError as exc:
            raise RunnerError(str(exc)) from exc
        if dependencies.is_windows() and binary.suffix.lower() != ".exe" and not binary.is_file():
            return binary.with_name(binary.name + ".exe")
        return binary

    def _wallet(self) -> str:
        return self.coin.wallet.strip() or "<ADDRESS>"

    def _worker(self) -> str:
        return self.settings.worker_name.strip() or "<WORKER>"

    @property
    def console_log_path(self) -> Path:
        return self.settings.log_dir / f"{self.coin.id}.console.log"

    def build_argv(self) -> list[str]:
        binary = self._binary()
        return [
            str(binary),
            "--disable-cpu",
            "--algorithm",
            str(self.coin.option("algorithm")),
            "--pool",
            str(self.coin.option("pool")),
            "--wallet",
            f"{self._wallet()}.{self._worker()}",
            "--log-file",
            str(self.log_path),
        ]

    def plan_start(self) -> list[PlannedCommand]:
        binary = self._binary()
        return [PlannedCommand(self.build_argv(), cwd=binary.parent)]

    def plan_stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        if entry and entry.get("pid"):
            return [PlannedCommand(["kill", "-TERM", str(entry["pid"])])]
        return []

    def start(self) -> dict[str, Any]:
        if not self.coin.wallet:
            raise RunnerError(
                f"{self.coin.name} wallet is not set. Add your public wallet address in Wallet settings."
            )
        binary = self._binary()
        if not binary.is_file():
            raise RunnerError(f"SRBMiner binary not found: {binary}")
        if not os.access(binary, os.X_OK):
            raise RunnerError(f"SRBMiner binary is not executable: {binary}")
        argv = self.build_argv()
        console_log = self.console_log_path
        try:
            console_log.parent.mkdir(parents=True, exist_ok=True)
            pid = self.executor.spawn(argv, cwd=binary.parent, log_path=console_log)
        except (ExecutorError, OSError) as exc:
            raise RunnerError(str(exc)) from exc
        if self.settle_s > 0:
            time.sleep(self.settle_s)
        if not self.executor.alive(pid):
            tail = read_tail(self.log_path) or read_tail(console_log)
            detail = f": {tail}" if tail else ""
            raise RunnerError(f"Pearl miner exited right after start{detail}")
        ticks = self.executor.start_ticks(pid)
        return {
            "runner": "srbminer",
            "pid": pid,
            "pgid": pid,
            "start_ticks": ticks,
            "started_at": time.time(),
            "command": argv,
        }

    def stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        commands = self.plan_stop(entry)
        if not self.is_running(entry):
            return commands
        assert entry is not None
        pid = int(entry["pid"])
        try:
            stopped = self.executor.terminate(
                pid,
                timeout=float(self.settings.stop_timeout_s),
                start_ticks=entry.get("start_ticks"),
            )
        except ExecutorError as exc:
            raise RunnerError(str(exc)) from exc
        if not stopped:
            raise RunnerError(
                f"Pearl miner (pid {pid}) did not stop within {self.settings.stop_timeout_s}s."
            )
        return commands

    def is_running(self, entry: dict[str, Any] | None) -> bool:
        if not entry:
            return False
        pid = entry.get("pid")
        if not pid:
            return False
        try:
            return bool(self.executor.alive(int(pid), entry.get("start_ticks")))
        except (TypeError, ValueError):
            return False


class DendraRunner(Runner):
    start_confirm_timeout_s = 15.0
    poll_interval_s = 0.5

    def _kit_dir(self) -> Path:
        try:
            return self.settings.path("dendra_kit")
        except ConfigError as exc:
            raise RunnerError(str(exc)) from exc

    def _install_script(self) -> Path:
        return self._kit_dir() / str(self.coin.option("install_script"))

    def _compose_cwd(self) -> Path:
        return self._install_script().parent

    def _wallet(self) -> str:
        return self.coin.wallet.strip() or "<ADDRESS>"

    def _project(self) -> str:
        return str(self.coin.option("project"))

    def _docker(self) -> str:
        if dependencies.is_windows():
            return dependencies.find_docker() or "docker"
        return "docker"

    def _bash(self) -> str:
        if dependencies.is_windows():
            bash = dependencies.find_bash()
            if not bash:
                raise RunnerError(
                    "Bash (Git for Windows) is required for Dendra but was not found."
                )
            return bash
        return "bash"

    def _compose_argv(self, *args: str) -> list[str]:
        return [self._docker(), "compose", "-p", self._project(), *args]

    def install_argv(self, apply: bool = True) -> list[str]:
        argv = [
            self._bash(),
            str(self.coin.option("install_script")),
            "--network",
            str(self.coin.option("network")),
            "--model",
            str(self.coin.option("model")),
            "--judge",
            str(self.coin.option("judge")),
            "--wallet",
            self._wallet(),
            "--no-auto-stake",
        ]
        if apply:
            argv.append("--yes")
        return argv

    def compose_stop_argv(self) -> list[str]:
        return self._compose_argv("stop")

    def compose_ps_argv(self) -> list[str]:
        return self._compose_argv("ps", "--status", "running", "--quiet", "miner")

    def compose_status_argv(self) -> list[str]:
        return self._compose_argv("exec", "-T", "miner", "dendra-miner", "status", "--json")

    def log_follower_command(self) -> list[str]:
        if getattr(sys, "frozen", False):
            base = [sys.executable, "--dendra-log-follower"]
        else:
            base = [sys.executable, str(Path(__file__).resolve().with_name("dendra_logs.py"))]
        return [
            *base,
            "--log-path",
            str(self.log_path),
            "--project",
            self._project(),
            "--cwd",
            str(self._compose_cwd()),
        ]

    def _run(self, argv: list[str], cwd: Path | None, timeout: float | None):
        try:
            return self.executor.run(argv, cwd=cwd, timeout=timeout)
        except ExecutorError as exc:
            raise RunnerError(str(exc)) from exc

    def _append_log(self, text: str) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8", errors="replace") as handle:
                handle.write(text)
                if not text.endswith("\n"):
                    handle.write("\n")
        except OSError:
            pass

    def _start_log_follower(self) -> dict[str, Any]:
        argv = self.log_follower_command()
        try:
            pid = self.executor.spawn(argv, cwd=self._compose_cwd())
            ticks = self.executor.start_ticks(pid)
        except (ExecutorError, OSError) as exc:
            self._append_log(f"[minerhub] warning: Dendra live log stream failed to start: {exc}")
            return {}
        return {"log_follower_pid": pid, "log_follower_start_ticks": ticks}

    def _stop_log_follower(self, entry: dict[str, Any] | None) -> None:
        if not entry:
            return
        pid = entry.get("log_follower_pid")
        if not pid:
            return
        try:
            self.executor.terminate(
                int(pid),
                timeout=float(self.settings.stop_timeout_s),
                start_ticks=entry.get("log_follower_start_ticks"),
            )
        except (ExecutorError, TypeError, ValueError):
            pass

    def ensure_log_follower(self, entry: dict[str, Any] | None) -> dict[str, Any]:
        if not entry:
            return {}
        pid = entry.get("log_follower_pid")
        if pid:
            try:
                if self.executor.alive(int(pid), entry.get("log_follower_start_ticks")):
                    return {}
            except (TypeError, ValueError):
                pass
        return self._start_log_follower()

    def cleanup(self, entry: dict[str, Any] | None) -> None:
        self._stop_log_follower(entry)

    def plan_start(self) -> list[PlannedCommand]:
        return [PlannedCommand(self.install_argv(True), cwd=self._kit_dir())]

    def plan_stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        cwd = self._compose_cwd()
        return [
            PlannedCommand(self.compose_stop_argv(), cwd=cwd),
            PlannedCommand(self.compose_ps_argv(), cwd=cwd),
        ]

    def start(self) -> dict[str, Any]:
        wallet = self.coin.wallet.strip()
        if not wallet or wallet.lower() == "new":
            raise RunnerError(
                "Dendra wallet is not set. MinerHub requires an existing dendra1... wallet address "
                "and never creates wallets or handles seed phrases."
            )
        kit_dir = self._kit_dir()
        if not kit_dir.is_dir():
            raise RunnerError(f"Dendra kit directory not found: {kit_dir}")
        script = self._install_script()
        if not script.is_file():
            raise RunnerError(f"Dendra install script not found: {script}")
        argv = self.install_argv(True)
        self._append_log(f"[minerhub] starting Dendra: {shlex.join(argv)}")
        result = self._run(argv, kit_dir, timeout=None)
        if result.output:
            self._append_log(result.output)
        if result.returncode != 0:
            tail = result.tail()
            detail = f": {tail}" if tail else ""
            if "sudo" in tail.lower() and ("terminal" in tail.lower() or "password" in tail.lower()):
                script = shlex.join(argv[:-1])
                raise RunnerError(
                    "Dendra first-time setup needs sudo to protect its keyring files, and MinerHub runs "
                    "the installer without a terminal. Run this once in a terminal, then click Start again: "
                    f"(cd {shlex.quote(str(kit_dir))} && {script} --yes). Nothing was started."
                )
            raise RunnerError(f"Dendra installer failed (exit {result.returncode}){detail}")
        deadline = time.monotonic() + self.start_confirm_timeout_s
        while not self.is_running(None):
            if time.monotonic() >= deadline:
                raise RunnerError(
                    "Dendra installer finished but the miner container is not confirmed running."
                )
            time.sleep(min(self.poll_interval_s, max(0.01, deadline - time.monotonic())))
        entry = {
            "runner": "dendra",
            "mode": "docker",
            "started_at": time.time(),
            "command": argv,
        }
        entry.update(self._start_log_follower())
        return entry

    def stop(self, entry: dict[str, Any] | None) -> list[PlannedCommand]:
        if not self.is_running(entry):
            self._stop_log_follower(entry)
            return []
        argv = self.compose_stop_argv()
        self._append_log(f"[minerhub] stopping Dendra: {shlex.join(argv)}")
        result = self._run(argv, self._compose_cwd(), timeout=120)
        if result.output:
            self._append_log(result.output)
        if result.returncode != 0:
            tail = result.tail()
            detail = f": {tail}" if tail else ""
            raise RunnerError(f"docker compose stop failed (exit {result.returncode}){detail}")
        if self.is_running(entry):
            raise RunnerError("Dendra containers are still running after docker compose stop.")
        self._stop_log_follower(entry)
        return self.plan_stop(entry)

    def is_running(self, entry: dict[str, Any] | None) -> bool:
        result = self._run(self.compose_ps_argv(), self._compose_cwd(), timeout=30)
        if result.returncode != 0:
            tail = result.tail()
            detail = f": {tail}" if tail else ""
            raise RunnerError(f"cannot confirm Dendra container state{detail}")
        container_ids = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        self._last_container_id = container_ids[0] if container_ids else None
        return bool(container_ids)

    def _miner_container_id(self) -> str | None:
        cached = getattr(self, "_last_container_id", None)
        if cached:
            return cached
        result = self._run(self.compose_ps_argv(), self._compose_cwd(), timeout=15)
        if result.returncode != 0:
            return None
        for line in result.stdout.splitlines():
            if line.strip():
                return line.strip()
        return None

    def process_info(self, entry: dict[str, Any] | None) -> tuple[int | None, float | None]:
        fallback = super().process_info(entry)
        try:
            container_id = self._miner_container_id()
            if not container_id:
                return fallback
            result = self._run(
                [
                    self._docker(),
                    "inspect",
                    "--format",
                    "{{.State.Pid}}|{{.State.StartedAt}}",
                    container_id,
                ],
                self._compose_cwd(),
                timeout=15,
            )
            if result.returncode != 0:
                return fallback
            line = next((item.strip() for item in result.stdout.splitlines() if item.strip()), "")
            pid_text, separator, started_text = line.partition("|")
            pid = int(pid_text)
            if pid <= 1:
                return fallback
            started = _parse_rfc3339(started_text) if separator else None
            return pid, started
        except (RunnerError, ValueError):
            return fallback

    def probe(self) -> dict[str, Any] | None:
        try:
            result = self._run(self.compose_status_argv(), self._compose_cwd(), timeout=15)
        except RunnerError as exc:
            return {"error": str(exc)}
        if result.returncode != 0:
            tail = result.tail()
            return {"error": tail or f"status exited {result.returncode}"}
        text = result.stdout.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}
        if isinstance(parsed, dict):
            return parsed
        return {"raw": parsed}


def build_runner(coin: CoinConfig, settings: Settings, executor: SystemExecutor) -> Runner:
    if coin.runner == "srbminer":
        return PearlRunner(coin, settings, executor)
    if coin.runner == "dendra":
        return DendraRunner(coin, settings, executor)
    raise RunnerError(f"unknown runner: {coin.runner}")
