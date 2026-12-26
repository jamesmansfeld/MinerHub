from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .process_utils import hidden_process_kwargs

GITHUB_REPO = "jamesmansfeld/MinerHub"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=100"
PLATFORM_TAG_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)-(windows|win|linux|appimage)$", re.IGNORECASE)
USER_AGENT = f"MinerHub/{__version__}"
DOWNLOAD_CHUNK = 256 * 1024
MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024

_WINDOWS_HELPER_SCRIPT = r'''param(
    [Parameter(Mandatory=$true)][int]$ProcessId,
    [Parameter(Mandatory=$true)][ValidateSet("dir", "exe")][string]$Mode,
    [Parameter(Mandatory=$true)][string]$AppDir,
    [Parameter(Mandatory=$true)][string]$Staged,
    [Parameter(Mandatory=$true)][string]$CurrentExe,
    [Parameter(Mandatory=$true)][string]$LogPath,
    [string]$RelaunchFlag = "",
    [switch]$Relaunch
)
$ErrorActionPreference = "Stop"
function Write-UpdateLog([string]$Message) {
    try {
        $dir = Split-Path -Parent $LogPath
        if ($dir -and -not (Test-Path -LiteralPath $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
        }
        Add-Content -LiteralPath $LogPath -Value ("{0} {1}" -f (Get-Date -Format "o"), $Message)
    } catch {
    }
}
try {
    Write-UpdateLog "waiting for process $ProcessId"
    while (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
        Start-Sleep -Milliseconds 400
    }
    Write-UpdateLog "installing $Mode update"
    if ($Mode -eq "exe") {
        if (-not (Test-Path -LiteralPath $Staged)) {
            throw "staged executable is missing"
        }
        Copy-Item -LiteralPath $Staged -Destination $CurrentExe -Force
        Remove-Item -LiteralPath $Staged -Force -ErrorAction SilentlyContinue
    } else {
        if (-not (Test-Path -LiteralPath $Staged)) {
            throw "staged directory is missing"
        }
        $parent = Split-Path -Parent $AppDir
        $leaf = Split-Path -Leaf $AppDir
        $newDir = Join-Path $parent ($leaf + ".new")
        $backup = Join-Path $parent ($leaf + ".old")
        if (Test-Path -LiteralPath $newDir) {
            Remove-Item -LiteralPath $newDir -Recurse -Force
        }
        if (Test-Path -LiteralPath $backup) {
            Remove-Item -LiteralPath $backup -Recurse -Force
        }
        New-Item -ItemType Directory -Path $newDir -Force | Out-Null
        Get-ChildItem -LiteralPath $Staged -Force | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $newDir -Recurse -Force
        }
        if (Test-Path -LiteralPath $AppDir) {
            Move-Item -LiteralPath $AppDir -Destination $backup -Force
        }
        try {
            Move-Item -LiteralPath $newDir -Destination $AppDir -Force
        } catch {
            if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $AppDir)) {
                Move-Item -LiteralPath $backup -Destination $AppDir -Force
            }
            throw
        }
        if (Test-Path -LiteralPath $backup) {
            Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    Write-UpdateLog "update installed"
    if ($Relaunch -or ($RelaunchFlag -and (Test-Path -LiteralPath $RelaunchFlag))) {
        if (Test-Path -LiteralPath $CurrentExe) {
            $argFile = Join-Path $PSScriptRoot "relaunch_args.json"
            $startArgs = @()
            if (Test-Path -LiteralPath $argFile) {
                try {
                    $parsedArgs = Get-Content -LiteralPath $argFile -Raw | ConvertFrom-Json
                    if ($null -ne $parsedArgs) {
                        $startArgs = @($parsedArgs)
                    }
                } catch {
                }
            }
            if ($startArgs.Count -gt 0) {
                $argLine = ($startArgs | ForEach-Object {
                    $text = [string]$_
                    if ($text -match '[\s"]') { '"' + ($text -replace '"', '\"') + '"' } else { $text }
                }) -join " "
                Start-Process -FilePath $CurrentExe -ArgumentList $argLine
            } else {
                Start-Process -FilePath $CurrentExe
            }
            Write-UpdateLog "relaunched"
        }
    }
} catch {
    Write-UpdateLog ("ERROR " + $_.Exception.Message)
}
'''


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int | None = None
    digest: str | None = None


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    version_text: str
    version: tuple[int, ...]
    name: str
    notes: str
    html_url: str
    published_at: str
    assets: tuple[ReleaseAsset, ...]


