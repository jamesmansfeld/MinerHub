from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from minerhub import wallet_creation
from minerhub.config import CoinConfig, Settings
from minerhub.wallet_creation import (
    DENDRA_WALLET_URL,
    WalletCreationError,
    create_guide,
    dendra_creation_guide,
    launch_terminal,
    pearl_creation_guide,
    resolve_oystercli,
    terminal_command,
)


def make_settings(tmp_path: Path, oystercli: str = "oystercli") -> Settings:
    return Settings(config_dir=tmp_path / "config", miner_paths={"oystercli": oystercli})


def make_tool(tmp_path: Path, name: str = "oystercli", executable: bool = True) -> Path:
    path = tmp_path / name
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755 if executable else 0o644)
    return path


def test_pearl_guide_found_on_path(tmp_path, monkeypatch):
    monkeypatch.setattr(wallet_creation.shutil, "which", lambda name: "/usr/bin/oystercli" if name == "oystercli" else None)
    guide = pearl_creation_guide(make_settings(tmp_path))
    assert guide.error is None
    assert guide.argv == [str(Path("/usr/bin/oystercli").resolve())]
    assert guide.cwd == Path("/usr/bin")
    assert "seed phrase" in guide.instructions


def test_pearl_guide_found_by_explicit_path(tmp_path):
    tool = make_tool(tmp_path)
    guide = pearl_creation_guide(make_settings(tmp_path, str(tool)))
    assert guide.error is None
    assert guide.argv == [str(tool.resolve())]
    assert guide.cwd == tool.resolve().parent


def test_pearl_guide_reports_missing_tool(tmp_path):
    guide = pearl_creation_guide(make_settings(tmp_path, str(tmp_path / "missing")))
    assert guide.error is not None
    assert "oystercli not found" in guide.error
    assert "Set the correct path in Settings" in guide.error
    assert guide.argv is None
    assert "oystercli" in guide.instructions


def test_pearl_guide_reports_not_executable(tmp_path):
    tool = make_tool(tmp_path, executable=False)
    with pytest.raises(WalletCreationError, match="not executable"):
        resolve_oystercli(make_settings(tmp_path, str(tool)))


def test_pearl_guide_reports_not_on_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(wallet_creation.shutil, "which", lambda name: None)
    guide = pearl_creation_guide(make_settings(tmp_path))
    assert guide.error is not None
    assert "was not found on PATH" in guide.error


def test_pearl_guide_falls_back_to_local_bin_and_passes_oysterbin(tmp_path, monkeypatch):
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("oystercli", "oyster"):
        tool = bin_dir / name
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        tool.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(wallet_creation.shutil, "which", lambda name: None)
    guide = pearl_creation_guide(make_settings(tmp_path))
    assert guide.error is None
    assert guide.argv == [
        str((bin_dir / "oystercli").resolve()),
        "--oysterbin",
        str((bin_dir / "oyster").resolve()),
    ]
    assert guide.cwd == bin_dir.resolve()


def test_dendra_guide_uses_official_web_wallet():
    guide = dendra_creation_guide()
    assert guide.error is None
    assert guide.url == DENDRA_WALLET_URL
    assert guide.url == "https://app.dendranetwork.com/wallet/"
    assert guide.argv is None
    assert "dendra1" in guide.instructions
    assert "never" in guide.instructions.lower()


def test_create_guide_dispatches_by_runner(tmp_path):
    settings = make_settings(tmp_path)
    pearl = CoinConfig(id="pearl", name="Pearl", ticker="PRL", runner="srbminer", options={"algorithm": "a", "pool": "p"})
    dendra = CoinConfig(
        id="dendra",
        name="Dendra",
        ticker="DNDR",
        runner="dendra",
        options={"network": "mainnet", "model": "m", "judge": "off", "project": "p", "install_script": "i"},
    )
    unknown = CoinConfig(id="other", name="Other", ticker="OTH", runner="mystery", options={})
    assert create_guide(pearl, settings).tool == "oystercli"
    assert create_guide(dendra, settings).url == DENDRA_WALLET_URL
    unknown_guide = create_guide(unknown, settings)
    assert unknown_guide.error is not None


