from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from .config import CoinConfig
from .process_utils import hidden_process_kwargs


def _hidden_runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    if os.name == "nt":
        options = hidden_process_kwargs()
        options.update(kwargs)
        options["creationflags"] = (
            int(options.get("creationflags", 0))
            | int(hidden_process_kwargs().get("creationflags", 0))
        )
        kwargs = options
    return subprocess.run(command, **kwargs)

if os.name == "nt":
    VAULT_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "MinerHub"
else:
    VAULT_DIR = Path("/var/lib/minerhub")
VAULT_PATH = VAULT_DIR / "vault.json"
HELPER_SCRIPT = Path(__file__).resolve().parent / "vault_helper.py"
HELPER_PYTHON_CANDIDATES = (sys.executable, "/usr/bin/python3")


def _windows_is_admin() -> bool:
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class VaultError(Exception):
    pass


def pick_helper_python() -> str:
    for candidate in HELPER_PYTHON_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    return sys.executable


def vault_exists(path: Path = VAULT_PATH) -> bool:
    try:
        return Path(path).is_file()
    except OSError:
        return False


def build_initial_payload(coins: dict[str, CoinConfig]) -> dict[str, Any]:
    coin_rows: dict[str, Any] = {}
    for coin in coins.values():
        coin_rows[coin.id] = {
            "name": coin.name,
            "ticker": coin.ticker,
            "runner": coin.runner,
            "algorithm": coin.options.get("algorithm"),
            "address": coin.wallet,
            "key_status": "not_generated",
        }
    return {
        "version": 1,
        "tables": {
            "coins": coin_rows,
        },
    }


