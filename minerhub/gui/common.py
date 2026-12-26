from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..manager import ActionResult


def format_uptime(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def label(text: str = "", object_name: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if object_name:
        widget.setObjectName(object_name)
    return widget


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class Card(QFrame):
    def __init__(self, object_name: str = "Card", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(18, 16, 18, 16)
        self.layout.setSpacing(10)


class Badge(QLabel):
    def __init__(self, text: str = "", kind: str = "stopped", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_state(kind, text)

    def set_state(self, kind: str, text: str | None = None) -> None:
        mapping = {
            "running": "BadgeRunning",
            "stopped": "BadgeStopped",
            "unknown": "BadgeWarn",
            "warn": "BadgeWarn",
            "dry": "BadgeDryRun",
            "live": "BadgeLive",
        }
        self.setObjectName(mapping.get(kind, "BadgeStopped"))
        if text is not None:
            self.setText(text)
        repolish(self)


class PageHeading(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.title_label = label(title, "PageTitle")
        self.subtitle_label = label(subtitle, "PageSubtitle")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        layout.addWidget(self.subtitle_label)


class ActionOutput(QPlainTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ActionOutput")
        self.setReadOnly(True)
        self.setMaximumHeight(120)
        self.setVisible(False)

    def show_result(self, result: ActionResult) -> None:
        lines = list(result.messages)
        for command in result.commands:
            lines.append(f"$ {command.display()}")
        self.setVisible(bool(lines))
        self.setPlainText("\n".join(lines))
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def show_error(self, message: str) -> None:
        self.setVisible(True)
        self.setPlainText(message)

    def show_message(self, message: str) -> None:
        self.setVisible(True)
        self.setPlainText(message)


def read_log_tail(path: Path, max_lines: int = 400, max_bytes: int = 65536) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return "\n".join(lines)


class BackgroundTask(QThread):
    succeeded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, token: str, fn: Callable[[], Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.token = token
        self.fn = fn

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:
            self.failed.emit(self.token, str(exc))
        else:
            self.succeeded.emit(self.token, result)


def horizontal(container: QWidget, spacing: int = 10) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    container.setLayout(layout)
    return layout
