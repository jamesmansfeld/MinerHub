from __future__ import annotations

import os
import shlex
import shutil
import sys
from pathlib import Path

from .theme import asset_path


def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "autostart" / "minerhub.desktop"


def _launch_command() -> str:
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return shlex.quote(appimage)
    if getattr(sys, "frozen", False):
        return shlex.quote(str(Path(sys.executable).resolve()))
    script = Path(sys.argv[0])
    if script.name.startswith("minerhub-gui"):
        candidate = script if script.is_absolute() else (Path.cwd() / script)
        if candidate.exists():
            return shlex.quote(str(candidate.resolve()))
    found = shutil.which("minerhub-gui")
    if found:
        return shlex.quote(str(Path(found).resolve()))
    return f"{shlex.quote(str(Path(sys.executable).resolve()))} -m minerhub"


def _windows_launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    return f'"{Path(sys.executable).resolve()}" -m minerhub'


def _apply_windows_autostart(enabled: bool) -> Path | None:
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    location = Path("HKCU:\\" + key_path)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "MinerHub", 0, winreg.REG_SZ, _windows_launch_command())
            return location
        try:
            winreg.DeleteValue(key, "MinerHub")
        except FileNotFoundError:
            pass
    return None


def apply_autostart(enabled: bool) -> Path | None:
    if os.name == "nt":
        return _apply_windows_autostart(enabled)
    path = autostart_file()
    if not enabled:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    icon = asset_path("minerhub-icon.png")
    content = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=MinerHub",
            "Comment=GPU mining manager",
            f"Exec={_launch_command()}",
            f"Icon={icon}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ]
    )
    path.write_text(content, encoding="utf-8")
    return path
