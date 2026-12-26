from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

try:
    from .process_utils import hidden_process_kwargs
except ImportError:
    from process_utils import hidden_process_kwargs

ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PREFIX_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+?)(?:-\d+)?\s+\|\s?(.*)$")
NODE_MODULE_RE = re.compile(r"\bmodule=(?:p2p|pex|addrbook|rpc|blocksync|statesync)\b", re.IGNORECASE)
NODE_CONNECTION_RE = re.compile(
    r"(?i)\b(?:peer|peers|p2p|pex|dial|dialing|dialed|listen|listening|"
    r"connection|connections|connected|disconnect|disconnected|inbound|outbound|"
    r"external_address)\b"
)
OLLAMA_USAGE_MARKERS = ("[GIN]", "print_timing", "serve-guard")
CONNECTION_BLOCKS = ("capacity", "identity", "p2p", "registration", "telemetry")
USAGE_BLOCKS = ("models", "engine", "hardware", "presence", "disk", "judge", "reveal")
STATUS_INTERVAL_S = 30.0
STATUS_SNAPSHOT_EVERY_S = 300.0


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "")


def split_compose_line(line: str) -> tuple[str | None, str]:
    cleaned = strip_ansi(line).rstrip("\n")
    match = PREFIX_RE.match(cleaned)
    if not match:
        return None, cleaned.strip()
    return match.group(1).lower(), match.group(2).strip()


class LogFilter:
    def __init__(self) -> None:
        self._last_upnp: str | None = None
        self._last_compose: str | None = None

    def keep(self, service: str | None, content: str) -> bool:
        if service is None or service == "compose":
            if content == self._last_compose:
                return False
            self._last_compose = content
            return True
        if service == "miner":
            return True
        if service == "ollama":
            return any(marker in content for marker in OLLAMA_USAGE_MARKERS)
        if service == "node":
            if "module=" in content:
                return bool(NODE_MODULE_RE.search(content))
            return bool(NODE_CONNECTION_RE.search(content))
        if service.startswith("upnp"):
            if content == self._last_upnp:
                return False
            self._last_upnp = content
            return True
        return True


def clean_log_line(line: str) -> str:
    return strip_ansi(line).rstrip("\n")


def _compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _stamp(now: dt.datetime | None = None) -> str:
    current = now or dt.datetime.now(dt.timezone.utc)
    return current.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def status_entries(status: dict[str, Any]) -> list[tuple[str, str]]:
    blocks = status.get("blocks")
    if not isinstance(blocks, dict):
        blocks = status if isinstance(status, dict) else {}
    entries: list[tuple[str, str]] = []
    for name in CONNECTION_BLOCKS:
        if name in blocks:
            entries.append(
                (f"connection:{name}", f"[minerhub] connection {name} {_compact(blocks[name])}")
            )
    jobs = blocks.get("jobs")
    if isinstance(jobs, dict) and "relay_poll" in jobs:
        entries.append(
            (
                "connection:relay_poll",
                f"[minerhub] connection relay_poll {_compact(jobs['relay_poll'])}",
            )
        )
    for name in USAGE_BLOCKS:
        if name in blocks:
            entries.append((f"usage:{name}", f"[minerhub] usage {name} {_compact(blocks[name])}"))
    if jobs is not None:
        entries.append(("usage:jobs", f"[minerhub] usage jobs {_compact(jobs)}"))
    return entries


def format_status_lines(
    status: dict[str, Any],
    now: dt.datetime | None = None,
) -> list[str]:
    stamp = _stamp(now)
    return [f"{stamp} {line}" for _key, line in status_entries(status)]


class LogWriter:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self.path, "a", encoding="utf-8", errors="replace", buffering=1)
        self._lock = threading.Lock()

    def write(self, lines: list[str] | str) -> None:
        if isinstance(lines, str):
            lines = [lines]
        if not lines:
            return
        with self._lock:
            for line in lines:
                self._handle.write(line.rstrip("\n") + "\n")
            self._handle.flush()

    def close(self) -> None:
        with self._lock:
            try:
                self._handle.close()
            except OSError:
                pass