class VaultClient:
    def __init__(
        self,
        helper_python: str | None = None,
        helper_script: Path = HELPER_SCRIPT,
        runner: Callable[..., Any] | None = None,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.helper_python = helper_python or pick_helper_python()
        self.helper_script = Path(helper_script)
        self.runner = runner or _hidden_runner
        self._which = which

    def exists(self) -> bool:
        return vault_exists()

    def elevation_mode(self) -> str | None:
        if os.name == "nt":
            return "admin" if _windows_is_admin() else None
        if self._which("pkexec"):
            return "pkexec"
        if self._which("sudo"):
            return "sudo"
        return None

    def _helper_command(self) -> list[str]:
        if getattr(sys, "frozen", False):
            if os.name == "nt":
                helper = Path(sys.executable).resolve().with_name("MinerHubVault.exe")
                if helper.is_file():
                    return [str(helper), "--vault-helper"]
            return [sys.executable, "--vault-helper"]
        if os.name == "nt":
            return [sys.executable, "-m", "minerhub", "--vault-helper"]
        return [self.helper_python, str(self.helper_script)]

    def _uses_self_helper_files(self) -> bool:
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return False
        helper = Path(sys.executable).resolve().with_name("MinerHubVault.exe")
        return not helper.is_file()

    @staticmethod
    def _parse_stdout(completed: Any) -> dict[str, Any]:
        stdout = (getattr(completed, "stdout", "") or "").strip()
        try:
            parsed = json.loads(stdout) if stdout else {}
        except json.JSONDecodeError:
            parsed = {}
        return parsed if isinstance(parsed, dict) else {}

    def _invoke(self, request: dict[str, Any], admin_password: str | None = None) -> dict[str, Any]:
        mode = self.elevation_mode()
        payload = json.dumps(request)
        if os.name == "nt" and mode is None:
            raise VaultError(
                "Administrator privileges are required. Restart MinerHub with 'Run as administrator'."
            )
        temp_dir: Path | None = None
        try:
            if mode == "admin":
                if self._uses_self_helper_files():
                    temp_dir = Path(tempfile.mkdtemp(prefix="minerhub-vault-"))
                    request_path = temp_dir / "request.json"
                    response_path = temp_dir / "response.json"
                    request_path.write_text(payload, encoding="utf-8")
                    try:
                        os.chmod(request_path, 0o600)
                    except OSError:
                        pass
                    completed = self.runner(
                        [
                            *self._helper_command(),
                            "--request-file",
                            str(request_path),
                            "--response-file",
                            str(response_path),
                        ],
                        text=True,
                        capture_output=True,
                        timeout=180,
                    )
                    if response_path.is_file():
                        try:
                            parsed = json.loads(response_path.read_text(encoding="utf-8"))
                            response = parsed if isinstance(parsed, dict) else {}
                        except (OSError, json.JSONDecodeError):
                            response = {}
                    else:
                        response = {}
                else:
                    completed = self.runner(
                        self._helper_command(),
                        input=payload,
                        text=True,
                        capture_output=True,
                        timeout=180,
                    )
                    response = self._parse_stdout(completed)
            elif mode == "pkexec":
                pkexec = self._which("pkexec") or "pkexec"
                command = [pkexec, *self._helper_command()]
                completed = self.runner(
                    command,
                    input=payload,
                    text=True,
                    capture_output=True,
                    timeout=180,
                )
                response = self._parse_stdout(completed)
            elif mode == "sudo":
                if not admin_password:
                    raise VaultError("Administrator password is required for sudo access.")
                sudo = self._which("sudo") or "sudo"
                auth = self.runner(
                    [sudo, "-S", "-p", "", "-v"],
                    input=admin_password + "\n",
                    text=True,
                    capture_output=True,
                    timeout=60,
                )
                if getattr(auth, "returncode", 1) != 0:
                    raise VaultError("Administrator authentication failed.")
                completed = self.runner(
                    [sudo, "-n", "-p", "", *self._helper_command()],
                    input=payload,
                    text=True,
                    capture_output=True,
                    timeout=180,
                )
                response = self._parse_stdout(completed)
            else:
                raise VaultError(
                    "Neither pkexec nor sudo is available; administrator access to the vault is required."
                )
        finally:
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)
        if getattr(completed, "returncode", 1) != 0 or not response.get("ok"):
            error = response.get("error")
            if not error:
                error = (getattr(completed, "stderr", "") or "").strip()
            if not error:
                error = f"Vault helper failed (exit {getattr(completed, 'returncode', '?')})"
            raise VaultError(str(error))
        return response

    def create(
        self,
        password: str,
        payload: dict[str, Any],
        admin_password: str | None = None,
    ) -> dict[str, Any]:
        return self._invoke(
            {"action": "create", "password": password, "payload": payload},
            admin_password=admin_password,
        )

    def unlock(self, password: str, admin_password: str | None = None) -> dict[str, Any]:
        response = self._invoke(
            {"action": "unlock", "password": password},
            admin_password=admin_password,
        )
        if not isinstance(response.get("payload"), dict):
            raise VaultError("Vault helper returned no decrypted payload.")
        return response

    def update(
        self,
        password: str,
        payload: dict[str, Any],
        admin_password: str | None = None,
    ) -> dict[str, Any]:
        return self._invoke(
            {"action": "update", "password": password, "payload": payload},
            admin_password=admin_password,
        )

    def send_etc(
        self,
        vault_password: str,
        coin_id: str,
        to_address: str,
        amount_wei: str | int,
        admin_password: str | None = None,
    ) -> dict[str, Any]:
        return self._invoke(
            {
                "action": "send_etc",
                "vault_password": vault_password,
                "coin_id": coin_id,
                "to": to_address,
                "amount_wei": str(amount_wei),
            },
            admin_password=admin_password,
        )

    def send_dendra(
        self,
        vault_password: str,
        coin_id: str,
        to_address: str,
        amount_udndr: str | int,
        admin_password: str | None = None,
    ) -> dict[str, Any]:
        return self._invoke(
            {
                "action": "send_dendra",
                "vault_password": vault_password,
                "coin_id": coin_id,
                "to": to_address,
                "amount_udndr": str(amount_udndr),
            },
            admin_password=admin_password,
        )


def password_problem(password: str) -> str | None:
    if len(password) < 12:
        return "Vault password must be at least 12 characters long."
    classes = sum(
        [
            any(ch.islower() for ch in password),
            any(ch.isupper() for ch in password),
            any(ch.isdigit() for ch in password),
            any(not ch.isalnum() for ch in password),
        ]
    )
    if classes < 3:
        return "Use at least three of: uppercase, lowercase, numbers, symbols."
    return None
