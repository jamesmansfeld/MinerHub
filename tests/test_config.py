from __future__ import annotations

from pathlib import Path

import pytest

from minerhub.config import ConfigError, load_all, load_coins, load_settings
from tests.conftest import coin_data, write_config


REPO_CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_repo_configs_load():
    settings, coins = load_all(REPO_CONFIG)
    assert isinstance(settings.dry_run, bool)
    assert settings.worker_name == "rig"
    assert settings.temp_limit_c == 80
    assert settings.autostart is False
    assert settings.miner_paths["oystercli"] == "~/.local/bin/oystercli"
    assert set(coins) == {
        "pearl",
        "dendra",
        "xelis",
        "zano",
        "ergo",
        "quai",
        "neurai",
        "ravencoin",
        "ethereum-classic",
        "quantus",
    }

    pearl = coins["pearl"]
    assert pearl.name == "Pearl"
    assert pearl.ticker == "PRL"
    assert pearl.runner == "srbminer"
    assert pearl.options["algorithm"] == "pearlhash"
    assert isinstance(pearl.options["pool"], str) and pearl.options["pool"]
    assert isinstance(pearl.options.get("auto_pool"), bool)
    assert isinstance(pearl.wallet, str)

    dendra = coins["dendra"]
    assert dendra.name == "Dendra"
    assert dendra.ticker == "DNDR"
    assert dendra.runner == "dendra"
    assert dendra.options["network"] == "mainnet"
    assert dendra.options["model"] == "text-8gb"
    assert dendra.options["judge"] == "off"
    assert dendra.options["project"] == "dendra-miner-mainnet"
    assert dendra.options["install_script"] == "deploy/mainnet-miner/install.sh"
    assert isinstance(dendra.wallet, str)

    expected_new = {
        "xelis": "xelishashv3",
        "zano": "progpow_zano",
        "ergo": "autolykos2",
        "quai": "kawpow",
        "neurai": "kawpow",
        "ravencoin": "kawpow",
        "ethereum-classic": "etchash",
        "quantus": "quantus",
    }
    for coin_id, algorithm in expected_new.items():
        coin = coins[coin_id]
        assert coin.runner == "srbminer"
        assert coin.options["algorithm"] == algorithm
        assert coin.options["pool"]
        assert coin.options["pool_id"]
        assert coin.options["auto_pool"] is True
        assert isinstance(coin.wallet, str)


def test_fresh_default_config_keeps_state_inside_config_directory(tmp_path):
    from minerhub.defaults import ensure_fresh_config

    config = tmp_path / "config"
    ensure_fresh_config(config)
    settings = load_settings(config)
    assert settings.state_dir == "state"
    assert settings.resolved_state_dir == (config / "state").resolve()
    assert settings.resolved_state_dir.parent == config.resolve()


def test_settings_rejects_unknown_key(tmp_path):
    config = write_config(tmp_path, settings={"surprise": 1})
    with pytest.raises(ConfigError, match="unknown settings"):
        load_settings(config)


def test_settings_rejects_bad_values(tmp_path):
    config = write_config(tmp_path, settings={"dry_run": "yes"})
    with pytest.raises(ConfigError, match="dry_run"):
        load_settings(config)
    config = write_config(tmp_path, settings={"temp_limit_c": 500})
    with pytest.raises(ConfigError, match="temp_limit_c"):
        load_settings(config)
    config = write_config(tmp_path, settings={"stop_timeout_s": 0})
    with pytest.raises(ConfigError, match="stop_timeout_s"):
        load_settings(config)


def test_coin_requires_runner_options(tmp_path):
    bad = coin_data("pearl")
    del bad["pool"]
    config = write_config(tmp_path, coins={"pearl": bad})
    with pytest.raises(ConfigError, match="missing required option pool"):
        load_coins(config)


def test_coin_judge_cannot_become_boolean(tmp_path):
    bad = coin_data("dendra", judge="maybe")
    config = write_config(tmp_path, coins={"dendra": bad})
    with pytest.raises(ConfigError, match="judge"):
        load_coins(config)


def test_coin_id_must_match_filename(tmp_path):
    bad = coin_data("pearl")
    config = write_config(tmp_path, coins={"pearl": bad})
    path = config / "coins" / "pearl.yaml"
    path.rename(config / "coins" / "other.yaml")
    with pytest.raises(ConfigError, match="file name must match"):
        load_coins(config)


def test_unknown_runner_rejected(tmp_path):
    bad = coin_data("pearl", runner="mystery")
    config = write_config(tmp_path, coins={"pearl": bad})
    with pytest.raises(ConfigError, match="unknown runner"):
        load_coins(config)


def test_relative_miner_paths_resolve_against_config_dir(tmp_path):
    config = write_config(tmp_path, settings={"miner_paths": {"srbminer": "../bin/SRBMiner-MULTI"}})
    settings = load_settings(config)
    assert settings.path("srbminer") == (config / "../bin/SRBMiner-MULTI").resolve()
    assert settings.resolved_state_dir == (config.parent / "state").resolve()


def test_coin_yaml_must_be_mapping(tmp_path):
    config = write_config(tmp_path)
    (config / "coins" / "pearl.yaml").write_text("- not\n- mapping\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="expected a mapping"):
        load_coins(config)


def test_state_dir_override(tmp_path):
    config = write_config(tmp_path, settings={"state_dir": "custom/state"})
    settings = load_settings(config)
    assert settings.resolved_state_dir == (config / "custom/state").resolve()
    assert settings.state_file.parent == settings.resolved_state_dir


def test_enabled_false_parsed(tmp_path):
    data = coin_data("pearl", enabled=False)
    config = write_config(tmp_path, coins={"pearl": data})
    coins = load_coins(config)
    assert coins["pearl"].enabled is False
