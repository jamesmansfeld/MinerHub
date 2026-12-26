from __future__ import annotations

import hashlib
import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

from minerhub import updater


class FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._stream = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._stream.close()
        return False


class FakeOpener:
    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("unexpected HTTP request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return FakeResponse(response)


def sha256_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def release_payload(*, tag: str = "v1.2.0", assets: list[dict] | None = None) -> dict:
    return {
        "tag_name": tag,
        "name": f"MinerHub {tag}",
        "body": "Release notes",
        "html_url": f"https://github.com/jamesmansfeld/MinerHub/releases/tag/{tag}",
        "published_at": "2026-12-26T10:00:00Z",
        "assets": assets or [],
    }


def make_plan(*, name: str, data: bytes, version: str = "1.2.0", digest: str | None = None):
    asset = updater.ReleaseAsset(
        name=name,
        url=f"https://github.com/jamesmansfeld/MinerHub/releases/download/v{version}/{name}",
        size=len(data),
        digest=digest if digest is not None else sha256_digest(data),
    )
    release = updater.ReleaseInfo(
        tag=f"v{version}",
        version_text=version,
        version=updater.parse_version(version),
        name=f"MinerHub v{version}",
        notes="",
        html_url=f"https://github.com/jamesmansfeld/MinerHub/releases/tag/v{version}",
        published_at="",
        assets=(asset,),
    )
    return updater.UpdatePlan(current_version="1.0.0", release=release, asset=asset)


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_version_parsing_and_comparison():
    assert updater.parse_version("v1.2.3") == (1, 2, 3)
    assert updater.parse_version("1.2") == (1, 2, 0)
    assert updater.parse_version("2") == (2, 0, 0)
    assert updater.version_is_newer("1.0.1", "1.0.0")
    assert updater.version_is_newer("v1.1.0", "1.0.9")
    assert not updater.version_is_newer("1.0.0", "1.0.0")
    assert not updater.version_is_newer("0.9.9", "1.0.0")
    with pytest.raises(updater.UpdateError):
        updater.parse_version("nightly")


def test_fetch_latest_release_parses_single_release():
    payload = release_payload(
        assets=[
            {
                "name": "MinerHub-1.2.0-windows-x64.zip",
                "browser_download_url": "https://example.test/win.zip",
                "size": 1234,
                "digest": "sha256:" + "a" * 64,
                "state": "uploaded",
            },
            {
                "name": "MinerHub-1.2.0.exe",
                "browser_download_url": "https://example.test/MinerHub.exe",
                "size": 2345,
                "digest": "sha256:" + "b" * 64,
            },
            {
                "name": "MinerHub-1.2.0-x86_64.AppImage",
                "browser_download_url": "https://example.test/minerhub.AppImage",
                "size": 4321,
                "digest": None,
            },
            {"name": "notes.txt", "browser_download_url": "https://example.test/notes.txt"},
        ]
    )
    payload["draft"] = False
    payload["prerelease"] = False
    raw = updater.json.dumps(payload).encode("utf-8")
    opener = FakeOpener(raw)
    release = updater.fetch_latest_release(opener=opener)
    assert release.tag == "v1.2.0"
    assert release.version_text == "1.2.0"
    assert len(release.assets) == 4
    assert release.assets[0].digest == "sha256:" + "a" * 64


def test_check_for_update_uses_separate_platform_releases_only():
    linux_release = release_payload(
        tag="v1.2.0-linux",
        assets=[
            {
                "name": "MinerHub-1.2.0-x86_64.AppImage",
                "browser_download_url": "https://example.test/minerhub.AppImage",
                "size": 4321,
                "digest": "sha256:" + "c" * 64,
            }
        ],
    )
    windows_release = release_payload(
        tag="v1.2.0-windows",
        assets=[
            {
                "name": "MinerHub-1.2.0-windows-x64.zip",
                "browser_download_url": "https://example.test/win.zip",
                "size": 1234,
            },
            {
                "name": "MinerHub-1.2.0.exe",
                "browser_download_url": "https://example.test/MinerHub.exe",
                "size": 2345,
                "digest": "sha256:" + "b" * 64,
            },
        ],
    )
    mixed_old = release_payload(
        tag="v1.3.0",
        assets=[
            {"name": "MinerHub-1.3.0.exe", "browser_download_url": "https://example.test/new.exe", "size": 1},
            {
                "name": "MinerHub-1.3.0-x86_64.AppImage",
                "browser_download_url": "https://example.test/new.AppImage",
                "size": 1,
            },
        ],
    )
    draft_linux = release_payload(
        tag="v1.9.0-linux",
        assets=[{"name": "MinerHub-1.9.0-x86_64.AppImage", "browser_download_url": "https://x", "size": 1}],
    )
    draft_linux["draft"] = True
    releases = [mixed_old, draft_linux, windows_release, linux_release]
    raw = updater.json.dumps(releases).encode("utf-8")

    plan = updater.check_for_update(
        current_version="1.0.0", opener=FakeOpener(raw), platform="linux", machine="x86_64"
    )
    assert plan is not None and plan.asset is not None
    assert plan.release.tag == "v1.2.0-linux"
    assert plan.asset.name == "MinerHub-1.2.0-x86_64.AppImage"
    assert plan.version_text == "1.2.0"

    win_plan = updater.check_for_update(
        current_version="1.0.0", opener=FakeOpener(raw), platform="win32", machine="AMD64"
    )
    assert win_plan is not None and win_plan.asset is not None
    assert win_plan.release.tag == "v1.2.0-windows"
    assert win_plan.asset.name == "MinerHub-1.2.0.exe"

    assert (
        updater.check_for_update(
            current_version="1.2.0", opener=FakeOpener(raw), platform="linux", machine="x86_64"
        )
        is None
    )
    assert (
        updater.check_for_update(
            current_version="2.0.0", opener=FakeOpener(raw), platform="win32", machine="AMD64"
        )
        is None
    )


def test_check_for_update_ignores_wrong_asset_type_in_platform_release():
    zip_only_windows = [
        release_payload(
            tag="v1.2.0-windows",
            assets=[
                {
                    "name": "MinerHub-1.2.0-windows-x64.zip",
                    "browser_download_url": "https://example.test/win.zip",
                    "size": 1234,
                }
            ],
        )
    ]
    raw = updater.json.dumps(zip_only_windows).encode("utf-8")
    assert (
        updater.check_for_update(
            current_version="1.0.0", opener=FakeOpener(raw), platform="win32", machine="AMD64"
        )
        is None
    )

    exe_only_linux = [
        release_payload(
            tag="v1.2.0-linux",
            assets=[
                {
                    "name": "MinerHub-1.2.0.exe",
                    "browser_download_url": "https://example.test/MinerHub.exe",
                    "size": 2345,
                }
            ],
        )
    ]
    raw = updater.json.dumps(exe_only_linux).encode("utf-8")
    assert (
        updater.check_for_update(
            current_version="1.0.0", opener=FakeOpener(raw), platform="linux", machine="x86_64"
        )
        is None
    )


def test_choose_asset_prefers_matching_platform_and_architecture():
    release = updater.ReleaseInfo(
        tag="v1.2.0",
        version_text="1.2.0",
        version=(1, 2, 0),
        name="x",
        notes="",
        html_url="",
        published_at="",
        assets=(
            updater.ReleaseAsset("MinerHub-1.2.0-arm64.AppImage", "https://example.test/arm"),
            updater.ReleaseAsset("MinerHub-1.2.0-x86_64.AppImage", "https://example.test/x64"),
            updater.ReleaseAsset("MinerHub-1.2.0-windows-x64.zip", "https://example.test/win"),
            updater.ReleaseAsset("MinerHub-1.2.0-windows-arm64.zip", "https://example.test/winarm"),
            updater.ReleaseAsset("MinerHub-1.2.0.exe", "https://example.test/exe"),
        ),
    )
    assert updater.choose_asset(release, platform="linux", machine="x86_64").name.endswith("x86_64.AppImage")
    assert updater.choose_asset(release, platform="linux", machine="aarch64").name.endswith("arm64.AppImage")
    assert updater.choose_asset(release, platform="win32", machine="AMD64").name == "MinerHub-1.2.0.exe"
    assert updater.choose_asset(release, platform="win32", machine="ARM64").name == "MinerHub-1.2.0.exe"
    raw_only = updater.ReleaseInfo(
        tag="v1.2.0",
        version_text="1.2.0",
        version=(1, 2, 0),
        name="x",
        notes="",
        html_url="",
        published_at="",
        assets=(updater.ReleaseAsset("MinerHub-1.2.0.exe", "https://example.test/exe"),),
    )
    assert updater.choose_asset(raw_only, platform="win32", machine="AMD64").name.endswith(".exe")
    assert updater.choose_asset(raw_only, platform="linux", machine="x86_64") is None
    zip_only = updater.ReleaseInfo(
        tag="v1.2.0",
        version_text="1.2.0",
        version=(1, 2, 0),
        name="x",
        notes="",
        html_url="",
        published_at="",
        assets=(updater.ReleaseAsset("MinerHub-1.2.0-windows-x64.zip", "https://example.test/win"),),
    )
    assert updater.choose_asset(zip_only, platform="win32", machine="AMD64") is None


def test_download_asset_verifies_digest_and_size(tmp_path):
    content = b"new appimage content"
    asset = updater.ReleaseAsset(
        name="MinerHub-1.2.0-x86_64.AppImage",
        url="https://example.test/app",
        size=len(content),
        digest=sha256_digest(content),
    )
    destination = tmp_path / "download.bin"
    updater.download_asset(asset, destination, opener=FakeOpener(content))
    assert destination.read_bytes() == content

    bad_digest = updater.ReleaseAsset(
        name="MinerHub-1.2.0-x86_64.AppImage",
        url="https://example.test/app",
        size=len(content),
        digest="sha256:" + "0" * 64,
    )
    bad_destination = tmp_path / "bad.bin"
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.download_asset(bad_digest, bad_destination, opener=FakeOpener(content))
    assert not bad_destination.exists()

    bad_size = updater.ReleaseAsset(
        name="MinerHub-1.2.0-x86_64.AppImage",
        url="https://example.test/app",
        size=len(content) + 1,
        digest=sha256_digest(content),
    )
    size_destination = tmp_path / "size.bin"
    with pytest.raises(updater.UpdateError, match="size"):
        updater.download_asset(bad_size, size_destination, opener=FakeOpener(content))
    assert not size_destination.exists()


def test_perform_update_replaces_appimage_atomically(tmp_path, monkeypatch):
    target = tmp_path / "MinerHub.AppImage"
    target.write_bytes(b"old version")
    target.chmod(0o644)
    content = b"new appimage version"
    plan = make_plan(name="MinerHub-1.2.0-x86_64.AppImage", data=content)
    monkeypatch.setenv("APPIMAGE", str(target))
    result = updater.perform_update(plan, opener=FakeOpener(content))
    assert result.kind == "appimage"
    assert result.target == target.resolve()
    assert target.read_bytes() == content
    assert target.stat().st_mode & stat.S_IXUSR
    assert not list(tmp_path.glob(".MinerHub-update-*"))
    assert updater.auto_update_supported()
    assert str(plan.release.version_text) in result.message


def test_stage_windows_zip_and_helper_command(tmp_path):
    archive = zip_bytes(
        {
            "MinerHub/MinerHub.exe": b"fake exe",
            "MinerHub/MinerHubVault.exe": b"fake vault exe",
            "MinerHub/_internal/runtime.bin": b"runtime",
        }
    )
    plan = make_plan(name="MinerHub-1.2.0-windows-x64.zip", data=archive)
    stage = updater.stage_windows_update(
        plan,
        staging_root=tmp_path / "updates",
        opener=FakeOpener(archive),
        relaunch_args=["--config-dir", r"C:\My Config"],
    )
    assert stage.mode == "dir"
    assert stage.relaunch_args_path is not None
    assert json.loads(stage.relaunch_args_path.read_text(encoding="utf-8")) == [
        "--config-dir",
        r"C:\My Config",
    ]
    assert stage.staged_path.name == "MinerHub"
    assert (stage.staged_path / "MinerHub.exe").read_bytes() == b"fake exe"
    assert (stage.staged_path / "_internal" / "runtime.bin").read_bytes() == b"runtime"
    assert stage.script_path.is_file()
    assert "ProcessId" in stage.script_path.read_text(encoding="utf-8")

    current_exe = tmp_path / "app" / "MinerHub.exe"
    command = updater.windows_helper_command(stage, current_exe=current_exe, pid=1234, relaunch=True)
    assert "-ProcessId" in command and "1234" in command
    assert "-Mode" in command and "dir" in command
    assert str(current_exe.resolve().parent) in command
    assert str(stage.staged_path) in command
    assert command[-1] == "-Relaunch"
    updater.mark_windows_relaunch(stage)
    assert stage.relaunch_flag.is_file()


def test_stage_windows_raw_exe_and_unsafe_zip(tmp_path):
    content = b"standalone exe"
    plan = make_plan(name="MinerHub-1.2.0.exe", data=content)
    stage = updater.stage_windows_update(plan, staging_root=tmp_path / "updates-exe", opener=FakeOpener(content))
    assert stage.mode == "exe"
    assert stage.staged_path.name == "MinerHub.exe"
    assert stage.staged_path.read_bytes() == content

    unsafe = zip_bytes({"../evil.txt": b"bad"})
    unsafe_plan = make_plan(name="MinerHub-1.2.0-windows-x64.zip", data=unsafe)
    with pytest.raises(updater.UpdateError, match="unsafe"):
        updater.stage_windows_update(unsafe_plan, staging_root=tmp_path / "updates-unsafe", opener=FakeOpener(unsafe))


def test_perform_update_requires_supported_context(tmp_path, monkeypatch):
    monkeypatch.delenv("APPIMAGE", raising=False)
    plan = make_plan(name="MinerHub-1.2.0-x86_64.AppImage", data=b"x")
    if updater.os.name != "nt":
        with pytest.raises(updater.UpdateError, match="Automatic installation"):
            updater.perform_update(plan, opener=FakeOpener(b"x"))