@dataclass(frozen=True)
class UpdatePlan:
    current_version: str
    release: ReleaseInfo
    asset: ReleaseAsset | None

    @property
    def version_text(self) -> str:
        return self.release.version_text


@dataclass(frozen=True)
class UpdateResult:
    kind: str
    version: str
    target: Path | None = None
    relaunch_flag: Path | None = None
    message: str = ""


@dataclass(frozen=True)
class WindowsUpdateStage:
    version: str
    mode: str
    staged_path: Path
    script_path: Path
    log_path: Path
    relaunch_flag: Path
    relaunch_args_path: Path | None = None


def parse_version(value: str) -> tuple[int, ...]:
    text = str(value).strip()
    match = re.match(r"^[vV]?(\d+(?:\.\d+)*)(?:[-+].*)?$", text)
    if not match:
        raise UpdateError(f"Invalid version: {value!r}")
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def version_is_newer(latest: Any, current: Any) -> bool:
    latest_parts = list(parse_version(str(latest)) if isinstance(latest, str) else tuple(latest))
    current_parts = list(parse_version(str(current)) if isinstance(current, str) else tuple(current))
    length = max(len(latest_parts), len(current_parts))
    latest_parts.extend([0] * (length - len(latest_parts)))
    current_parts.extend([0] * (length - len(current_parts)))
    return tuple(latest_parts) > tuple(current_parts)


