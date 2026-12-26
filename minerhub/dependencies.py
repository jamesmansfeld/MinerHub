from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import updater
from .config import CoinConfig, ConfigError, Settings
from .process_utils import hidden_process_kwargs


class DependencyError(Exception):
    pass


SRBMINER_LATEST_URL = "https://api.github.com/repos/doktor83/SRBMiner-Multi/releases/latest"
SRBMINER_FALLBACK_ASSET = updater.ReleaseAsset(
    name="SRBMiner-Multi-4-0-0-win64.zip",
    url="https://github.com/doktor83/SRBMiner-Multi/releases/download/4.0.0/SRBMiner-Multi-4-0-0-win64.zip",
    size=30017748,
    digest="sha256:2cf59bcca70d534fd989ea265f5bf8e756b79e9b15a0e80c873368e80f2987f6",
)
SRBMINER_LINUX_FALLBACK_ASSET = updater.ReleaseAsset(
    name="SRBMiner-Multi-4-0-0-Linux.tar.gz",
    url="https://github.com/doktor83/SRBMiner-Multi/releases/download/4.0.0/SRBMiner-Multi-4-0-0-Linux.tar.gz",
    size=21518418,
    digest="sha256:d8a4003122082f42bc7224e9350f5e3c02e42b41a8414bb0fc9861036568b142",
)
DENDRA_KIT_REPO = "https://github.com/DendraNetwork/dendra-network.git"
WINGET_GIT = "Git.Git"
WINGET_DOCKER = "Docker.DockerDesktop"
WINGET_VCRUN = "Microsoft.VCRedist.2015+.x64"
DOCKER_START_TIMEOUT_S = 90.0
MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024

LINUX_PACKAGES: dict[str, dict[str, str]] = {
    "git": {"apt-get": "git", "dnf": "git", "pacman": "git"},
    "curl": {"apt-get": "curl", "dnf": "curl", "pacman": "curl"},
    "ssh-keygen": {
        "apt-get": "openssh-client",
        "dnf": "openssh-clients",
        "pacman": "openssh",
    },
    "bash": {"apt-get": "bash", "dnf": "bash", "pacman": "bash"},
    "docker": {"apt-get": "docker.io", "dnf": "docker", "pacman": "docker"},
    "compose": {
        "apt-get": "docker-compose-v2",
        "dnf": "docker-compose-plugin",
        "pacman": "docker-compose",
    },
}


def is_windows() -> bool:
    return os.name == "nt"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def _log(log: Callable[[str], None] | None, message: str) -> None:
    if log is not None:
        try:
            log(message)
        except Exception:
            pass


def _run_hidden(
    argv: list[str],
    *,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(arg) for arg in argv],
        cwd=None if cwd is None else str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        **hidden_process_kwargs(),
    )


