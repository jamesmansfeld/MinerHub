from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from minerhub import dependencies
from minerhub.config import CoinConfig, Settings


class FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._stream = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeOpener:
    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("unexpected download request")
        return FakeResponse(self.responses.pop(0))


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_ensure_srbminer_downloads_and_extracts_official_archive(tmp_path, monkeypatch):
    archive = _zip_bytes(
        {
            "SRBMiner-Multi-4-0-0/SRBMiner-MULTI.exe": b"exe-bytes",
            "SRBMiner-Multi-4-0-0/WinRing0x64.sys": b"driver-bytes",
            "SRBMiner-Multi-4-0-0/Help/readme.txt": b"help-bytes",
        }
    )
    digest = "sha256:" + hashlib.sha256(archive).hexdigest()
    payload = {
        "tag_name": "4.0.0",
        "name": "4.0.0",
        "assets": [
            {
                "name": "SRBMiner-Multi-4-0-0-Linux.tar.gz",
                "browser_download_url": "https://example.test/linux.tar.gz",
                "size": 1,
            },
            {
                "name": "SRBMiner-Multi-4-0-0-win64.zip",
                "browser_download_url": "https://example.test/win64.zip",
                "size": len(archive),
                "digest": digest,
            },
        ],
    }
    opener = FakeOpener(json.dumps(payload).encode(), archive)
    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    monkeypatch.setattr(dependencies, "ensure_vc_runtime", lambda log=None: None)
    logs = []
    target = tmp_path / "miners" / "SRBMiner-MULTI.exe"
    result = dependencies.ensure_srbminer(target, opener=opener, log=logs.append)
    assert result == target
    assert target.read_bytes() == b"exe-bytes"
    assert (target.parent / "WinRing0x64.sys").read_bytes() == b"driver-bytes"
    assert (target.parent / "Help" / "readme.txt").read_bytes() == b"help-bytes"
    assert any("SRBMiner-Multi" in message for message in logs)
    assert len(opener.requests) == 2


def test_ensure_srbminer_adds_exe_suffix_and_skips_when_present(tmp_path, monkeypatch):
    existing = tmp_path / "SRBMiner-MULTI.exe"
    existing.write_bytes(b"already")
    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    assert dependencies.ensure_srbminer(tmp_path / "SRBMiner-MULTI") == existing

    replacement = tmp_path / "fresh" / "SRBMiner-MULTI"
    archive = _zip_bytes({"pkg/SRBMiner-MULTI.exe": b"fresh"})
    payload = {
        "tag_name": "4.0.0",
        "name": "4.0.0",
        "assets": [
            {
                "name": "SRBMiner-Multi-4-0-0-win64.zip",
                "browser_download_url": "https://example.test/win64.zip",
                "size": len(archive),
                "digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
            }
        ],
    }
    monkeypatch.setattr(dependencies, "ensure_vc_runtime", lambda log=None: None)
    result = dependencies.ensure_srbminer(
        replacement,
        opener=FakeOpener(json.dumps(payload).encode(), archive),
    )
    assert result == replacement.with_name("SRBMiner-MULTI.exe")
    assert result.read_bytes() == b"fresh"


def test_ensure_dendra_installs_git_docker_and_clones_kit(tmp_path, monkeypatch):
    kit = tmp_path / "dendra-network"
    state = {"git": None, "docker": None}
    calls = []

    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    monkeypatch.setattr(dependencies, "find_git", lambda: state["git"])
    monkeypatch.setattr(dependencies, "find_docker", lambda: state["docker"])
    monkeypatch.setattr(
        dependencies,
        "find_bash",
        lambda: r"C:\Program Files\Git\bin\bash.exe" if state["git"] else None,
    )

    def fake_winget(package_id, log=None, timeout=1200.0):
        calls.append(("winget", package_id))
        if package_id == dependencies.WINGET_GIT:
            state["git"] = "git.exe"
        elif package_id == dependencies.WINGET_DOCKER:
            state["docker"] = "docker.exe"

    def fake_run(argv, *, timeout=None, cwd=None):
        calls.append(("run", argv))
        if argv[:2] == ["git.exe", "clone"]:
            script = kit / "deploy" / "mainnet-miner" / "install.sh"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("#!/bin/sh\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[:2] == ["docker.exe", "version"]:
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dependencies, "_winget_install", fake_winget)
    monkeypatch.setattr(dependencies, "_run_hidden", fake_run)
    dependencies.ensure_dendra_dependencies(kit, "deploy/mainnet-miner/install.sh")
    assert ("winget", dependencies.WINGET_GIT) in calls
    assert ("winget", dependencies.WINGET_DOCKER) in calls
    assert any(call[0] == "run" and call[1][0] == "git.exe" for call in calls)
    assert (kit / "deploy" / "mainnet-miner" / "install.sh").is_file()
    assert any(call[0] == "run" and call[1][0] == "docker.exe" for call in calls)


