from __future__ import annotations

import json
from pathlib import Path

from minerhub.cli import main
from tests.conftest import coin_data, write_config


def test_cli_status_json_dry_run(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "status", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["coins"][0]["id"] == "pearl"
    assert payload["coins"][0]["state"] == "stopped"


def test_cli_dry_run_start_prints_plan_without_side_effects(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "start", "pearl"])
    assert code == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "--disable-cpu" in out
    assert "--wallet" in out
    assert not (config.parent / "state").exists()


def test_cli_live_start_fails_when_binary_missing(tmp_path, capsys, monkeypatch):
    from minerhub import dependencies

    def fail_download(coin, settings, log=None):
        raise dependencies.DependencyError("SRBMiner binary not found")

    monkeypatch.setattr(dependencies, "ensure_coin_dependencies", fail_download)
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "start", "pearl", "--live"])
    assert code == 1
    out = capsys.readouterr().out
    assert "SRBMiner binary not found" in out


def test_cli_unknown_coin_exit_code(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "switch", "missing"])
    assert code == 2
    assert "unknown coin" in capsys.readouterr().err


def test_cli_conflicting_mode_flags(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "start", "pearl", "--dry-run", "--live"])
    assert code == 2
    assert "either --dry-run or --live" in capsys.readouterr().err


def test_cli_coins_list_and_json(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True)
    code = main(["--config-dir", str(config), "coins"])
    assert code == 0
    out = capsys.readouterr().out
    assert "pearl" in out and "dendra" in out
    assert "wallet not set" not in out

    code = main(["--config-dir", str(config), "coins", "--json"])
    assert code == 0
    rows = json.loads(capsys.readouterr().out)
    assert {row["id"] for row in rows} == {"pearl", "dendra"}
    assert all(row["wallet_set"] for row in rows)


def test_cli_action_json(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    code = main(["--config-dir", str(config), "stop", "pearl", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["action"] == "stop"
    assert payload["dry_run"] is True
    assert payload["ok"] is True


def test_cli_config_error_exit_code(tmp_path, capsys):
    config = write_config(tmp_path, dry_run=True, coins={"pearl": coin_data("pearl")})
    (config / "settings.yaml").write_text("dry_run: [broken\n", encoding="utf-8")
    code = main(["--config-dir", str(config), "status"])
    assert code == 2
    assert "invalid YAML" in capsys.readouterr().err
