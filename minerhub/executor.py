from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class ExecutorError(Exception):
    pass


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        parts = [part.strip() for part in (self.stdout, self.stderr) if part and part.strip()]
        return "\n".join(parts)

    def tail(self, lines: int = 8) -> str:
        output = self.output
        if not output:
            return ""
        return "\n".join(output.splitlines()[-lines:])


def read_tail(path: Path, lines: int = 8, max_bytes: int = 8192) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


class SystemExecutor:
    def run(
        self,
        argv: Sequence[str],
        cwd: Path | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        args = [str(arg) for arg in argv]
        try:
            completed = subprocess.run(
                args,
                cwd=None if cwd is None else str(cwd),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        except FileNotFoundError as exc:
            raise ExecutorError(f"command not found: {args[0]}") from exc
        except PermissionError as exc:
            raise ExecutorError(f"permission denied: {args[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExecutorError(f"command timed out after {timeout}s: {shlex.join(args)}") from exc
        except OSError as exc:
            raise ExecutorError(f"cannot run {args[0]}: {exc}") from exc
        return CommandResult(args, completed.returncode, completed.stdout or "", completed.stderr or "")

    def spawn(self, argv: Sequence[str], cwd: Path | None = None, log_path: Path | None = None) -> int:
        args = [str(arg) for arg in argv]
        log_handle = None
        try:
            if log_path is not None:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_handle = open(log_path, "ab", buffering=0)
                stdout_target = log_handle
            else:
                stdout_target = subprocess.DEVNULL
            options = {
                "cwd": None if cwd is None else str(cwd),
                "stdin": subprocess.DEVNULL,
                "stdout": stdout_target,
                "stderr": subprocess.STDOUT,
                "close_fds": True,
            }
            if os.name == "nt":
                options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                    subprocess, "CREATE_NO_WINDOW", 0
                )
            else:
                options["start_new_session"] = True
            process = subprocess.Popen(args, **options)
        except FileNotFoundError as exc:
            raise ExecutorError(f"executable not found: {args[0]}") from exc
        except PermissionError as exc:
            raise ExecutorError(f"permission denied: {args[0]}") from exc
        except OSError as exc:
            raise ExecutorError(f"cannot start {args[0]}: {exc}") from exc
        finally:
            if log_handle is not None:
                log_handle.close()
        return process.pid

    def start_ticks(self, pid: int) -> int | None:
        if os.name == "nt":
            try:
                import psutil

                return int(round(psutil.Process(int(pid)).create_time() * 1000))
            except Exception:
                return None
        try:
            data = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        end = data.rfind(")")
        if end == -1:
            return None
        fields = data[end + 2 :].split()
        if len(fields) <= 19:
            return None
        try:
            return int(fields[19])
        except ValueError:
            return None

    def alive(self, pid: int | None, start_ticks: int | None = None) -> bool:
        if not pid or pid <= 1:
            return False
        if os.name == "nt":
            try:
                import psutil

                process = psutil.Process(int(pid))
                if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                    return False
                if start_ticks is not None:
                    current = int(round(process.create_time() * 1000))
                    if current != int(start_ticks):
                        return False
                return True
            except Exception:
                return False
        try:
            reaped_pid, _ = os.waitpid(pid, os.WNOHANG)
            if reaped_pid == pid:
                return False
        except (ChildProcessError, OSError):
            pass
        try:
            data = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        end = data.rfind(")")
        if end == -1:
            return False
        fields = data[end + 2 :].split()
        if not fields or fields[0] == "Z":
            return False
        if start_ticks is not None:
            if len(fields) <= 19:
                return False
            try:
                if int(fields[19]) != int(start_ticks):
                    return False
            except ValueError:
                return False
        return True

    def terminate(self, pid: int, timeout: float, start_ticks: int | None = None) -> bool:
        if not self.alive(pid, start_ticks):
            return True
        if os.name == "nt":
            try:
                import psutil

                process = psutil.Process(int(pid))
            except Exception:
                return not self.alive(pid, start_ticks)
            try:
                process.terminate()
                process.wait(timeout=max(0.1, timeout))
                return True
            except Exception:
                pass
            try:
                process.kill()
                process.wait(timeout=5)
            except Exception:
                pass
            return not self.alive(pid, start_ticks)
        self._signal(pid, signal.SIGCONT)
        self._signal(pid, signal.SIGTERM)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive(pid, start_ticks):
                return True
            time.sleep(0.05)
        self._signal(pid, signal.SIGKILL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if not self.alive(pid, start_ticks):
                return True
            time.sleep(0.05)
        return not self.alive(pid, start_ticks)

    @staticmethod
    def _signal(pid: int, sig: int) -> None:
        try:
            os.killpg(pid, sig)
            return
        except ProcessLookupError:
            pass
        except PermissionError:
            pass
        except OSError:
            pass
        try:
            os.kill(pid, sig)
        except OSError:
            pass
