from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from PySide6.QtWidgets import QApplication, QMessageBox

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


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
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
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
