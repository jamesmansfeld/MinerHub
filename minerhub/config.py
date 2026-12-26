from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    pass


COIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
RUNNER_REQUIRED_OPTIONS = {
    "srbminer": ("algorithm", "pool"),
    "dendra": ("network", "model", "judge", "project", "install_script"),
}
BASE_COIN_KEYS = {"id", "name", "ticker", "runner", "enabled", "wallet"}
SETTINGS_KEYS = (
    "dry_run",
    "worker_name",
    "temp_limit_c",
    "autostart",
    "stop_timeout_s",
    "miner_paths",
    "state_dir",
)


@dataclass(frozen=True)
class Settings:
    dry_run: bool = True
    worker_name: str = "rig"
    temp_limit_c: int = 80
    autostart: bool = False
    stop_timeout_s: int = 15
    miner_paths: dict[str, str] = field(default_factory=dict)
    state_dir: str = ""
    config_dir: Path = field(default_factory=lambda: Path("config"))

    def path(self, key: str) -> Path:
        raw = self.miner_paths.get(key)
        if not raw:
            raise ConfigError(f"settings.miner_paths.{key} is not set")
        path = Path(os.path.expandvars(str(raw))).expanduser()
        if not path.is_absolute():
            path = (self.config_dir / path).resolve()
        return path

    @property
    def resolved_state_dir(self) -> Path:
        if self.state_dir:
            path = Path(os.path.expandvars(self.state_dir)).expanduser()
            if not path.is_absolute():
                path = (self.config_dir / path).resolve()
            return path
        return (self.config_dir.parent / "state").resolve()

    @property
    def log_dir(self) -> Path:
        return self.resolved_state_dir / "logs"

    @property
    def state_file(self) -> Path:
        return self.resolved_state_dir / "state.json"

    @property
    def lock_file(self) -> Path:
        return self.resolved_state_dir / "minerhub.lock"


@dataclass(frozen=True)
class CoinConfig:
    id: str
    name: str
    ticker: str
    runner: str
    enabled: bool = True
    wallet: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    def option(self, key: str) -> Any:
        if key not in self.options:
            raise ConfigError(f"coin {self.id}: missing option {key}")
        return self.options[key]

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "ticker": self.ticker,
            "runner": self.runner,
            "enabled": self.enabled,
            "wallet": self.wallet,
        }
        data.update(self.options)
        return data