def _request_headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _read_json(request: urllib.request.Request, opener: Callable[..., Any]) -> Any:
    try:
        with opener(request, timeout=15) as response:
            raw = response.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        message = f"GitHub release request failed (HTTP {exc.code})"
        try:
            body = exc.read(256 * 1024)
            data = json.loads(body.decode("utf-8"))
            if isinstance(data, dict) and data.get("message"):
                message = f"{message}: {data['message']}"
        except Exception:
            pass
        raise UpdateError(message) from exc
    except urllib.error.URLError as exc:
        raise UpdateError(f"Cannot reach GitHub releases: {exc.reason}") from exc
    except OSError as exc:
        raise UpdateError(f"Cannot reach GitHub releases: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("GitHub release response is not valid JSON") from exc


def _read_json_response(request: urllib.request.Request, opener: Callable[..., Any]) -> dict[str, Any]:
    data = _read_json(request, opener)
    if not isinstance(data, dict):
        raise UpdateError("GitHub release response is malformed")
    return data


def _platform_from_tag(tag: str) -> str | None:
    match = PLATFORM_TAG_RE.match(tag.strip())
    if not match:
        return None
    suffix = match.group(2).lower()
    if suffix in ("windows", "win"):
        return "windows"
    if suffix in ("linux", "appimage"):
        return "linux"
    return None


def _parse_release(data: dict[str, Any]) -> ReleaseInfo:
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.strip():
        raise UpdateError("GitHub release has no tag")
    tag = tag.strip()
    version = parse_version(tag)
    match = PLATFORM_TAG_RE.match(tag)
    version_text = match.group(1) if match else tag.lstrip("vV")
    assets: list[ReleaseAsset] = []
    for entry in data.get("assets") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("state") not in (None, "uploaded"):
            continue
        name = entry.get("name")
        url_value = entry.get("browser_download_url")
        if not isinstance(name, str) or not isinstance(url_value, str):
            continue
        size_value = entry.get("size")
        try:
            size = int(size_value) if size_value is not None else None
        except (TypeError, ValueError):
            size = None
        digest = entry.get("digest") if isinstance(entry.get("digest"), str) else None
        assets.append(ReleaseAsset(name=name, url=url_value, size=size, digest=digest))
    return ReleaseInfo(
        tag=tag,
        version_text=version_text,
        version=version,
        name=str(data.get("name") or tag),
        notes=str(data.get("body") or ""),
        html_url=str(data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases"),
        published_at=str(data.get("published_at") or ""),
        assets=tuple(assets),
    )


def fetch_latest_release(
    opener: Callable[..., Any] | None = None,
    url: str = LATEST_RELEASE_URL,
) -> ReleaseInfo:
    open_fn = opener or urllib.request.urlopen
    request = urllib.request.Request(url, headers=_request_headers(), method="GET")
    return _parse_release(_read_json_response(request, open_fn))


def fetch_latest_platform_release(
    platform: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> ReleaseInfo | None:
    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        wanted = "windows"
    elif plat.startswith("linux"):
        wanted = "linux"
    else:
        return None
    open_fn = opener or urllib.request.urlopen
    request = urllib.request.Request(RELEASES_URL, headers=_request_headers(), method="GET")
    data = _read_json(request, open_fn)
    if not isinstance(data, list):
        raise UpdateError("GitHub releases response is malformed")
    best: ReleaseInfo | None = None
    for entry in data:
        if not isinstance(entry, dict):
            continue
        if entry.get("draft") or entry.get("prerelease"):
            continue
        tag = entry.get("tag_name")
        if not isinstance(tag, str) or _platform_from_tag(tag) != wanted:
            continue
        release = _parse_release(entry)
        if best is None or release.version > best.version:
            best = release
        elif release.version == best.version and release.published_at > best.published_at:
            best = release
    return best


def choose_asset(
    release: ReleaseInfo,
    platform: str | None = None,
    machine: str | None = None,
) -> ReleaseAsset | None:
    plat = (platform or sys.platform).lower()
    if machine:
        arch = machine.lower()
    elif hasattr(os, "uname"):
        arch = os.uname().machine.lower()
    else:
        arch = "x86_64"
    is_x64 = arch in ("x86_64", "amd64", "x64")
    is_arm = arch in ("aarch64", "arm64")

    def score(asset: ReleaseAsset) -> int | None:
        name = asset.name.lower()
        if plat.startswith("win"):
            if not name.endswith(".exe") or "vault" in name:
                return None
            base = 200
            if ("arm64" in name or "aarch64" in name) and not is_arm:
                return None
            if ("x86_64" in name or "amd64" in name or "x64" in name or "win64" in name) and not is_x64:
                if is_arm:
                    return None
                base -= 20
            if is_x64 and any(tag in name for tag in ("x86_64", "amd64", "x64", "win64")):
                base += 20
            if is_arm and ("arm64" in name or "aarch64" in name):
                base += 20
            return base
        if plat.startswith("linux"):
            if not name.endswith(".appimage"):
                return None
            base = 200
            if ("arm64" in name or "aarch64" in name) and not is_arm:
                return None
            if ("x86_64" in name or "amd64" in name or "x64" in name) and not is_x64:
                if is_arm:
                    return None
                base -= 20
            if is_x64 and any(tag in name for tag in ("x86_64", "amd64", "x64")):
                base += 20
            if is_arm and ("arm64" in name or "aarch64" in name):
                base += 20
            return base
        return None

    scored: list[tuple[int, ReleaseAsset]] = []
    for asset in release.assets:
        value = score(asset)
        if value is not None:
            scored.append((value, asset))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], item[1].name.lower()))
    return scored[0][1]


def check_for_update(
    current_version: str = __version__,
    opener: Callable[..., Any] | None = None,
    platform: str | None = None,
    machine: str | None = None,
) -> UpdatePlan | None:
    release = fetch_latest_platform_release(platform=platform, opener=opener)
    if release is None:
        return None
    current = parse_version(current_version)
    if release.version <= current:
        return None
    asset = choose_asset(release, platform=platform, machine=machine)
    if asset is None:
        return None
    return UpdatePlan(current_version=current_version, release=release, asset=asset)


def download_asset(
    asset: ReleaseAsset,
    destination: Path,
    opener: Callable[..., Any] | None = None,
) -> Path:
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    open_fn = opener or urllib.request.urlopen
    request = urllib.request.Request(
        asset.url,
        headers={"Accept": "application/octet-stream", "User-Agent": USER_AGENT},
        method="GET",
    )
    hasher = hashlib.sha256()
    downloaded = 0
    try:
        with open_fn(request, timeout=60) as response, open(destination, "wb") as handle:
            while True:
                chunk = response.read(DOWNLOAD_CHUNK)
                if not chunk:
                    break
                handle.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        if asset.size is not None and downloaded != asset.size:
            raise UpdateError(
                f"Update download size mismatch: expected {asset.size} bytes, got {downloaded}"
            )
        if asset.digest and asset.digest.lower().startswith("sha256:"):
            expected = asset.digest.partition(":")[2].strip().lower()
            if expected and hasher.hexdigest().lower() != expected:
                raise UpdateError("Update checksum verification failed")
    except UpdateError:
        try:
            destination.unlink()
        except OSError:
            pass
        raise
    except urllib.error.HTTPError as exc:
        try:
            destination.unlink()
        except OSError:
            pass
        raise UpdateError(f"Download failed (HTTP {exc.code})") from exc
    except urllib.error.URLError as exc:
        try:
            destination.unlink()
        except OSError:
            pass
        raise UpdateError(f"Download failed: {exc.reason}") from exc
    except OSError as exc:
        try:
            destination.unlink()
        except OSError:
            pass
        raise UpdateError(f"Download failed: {exc}") from exc
    return destination