def test_new_coin_wallet_guides(tmp_path):
    settings = make_settings(tmp_path)
    expected = {
        "xelis": "https://docs.xelis.io/getting-started/guides/wallet-cli",
        "zano": "https://zano.org/wallets",
        "ergo": "https://ergoplatform.org/en/get-erg/",
        "quai": "https://pelaguswallet.io/",
        "neurai": "https://neurai.org/wallets",
        "ravencoin": "https://ravencoin.org/wallet/",
        "ethereum-classic": "https://ethereumclassic.org/services/wallets",
        "quantus": "https://quantus.com/wallet/",
    }
    for coin_id, url in expected.items():
        coin = CoinConfig(
            id=coin_id,
            name=coin_id.title(),
            ticker=coin_id[:3].upper(),
            runner="srbminer",
            options={"algorithm": "kawpow", "pool": "example:1"},
        )
        guide = create_guide(coin, settings)
        assert guide.error is None
        assert guide.url == url
        assert guide.argv is None
        assert "never sees" in guide.instructions
        assert coin_id[:3].upper() in guide.instructions


def test_terminal_command_prefers_gnome_and_supports_konsole(monkeypatch):
    available = {"konsole"}
    monkeypatch.setattr(
        wallet_creation.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in available else None,
    )
    assert terminal_command(["/x/oystercli"]) == ["/usr/bin/konsole", "-e", "/x/oystercli"]
    available.clear()
    available.add("gnome-terminal")
    assert terminal_command(["/x/oystercli"]) == [
        "/usr/bin/gnome-terminal",
        "--",
        "/x/oystercli",
    ]
    available.clear()
    available.add("kitty")
    assert terminal_command(["/x/oystercli"]) == ["/usr/bin/kitty", "/x/oystercli"]


def test_terminal_command_none_found(monkeypatch):
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    monkeypatch.setattr(wallet_creation.shutil, "which", lambda name: None)
    with pytest.raises(WalletCreationError, match="No terminal emulator"):
        terminal_command(["/x/oystercli"])


def test_terminal_command_uses_flatpak_host_fallback(monkeypatch):
    monkeypatch.setenv("FLATPAK_ID", "com.visualstudio.code")
    monkeypatch.setattr(
        wallet_creation.shutil,
        "which",
        lambda name: "/usr/bin/flatpak-spawn" if name == "flatpak-spawn" else None,
    )
    runs = []

    def fake_run(command, **kwargs):
        runs.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="/usr/bin/gnome-terminal\n", stderr="")

    monkeypatch.setattr(wallet_creation.subprocess, "run", fake_run)
    command = terminal_command(["/x/oystercli"])
    assert command == [
        "/usr/bin/flatpak-spawn",
        "--host",
        "/usr/bin/gnome-terminal",
        "--",
        "/x/oystercli",
    ]
    assert runs[0][0][:3] == ["/usr/bin/flatpak-spawn", "--host", "sh"]
    assert runs[0][0][3] == "-c"
    assert runs[0][1]["capture_output"] is True


def test_open_host_url_uses_flatpak_spawn_inside_sandbox(monkeypatch):
    monkeypatch.setenv("FLATPAK_ID", "com.visualstudio.code")
    monkeypatch.setattr(
        wallet_creation.shutil,
        "which",
        lambda name: "/usr/bin/flatpak-spawn" if name == "flatpak-spawn" else None,
    )
    calls = []
    monkeypatch.setattr(
        wallet_creation.subprocess,
        "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)) or SimpleNamespace(pid=1),
    )
    wallet_creation.open_host_url("https://app.dendranetwork.com/wallet/")
    assert calls[0][0] == [
        "/usr/bin/flatpak-spawn",
        "--host",
        "xdg-open",
        "https://app.dendranetwork.com/wallet/",
    ]
    assert calls[0][1]["stdout"] is subprocess.DEVNULL


def test_open_host_url_uses_xdg_open_outside_sandbox(monkeypatch):
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    monkeypatch.setattr(
        wallet_creation.shutil,
        "which",
        lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None,
    )
    calls = []
    monkeypatch.setattr(
        wallet_creation.subprocess,
        "Popen",
        lambda command, **kwargs: calls.append(command) or SimpleNamespace(pid=1),
    )
    wallet_creation.open_host_url("https://app.dendranetwork.com/wallet/")
    assert calls == [["/usr/bin/xdg-open", "https://app.dendranetwork.com/wallet/"]]


def test_launch_terminal_never_captures_output(tmp_path, monkeypatch):
    monkeypatch.setattr(
        wallet_creation.shutil,
        "which",
        lambda name: "/usr/bin/gnome-terminal" if name == "gnome-terminal" else None,
    )
    calls = []

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(pid=1234)

    monkeypatch.setattr(wallet_creation.subprocess, "Popen", fake_popen)
    cwd = tmp_path / "tool-dir"
    launch_terminal(["/x/oystercli"], cwd)
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == ["/usr/bin/gnome-terminal", "--", "/x/oystercli"]
    assert kwargs["cwd"] == str(cwd)
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True
    assert "capture_output" not in kwargs
    assert "text" not in kwargs