def find_git() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(program_files) / "Git" / "cmd" / "git.exe",
        Path(program_files) / "Git" / "bin" / "git.exe",
    ]
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Git" / "cmd" / "git.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_bash() -> str | None:
    found = shutil.which("bash")
    if found:
        return found
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(program_files) / "Git" / "bin" / "bash.exe",
        Path(program_files) / "Git" / "usr" / "bin" / "bash.exe",
    ]
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Git" / "bin" / "bash.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_docker() -> str | None:
    found = shutil.which("docker")
    if found:
        return found
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates = [
        Path(program_files) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe",
        Path(program_files) / "Docker" / "Docker" / "resources" / "bin" / "com.docker.cli.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _winget_install(package_id: str, log: Callable[[str], None] | None, timeout: float = 1200.0) -> None:
    winget = shutil.which("winget")
    if not winget:
        raise DependencyError(
            f"Dependency {package_id} is not installed and winget/App Installer is unavailable. "
            "Install App Installer from Microsoft Store or install the dependency manually."
        )
    _log(log, f"Installing Windows dependency {package_id} with winget...")
    try:
        completed = _run_hidden(
            [
                winget,
                "install",
                "--id",
                package_id,
                "-e",
                "--source",
                "winget",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--silent",
                "--disable-interactivity",
            ],
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DependencyError(f"Could not run winget to install {package_id}: {exc}") from exc
    if completed.returncode not in (0, 3010):
        detail = (completed.stderr or completed.stdout or "").strip()
        tail = " ".join(detail.splitlines()[-3:]) if detail else f"exit {completed.returncode}"
        raise DependencyError(f"winget could not install {package_id}: {tail}")


def ensure_vc_runtime(log: Callable[[str], None] | None = None) -> None:
    if not is_windows():
        return
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    runtime = Path(system_root) / "System32" / "vcruntime140.dll"
    if runtime.is_file():
        return
    _winget_install(WINGET_VCRUN, log)
    if not runtime.is_file():
        _log(
            log,
            "Microsoft Visual C++ runtime installer finished; a Windows restart may be required "
            "before SRBMiner can use it.",
        )


def _srbminer_asset(release: updater.ReleaseInfo, windows: bool) -> updater.ReleaseAsset | None:
    assets = release.assets
    if windows:
        candidates = [
            asset
            for asset in assets
            if asset.name.lower().endswith(".zip")
            and ("win64" in asset.name.lower() or "windows" in asset.name.lower())
        ]
        if not candidates:
            return None
        candidates.sort(
            key=lambda asset: (
                0 if "win64" in asset.name.lower() else 1,
                asset.name.lower(),
            )
        )
        return candidates[0]
    candidates = [
        asset
        for asset in assets
        if asset.name.lower().endswith((".tar.gz", ".tgz"))
        and "linux" in asset.name.lower()
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda asset: (
            0 if asset.name.lower().startswith("srbminer-multi") else 1,
            0 if "custom" not in asset.name.lower() else 1,
            asset.name.lower(),
        )
    )
    return candidates[0]


def _safe_extract_tar(archive_path: Path, destination: Path) -> None:
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive_path, "r:*") as archive:
            members = archive.getmembers()
            total_size = sum(member.size for member in members if member.isfile())
            if total_size > MAX_EXTRACT_BYTES:
                raise updater.UpdateError("Update archive is too large to extract")
            for member in members:
                if not member.isfile() and not member.isdir():
                    continue
                normalized = member.name.replace("\\", "/")
                if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
                    raise updater.UpdateError("Update archive contains an unsafe path")
                parts = [part for part in normalized.split("/") if part not in ("", ".")]
                if not parts:
                    continue
                if any(part == ".." for part in parts):
                    raise updater.UpdateError("Update archive contains an unsafe path")
                target = destination.joinpath(*parts).resolve()
                if not target.is_relative_to(destination):
                    raise updater.UpdateError("Update archive contains an unsafe path")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    continue
                with source, open(target, "wb") as output:
                    shutil.copyfileobj(source, output)
                try:
                    os.chmod(target, member.mode & 0o777 or 0o644)
                except OSError:
                    pass
    except tarfile.TarError as exc:
        raise updater.UpdateError("Update archive is not a valid tar archive") from exc


def ensure_srbminer(
    binary: Path,
    opener: Callable[..., Any] | None = None,
    log: Callable[[str], None] | None = None,
) -> Path:
    windows = is_windows()
    linux = is_linux()
    binary = Path(binary).expanduser()
    if windows and binary.suffix.lower() != ".exe" and not binary.is_file():
        binary = binary.with_name(binary.name + ".exe")
    if binary.is_file():
        return binary
    if not windows and not linux:
        raise DependencyError(f"SRBMiner binary not found: {binary}")
    if windows:
        ensure_vc_runtime(log)
    platform_label = "Windows x64" if windows else "Linux x64"
    _log(log, f"SRBMiner-Multi is missing; downloading official {platform_label} build for {binary.parent}...")
    asset: updater.ReleaseAsset | None = None
    try:
        release = updater.fetch_latest_release(opener=opener, url=SRBMINER_LATEST_URL)
        asset = _srbminer_asset(release, windows)
    except updater.UpdateError:
        asset = None
    if asset is None:
        asset = SRBMINER_FALLBACK_ASSET if windows else SRBMINER_LINUX_FALLBACK_ASSET
    temporary_root = Path(tempfile.mkdtemp(prefix="minerhub-srbminer-"))
    try:
        archive = temporary_root / Path(asset.name).name
        updater.download_asset(asset, archive, opener=opener)
        extract_dir = temporary_root / "extract"
        if windows:
            updater._safe_extract_zip(archive, extract_dir)
            executable_name = "srbminer-multi.exe"
        else:
            _safe_extract_tar(archive, extract_dir)
            executable_name = "srbminer-multi"
        candidates = [
            path
            for path in extract_dir.rglob("*")
            if path.is_file() and path.name.lower() == executable_name
        ]
        if not candidates:
            raise DependencyError(
                f"Downloaded SRBMiner archive {asset.name} does not contain {executable_name}"
            )
        source_exe = candidates[0]
        source_dir = source_exe.parent
        target_dir = binary.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        for item in source_dir.iterdir():
            if item.is_dir():
                shutil.copytree(item, target_dir / item.name, dirs_exist_ok=True)
                continue
            target = binary if item.name.lower() == source_exe.name.lower() else target_dir / item.name
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_target = target.with_name(f".{target.name}.tmp-{os.getpid()}")
            try:
                shutil.copy2(item, temp_target)
                os.replace(temp_target, target)
            finally:
                try:
                    temp_target.unlink()
                except OSError:
                    pass
        if not binary.is_file():
            shutil.copy2(source_exe, binary)
        if not binary.is_file():
            raise DependencyError(f"SRBMiner installation did not create {binary}")
        if linux:
            try:
                os.chmod(binary, 0o755)
            except OSError as exc:
                raise DependencyError(f"Could not make {binary} executable: {exc}") from exc
        _log(log, f"Installed SRBMiner-Multi {asset.name} to {binary}")
        return binary
    except updater.UpdateError as exc:
        raise DependencyError(f"Could not download SRBMiner-Multi: {exc}") from exc
    except OSError as exc:
        raise DependencyError(f"Could not install SRBMiner-Multi: {exc}") from exc
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)