def appimage_path() -> Path | None:
    value = os.environ.get("APPIMAGE", "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_file():
        return None
    return path.resolve()


def auto_update_supported() -> bool:
    if appimage_path() is not None:
        return True
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def install_appimage(
    plan: UpdatePlan,
    target: Path | None = None,
    opener: Callable[..., Any] | None = None,
) -> Path:
    if plan.asset is None:
        raise UpdateError("The latest release has no AppImage asset for this platform")
    selected = target or appimage_path()
    if selected is None:
        raise UpdateError("Not running from an AppImage")
    destination = Path(selected).expanduser().resolve()
    if not destination.is_file():
        raise UpdateError(f"AppImage not found: {destination}")
    fd, temp_name = tempfile.mkstemp(
        prefix=".MinerHub-update-", suffix=".AppImage.tmp", dir=str(destination.parent)
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        download_asset(plan.asset, temp_path, opener=opener)
        try:
            os.chmod(temp_path, 0o755)
        except OSError:
            pass
        os.replace(temp_path, destination)
    except Exception:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
    return destination


def _safe_extract_zip(zip_path: Path, destination: Path) -> None:
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            total_size = sum(info.file_size for info in archive.infolist())
            if total_size > MAX_EXTRACT_BYTES:
                raise UpdateError("Update archive is too large to extract")
            for info in archive.infolist():
                normalized = info.filename.replace("\\", "/")
                if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
                    raise UpdateError("Update archive contains an unsafe path")
                parts = [part for part in normalized.split("/") if part not in ("", ".")]
                if not parts or any(part == ".." for part in parts):
                    if not parts:
                        continue
                    raise UpdateError("Update archive contains an unsafe path")
                target = destination.joinpath(*parts).resolve()
                if not target.is_relative_to(destination):
                    raise UpdateError("Update archive contains an unsafe path")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, open(target, "wb") as output:
                    shutil.copyfileobj(source, output)
    except zipfile.BadZipFile as exc:
        raise UpdateError("Update archive is not a valid ZIP file") from exc


def default_windows_update_root() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "MinerHub" / "updates"
    return Path.home() / "AppData" / "Local" / "MinerHub" / "updates"


def stage_windows_update(
    plan: UpdatePlan,
    staging_root: Path | None = None,
    opener: Callable[..., Any] | None = None,
    relaunch_args: list[str] | None = None,
) -> WindowsUpdateStage:
    if plan.asset is None:
        raise UpdateError("The latest release has no Windows asset for this platform")
    asset_name = Path(plan.asset.name).name
    lower_name = asset_name.lower()
    if not lower_name.endswith((".zip", ".exe")):
        raise UpdateError("Unsupported Windows update asset type")
    safe_version = re.sub(r"[^A-Za-z0-9._-]+", "_", plan.release.version_text).strip("._") or "latest"
    root = Path(staging_root) / safe_version if staging_root else default_windows_update_root() / safe_version
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    asset_path = root / asset_name
    download_asset(plan.asset, asset_path, opener=opener)
    if lower_name.endswith(".zip"):
        extract_dir = root / "extract"
        _safe_extract_zip(asset_path, extract_dir)
        candidates = sorted(
            path for path in extract_dir.rglob("*") if path.is_file() and path.name.lower() == "minerhub.exe"
        )
        if not candidates:
            raise UpdateError("Update archive does not contain MinerHub.exe")
        staged_path = candidates[0].parent
        mode = "dir"
    else:
        exe_path = root / "MinerHub.exe"
        if asset_path.resolve() != exe_path.resolve():
            os.replace(asset_path, exe_path)
        staged_path = exe_path
        mode = "exe"
    relaunch_args_path = root / "relaunch_args.json"
    relaunch_args_path.write_text(
        json.dumps([str(arg) for arg in (relaunch_args or [])]),
        encoding="utf-8",
    )
    script_path = root / "apply_update.ps1"
    script_path.write_text(_WINDOWS_HELPER_SCRIPT, encoding="utf-8")
    return WindowsUpdateStage(
        version=plan.release.version_text,
        mode=mode,
        staged_path=staged_path,
        script_path=script_path,
        log_path=root / "update.log",
        relaunch_flag=root / "relaunch.flag",
        relaunch_args_path=relaunch_args_path,
    )


def windows_helper_command(
    stage: WindowsUpdateStage,
    current_exe: Path,
    pid: int,
    relaunch: bool = False,
) -> list[str]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    current_exe = current_exe.resolve()
    command = [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(stage.script_path),
        "-ProcessId",
        str(int(pid)),
        "-Mode",
        stage.mode,
        "-AppDir",
        str(current_exe.parent),
        "-Staged",
        str(stage.staged_path),
        "-CurrentExe",
        str(current_exe),
        "-LogPath",
        str(stage.log_path),
        "-RelaunchFlag",
        str(stage.relaunch_flag),
    ]
    if relaunch:
        command.append("-Relaunch")
    return command


def launch_windows_helper(
    stage: WindowsUpdateStage,
    current_exe: Path | None = None,
    pid: int | None = None,
    relaunch: bool = False,
) -> None:
    if os.name != "nt":
        raise UpdateError("Windows installer helper is only available on Windows")
    exe = Path(current_exe or sys.executable).resolve()
    command = windows_helper_command(
        stage,
        current_exe=exe,
        pid=os.getpid() if pid is None else pid,
        relaunch=relaunch,
    )
    subprocess.Popen(
        command,
        cwd=str(stage.script_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **hidden_process_kwargs(create_process_group=True, detached=True),
    )


def mark_windows_relaunch(stage: WindowsUpdateStage) -> None:
    stage.relaunch_flag.parent.mkdir(parents=True, exist_ok=True)
    stage.relaunch_flag.write_text("relaunch\n", encoding="utf-8")


def perform_update(
    plan: UpdatePlan,
    opener: Callable[..., Any] | None = None,
    current_exe: Path | None = None,
    pid: int | None = None,
    staging_root: Path | None = None,
    relaunch_args: list[str] | None = None,
) -> UpdateResult:
    if plan.asset is None:
        raise UpdateError("No update package is available for this platform")
    if appimage_path() is not None:
        target = install_appimage(plan, opener=opener)
        return UpdateResult(
            kind="appimage",
            version=plan.release.version_text,
            target=target,
            message=(
                f"MinerHub {plan.release.version_text} has been downloaded and installed. "
                "Restart MinerHub to use it."
            ),
        )
    if os.name == "nt" and getattr(sys, "frozen", False):
        exe = Path(current_exe or sys.executable).resolve()
        is_onedir = (exe.parent / "_internal").is_dir()
        if plan.asset.name.lower().endswith(".exe") and is_onedir:
            raise UpdateError(
                "The latest release provides a standalone EXE, but this installation is a folder package. "
                "Download and replace the full Windows ZIP manually."
            )
        if plan.asset.name.lower().endswith(".zip"):
            if not os.access(exe.parent.parent, os.W_OK):
                raise UpdateError(
                    f"Cannot install update: {exe.parent.parent} is not writable. "
                    "Move MinerHub to a writable folder or update manually."
                )
        elif not os.access(exe.parent, os.W_OK):
            raise UpdateError(
                f"Cannot install update: {exe.parent} is not writable. "
                "Move MinerHub to a writable folder or update manually."
            )
        stage = stage_windows_update(
            plan,
            staging_root=staging_root,
            opener=opener,
            relaunch_args=relaunch_args,
        )
        launch_windows_helper(stage, current_exe=exe, pid=pid, relaunch=False)
        return UpdateResult(
            kind="windows",
            version=plan.release.version_text,
            target=stage.staged_path,
            relaunch_flag=stage.relaunch_flag,
            message=(
                f"MinerHub {plan.release.version_text} has been downloaded. "
                "MinerHub will restart automatically after the installer swaps the EXE."
            ),
        )
    raise UpdateError(
        "Automatic installation is only available for the Linux AppImage and packaged Windows builds."
    )
