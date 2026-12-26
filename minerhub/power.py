from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .process_utils import hidden_process_kwargs


class PowerError(Exception):
    pass


@dataclass(frozen=True)
class PowerSample:
    power_w: float
    duration_s: float


def parse_nvidia_smi_power(text: str) -> PowerSample:
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if "Power Samples" in line), None)
    if start is None:
        raise PowerError("Power Samples section not found in nvidia-smi output")
    duration = None
    average = None
    for line in lines[start + 1 : start + 12]:
        stripped = line.strip()
        if not stripped or stripped.startswith("GPU Memory"):
            break
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key = key.strip()
        value = value.strip()
        if key == "Duration":
            match = re.match(r"([0-9.]+)\s*sec", value)
            if match:
                duration = float(match.group(1))
        elif key == "Avg":
            match = re.match(r"([0-9.]+)\s*W", value)
            if match:
                average = float(match.group(1))
    if duration is None or average is None:
        raise PowerError("Power Samples readings are not available")
    if duration <= 0 or average < 0 or not math.isfinite(average):
        raise PowerError("Power Samples readings are not valid")
    return PowerSample(power_w=average, duration_s=duration)


def sample_nvidia_smi_power() -> tuple[float, float]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        completed = subprocess.run(
            ["nvidia-smi", "-q", "-d", "POWER"],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            **hidden_process_kwargs(),
        )
    except FileNotFoundError as exc:
        raise PowerError("nvidia-smi was not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise PowerError("nvidia-smi power query timed out") from exc
    except OSError as exc:
        raise PowerError(f"cannot run nvidia-smi: {exc}") from exc
    if completed.returncode != 0:
        raise PowerError(f"nvidia-smi exited {completed.returncode}")
    sample = parse_nvidia_smi_power(completed.stdout or "")
    return sample.power_w, sample.duration_s


class EnergyStore:
    def __init__(self, path: Path, save_interval_s: float = 15.0) -> None:
        self.path = Path(path)
        self.save_interval_s = save_interval_s
        self.entries: dict[str, dict] = {}
        self._dirty = False
        self._last_save = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        coins = data.get("coins") if isinstance(data, dict) else None
        if not isinstance(coins, dict):
            return
        for coin_id, value in coins.items():
            if not isinstance(coin_id, str):
                continue
            if isinstance(value, dict):
                try:
                    kwh = float(value.get("kwh", 0.0))
                except (TypeError, ValueError):
                    continue
                if kwh < 0 or not math.isfinite(kwh):
                    continue
                session_key = value.get("session_key")
                if session_key is not None and not isinstance(session_key, str):
                    session_key = None
                self.entries[coin_id] = {"session_key": session_key, "kwh": kwh}
            else:
                try:
                    kwh = float(value)
                except (TypeError, ValueError):
                    continue
                if kwh > 0 and math.isfinite(kwh):
                    self.entries[coin_id] = {"session_key": None, "kwh": kwh}

    @property
    def totals(self) -> dict[str, float]:
        return {coin_id: float(entry.get("kwh", 0.0)) for coin_id, entry in self.entries.items()}

    def get(self, coin_id: str, session_key: str | None = None) -> float:
        entry = self.entries.get(coin_id)
        if not isinstance(entry, dict):
            return 0.0
        if session_key is not None and entry.get("session_key") != session_key:
            return 0.0
        try:
            return float(entry.get("kwh", 0.0))
        except (TypeError, ValueError):
            return 0.0

    def session_key(self, coin_id: str) -> str | None:
        entry = self.entries.get(coin_id)
        if not isinstance(entry, dict):
            return None
        value = entry.get("session_key")
        return value if isinstance(value, str) else None

    def sync(self, coin_id: str, session_key: str) -> float:
        entry = self.entries.get(coin_id)
        if not isinstance(entry, dict) or entry.get("session_key") != session_key:
            self.entries[coin_id] = {"session_key": session_key, "kwh": 0.0}
            self._dirty = True
            self.flush()
        return self.get(coin_id, session_key)

    def add(self, coin_id: str, kwh: float, session_key: str | None = None) -> None:
        if kwh <= 0 or not math.isfinite(kwh):
            return
        if session_key is not None:
            self.sync(coin_id, session_key)
        elif coin_id not in self.entries:
            self.entries[coin_id] = {"session_key": None, "kwh": 0.0}
        entry = self.entries[coin_id]
        try:
            current = float(entry.get("kwh", 0.0))
        except (TypeError, ValueError):
            current = 0.0
        entry["kwh"] = current + kwh
        self._dirty = True
        self.flush()

    def prune(self, keep_coin_ids: set[str]) -> None:
        stale = [coin_id for coin_id in self.entries if coin_id not in keep_coin_ids]
        if not stale:
            return
        for coin_id in stale:
            self.entries.pop(coin_id, None)
        self._dirty = True
        self.flush()

    def flush(self, force: bool = False) -> None:
        if not self._dirty:
            return
        now = time.monotonic()
        if not force and self._last_save and (now - self._last_save) < self.save_interval_s:
            return
        payload = {
            "coins": {
                key: {
                    "session_key": entry.get("session_key"),
                    "kwh": round(float(entry.get("kwh", 0.0)), 9),
                }
                for key, entry in sorted(self.entries.items())
            }
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temp_name = tempfile.mkstemp(
                prefix=".energy-", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(payload, stream, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp_name, self.path)
            except OSError:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
        except OSError:
            return
        self._dirty = False
        self._last_save = now
