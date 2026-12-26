from __future__ import annotations

import hashlib
import io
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


def test_fetch_latest_release_and_check_for_update():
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
    raw = updater.json.dumps(payload).encode("utf-8")
    opener = FakeOpener(raw)
    release = updater.fetch_latest_release(opener=opener)
    assert release.tag == "v1.2.0"
    assert release.version_text == "1.2.0"
    assert len(release.assets) == 4
    assert release.assets[0].digest == "sha256:" + "a" * 64

    plan = updater.check_for_update(current_version="1.0.0", opener=FakeOpener(raw), platform="linux", machine="x86_64")
    assert plan is not None
    assert plan.asset is not None
    assert plan.asset.name == "MinerHub-1.2.0-x86_64.AppImage"
    assert plan.version_text == "1.2.0"

    win_plan = updater.check_for_update(current_version="1.0.0", opener=FakeOpener(raw), platform="win32", machine="AMD64")
    assert win_plan is not None and win_plan.asset is not None
    assert win_plan.asset.name == "MinerHub-1.2.0.exe"

    assert updater.check_for_update(current_version="1.2.0", opener=FakeOpener(raw), platform="linux", machine="x86_64") is None
    assert updater.check_for_update(current_version="2.0.0", opener=FakeOpener(raw), platform="linux", machine="x86_64") is None

    zip_only = release_payload(
        assets=[
            {
                "name": "MinerHub-1.2.0-windows-x64.zip",
                "browser_download_url": "https://example.test/win.zip",
                "size": 1234,
            }
        ]
    )
    zip_raw = updater.json.dumps(zip_only).encode("utf-8")
    assert updater.check_for_update(current_version="1.0.0", opener=FakeOpener(zip_raw), platform="win32", machine="AMD64") is None

    no_appimage = release_payload(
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
            },
        ]
    )
    no_appimage_raw = updater.json.dumps(no_appimage).encode("utf-8")
    assert updater.check_for_update(current_version="1.0.0", opener=FakeOpener(no_appimage_raw), platform="linux", machine="x86_64") is None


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
    stage = updater.stage_windows_update(plan, staging_root=tmp_path / "updates", opener=FakeOpener(archive))
    assert stage.mode == "dir"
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
