from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_keys import keys

from minerhub import dendra_tx as dt
from minerhub import vault_helper as vh
from minerhub.vault import VaultClient

MNEMONIC = "test test test test test test test test test test test junk"
PASSWORD = "Correct-Horse-Battery-9!"
DERIVED_ADDRESS = "dendra15yk64u7zc9g9k2yr2wmzeva5qgwxps6yu45r0g"
RECIPIENT = "dendra1vf0hp4rwrzyey2rwe2xl4muqgy8f0zzcrrxm7n"
USER_ADDRESS = "dendra1u83ys26d7slavvlxjnzecewee078luxxg6qc3r"


def _read_varint(data: bytes, index: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        byte = data[index]
        index += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, index
        shift += 7


def parse_fields(data: bytes) -> dict[int, list[bytes | int]]:
    fields: dict[int, list[bytes | int]] = {}
    index = 0
    while index < len(data):
        key, index = _read_varint(data, index)
        number, wire = key >> 3, key & 7
        if wire == 2:
            length, index = _read_varint(data, index)
            value = data[index : index + length]
            index += length
            fields.setdefault(number, []).append(value)
        elif wire == 0:
            value, index = _read_varint(data, index)
            fields.setdefault(number, []).append(value)
        else:
            raise AssertionError(f"unsupported wire type {wire}")
    return fields


def make_vault(tmp_path: Path, *, address: str = DERIVED_ADDRESS, with_secret: bool = True) -> Path:
    payload = {
        "version": 1,
        "tables": {
            "coins": {
                "dendra": {
                    "name": "Dendra",
                    "ticker": "DNDR",
                    "address": address,
                    "key_status": "secret_stored" if with_secret else "not_generated",
                }
            },
            "wallet_secrets": {},
        },
    }
    if with_secret:
        payload["tables"]["wallet_secrets"]["dendra"] = {
            "kind": "mnemonic",
            "word_count": 12,
            "phrase": MNEMONIC,
            "updated_at": 1,
        }
    path = tmp_path / "vault.json"
    vh.create_vault_file(path, PASSWORD, payload)
    return path


class FakeRest:
    def __init__(
        self,
        *,
        balance_udndr: str = "10000000",
        account_number: str = "16330774723942236585",
        sequence: str = "4",
        account_missing: bool = False,
        receipt_unavailable: bool = False,
    ) -> None:
        self.balance_udndr = balance_udndr
        self.account_number = account_number
        self.sequence = sequence
        self.account_missing = account_missing
        self.receipt_unavailable = receipt_unavailable
        self.calls: list[tuple[str, str, object]] = []
        self.broadcast_body: dict | None = None
        self.tx_bytes: bytes | None = None
        self.tx_hash = ""

    def __call__(self, method: str, path: str, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path == "/cosmos/base/tendermint/v1beta1/node_info":
            return 200, {"default_node_info": {"network": "dendra"}}
        if method == "GET" and path.startswith("/cosmos/auth/v1beta1/accounts/"):
            if self.account_missing:
                return 404, {"message": "not found"}
            return 200, {
                "account": {
                    "@type": "/cosmos.auth.v1beta1.BaseAccount",
                    "address": path.rsplit("/", 1)[-1],
                    "account_number": self.account_number,
                    "sequence": self.sequence,
                }
            }
        if method == "GET" and path.startswith("/cosmos/bank/v1beta1/balances/"):
            return 200, {"balances": [{"denom": "udndr", "amount": self.balance_udndr}]}
        if method == "POST" and path == "/cosmos/tx/v1beta1/txs":
            self.broadcast_body = body
            self.tx_bytes = base64.b64decode(body["tx_bytes"])
            self.tx_hash = hashlib.sha256(self.tx_bytes).hexdigest().upper()
            return 200, {
                "tx_response": {
                    "height": "0",
                    "txhash": self.tx_hash,
                    "code": 0,
                    "raw_log": "",
                }
            }
        if method == "GET" and path.startswith("/cosmos/tx/v1beta1/txs/"):
            if self.receipt_unavailable or path.rsplit("/", 1)[-1] != self.tx_hash:
                return 404, {"message": "tx not found"}
            return 200, {
                "tx_response": {
                    "height": "55",
                    "txhash": self.tx_hash,
                    "code": 0,
                    "raw_log": "",
                }
            }
        raise AssertionError(f"unexpected REST call {method} {path}")


def test_bech32_vectors_and_dendra_address_roundtrip():
    assert dt.bech32_decode("A12UEL5L") == ("a", b"")
    hrp, payload = dt.bech32_decode(USER_ADDRESS)
    assert hrp == "dendra"
    assert len(payload) == 20
    assert dt.bech32_encode(hrp, payload) == USER_ADDRESS
    with pytest.raises(dt.DendraTxError):
        dt.bech32_decode("dendra1invalidchecksum")
    with pytest.raises(dt.DendraTxError):
        dt.validate_dendra_address("cosmos1" + "q" * 38)


def test_derive_dendra_account_standard_path():
    account = dt.derive_dendra_account(MNEMONIC)
    assert account["address"] == DERIVED_ADDRESS
    assert len(account["pubkey"]) == 33
    assert dt.derive_dendra_account(MNEMONIC, account_path="m/44'/118'/0'/0/1")["address"] != DERIVED_ADDRESS


def test_build_bank_send_tx_signs_with_recoverable_signature():
    tx = dt.build_bank_send_tx(
        MNEMONIC,
        USER_ADDRESS,
        1_500_000,
        500,
        200000,
        sequence=4,
        account_number=12345678901234567890,
        chain_id="dendra",
    )
    assert tx["from"] == DERIVED_ADDRESS
    assert tx["to"] == USER_ADDRESS
    body = parse_fields(tx["tx_body"])
    message_any = parse_fields(body[1][0])
    assert message_any[1][0] == b"/cosmos.bank.v1beta1.MsgSend"
    msg_send = parse_fields(message_any[2][0])
    assert msg_send[1][0].decode() == DERIVED_ADDRESS
    assert msg_send[2][0].decode() == USER_ADDRESS
    coin = parse_fields(msg_send[3][0])
    assert coin[1][0] == b"udndr"
    assert coin[2][0] == b"1500000"

    sig = tx["signature"]
    r = int.from_bytes(sig[:32], "big")
    s = int.from_bytes(sig[32:], "big")
    recovered = None
    for v in (0, 1):
        try:
            candidate = keys.Signature(vrs=(v, r, s)).recover_public_key_from_msg_hash(tx["digest"])
        except Exception:
            continue
        if candidate.to_compressed_bytes() == tx["pubkey"]:
            recovered = candidate
            break
    assert recovered is not None
    tx_raw_fields = parse_fields(tx["tx_raw"])
    assert tx_raw_fields[1][0] == tx["tx_body"]
    assert tx_raw_fields[2][0] == tx["auth_info"]
    assert tx_raw_fields[3][0] == tx["signature"]
    assert tx["tx_hash"] == hashlib.sha256(tx["tx_raw"]).hexdigest().upper()


def test_send_dendra_from_vault_success(tmp_path):
    vault = make_vault(tmp_path)
    rest = FakeRest()
    result = vh.send_dendra_from_vault(
        vault,
        PASSWORD,
        "dendra",
        RECIPIENT,
        1_500_000,
        rest_call=rest,
        receipt_attempts=1,
        receipt_interval=0,
    )
    assert result["tx_hash"] == rest.tx_hash
    assert result["from"] == DERIVED_ADDRESS
    assert result["to"] == RECIPIENT
    assert result["amount_udndr"] == "1500000"
    assert result["fee_udndr"] == "500"
    assert result["gas_limit"] == 200000
    assert result["sequence"] == 4
    assert result["account_number"] == "16330774723942236585"
    assert result["status"] == "confirmed"
    assert result["block_height"] == 55
    assert rest.broadcast_body["mode"] == "BROADCAST_MODE_SYNC"
    tx_raw = parse_fields(rest.tx_bytes)
    assert len(tx_raw[3][0]) == 64
    assert RECIPIENT.encode() in tx_raw[1][0]
    assert b"udndr" in tx_raw[2][0]


def test_send_dendra_pending_without_receipt(tmp_path):
    vault = make_vault(tmp_path)
    rest = FakeRest(receipt_unavailable=True)
    result = vh.send_dendra_from_vault(
        vault,
        PASSWORD,
        "dendra",
        RECIPIENT,
        1_000_000,
        rest_call=rest,
        receipt_attempts=0,
    )
    assert result["status"] == "pending"
    assert result["tx_hash"] == rest.tx_hash


def test_send_dendra_validation_errors(tmp_path):
    vault = make_vault(tmp_path)
    rest = FakeRest()
    with pytest.raises(vh.VaultHelperError, match="Invalid vault password"):
        vh.send_dendra_from_vault(vault, "Wrong-Password-123", "dendra", RECIPIENT, 1_000_000, rest_call=rest)
    with pytest.raises(vh.VaultHelperError, match="Invalid Dendra recipient"):
        vh.send_dendra_from_vault(vault, PASSWORD, "dendra", "bad-address", 1_000_000, rest_call=rest)
    with pytest.raises(vh.VaultHelperError, match="different Dendra address"):
        vh.send_dendra_from_vault(vault, PASSWORD, "dendra", DERIVED_ADDRESS, 1_000_000, rest_call=rest)
    with pytest.raises(vh.VaultHelperError, match="greater than zero"):
        vh.send_dendra_from_vault(vault, PASSWORD, "dendra", RECIPIENT, 0, rest_call=rest)
    assert rest.calls == []

    poor = FakeRest(balance_udndr="1000")
    with pytest.raises(vh.VaultHelperError, match="Insufficient DNDR balance"):
        vh.send_dendra_from_vault(vault, PASSWORD, "dendra", RECIPIENT, 1_000_000, rest_call=poor)
    assert poor.broadcast_body is None

    missing_account = FakeRest(account_missing=True)
    with pytest.raises(vh.VaultHelperError, match="does not exist on chain"):
        vh.send_dendra_from_vault(vault, PASSWORD, "dendra", RECIPIENT, 1_000_000, rest_call=missing_account)

    no_secret_dir = tmp_path / "no-secret"
    no_secret_dir.mkdir()
    no_secret = make_vault(no_secret_dir, with_secret=False)
    with pytest.raises(vh.VaultHelperError, match="No recovery phrase is stored"):
        vh.send_dendra_from_vault(no_secret, PASSWORD, "dendra", RECIPIENT, 1_000_000, rest_call=FakeRest())

    mismatch_dir = tmp_path / "mismatch"
    mismatch_dir.mkdir()
    mismatch = make_vault(mismatch_dir, address=USER_ADDRESS)
    with pytest.raises(vh.VaultHelperError, match="does not match"):
        vh.send_dendra_from_vault(mismatch, PASSWORD, "dendra", RECIPIENT, 1_000_000, rest_call=FakeRest())


def test_vault_client_send_dendra_request():
    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "action": "send_dendra", "tx_hash": "ABC", "status": "confirmed"}),
            stderr="",
        )

    client = VaultClient(
        helper_python="helper-python",
        helper_script=Path("/opt/minerhub/vault_helper.py"),
        runner=runner,
        which=lambda name: "/usr/bin/pkexec" if name == "pkexec" else None,
    )
    response = client.send_dendra(PASSWORD, "dendra", RECIPIENT, "1500000")
    assert response["tx_hash"] == "ABC"
    command, kwargs = calls[0]
    assert PASSWORD not in " ".join(command)
    assert json.loads(kwargs["input"]) == {
        "action": "send_dendra",
        "vault_password": PASSWORD,
        "coin_id": "dendra",
        "to": RECIPIENT,
        "amount_udndr": "1500000",
    }
