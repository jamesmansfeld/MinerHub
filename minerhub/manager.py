from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from . import dependencies
from .config import CoinConfig, Settings, load_all
from .executor import SystemExecutor
from .runners import DendraRunner, PearlRunner, PlannedCommand, Runner, RunnerError, build_runner
from .state import FileLock, StateError, load_state, save_state


class ManagerError(Exception):
    pass


def _extract_miner_id(detail: dict[str, Any] | None) -> str | None:
    if not isinstance(detail, dict):
        return None
    blocks = detail.get("blocks") if isinstance(detail.get("blocks"), dict) else detail
    if not isinstance(blocks, dict):
        return None
    identity = blocks.get("identity")
    if isinstance(identity, dict):
        value = identity.get("id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    for key in ("miner_id", "minerId"):
        value = detail.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


@dataclass
class ActionResult:
    ok: bool
    action: str
    coin: str | None
    dry_run: bool
    messages: list[str] = field(default_factory=list)
    commands: list[PlannedCommand] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "coin": self.coin,
            "dry_run": self.dry_run,
            "messages": list(self.messages),
            "commands": [
                {
                    "command": command.display(),
                    "argv": list(command.argv),
                    "cwd": str(command.cwd) if command.cwd is not None else None,
                }
                for command in self.commands
            ],
        }


@dataclass
class CoinStatus:
    id: str
    name: str
    ticker: str
    runner: str
    enabled: bool
    running: bool
    recorded: bool
    active: bool
    pid: int | None = None
    started_at: float | None = None
    uptime_s: float | None = None
    miner_id: str | None = None
    error: str | None = None
    detail: dict[str, Any] | None = None

    @property
    def state(self) -> str:
        if self.running:
            return "running"
        if self.error:
            return "unknown"
        return "stopped"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "ticker": self.ticker,
            "runner": self.runner,
            "enabled": self.enabled,
            "state": self.state,
            "running": self.running,
            "recorded": self.recorded,
            "active": self.active,
            "pid": self.pid,
            "started_at": self.started_at,
            "uptime_s": self.uptime_s,
            "miner_id": self.miner_id,
            "error": self.error,
            "detail": self.detail,
        }


@dataclass
class StatusReport:
    dry_run: bool
    active_coin: str | None
    coins: list[CoinStatus]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "active_coin": self.active_coin,
            "coins": [coin.to_dict() for coin in self.coins],
            "warnings": list(self.warnings),
        }