def fetch_status(project: str, cwd: Path, timeout: float = 20.0) -> tuple[dict[str, Any] | None, str | None]:
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "exec",
        "-T",
        "miner",
        "dendra-miner",
        "status",
        "--json",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            **hidden_process_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return None, detail or f"status exited {completed.returncode}"
    try:
        parsed = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid status JSON: {exc}"
    if not isinstance(parsed, dict):
        return None, "status JSON is not an object"
    return parsed, None


class StatusPublisher(threading.Thread):
    def __init__(
        self,
        writer: LogWriter,
        project: str,
        cwd: Path,
        stop_event: threading.Event,
        interval: float,
        snapshot_every: float = STATUS_SNAPSHOT_EVERY_S,
    ) -> None:
        super().__init__(daemon=True)
        self.writer = writer
        self.project = project
        self.cwd = cwd
        self.stop_event = stop_event
        self.interval = interval
        self.snapshot_every = snapshot_every
        self._seen: dict[str, str] = {}
        self._last_snapshot = 0.0
        self._last_error: str | None = None

    def run(self) -> None:
        while not self.stop_event.is_set():
            status, error = fetch_status(self.project, self.cwd)
            if status is not None:
                self._last_error = None
                current_time = time.monotonic()
                force_snapshot = (current_time - self._last_snapshot) >= self.snapshot_every
                if force_snapshot:
                    self._last_snapshot = current_time
                entries = status_entries(status)
                changed = [
                    line for key, line in entries if force_snapshot or self._seen.get(key) != line
                ]
                self._seen = {key: line for key, line in entries}
                if changed:
                    stamp = _stamp()
                    self.writer.write([f"{stamp} {line}" for line in changed])
            else:
                message = error or "status unavailable"
                if message != self._last_error:
                    self._last_error = message
                    self.writer.write(f"{_stamp()} [minerhub] status unavailable: {message}")
            if self.stop_event.wait(self.interval):
                break


def follow_logs(
    writer: LogWriter,
    project: str,
    cwd: Path,
    stop_event: threading.Event,
) -> int:
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "logs",
        "--follow",
        "--tail",
        "0",
        "--no-color",
        "--timestamps",
    ]
    try:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            **hidden_process_kwargs(create_process_group=True),
        )
    except OSError as exc:
        writer.write(f"{_stamp()} [minerhub] log stream failed: {exc}")
        return 1
    log_filter = LogFilter()

    def stop_process(*_args) -> None:
        stop_event.set()
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    previous_term = signal.getsignal(signal.SIGTERM)
    previous_int = signal.getsignal(signal.SIGINT)
    try:
        signal.signal(signal.SIGTERM, stop_process)
        signal.signal(signal.SIGINT, stop_process)
    except (ValueError, OSError):
        previous_term = None
        previous_int = None

    try:
        assert process.stdout is not None
        for raw_line in process.stdout:
            if stop_event.is_set():
                break
            service, content = split_compose_line(raw_line)
            if not log_filter.keep(service, content):
                continue
            cleaned = clean_log_line(raw_line)
            if service is None:
                cleaned = f"[compose] {cleaned}"
            writer.write(cleaned)
    finally:
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
        try:
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)
        except (ValueError, OSError, TypeError):
            pass
    return 0


def run_follower(
    log_path: Path,
    project: str,
    cwd: Path,
    status_interval: float = STATUS_INTERVAL_S,
) -> int:
    writer = LogWriter(log_path)
    stop_event = threading.Event()
    writer.write(
        f"{_stamp()} [minerhub] streaming Dendra logs: miner output, node connections, "
        "Ollama request/generation usage, and periodic status snapshots."
    )
    publisher = StatusPublisher(writer, project, cwd, stop_event, max(1.0, status_interval))
    publisher.start()
    try:
        code = follow_logs(writer, project, cwd, stop_event)
    finally:
        stop_event.set()
        publisher.join(timeout=5)
        writer.write(f"{_stamp()} [minerhub] Dendra log stream stopped.")
        writer.close()
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stream filtered Dendra docker compose logs and status")
    parser.add_argument("--log-path", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--status-interval", type=float, default=STATUS_INTERVAL_S)
    args = parser.parse_args(argv)
    return run_follower(
        Path(args.log_path).expanduser(),
        args.project,
        Path(args.cwd).expanduser(),
        args.status_interval,
    )


if __name__ == "__main__":
    sys.exit(main())
