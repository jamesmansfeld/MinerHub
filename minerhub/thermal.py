from __future__ import annotations

import os
import signal
import time
from typing import Callable

THROTTLE_TEMP_C = 70.0
RESUME_TEMP_C = 60.0
THROTTLE_ACTIVE_S = 0.25
THROTTLE_PAUSE_S = 0.75


def _signal_group(pid: int, sig: int) -> None:
    if not pid or pid <= 1:
        return
    try:
        os.killpg(pid, sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        os.kill(pid, sig)
    except OSError:
        pass


def pause_process_group(pid: int) -> None:
    if not pid or pid <= 1:
        return
    if os.name == "nt":
        try:
            import psutil

            psutil.Process(pid).suspend()
        except Exception:
            pass
        return
    _signal_group(pid, signal.SIGSTOP)


def resume_process_group(pid: int) -> None:
    if not pid or pid <= 1:
        return
    if os.name == "nt":
        try:
            import psutil

            psutil.Process(pid).resume()
        except Exception:
            pass
        return
    _signal_group(pid, signal.SIGCONT)


class ThermalThrottle:
    def __init__(
        self,
        pause_fn: Callable[[int], None] = pause_process_group,
        resume_fn: Callable[[int], None] = resume_process_group,
        clock: Callable[[], float] = time.monotonic,
        throttle_temp: float = THROTTLE_TEMP_C,
        resume_temp: float = RESUME_TEMP_C,
        active_s: float = THROTTLE_ACTIVE_S,
        pause_s: float = THROTTLE_PAUSE_S,
    ) -> None:
        self._pause = pause_fn
        self._resume = resume_fn
        self._clock = clock
        self.throttle_temp = throttle_temp
        self.resume_temp = resume_temp
        self.active_s = active_s
        self.pause_s = pause_s
        self._pid: int | None = None
        self._paused = False
        self._phase_end = 0.0

    @property
    def throttled(self) -> bool:
        return self._pid is not None

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def pid(self) -> int | None:
        return self._pid

    def release(self) -> None:
        if self._paused and self._pid is not None:
            self._resume(self._pid)
        self._pid = None
        self._paused = False
        self._phase_end = 0.0

    def _begin(self, pid: int) -> None:
        self._pid = pid
        self._paused = False
        self._pause(pid)
        self._paused = True
        self._phase_end = self._clock() + self.pause_s

    def update(self, temperature: float | None, pid: int | None) -> bool:
        if pid is None:
            self.release()
            return False
        if pid != self._pid:
            self.release()
            if temperature is not None and temperature >= self.throttle_temp:
                self._begin(pid)
            return self.throttled
        if temperature is None:
            return self.throttled
        if not self.throttled:
            if temperature >= self.throttle_temp:
                self._begin(pid)
        elif temperature < self.resume_temp:
            self.release()
        return self.throttled

    def tick(self) -> None:
        if not self.throttled or self._pid is None:
            return
        now = self._clock()
        if now < self._phase_end:
            return
        pid = self._pid
        if self._paused:
            self._resume(pid)
            self._paused = False
            self._phase_end = now + self.active_s
        else:
            self._pause(pid)
            self._paused = True
            self._phase_end = now + self.pause_s
