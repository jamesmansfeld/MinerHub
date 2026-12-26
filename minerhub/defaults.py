from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


def default_settings() -> dict[str, Any]:
    srbminer = "~/miners/SRBMiner-MULTI.exe" if os.name == "nt" else "~/miners/SRBMiner-MULTI"
    return {
        "dry_run": True,
        "worker_name": "rig",
        "temp_limit_c": 80,
        "autostart": False,
        "stop_timeout_s": 15,
        "state_dir": "state",
        "miner_paths": {
            "srbminer": srbminer,
            "dendra_kit": "~/dendra-network",
            "oystercli": "oystercli",
        },
    }


def default_coins() -> dict[str, dict[str, Any]]:
    return {
        "pearl": {
            "id": "pearl",
            "name": "Pearl",
            "ticker": "PRL",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "pearlhash",
            "pool": "pearl.herominers.com:1200",
            "pool_id": "herominers",
            "auto_pool": True,
        },
        "dendra": {
            "id": "dendra",
            "name": "Dendra",
            "ticker": "DNDR",
            "runner": "dendra",
            "enabled": True,
            "wallet": "",
            "network": "mainnet",
            "model": "text-8gb",
            "judge": "off",
            "project": "dendra-miner-mainnet",
            "install_script": "deploy/mainnet-miner/install.sh",
        },
        "xelis": {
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
        },
        "zano": {
            "id": "zano",
            "name": "Zano",
            "ticker": "ZANO",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "progpow_zano",
            "pool": "zano.herominers.com:1110",
            "pool_id": "herominers",
            "auto_pool": True,
        },
        "ergo": {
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
        },
        "quai": {
            "id": "quai",
            "name": "Quai",
            "ticker": "QUAI",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "kawpow",
            "pool": "quai.herominers.com:1185",
            "pool_id": "herominers",
            "auto_pool": True,
        },
        "neurai": {
            "id": "neurai",
            "name": "Neurai",
            "ticker": "XNA",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "kawpow",
            "pool": "xna.2miners.com:6060",
            "pool_id": "2miners",
            "auto_pool": True,
        },
        "ravencoin": {
            "id": "ravencoin",
            "name": "Ravencoin",
            "ticker": "RVN",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "kawpow",
            "pool": "ravencoin.herominers.com:1140",
            "pool_id": "herominers",
            "auto_pool": True,
        },
        "ethereum-classic": {
            "id": "ethereum-classic",
            "name": "Ethereum Classic",
            "ticker": "ETC",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "etchash",
            "pool": "etc.herominers.com:1150",
            "pool_id": "herominers",
            "auto_pool": True,
        },
        "quantus": {
            "id": "quantus",
            "name": "Quantus",
            "ticker": "QTC",
            "runner": "srbminer",
            "enabled": True,
            "wallet": "",
            "algorithm": "quantus",
            "pool": "quantus.herominers.com:1155",
            "pool_id": "herominers",
            "auto_pool": True,
        },
    }


def ensure_fresh_config(config_dir: Path) -> None:
    config_dir = Path(config_dir)
    settings_path = config_dir / "settings.yaml"
    coins_dir = config_dir / "coins"
    if settings_path.exists() and coins_dir.is_dir() and any(coins_dir.glob("*.yaml")):
        return
    config_dir.mkdir(parents=True, exist_ok=True)
    coins_dir.mkdir(parents=True, exist_ok=True)
    if not settings_path.exists():
        settings_path.write_text(
            yaml.safe_dump(default_settings(), sort_keys=False), encoding="utf-8"
        )
    for coin_id, data in default_coins().items():
        path = coins_dir / f"{coin_id}.yaml"
        if not path.exists():
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
