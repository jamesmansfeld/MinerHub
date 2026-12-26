from __future__ import annotations

import json
import os
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path


def _to_decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


class SessionMinedStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._coins: dict[str, dict] = {}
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
        for coin_id, entry in coins.items():
            if isinstance(coin_id, str) and isinstance(entry, dict):
                self._coins[coin_id] = entry

    def _save(self) -> None:
        payload = {"coins": self._coins}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temp_name = tempfile.mkstemp(
                prefix=".session-mined-", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(payload, stream, indent=2, sort_keys=True)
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
            pass

    def sync(self, coin_id: str, session_key: str, balance: Decimal | None) -> Decimal | None:
        entry = self._coins.get(coin_id)
        if not isinstance(entry, dict) or entry.get("session_key") != session_key:
            if balance is None:
                self._coins[coin_id] = {
                    "session_key": session_key,
                    "baseline": None,
                    "mined": "0",
                }
                self._save()
                return None
            self._coins[coin_id] = {
                "session_key": session_key,
                "baseline": str(balance),
                "mined": "0",
            }
            self._save()
            return Decimal(0)

        baseline = _to_decimal(entry.get("baseline"))
        mined = _to_decimal(entry.get("mined")) or Decimal(0)
        if balance is None:
            return mined if baseline is not None else None
        if baseline is None:
            entry["baseline"] = str(balance)
            entry["mined"] = str(mined)
            self._save()
            return mined
        delta = balance - baseline
        if delta > 0:
            mined += delta
            entry["baseline"] = str(balance)
            entry["mined"] = str(mined)
            self._save()
        elif delta < 0:
            entry["baseline"] = str(balance)
            self._save()
        return mined

    def prune(self, keep_coin_ids: set[str]) -> None:
        stale = [coin_id for coin_id in self._coins if coin_id not in keep_coin_ids]
        if not stale:
            return
        for coin_id in stale:
            self._coins.pop(coin_id, None)
        self._save()

    def get(self, coin_id: str, session_key: str) -> Decimal | None:
        entry = self._coins.get(coin_id)
        if not isinstance(entry, dict) or entry.get("session_key") != session_key:
            return None
        if _to_decimal(entry.get("baseline")) is None:
            return None
        return _to_decimal(entry.get("mined")) or Decimal(0)
