from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import __version__

SEEN_FILE_NAME = "update_seen.json"


@dataclass(frozen=True)
class ReleaseNotes:
    version: str
    title: str
    changes: tuple[str, ...]


RELEASES: tuple[ReleaseNotes, ...] = (
    ReleaseNotes(
        version="1.1.3",
        title="Separate platform releases and background updates",
        changes=(
            "Separate Windows and Linux GitHub releases: Windows releases use tags like "
            "v1.1.3-windows and contain a standalone MinerHub.exe only; Linux releases use tags "
            "like v1.1.3-linux and contain an AppImage only. The updater now scans the release list "
            "and only considers the matching platform tag and matching asset type (EXE for Windows, "
            "AppImage for Linux); generic or mixed releases, zips, and wrong-platform assets are ignored.",
            "Background auto-updates: startup and periodic checks download and verify the update in "
            "the background, then install and restart automatically. Linux atomically replaces the "
            "AppImage and relaunches it with the original command-line arguments; Windows stages the "
            "new EXE, lets a hidden PowerShell helper swap it after exit, and relaunches it with the "
            "original arguments.",
            "Active mining sessions are preserved across an update restart: the old GUI closes without "
            "stopping SRBMiner processes or Dendra containers, persists state/energy, and the new "
            "version reattaches to running miners, PIDs/containers, logs, thermal protection and "
            "the Mined this session baseline.",
            "Automatic dependency installation on both platforms: SRBMiner-Multi is downloaded from "
            "the official GitHub release with size/SHA-256 verification and extracted on first live "
            "start on Windows/Linux; Dendra installs/clones missing Git, curl, ssh-keygen, bash, "
            "Docker/Compose and the official kit using winget on Windows or apt-get/dnf/pacman via "
            "root/pkexec/passwordless sudo on Linux, then reports any restart/elevation requirement.",
            "The Dashboard is now vertically scrollable on both platforms whenever the window is "
            "shorter than the dashboard content.",
            "Coins that expose an identity now show a copiable Miner ID string (Dendra dm1... id) "
            "on the Dashboard with a Copy button and in the Coins detail card.",
            "Update availability is asset-type strict: Linux only offers an update when the Linux "
            "release has an AppImage; Windows only offers one when the Windows release has an EXE.",
            "Build/UI refinements carried in this release: Windows standalone EXE uses the same "
            "Arimo/DejaVu fonts and Fusion styling as Linux, no console terminal flashes for "
            "background probes, native AppUserModelID, PE version/manifest metadata, and optional "
            "signtool signing support in windows/build.ps1.",
        ),
    ),
    ReleaseNotes(
        version="1.1.2",
        title="Windows-only hotfix",
        changes=(
            "Windows-only hotfix: all background probe processes (Docker status, nvidia-smi power "
            "sampling, icacls ACL calls and updater helpers) now run with CREATE_NO_WINDOW and a "
            "hidden STARTUPINFO, eliminating the recurring terminal flash.",
            "Added a native Windows AppUserModelID for correct taskbar identity. Linux functionality "
            "is unchanged in this hotfix.",
        ),
    ),
    ReleaseNotes(
        version="1.1.1",
        title="Windows hotfix",
        changes=(
            "All currencies now use the wallet address configured in Wallet settings for payouts. "
            "Dendra starts with --no-auto-stake so mining income goes directly to the configured "
            "dendra1... wallet instead of being held on the machine key.",
            "Removed the LIVE label from the application header. The DRY-RUN badge still appears "
            "while dry-run mode is enabled.",
            "Bundled the same Arimo and DejaVu fonts used on Linux with the Windows build so Windows "
            "renders the interface, symbols and logs identically instead of showing missing-glyph "
            "boxes.",
            "Added this one-time update log showing what changed after an update.",
        ),
    ),
    ReleaseNotes(
        version="1.1.0",
        title="Automatic updates and Dendra logs",
        changes=(
            "Added automatic update checks for packaged Windows builds and Linux AppImages, with "
            "SHA-256 verification and Windows folder-swap helper support.",
            "Added live Dendra log streaming covering miner output, node p2p/pex connections, "
            "Ollama request and token-generation usage, UPnP messages, and periodic connection/usage "
            "status snapshots.",
            "Added the detailed README documentation.",
        ),
    ),
    ReleaseNotes(
        version="1.0.0",
        title="Initial release",
        changes=(
            "MinerHub 1.0.0: desktop mining manager with SRBMiner and Dendra runners, pool selection, "
            "portfolio and wallet views, dry-run mode, thermal protection, custody vault and GPLv3 license.",
        ),
    ),
)


def _version_key(value: str) -> tuple[int, ...]:
    text = str(value).strip().lstrip("vV")
    parts: list[int] = []
    for part in text.split("."):
        digits = ""
        for char in part:
            if char.isdigit():
                digits += char
            else:
                break
        if not digits:
            break
        parts.append(int(digits))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def releases_between(previous: str | None, current: str) -> tuple[ReleaseNotes, ...]:
    current_key = _version_key(current)
    if previous is None or not str(previous).strip():
        return tuple(note for note in RELEASES if _version_key(note.version) == current_key)
    previous_key = _version_key(previous)
    if previous_key >= current_key:
        return ()
    selected = [
        note
        for note in RELEASES
        if previous_key < _version_key(note.version) <= current_key
    ]
    selected.sort(key=lambda note: _version_key(note.version))
    return tuple(selected)


def _seen_path(state_dir: Path) -> Path:
    return Path(state_dir) / SEEN_FILE_NAME


def read_seen_version(state_dir: Path) -> str | None:
    try:
        data = json.loads(_seen_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if isinstance(data, dict):
        value = data.get("version")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def mark_version_seen(state_dir: Path, version: str) -> None:
    destination = _seen_path(Path(state_dir))
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".update-seen-", suffix=".tmp", dir=str(destination.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": version}, handle)
                handle.write("\n")
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            os.replace(temp_name, destination)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    except OSError:
        pass


def pending_releases(state_dir: Path, current_version: str = __version__) -> tuple[ReleaseNotes, ...]:
    current_key = _version_key(current_version)
    seen = read_seen_version(state_dir)
    if seen is not None and _version_key(seen) >= current_key:
        return ()
    return releases_between(seen, current_version)


def format_release_notes(releases: tuple[ReleaseNotes, ...]) -> str:
    sections: list[str] = []
    for release in reversed(releases):
        lines = [f"MinerHub {release.version} - {release.title}"]
        lines.extend(f"  - {change}" for change in release.changes)
        sections.append("\n".join(lines))
    return "\n\n".join(sections)
