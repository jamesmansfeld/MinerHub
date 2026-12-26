from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from .config import ConfigError
from .defaults import ensure_fresh_config
from .manager import ActionResult, CoinStatus, ManagerError, MiningManager
from .state import StateError


def default_config_dir() -> Path:
    env = os.environ.get("MINERHUB_CONFIG_DIR")
    if env:
        return Path(env).expanduser()
    if getattr(sys, "frozen", False):
        appdata = os.environ.get("APPDATA") if os.name == "nt" else None
        if appdata:
            return Path(appdata) / "MinerHub"
        return Path.home() / ".config" / "minerhub"
    cwd_config = Path.cwd() / "config"
    if cwd_config.is_dir():
        return cwd_config
    return Path(__file__).resolve().parent.parent / "config"


def format_uptime(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _print_action(result: ActionResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return
    for message in result.messages:
        print(message)
    for command in result.commands:
        print(f"  $ {command.display()}")


def _status_line(status: CoinStatus) -> str:
    marker = "*" if status.active else " "
    flags = ""
    if not status.enabled:
        flags = " (disabled)"
    if status.running:
        parts = ["running"]
        if status.pid:
            parts.append(f"pid {status.pid}")
        parts.append(f"uptime {format_uptime(status.uptime_s)}")
        detail = " ".join(parts)
    elif status.error:
        detail = f"unknown ({status.error})"
    else:
        detail = "stopped"
    line = f"  {marker} {status.id:<8} {status.name} ({status.ticker})  {detail}{flags}"
    if status.detail and "error" in status.detail:
        line += f"  [status probe: {status.detail['error']}]"
    return line


def _print_status(report, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return
    print(f"MinerHub  dry-run: {'on' if report.dry_run else 'off'}")
    print(f"Active coin: {report.active_coin or 'none'}")
    for status in report.coins:
        print(_status_line(status))
    for warning in report.warnings:
        print(f"warning: {warning}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="minerhub", description="MinerHub GPU mining manager")
    parser.add_argument(
        "--config-dir",
        default=None,
        help="directory containing settings.yaml and coins/ (default: ./config)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    status = subparsers.add_parser("status", help="show coin and GPU state")
    status.add_argument("--json", action="store_true", help="print JSON")
    status.add_argument("--dry-run", action="store_true", help="force dry-run mode")
    status.add_argument("--live", action="store_true", help="override dry_run setting")

    for name, help_text in (
        ("start", "start a coin"),
        ("stop", "stop a coin"),
        ("switch", "stop the current coin then start another"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("coin", help="coin id from config/coins")
        sub.add_argument("--json", action="store_true", help="print JSON")
        sub.add_argument("--dry-run", action="store_true", help="force dry-run mode")
        sub.add_argument("--live", action="store_true", help="override dry_run setting")

    coins = subparsers.add_parser("coins", help="list configured coins")
    coins.add_argument("--json", action="store_true", help="print JSON")
    return parser


def _dry_override(args: argparse.Namespace) -> bool | None:
    if getattr(args, "dry_run", False) and getattr(args, "live", False):
        raise ConfigError("choose either --dry-run or --live, not both")
    if getattr(args, "dry_run", False):
        return True
    if getattr(args, "live", False):
        return False
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config_dir = Path(args.config_dir).expanduser() if args.config_dir else default_config_dir()
        if not (config_dir / "settings.yaml").exists() or not (config_dir / "coins").is_dir():
            ensure_fresh_config(config_dir)
        manager = MiningManager.from_config_dir(config_dir)
        dry_override = _dry_override(args)

        if args.command == "coins":
            rows = []
            for coin in manager.coins.values():
                rows.append(
                    {
                        "id": coin.id,
                        "name": coin.name,
                        "ticker": coin.ticker,
                        "runner": coin.runner,
                        "enabled": coin.enabled,
                        "wallet_set": bool(coin.wallet),
                        "wallet": coin.wallet,
                    }
                )
            if args.json:
                print(json.dumps(rows, indent=2))
            else:
                for row in rows:
                    state = "enabled" if row["enabled"] else "disabled"
                    wallet = row["wallet"] or "(wallet not set)"
                    print(f"{row['id']:<8} {row['name']} ({row['ticker']})  {row['runner']}  {state}  {wallet}")
            return 0

        if args.command == "status":
            report = manager.status()
            if dry_override is not None:
                report.dry_run = dry_override
            _print_status(report, args.json)
            return 0

        if args.command == "start":
            result = manager.start(args.coin, dry_run=dry_override)
        elif args.command == "stop":
            result = manager.stop(args.coin, dry_run=dry_override)
        elif args.command == "switch":
            result = manager.switch(args.coin, dry_run=dry_override)
        else:
            parser.error(f"unknown command {args.command}")
        _print_action(result, args.json)
        return 0 if result.ok else 1
    except (ConfigError, ManagerError, StateError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