def _docker_ready(docker: str) -> bool:
    try:
        completed = _run_hidden([docker, "version"], timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def ensure_docker(log: Callable[[str], None] | None = None) -> str:
    docker = find_docker()
    if docker is None:
        _winget_install(WINGET_DOCKER, log)
        docker = find_docker()
        if docker is None:
            raise DependencyError(
                "Docker Desktop was installed but docker.exe is still not available. Restart Windows, "
                "start Docker Desktop (with WSL 2) and click Start again."
            )
    if _docker_ready(docker):
        return docker
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    desktop = Path(program_files) / "Docker" / "Docker" / "Docker Desktop.exe"
    if desktop.is_file():
        _log(log, "Starting Docker Desktop and waiting for the Docker engine...")
        try:
            subprocess.Popen(
                [str(desktop)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                **hidden_process_kwargs(detached=True),
            )
        except OSError:
            pass
        deadline = time.monotonic() + DOCKER_START_TIMEOUT_S
        while time.monotonic() < deadline:
            if _docker_ready(docker):
                return docker
            time.sleep(1.0)
    raise DependencyError(
        "Docker Desktop is installed but the Docker engine is not running. Start Docker Desktop and "
        "wait for it to finish starting, then click Start again."
    )


def ensure_dendra_dependencies(
    kit_dir: Path,
    install_script: str,
    log: Callable[[str], None] | None = None,
) -> None:
    if not is_windows():
        return
    kit_dir = Path(kit_dir).expanduser()
    script = kit_dir / install_script
    if not script.is_file():
        git = find_git()
        if git is None:
            _winget_install(WINGET_GIT, log)
            git = find_git()
            if git is None:
                raise DependencyError(
                    "Git for Windows was installed but git.exe was not found. Restart Windows and "
                    "click Start again."
                )
        if kit_dir.exists():
            if any(kit_dir.iterdir()):
                raise DependencyError(
                    f"Dendra kit directory exists but {install_script} is missing: {kit_dir}"
                )
            try:
                kit_dir.rmdir()
            except OSError as exc:
                raise DependencyError(f"Cannot prepare Dendra kit directory {kit_dir}: {exc}") from exc
        kit_dir.parent.mkdir(parents=True, exist_ok=True)
        _log(log, f"Cloning official Dendra kit into {kit_dir}...")
        try:
            completed = _run_hidden([git, "clone", DENDRA_KIT_REPO, str(kit_dir)], timeout=900)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DependencyError(f"Could not clone Dendra kit: {exc}") from exc
        if completed.returncode != 0 or not script.is_file():
            detail = (completed.stderr or completed.stdout or "").strip()
            tail = " ".join(detail.splitlines()[-3:]) if detail else f"exit {completed.returncode}"
            raise DependencyError(f"Could not install Dendra kit: {tail}")
        _log(log, f"Installed Dendra kit at {kit_dir}")
    ensure_docker(log)
    bash = find_bash()
    if bash is None:
        git = find_git()
        if git is None:
            _winget_install(WINGET_GIT, log)
        bash = find_bash()
    if bash is None:
        raise DependencyError(
            "Bash (Git for Windows) is required to run the Dendra installer but was not found. "
            "Install Git for Windows, restart MinerHub and click Start again."
        )


def _docker_compose_ready(docker: str) -> bool:
    try:
        completed = _run_hidden([docker, "compose", "version"], timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _elevated_linux_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return []
    pkexec = shutil.which("pkexec")
    if pkexec:
        return [pkexec]
    sudo = shutil.which("sudo")
    if sudo:
        try:
            probe = _run_hidden([sudo, "-n", "true"], timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            probe = None
        if probe is not None and probe.returncode == 0:
            return [sudo, "-n"]
    raise DependencyError(
        "Administrator privileges are required to install missing Linux dependencies, but neither "
        "pkexec nor passwordless sudo is available."
    )


def _linux_install_packages(keys: list[str], log: Callable[[str], None] | None) -> None:
    manager = next(
        (name for name in ("apt-get", "dnf", "pacman") if shutil.which(name)),
        None,
    )
    if manager is None:
        raise DependencyError(
            "Cannot automatically install Linux dependencies: apt-get, dnf and pacman were not found."
        )
    packages: list[str] = []
    for key in keys:
        mapping = LINUX_PACKAGES.get(key, {})
        package = mapping.get(manager)
        if package and package not in packages:
            packages.append(package)
    if not packages:
        raise DependencyError(f"No package mapping for {', '.join(keys)} on {manager}.")
    if manager in ("apt-get", "dnf"):
        command = [manager, "install", "-y", *packages]
    else:
        command = [manager, "-S", "--noconfirm", *packages]
    command = [*_elevated_linux_prefix(), *command]
    _log(log, f"Installing Linux dependencies ({', '.join(packages)}) with {manager}...")
    try:
        completed = _run_hidden(command, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DependencyError(f"Could not install Linux packages {', '.join(packages)}: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        tail = " ".join(detail.splitlines()[-3:]) if detail else f"exit {completed.returncode}"
        raise DependencyError(f"Could not install Linux packages {', '.join(packages)}: {tail}")


def _ensure_linux_tools(keys: list[str], log: Callable[[str], None] | None) -> None:
    tool_names = {"git": "git", "curl": "curl", "ssh-keygen": "ssh-keygen", "bash": "bash"}
    missing = [key for key in keys if not shutil.which(tool_names[key])]
    if not missing:
        return
    _linux_install_packages(missing, log)
    still_missing = [key for key in missing if not shutil.which(tool_names[key])]
    if still_missing:
        raise DependencyError(
            f"Linux dependencies were installed but still not found on PATH: {', '.join(still_missing)}"
        )


def ensure_linux_docker(log: Callable[[str], None] | None = None) -> str:
    docker = find_docker()
    compose_ok = bool(docker) and _docker_compose_ready(docker)
    if docker is None or not compose_ok:
        packages: list[str] = []
        if docker is None:
            packages.append("docker")
        if not compose_ok:
            packages.append("compose")
        _linux_install_packages(packages, log)
        docker = find_docker()
    if docker is None:
        raise DependencyError("Docker was installed but the docker executable was not found.")
    if not _docker_ready(docker):
        try:
            prefix = _elevated_linux_prefix()
            _run_hidden([*prefix, "systemctl", "enable", "--now", "docker"], timeout=60)
        except (DependencyError, OSError, subprocess.TimeoutExpired):
            pass
    if not _docker_ready(docker):
        raise DependencyError(
            "Docker is installed but the Docker engine is not running. Start Docker and click Start again."
        )
    if not _docker_compose_ready(docker):
        raise DependencyError(
            "Docker Compose v2 is required for Dendra. Install the docker compose plugin and click Start again."
        )
    return docker


def ensure_linux_dendra_dependencies(
    kit_dir: Path,
    install_script: str,
    log: Callable[[str], None] | None = None,
) -> None:
    if not is_linux():
        return
    kit_dir = Path(kit_dir).expanduser()
    script = kit_dir / install_script
    if script.is_file():
        return
    _ensure_linux_tools(["git", "curl", "ssh-keygen", "bash"], log)
    git = shutil.which("git") or find_git()
    if git is None:
        raise DependencyError("Git is required to install the Dendra kit but was not found.")
    if kit_dir.exists():
        if any(kit_dir.iterdir()):
            raise DependencyError(
                f"Dendra kit directory exists but {install_script} is missing: {kit_dir}"
            )
        try:
            kit_dir.rmdir()
        except OSError as exc:
            raise DependencyError(f"Cannot prepare Dendra kit directory {kit_dir}: {exc}") from exc
    kit_dir.parent.mkdir(parents=True, exist_ok=True)
    _log(log, f"Cloning official Dendra kit into {kit_dir}...")
    try:
        completed = _run_hidden([git, "clone", DENDRA_KIT_REPO, str(kit_dir)], timeout=900)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DependencyError(f"Could not clone Dendra kit: {exc}") from exc
    if completed.returncode != 0 or not script.is_file():
        detail = (completed.stderr or completed.stdout or "").strip()
        tail = " ".join(detail.splitlines()[-3:]) if detail else f"exit {completed.returncode}"
        raise DependencyError(f"Could not install Dendra kit: {tail}")
    _log(log, f"Installed Dendra kit at {kit_dir}")
    ensure_linux_docker(log)


def ensure_coin_dependencies(
    coin: CoinConfig,
    settings: Settings,
    log: Callable[[str], None] | None = None,
) -> None:
    if coin.runner == "srbminer":
        try:
            binary = settings.path("srbminer")
        except ConfigError as exc:
            raise DependencyError(str(exc)) from exc
        ensure_srbminer(binary, log=log)
    elif coin.runner == "dendra":
        try:
            kit_dir = settings.path("dendra_kit")
        except ConfigError as exc:
            raise DependencyError(str(exc)) from exc
        script = str(coin.option("install_script"))
        if is_windows():
            ensure_dendra_dependencies(kit_dir, script, log=log)
        elif is_linux():
            ensure_linux_dendra_dependencies(kit_dir, script, log=log)
