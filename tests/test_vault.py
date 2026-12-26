from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from minerhub.config import load_all
from minerhub.vault import (
    VaultClient,
    VaultError,
    build_initial_payload,
    password_problem,
)

PROJECT = Path(__file__).resolve().parents[1]
HELPER_SCRIPT = PROJECT / "minerhub" / "vault_helper.py"


def _python_with_cryptography():
    try:
        result = subprocess.run(
            [sys.executable, "-c", "import cryptography"],
            capture_output=True,
            timeout=10,
        )
        if result.returncode == 0:
            return [sys.executable]
    except OSError:
        pass
    candidates = []
    if Path("/usr/bin/python3").exists():
        candidates.append(["/usr/bin/python3"])
    spawn = shutil.which("flatpak-spawn")
    if spawn:
        candidates.append([spawn, "--host", "/usr/bin/python3"])
    for command in candidates:
        try:
            result = subprocess.run(
                [*command, "-c", "import cryptography"],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                return command
        except OSError:
            continue
    pytest.skip("no Python interpreter with cryptography available")


CRYPTO_TEST = r'''
import base64, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, PROJECT_PATH)
from minerhub import vault_helper as vh

payload = {"version": 1, "tables": {"coins": {"pearl": {"name": "Pearl", "ticker": "PRL", "address": "prl1test"}}}}
password = "Correct-Horse-Battery-9!"
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / "vault.json"
    meta = vh.create_vault_file(path, password, payload)
    raw = path.read_bytes()
    assert b"prl1test" not in raw
    assert password.encode() not in raw
    envelope = json.loads(raw)
    assert envelope["format"] == "minerhub-vault"
    assert envelope["kdf"]["algorithm"] == "scrypt"
    assert envelope["kdf"]["n"] >= 131072
    assert envelope["key_wrap"]["algorithm"] == "AES-256-GCM"
    assert vh.unlock_vault_file(path, password) == payload
    try:
        vh.unlock_vault_file(path, "Wrong-Password-123")
    except vh.VaultHelperError:
        pass
    else:
        raise AssertionError("wrong password unlocked vault")
    tampered = json.loads(raw)
    ct = bytearray(base64.urlsafe_b64decode(tampered["payload"]["ciphertext"]))
    ct[0] ^= 1
    tampered["payload"]["ciphertext"] = base64.urlsafe_b64encode(bytes(ct)).decode()
    path.write_text(json.dumps(tampered))
    try:
        vh.unlock_vault_file(path, password)
    except vh.VaultHelperError:
        pass
    else:
        raise AssertionError("tampered payload unlocked")
    vh.create_vault_file(path, password, payload, overwrite=True)
    payload2 = {"version": 1, "tables": {"coins": {}}}
    vh.update_vault_file(path, password, payload2)
    assert vh.unlock_vault_file(path, password) == payload2
    try:
        vh.create_vault_file(Path(directory) / "short.json", "short", payload)
    except vh.VaultHelperError:
        pass
    else:
        raise AssertionError("short password accepted")
    try:
        vh.create_vault_file(path, password, payload)
    except vh.VaultHelperError:
        pass
    else:
        raise AssertionError("existing vault overwritten")
print("CRYPTO_OK")
'''


def test_vault_helper_encryption_roundtrip_and_tamper_detection():
    code = CRYPTO_TEST.replace("PROJECT_PATH", repr(str(PROJECT)))
    result = subprocess.run(
        [*_python_with_cryptography(), "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "CRYPTO_OK" in result.stdout


def test_vault_helper_cli_refuses_non_root():
    if hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() == 0:
        pytest.skip("running as root")
    result = subprocess.run(
        [*_python_with_cryptography(), str(HELPER_SCRIPT)],
        input=json.dumps({"action": "status"}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    response = json.loads(result.stdout)
    assert response["ok"] is False
    assert "Administrator privileges" in response["error"]


def test_vault_helper_cli_request_response_files(tmp_path):
    if hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() == 0:
        pytest.skip("running as root")
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    request_path.write_text(json.dumps({"action": "status"}), encoding="utf-8")
    result = subprocess.run(
        [
            *_python_with_cryptography(),
            str(HELPER_SCRIPT),
            "--request-file",
            str(request_path),
            "--response-file",
            str(response_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    response = json.loads(response_path.read_text(encoding="utf-8"))
    assert response["ok"] is False
    assert "Administrator privileges" in response["error"]


def test_vault_client_self_helper_uses_request_response_files(tmp_path, monkeypatch):
    from minerhub import vault as vault_module

    captured = {}

    def fake_runner(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        request_index = command.index("--request-file") + 1
        response_index = command.index("--response-file") + 1
        request = json.loads(Path(command[request_index]).read_text(encoding="utf-8"))
        captured["request"] = request
        Path(command[response_index]).write_text(
            json.dumps({"ok": True, "action": "create", "created_at": 123}),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    client = VaultClient(helper_python=sys.executable, runner=fake_runner, which=lambda name: None)
    monkeypatch.setattr(client, "elevation_mode", lambda: "admin")
    monkeypatch.setattr(client, "_uses_self_helper_files", lambda: True)
    response = client.create("Correct-Horse-Battery-9!", {"version": 1, "tables": {"coins": {}}})
    assert response["created_at"] == 123
    assert captured["request"]["action"] == "create"
    assert captured["request"]["password"] == "Correct-Horse-Battery-9!"
    command = captured["command"]
    assert "--request-file" in command and "--response-file" in command
    assert "Correct-Horse-Battery-9!" not in " ".join(command)
    assert "input" not in captured["kwargs"]
    request_path = Path(command[command.index("--request-file") + 1])
    response_path = Path(command[command.index("--response-file") + 1])
    assert not request_path.exists()
    assert not response_path.exists()


def test_build_initial_payload_includes_all_configured_coins():
    _settings, coins = load_all(PROJECT / "config")
    payload = build_initial_payload(coins)
    rows = payload["tables"]["coins"]
    assert set(rows) == set(coins)
    assert rows["pearl"]["ticker"] == "PRL"
    assert rows["xelis"]["algorithm"] == "xelishashv3"
    assert rows["ethereum-classic"]["key_status"] == "not_generated"
    assert rows["pearl"]["address"] == coins["pearl"].wallet


def test_password_problem():
    assert password_problem("short") is not None
    assert password_problem("alllowercase123456") is not None
    assert password_problem("Correct-Horse-Battery-9!") is None


class FakeRunner:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if not self.responses:
            raise AssertionError("unexpected extra subprocess call")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def make_client(runner, *, mode):
    which = lambda name: "/usr/bin/pkexec" if mode == "pkexec" and name == "pkexec" else (
        "/usr/bin/sudo" if mode == "sudo" and name == "sudo" else None
    )
    return VaultClient(
        helper_python="helper-python",
        helper_script=Path("/opt/minerhub/vault_helper.py"),
        runner=runner,
        which=which,
    )


def test_vault_client_pkexec_requests_without_secrets_in_argv():
    runner = FakeRunner(
        [
            SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "created_at": 1}), stderr=""),
            SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"ok": True, "payload": {"version": 1, "tables": {"coins": {}}}}),
                stderr="",
            ),
        ]
    )
    client = make_client(runner, mode="pkexec")
    assert client.elevation_mode() == "pkexec"
    client.create("Correct-Horse-Battery-9!", {"version": 1, "tables": {"coins": {}}})
    command, kwargs = runner.calls[0]
    assert command == [
        "/usr/bin/pkexec",
        "helper-python",
        "/opt/minerhub/vault_helper.py",
    ]
    assert "Correct-Horse-Battery-9!" not in " ".join(command)
    request = json.loads(kwargs["input"])
    assert request["action"] == "create"
    assert request["password"] == "Correct-Horse-Battery-9!"

    response = client.unlock("Correct-Horse-Battery-9!")
    assert response["payload"] == {"version": 1, "tables": {"coins": {}}}


def test_vault_client_sudo_mode_uses_admin_password_only_on_stdin():
    runner = FakeRunner(
        [
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "created_at": 1}), stderr=""),
        ]
    )
    client = make_client(runner, mode="sudo")
    with pytest.raises(VaultError, match="Administrator password is required"):
        client.create("Correct-Horse-Battery-9!", {"version": 1, "tables": {"coins": {}}})
    assert runner.calls == []

    client.create(
        "Correct-Horse-Battery-9!",
        {"version": 1, "tables": {"coins": {}}},
        admin_password="admin-secret",
    )
    assert runner.calls[0][0] == ["/usr/bin/sudo", "-S", "-p", "", "-v"]
    assert runner.calls[0][1]["input"] == "admin-secret\n"
    assert "admin-secret" not in " ".join(runner.calls[0][0])
    assert runner.calls[1][0] == [
        "/usr/bin/sudo",
        "-n",
        "-p",
        "",
        "helper-python",
        "/opt/minerhub/vault_helper.py",
    ]
    assert json.loads(runner.calls[1][1]["input"])["action"] == "create"


def test_vault_client_reports_helper_errors_and_missing_elevation():
    runner = FakeRunner(
        [
            SimpleNamespace(
                returncode=1,
                stdout=json.dumps({"ok": False, "error": "Vault already exists"}),
                stderr="",
            )
        ]
    )
    client = make_client(runner, mode="pkexec")
    with pytest.raises(VaultError, match="Vault already exists"):
        client.create("Correct-Horse-Battery-9!", {"version": 1, "tables": {"coins": {}}})

    unavailable = VaultClient(
        helper_python="helper-python",
        runner=FakeRunner([]),
        which=lambda name: None,
    )
    assert unavailable.elevation_mode() is None
    with pytest.raises(VaultError, match="Neither pkexec nor sudo"):
        unavailable.unlock("Correct-Horse-Battery-9!")