class MiningManager:
    def __init__(
        self,
        settings: Settings,
        coins: dict[str, CoinConfig],
        executor: SystemExecutor | None = None,
    ) -> None:
        self.settings = settings
        self.coins = coins
        self.executor = executor or SystemExecutor()
        self.runners: dict[str, Runner] = {
            coin_id: build_runner(coin, settings, self.executor)
            for coin_id, coin in coins.items()
        }

    @classmethod
    def from_config_dir(
        cls, config_dir: Path, executor: SystemExecutor | None = None
    ) -> "MiningManager":
        settings, coins = load_all(config_dir)
        return cls(settings, coins, executor)

    def _load_state(self) -> dict[str, Any]:
        try:
            return load_state(self.settings.state_file)
        except StateError as exc:
            raise ManagerError(str(exc)) from exc

    def _save_state(self, state: dict[str, Any]) -> None:
        try:
            save_state(self.settings.state_file, state)
        except StateError as exc:
            raise ManagerError(str(exc)) from exc

    @contextmanager
    def _locked(self) -> Iterator[None]:
        try:
            with FileLock(self.settings.lock_file):
                yield
        except StateError as exc:
            raise ManagerError(str(exc)) from exc

    def _require_coin(self, coin_id: str) -> CoinConfig:
        coin = self.coins.get(coin_id)
        if coin is None:
            known = ", ".join(sorted(self.coins)) or "(none)"
            raise ManagerError(f"unknown coin: {coin_id}. Configured coins: {known}")
        return coin

    def _require_enabled(self, coin_id: str) -> CoinConfig:
        coin = self._require_coin(coin_id)
        if not coin.enabled:
            raise ManagerError(f"coin {coin_id} is disabled in its config")
        return coin

    def _clean_state(self, state: dict[str, Any], running: list[str]) -> None:
        coins = state["coins"]
        for coin_id in list(coins):
            if coin_id not in self.coins or coin_id not in running:
                del coins[coin_id]
        active = state.get("active_coin")
        if active not in running:
            state["active_coin"] = running[0] if len(running) == 1 else None

    def _live_running(self, state: dict[str, Any]) -> list[str]:
        running: list[str] = []
        problems: list[str] = []
        for coin_id, runner in self.runners.items():
            entry = state["coins"].get(coin_id)
            try:
                if runner.is_running(entry):
                    running.append(coin_id)
            except RunnerError as exc:
                problems.append(f"{coin_id}: {exc}")
        if problems:
            raise ManagerError("Cannot confirm miner state: " + "; ".join(problems))
        return running

    def _recorded_running(self, state: dict[str, Any]) -> list[str]:
        running: list[str] = []
        for coin_id, runner in self.runners.items():
            entry = state["coins"].get(coin_id)
            if isinstance(runner, PearlRunner):
                if entry and runner.is_running(entry):
                    running.append(coin_id)
            elif isinstance(runner, DendraRunner):
                if entry:
                    running.append(coin_id)
        active = state.get("active_coin")
        if active in self.coins and active not in running:
            running.append(active)
        return running

    def _plan_start(self, runner: Runner) -> list[PlannedCommand]:
        try:
            return runner.plan_start()
        except RunnerError as exc:
            raise ManagerError(str(exc)) from exc

    def _coin_status(
        self,
        coin: CoinConfig,
        entry: dict[str, Any] | None,
        state: dict[str, Any],
    ) -> CoinStatus:
        runner = self.runners[coin.id]
        running = False
        error = None
        detail = None
        try:
            running = runner.is_running(entry)
            if running and isinstance(runner, DendraRunner):
                detail = runner.probe()
        except RunnerError as exc:
            error = str(exc)
        pid = None
        started = None
        uptime = None
        if running:
            try:
                pid, started = runner.process_info(entry)
            except RunnerError:
                pid, started = None, None
            if started is None and entry and isinstance(entry.get("started_at"), (int, float)):
                started = float(entry["started_at"])
            if started is not None:
                uptime = max(0.0, time.time() - float(started))
        miner_id = _extract_miner_id(detail) if running and isinstance(detail, dict) else None
        return CoinStatus(
            id=coin.id,
            name=coin.name,
            ticker=coin.ticker,
            runner=coin.runner,
            enabled=coin.enabled,
            running=running,
            recorded=entry is not None,
            active=state.get("active_coin") == coin.id,
            pid=pid,
            started_at=started,
            uptime_s=uptime,
            miner_id=miner_id,
            error=error,
            detail=detail,
        )

    def status(self) -> StatusReport:
        state = self._load_state()
        coins: list[CoinStatus] = []
        running: list[str] = []
        follow_needed: list[str] = []
        for coin_id, coin in self.coins.items():
            entry = state["coins"].get(coin_id)
            status = self._coin_status(coin, entry, state)
            coins.append(status)
            if status.running:
                running.append(coin_id)
                if isinstance(self.runners[coin_id], DendraRunner) and isinstance(entry, dict):
                    follow_needed.append(coin_id)
        if follow_needed:
            try:
                with self._locked():
                    fresh = self._load_state()
                    changed = False
                    for coin_id in follow_needed:
                        entry = fresh["coins"].get(coin_id)
                        if not isinstance(entry, dict):
                            continue
                        updates = self.runners[coin_id].ensure_log_follower(entry)
                        if updates:
                            entry.update(updates)
                            changed = True
                    if changed:
                        self._save_state(fresh)
            except ManagerError:
                pass
        warnings: list[str] = []
        if len(running) > 1:
            warnings.append(
                "More than one coin reports running (" + ", ".join(running) + "); only one coin may use the GPU."
            )
        active = state.get("active_coin")
        if active is not None and active not in self.coins:
            warnings.append(f"State file names unknown active coin {active!r}.")
            active = None
        if active is None and len(running) == 1:
            active = running[0]
        return StatusReport(
            dry_run=self.settings.dry_run,
            active_coin=active,
            coins=coins,
            warnings=warnings,
        )

    def start(self, coin_id: str, dry_run: bool | None = None) -> ActionResult:
        coin = self._require_coin(coin_id)
        if not coin.enabled:
            raise ManagerError(f"coin {coin_id} is disabled in its config")
        effective_dry_run = self.settings.dry_run if dry_run is None else dry_run
        if effective_dry_run:
            return self._dry_run_start(coin)
        return self._real_start(coin)

    def stop(self, coin_id: str, dry_run: bool | None = None) -> ActionResult:
        coin = self._require_coin(coin_id)
        effective_dry_run = self.settings.dry_run if dry_run is None else dry_run
        if effective_dry_run:
            return self._dry_run_stop(coin)
        return self._real_stop(coin)

    def switch(self, coin_id: str, dry_run: bool | None = None) -> ActionResult:
        coin = self._require_coin(coin_id)
        if not coin.enabled:
            raise ManagerError(f"coin {coin_id} is disabled in its config")
        effective_dry_run = self.settings.dry_run if dry_run is None else dry_run
        if effective_dry_run:
            return self._dry_run_switch(coin)
        return self._real_switch(coin)

    def _dry_run_start(self, coin: CoinConfig) -> ActionResult:
        state = self._load_state()
        recorded = self._recorded_running(state)
        others = [cid for cid in recorded if cid != coin.id]
        if others:
            return ActionResult(
                False,
                "start",
                coin.id,
                True,
                [
                    f"DRY RUN: {coin.name} cannot be started while {', '.join(others)} is recorded as running. "
                    f"Stop it first or use switch {coin.id}."
                ],
            )
        if coin.id in recorded:
            return ActionResult(True, "start", coin.id, True, [f"DRY RUN: {coin.name} is already running."])
        try:
            commands = self._plan_start(self.runners[coin.id])
        except ManagerError as exc:
            return ActionResult(False, "start", coin.id, True, [str(exc)])
        return ActionResult(
            True,
            "start",
            coin.id,
            True,
            [f"DRY RUN: would start {coin.name}. No process or container was changed."],
            commands,
        )

    def _dry_run_stop(self, coin: CoinConfig) -> ActionResult:
        state = self._load_state()
        entry = state["coins"].get(coin.id)
        recorded = self._recorded_running(state)
        commands = self.runners[coin.id].plan_stop(entry)
        if coin.id in recorded:
            messages = [
                f"DRY RUN: would stop {coin.name} and confirm it is stopped. "
                "No process or container was changed."
            ]
        elif commands:
            messages = [
                f"DRY RUN: {coin.name} is not recorded as running; stop would still confirm it is stopped. "
                "No process or container was changed."
            ]
        else:
            messages = [f"DRY RUN: {coin.name} is not recorded as running; nothing to stop."]
        return ActionResult(True, "stop", coin.id, True, messages, commands)

    def _dry_run_switch(self, coin: CoinConfig) -> ActionResult:
        state = self._load_state()
        recorded = self._recorded_running(state)
        others = [cid for cid in recorded if cid != coin.id]
        commands: list[PlannedCommand] = []
        messages = [
            "DRY RUN: would stop the current coin, confirm it is stopped, then start the target. "
            "No process or container was changed."
        ]
        for coin_id in others:
            commands.extend(self.runners[coin_id].plan_stop(state["coins"].get(coin_id)))
            messages.append(f"Would stop {self.coins[coin_id].name} and confirm it is stopped")
        if coin.id in recorded:
            messages.append(f"{coin.name} is already recorded as running")
            return ActionResult(True, "switch", coin.id, True, messages, commands)
        try:
            commands.extend(self._plan_start(self.runners[coin.id]))
        except ManagerError as exc:
            return ActionResult(False, "switch", coin.id, True, [str(exc)], commands)
        messages.append(f"Would start {coin.name}")
        return ActionResult(True, "switch", coin.id, True, messages, commands)

    def _dependency_log(self, coin_id: str):
        path = self.settings.log_dir / f"{coin_id}.log"

        def write(message: str) -> None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8", errors="replace") as handle:
                    handle.write(f"[minerhub] {message}\n")
            except OSError:
                pass

        return write

    def _real_start(self, coin: CoinConfig) -> ActionResult:
        with self._locked():
            state = self._load_state()
            try:
                running = self._live_running(state)
            except ManagerError as exc:
                return ActionResult(False, "start", coin.id, False, [str(exc)])
            self._clean_state(state, running)
            if len(running) > 1:
                self._save_state(state)
                return ActionResult(
                    False,
                    "start",
                    coin.id,
                    False,
                    ["More than one coin reports running (" + ", ".join(running) + "). Stop all coins first."],
                )
            if coin.id in running:
                entry = state["coins"].get(coin.id)
                if isinstance(entry, dict):
                    updates = self.runners[coin.id].ensure_log_follower(entry)
                    if updates:
                        entry.update(updates)
                state["active_coin"] = coin.id
                self._save_state(state)
                return ActionResult(True, "start", coin.id, False, [f"{coin.name} is already running."])
            if running:
                self._save_state(state)
                other = running[0]
                return ActionResult(
                    False,
                    "start",
                    coin.id,
                    False,
                    [
                        f"Cannot start {coin.name}: {self.coins[other].name} is running on the GPU. "
                        f"Stop {other} first or use switch {coin.id}."
                    ],
                )
            self._save_state(state)
            runner = self.runners[coin.id]
            try:
                dependencies.ensure_coin_dependencies(
                    coin,
                    self.settings,
                    log=self._dependency_log(coin.id),
                )
            except dependencies.DependencyError as exc:
                return ActionResult(False, "start", coin.id, False, [str(exc)])
            try:
                entry = runner.start()
            except RunnerError as exc:
                return ActionResult(False, "start", coin.id, False, [str(exc)])
            state["coins"][coin.id] = entry
            state["active_coin"] = coin.id
            self._save_state(state)
            try:
                confirmed = runner.is_running(entry)
            except RunnerError as exc:
                return ActionResult(
                    False,
                    "start",
                    coin.id,
                    False,
                    [
                        f"{coin.name} started but running state could not be confirmed: {exc}. "
                        f"Run stop {coin.id} or switch to clean up."
                    ],
                )
            if not confirmed:
                return ActionResult(
                    False,
                    "start",
                    coin.id,
                    False,
                    [
                        f"{coin.name} did not stay running. Check the log at {runner.log_path}."
                    ],
                )
            commands: list[PlannedCommand] = []
            try:
                commands = runner.plan_start()
            except RunnerError:
                pass
            return ActionResult(
                True,
                "start",
                coin.id,
                False,
                [f"Started {coin.name}. Log: {runner.log_path}"],
                commands,
            )

    def _real_stop(self, coin: CoinConfig) -> ActionResult:
        with self._locked():
            state = self._load_state()
            entry = state["coins"].get(coin.id)
            runner = self.runners[coin.id]
            try:
                running = runner.is_running(entry)
            except RunnerError as exc:
                return ActionResult(
                    False, "stop", coin.id, False, [f"Cannot confirm {coin.name} state: {exc}"]
                )
            if not running:
                runner.cleanup(entry)
                state["coins"].pop(coin.id, None)
                if state.get("active_coin") == coin.id:
                    state["active_coin"] = None
                self._save_state(state)
                return ActionResult(True, "stop", coin.id, False, [f"{coin.name} is already stopped."])
            try:
                commands = runner.stop(entry)
            except RunnerError as exc:
                return ActionResult(False, "stop", coin.id, False, [str(exc)])
            try:
                still_running = runner.is_running(entry)
            except RunnerError as exc:
                return ActionResult(
                    False,
                    "stop",
                    coin.id,
                    False,
                    [f"Stop command ran but {coin.name} state could not be confirmed: {exc}"],
                    commands,
                )
            if still_running:
                return ActionResult(
                    False,
                    "stop",
                    coin.id,
                    False,
                    [f"{coin.name} is still running after the stop command."],
                    commands,
                )
            state["coins"].pop(coin.id, None)
            if state.get("active_coin") == coin.id:
                state["active_coin"] = None
            self._save_state(state)
            return ActionResult(True, "stop", coin.id, False, [f"Stopped {coin.name}."], commands)

    def _real_switch(self, coin: CoinConfig) -> ActionResult:
        with self._locked():
            state = self._load_state()
            try:
                running = self._live_running(state)
            except ManagerError as exc:
                return ActionResult(False, "switch", coin.id, False, [str(exc)])
            self._clean_state(state, running)
            self._save_state(state)
            others = [cid for cid in running if cid != coin.id]
            commands: list[PlannedCommand] = []
            stopped: list[str] = []
            if not others and coin.id in running:
                state["active_coin"] = coin.id
                self._save_state(state)
                return ActionResult(True, "switch", coin.id, False, [f"{coin.name} is already running."])
            for coin_id in others:
                other_runner = self.runners[coin_id]
                other_entry = state["coins"].get(coin_id)
                try:
                    commands.extend(other_runner.stop(other_entry))
                except RunnerError as exc:
                    self._save_state(state)
                    return ActionResult(
                        False,
                        "switch",
                        coin.id,
                        False,
                        [f"Could not stop {self.coins[coin_id].name}; {coin.name} was not started: {exc}"],
                        commands,
                    )
                try:
                    still_running = other_runner.is_running(other_entry)
                except RunnerError as exc:
                    self._save_state(state)
                    return ActionResult(
                        False,
                        "switch",
                        coin.id,
                        False,
                        [
                            f"Could not confirm {self.coins[coin_id].name} stopped; "
                            f"{coin.name} was not started: {exc}"
                        ],
                        commands,
                    )
                if still_running:
                    self._save_state(state)
                    return ActionResult(
                        False,
                        "switch",
                        coin.id,
                        False,
                        [f"{self.coins[coin_id].name} is still running; {coin.name} was not started."],
                        commands,
                    )
                stopped.append(coin_id)
                state["coins"].pop(coin_id, None)
                if state.get("active_coin") == coin_id:
                    state["active_coin"] = None
                self._save_state(state)
            try:
                remaining = self._live_running(state)
            except ManagerError as exc:
                self._save_state(state)
                return ActionResult(
                    False,
                    "switch",
                    coin.id,
                    False,
                    [f"Could not confirm the GPU is free; {coin.name} was not started: {exc}"],
                    commands,
                )
            remaining_others = [cid for cid in remaining if cid != coin.id]
            if remaining_others:
                self._save_state(state)
                return ActionResult(
                    False,
                    "switch",
                    coin.id,
                    False,
                    [
                        f"GPU not confirmed free ({', '.join(remaining_others)} still running); "
                        f"{coin.name} was not started."
                    ],
                    commands,
                )
            messages: list[str] = []
            if stopped:
                messages.append("Stopped and confirmed stopped: " + ", ".join(stopped))
            if coin.id in remaining:
                state["active_coin"] = coin.id
                self._save_state(state)
                messages.append(f"{coin.name} is already running.")
                return ActionResult(True, "switch", coin.id, False, messages, commands)
            state["coins"].pop(coin.id, None)
            state["active_coin"] = None
            self._save_state(state)
            runner = self.runners[coin.id]
            try:
                entry = runner.start()
            except RunnerError as exc:
                return ActionResult(
                    False,
                    "switch",
                    coin.id,
                    False,
                    [*messages, f"{coin.name} was not started: {exc}"],
                    commands,
                )
            state["coins"][coin.id] = entry
            state["active_coin"] = coin.id
            self._save_state(state)
            try:
                confirmed = runner.is_running(entry)
            except RunnerError as exc:
                return ActionResult(
                    False,
                    "switch",
                    coin.id,
                    False,
                    [
                        *messages,
                        f"{coin.name} started but running state could not be confirmed: {exc}. "
                        f"Run stop {coin.id} to clean up.",
                    ],
                    commands,
                )
            if not confirmed:
                return ActionResult(
                    False,
                    "switch",
                    coin.id,
                    False,
                    [*messages, f"{coin.name} did not stay running. Check the log at {runner.log_path}."],
                    commands,
                )
            try:
                commands.extend(runner.plan_start())
            except RunnerError:
                pass
            messages.append(f"Started {coin.name}. Log: {runner.log_path}")
            return ActionResult(True, "switch", coin.id, False, messages, commands)
