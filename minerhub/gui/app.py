from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import __version__
from ..changelog import format_release_notes, mark_version_seen, pending_releases
from ..config import ConfigError
from ..defaults import ensure_fresh_config
from ..manager import ManagerError
from ..theme import apply_theme
from .main_window import MainWindow


def default_config_dir():
    from ..cli import default_config_dir as cli_default_config_dir

    return cli_default_config_dir()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="minerhub-gui", description="MinerHub desktop app")
    parser.add_argument(
        "--config-dir",
        default=None,
        help="directory containing settings.yaml and coins/ (default: ./config)",
    )
    return parser


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MinerHub.MinerHub")
    except Exception:
        pass


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _set_windows_app_id()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("MinerHub")
    app.setApplicationDisplayName("MinerHub")
    app.setDesktopFileName("minerhub")
    apply_theme(app)
    config_dir = Path(args.config_dir).expanduser() if args.config_dir else default_config_dir()
    try:
        if not (config_dir / "settings.yaml").exists() or not (config_dir / "coins").is_dir():
            ensure_fresh_config(config_dir)
        window = MainWindow(config_dir)
    except (ConfigError, ManagerError) as exc:
        QMessageBox.critical(None, "MinerHub", f"Cannot start MinerHub:\n{exc}")
        return 2
    window.show()
    state_dir = window.manager.settings.resolved_state_dir
    QTimer.singleShot(0, lambda: show_update_log(window, state_dir))
    return app.exec()


def show_update_log(window: MainWindow, state_dir: Path) -> None:
    releases = pending_releases(state_dir, __version__)
    if not releases:
        return
    box = QMessageBox(window)
    box.setWindowTitle("MinerHub update log")
    box.setIcon(QMessageBox.Icon.Information)
    box.setText(f"MinerHub {__version__} - What's new")
    box.setInformativeText(format_release_notes(releases))
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()
    mark_version_seen(state_dir, __version__)


if __name__ == "__main__":
    raise SystemExit(main())