def test_ensure_coin_dependencies_dispatches_by_runner(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    monkeypatch.setattr(
        dependencies,
        "ensure_srbminer",
        lambda binary, opener=None, log=None: called.append(("srbminer", Path(binary))),
    )
    monkeypatch.setattr(
        dependencies,
        "ensure_dendra_dependencies",
        lambda kit, script, log=None: called.append(("dendra", Path(kit), script)),
    )
    settings = Settings(
        config_dir=tmp_path,
        miner_paths={
            "srbminer": str(tmp_path / "miners" / "SRBMiner-MULTI.exe"),
            "dendra_kit": str(tmp_path / "dendra-network"),
        },
    )
    pearl = CoinConfig(
        id="pearl",
        name="Pearl",
        ticker="PRL",
        runner="srbminer",
        options={"algorithm": "pearlhash", "pool": "pool"},
    )
    dendra = CoinConfig(
        id="dendra",
        name="Dendra",
        ticker="DNDR",
        runner="dendra",
        options={"install_script": "deploy/mainnet-miner/install.sh"},
    )
    dependencies.ensure_coin_dependencies(pearl, settings)
    dependencies.ensure_coin_dependencies(dendra, settings)
    assert called[0] == ("srbminer", tmp_path / "miners" / "SRBMiner-MULTI.exe")
    assert called[1] == ("dendra", tmp_path / "dendra-network", "deploy/mainnet-miner/install.sh")


def test_manager_installs_dependencies_before_starting_coin(tmp_path, monkeypatch):
    from tests.test_manager import make_manager

    manager, _, _, _ = make_manager(tmp_path)
    calls = []

    def fake_ensure(coin, settings, log=None):
        calls.append(coin.id)

    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    monkeypatch.setattr(dependencies, "ensure_coin_dependencies", fake_ensure)
    result = manager.start("pearl")
    assert result.ok, result.messages
    assert calls == ["pearl"]


def test_ensure_srbminer_linux_extracts_tar_and_sets_executable(tmp_path, monkeypatch):
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data, mode in (
            ("SRBMiner-Multi-4-0-0/SRBMiner-MULTI", b"linux-exe", 0o755),
            ("SRBMiner-Multi-4-0-0/ReadMe.txt", b"readme", 0o644),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            archive.addfile(info, io.BytesIO(data))
    tar_bytes = buffer.getvalue()
    payload = {
        "tag_name": "4.0.0",
        "name": "4.0.0",
        "assets": [
            {
                "name": "SRBMiner-Multi-4-0-0-Linux.tar.gz",
                "browser_download_url": "https://example.test/linux.tar.gz",
                "size": len(tar_bytes),
                "digest": "sha256:" + hashlib.sha256(tar_bytes).hexdigest(),
            },
            {
                "name": "SRBMiner-Multi-4-0-0-win64.zip",
                "browser_download_url": "https://example.test/win64.zip",
                "size": 1,
            },
        ],
    }
    monkeypatch.setattr(dependencies, "is_windows", lambda: False)
    monkeypatch.setattr(dependencies, "is_linux", lambda: True)
    target = tmp_path / "miners" / "SRBMiner-MULTI"
    result = dependencies.ensure_srbminer(
        target,
        opener=FakeOpener(json.dumps(payload).encode(), tar_bytes),
    )
    assert result == target
    assert target.read_bytes() == b"linux-exe"
    assert (target.parent / "ReadMe.txt").read_bytes() == b"readme"
    assert target.stat().st_mode & 0o111


def test_ensure_linux_dendra_clones_kit_when_missing(tmp_path, monkeypatch):
    kit = tmp_path / "dendra-network"
    monkeypatch.setattr(dependencies, "is_windows", lambda: False)
    monkeypatch.setattr(dependencies, "is_linux", lambda: True)
    monkeypatch.setattr(dependencies, "find_docker", lambda: "docker")
    monkeypatch.setattr(dependencies, "_docker_ready", lambda docker: True)
    monkeypatch.setattr(dependencies, "_docker_compose_ready", lambda docker: True)
    calls = []

    def fake_run(argv, *, timeout=None, cwd=None):
        calls.append(argv)
        if Path(argv[0]).name == "git" and argv[1] == "clone":
            script = kit / "deploy" / "mainnet-miner" / "install.sh"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("#!/bin/sh\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dependencies, "_run_hidden", fake_run)
    dependencies.ensure_linux_dendra_dependencies(kit, "deploy/mainnet-miner/install.sh")
    assert any(Path(call[0]).name == "git" and call[1] == "clone" for call in calls)
    assert (kit / "deploy" / "mainnet-miner" / "install.sh").is_file()


def test_manager_reports_dependency_install_failure(tmp_path, monkeypatch):
    from tests.test_manager import make_manager

    manager, _, _, _ = make_manager(tmp_path)

    def fail_ensure(coin, settings, log=None):
        raise dependencies.DependencyError("official miner download failed")

    monkeypatch.setattr(dependencies, "is_windows", lambda: True)
    monkeypatch.setattr(dependencies, "ensure_coin_dependencies", fail_ensure)
    result = manager.start("pearl")
    assert result.ok is False
    assert "official miner download failed" in result.messages[0]