def _read_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    return data


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(data, sort_keys=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise ConfigError(f"cannot write {path}: {exc}") from exc


def _parse_settings(data: Any, config_dir: Path, label: str) -> Settings:
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{label}: expected a mapping")
    unknown = set(data) - set(SETTINGS_KEYS)
    if unknown:
        raise ConfigError(f"{label}: unknown settings: {', '.join(sorted(unknown))}")

    dry_run = data.get("dry_run", True)
    autostart = data.get("autostart", False)
    if not isinstance(dry_run, bool):
        raise ConfigError(f"{label}: dry_run must be true or false")
    if not isinstance(autostart, bool):
        raise ConfigError(f"{label}: autostart must be true or false")

    worker_name = data.get("worker_name", "rig")
    if not isinstance(worker_name, str):
        raise ConfigError(f"{label}: worker_name must be a string")

    temp_limit_c = data.get("temp_limit_c", 80)
    if isinstance(temp_limit_c, bool) or not isinstance(temp_limit_c, (int, float)):
        raise ConfigError(f"{label}: temp_limit_c must be a number")
    if not 0 < float(temp_limit_c) <= 120:
        raise ConfigError(f"{label}: temp_limit_c must be between 1 and 120")
    temp_limit_c = int(temp_limit_c)

    stop_timeout_s = data.get("stop_timeout_s", 15)
    if isinstance(stop_timeout_s, bool) or not isinstance(stop_timeout_s, (int, float)):
        raise ConfigError(f"{label}: stop_timeout_s must be a number")
    if float(stop_timeout_s) <= 0:
        raise ConfigError(f"{label}: stop_timeout_s must be greater than 0")
    stop_timeout_s = int(stop_timeout_s)

    miner_paths = data.get("miner_paths", {})
    if not isinstance(miner_paths, dict):
        raise ConfigError(f"{label}: miner_paths must be a mapping")
    parsed_paths: dict[str, str] = {}
    for key, value in miner_paths.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ConfigError(f"{label}: miner_paths entries must be strings")
        parsed_paths[key] = value

    state_dir = data.get("state_dir", "")
    if not isinstance(state_dir, str):
        raise ConfigError(f"{label}: state_dir must be a string")

    return Settings(
        dry_run=dry_run,
        worker_name=worker_name,
        temp_limit_c=temp_limit_c,
        autostart=autostart,
        stop_timeout_s=stop_timeout_s,
        miner_paths=parsed_paths,
        state_dir=state_dir,
        config_dir=config_dir,
    )


def load_settings(config_dir: Path) -> Settings:
    config_dir = config_dir.expanduser().resolve()
    path = config_dir / "settings.yaml"
    return _parse_settings(_read_yaml(path), config_dir, str(path))


def save_settings(config_dir: Path, settings: Settings) -> Settings:
    config_dir = config_dir.expanduser().resolve()
    data: dict[str, Any] = {
        "dry_run": settings.dry_run,
        "worker_name": settings.worker_name,
        "temp_limit_c": settings.temp_limit_c,
        "autostart": settings.autostart,
        "stop_timeout_s": settings.stop_timeout_s,
        "miner_paths": dict(settings.miner_paths),
    }
    if settings.state_dir:
        data["state_dir"] = settings.state_dir
    path = config_dir / "settings.yaml"
    parsed = _parse_settings(data, config_dir, str(path))
    _write_yaml(path, data)
    return parsed


def _parse_coin(data: Any, label: str) -> CoinConfig:
    if not isinstance(data, dict):
        raise ConfigError(f"{label}: expected a mapping")
    for key in ("id", "name", "ticker", "runner"):
        if key not in data or not isinstance(data[key], str) or not data[key].strip():
            raise ConfigError(f"{label}: {key} must be a non-empty string")
    coin_id = data["id"].strip()
    if not COIN_ID_RE.match(coin_id):
        raise ConfigError(f"{label}: invalid coin id {coin_id!r}")
    runner = data["runner"].strip()
    if runner not in RUNNER_REQUIRED_OPTIONS:
        raise ConfigError(f"{label}: unknown runner {runner!r}")

    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"{label}: enabled must be true or false")
    wallet = data.get("wallet", "")
    if wallet is None:
        wallet = ""
    if not isinstance(wallet, str):
        raise ConfigError(f"{label}: wallet must be a string")

    options = {key: value for key, value in data.items() if key not in BASE_COIN_KEYS}
    for key in RUNNER_REQUIRED_OPTIONS[runner]:
        if key not in options or options[key] in (None, ""):
            raise ConfigError(f"{label}: missing required option {key} for runner {runner}")
    if runner == "dendra":
        if str(options["judge"]) not in ("on", "off", "auto"):
            raise ConfigError(f"{label}: judge must be on, off or auto")
        options["judge"] = str(options["judge"])
        options["network"] = str(options["network"])
        options["model"] = str(options["model"])
        options["project"] = str(options["project"])
        options["install_script"] = str(options["install_script"])
    if runner == "srbminer":
        options["algorithm"] = str(options["algorithm"])
        options["pool"] = str(options["pool"])
        if "pool_id" in options and not isinstance(options["pool_id"], str):
            raise ConfigError(f"{label}: pool_id must be a string")
        if "auto_pool" in options and not isinstance(options["auto_pool"], bool):
            raise ConfigError(f"{label}: auto_pool must be true or false")

    return CoinConfig(
        id=coin_id,
        name=data["name"].strip(),
        ticker=data["ticker"].strip(),
        runner=runner,
        enabled=enabled,
        wallet=wallet.strip(),
        options=options,
    )


def load_coin(path: Path) -> CoinConfig:
    coin = _parse_coin(_read_yaml(path), str(path))
    if path.stem != coin.id:
        raise ConfigError(f"{path}: file name must match coin id {coin.id!r}")
    return coin


def load_coins(config_dir: Path) -> dict[str, CoinConfig]:
    coins_dir = config_dir.expanduser().resolve() / "coins"
    if not coins_dir.is_dir():
        raise ConfigError(f"coins directory not found: {coins_dir}")
    coins: dict[str, CoinConfig] = {}
    for path in sorted(coins_dir.glob("*.yaml")):
        if path.name.startswith("."):
            continue
        coin = load_coin(path)
        if coin.id in coins:
            raise ConfigError(f"duplicate coin id: {coin.id}")
        coins[coin.id] = coin
    if not coins:
        raise ConfigError(f"no coin configs found in {coins_dir}")
    return coins


def save_coin(config_dir: Path, data: dict[str, Any]) -> CoinConfig:
    config_dir = config_dir.expanduser().resolve()
    coin = _parse_coin(data, "coin")
    coins_dir = config_dir / "coins"
    path = coins_dir / f"{coin.id}.yaml"
    _write_yaml(path, coin.to_dict() | {key: value for key, value in data.items() if key not in coin.to_dict()})
    return coin


def save_coin_config(config_dir: Path, coin: CoinConfig) -> CoinConfig:
    return save_coin(config_dir, coin.to_dict())


def update_coin_wallet(config_dir: Path, coin_id: str, wallet: str) -> CoinConfig:
    config_dir = config_dir.expanduser().resolve()
    coins = load_coins(config_dir)
    coin = coins.get(coin_id)
    if coin is None:
        raise ConfigError(f"unknown coin: {coin_id}")
    data = coin.to_dict()
    data["wallet"] = wallet
    return save_coin(config_dir, data)


def has_wallet_address(coin: CoinConfig) -> bool:
    address = coin.wallet.strip()
    if not address or address.lower() == "new":
        return False
    return not any(character.isspace() for character in address)


def load_all(config_dir: Path) -> tuple[Settings, dict[str, CoinConfig]]:
    setup = load_settings(config_dir)
    return setup, load_coins(config_dir)
