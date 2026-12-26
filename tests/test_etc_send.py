from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import rlp
from eth_account import Account

from minerhub import vault_helper as vh
from minerhub.vault import VaultClient

MNEMONIC = "test test test test test test test test test test test junk"
PASSWORD = "Correct-Horse-Battery-9!"
ETC_ADDRESS = "0x91f81bacC4E8DC5d909993d86460B328cBa7e1A4"
RECIPIENT = "0x000000000000000000000000000000000000dEaD"
AMOUNT_WEI = 1234567890123456789


def make_vault(tmp_path: Path, *, address: str = ETC_ADDRESS, with_secret: bool = True) -> Path:
    payload = {
        "version": 1,
        "tables": {
            "coins": {
                "ethereum-classic": {
                    "name": "Ethereum Classic",
                    "ticker": "ETC",
                    "address": address,
                    "key_status": "secret_stored" if with_secret else "not_generated",
                }
            },
            "wallet_secrets": {},
        },
    }
    if with_secret:
        payload["tables"]["wallet_secrets"]["ethereum-classic"] = {
            "kind": "mnemonic",
            "word_count": 12,
            "phrase": MNEMONIC,
            "updated_at": 1,
        }
    path = tmp_path / "vault.json"
    vh.create_vault_file(path, PASSWORD, payload)
    return path


def make_rpc(*, receipt=None, sent=None, calls=None):
    tx_hash = "0x" + "11" * 32
    if calls is None:
        calls = []
    if sent is None:
        sent = {}

    def rpc(method, params):
        calls.append((method, params))
        if method == "eth_getTransactionCount":
            return "0x7"
        if method == "eth_gasPrice":
            return hex(3_000_000_000)
        if method == "eth_estimateGas":
            return "0x5208"
        if method == "eth_sendRawTransaction":
            sent["raw"] = params[0]
            return tx_hash
        if method == "eth_getTransactionReceipt":
            if receipt is None:
                return None
            return receipt
        raise AssertionError(f"unexpected RPC method {method}")

    return rpc, calls, sent, tx_hash


def test_etc_derivation_matches_bip44_path():
    account = vh._derive_etc_account(MNEMONIC)
    assert account.address == ETC_ADDRESS
    eth_account = Account.from_mnemonic(MNEMONIC, account_path="m/44'/60'/0'/0/0")
    assert eth_account.address == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def test_send_etc_from_vault_signs_and_broadcasts(tmp_path):
    vault = make_vault(tmp_path)
    receipt = {
        "status": "0x1",
        "blockNumber": "0x2a",
        "transactionHash": "0x" + "11" * 32,
    }
    rpc, calls, sent, tx_hash = make_rpc(receipt=receipt)
    result = vh.send_etc_from_vault(
        vault,
        PASSWORD,
        "ethereum-classic",
        RECIPIENT,
        AMOUNT_WEI,
        rpc_call=rpc,
        receipt_attempts=1,
        receipt_interval=0,
    )
    assert result["tx_hash"] == tx_hash
    assert result["from"] == ETC_ADDRESS
    assert result["to"] == "0x000000000000000000000000000000000000dEaD"
    assert result["amount_wei"] == str(AMOUNT_WEI)
    assert result["nonce"] == 7
    assert result["gas_limit"] == 21000
    assert result["gas_price_wei"] == str(3_000_000_000)
    assert result["fee_wei"] == str(21000 * 3_000_000_000)
    assert result["status"] == "confirmed"
    assert result["block_number"] == 42
    assert [call[0] for call in calls] == [
        "eth_getTransactionCount",
        "eth_gasPrice",
        "eth_estimateGas",
        "eth_sendRawTransaction",
        "eth_getTransactionReceipt",
    ]

    raw_hex = sent["raw"]
    assert raw_hex.startswith("0x")
    decoded = rlp.decode(bytes.fromhex(raw_hex[2:]))
    assert len(decoded) == 9
    assert int.from_bytes(decoded[0], "big") == 7
    assert int.from_bytes(decoded[1], "big") == 3_000_000_000
    assert int.from_bytes(decoded[2], "big") == 21000
    assert decoded[3].lower() == bytes.fromhex(RECIPIENT[2:]).lower()
    assert int.from_bytes(decoded[4], "big") == AMOUNT_WEI
    assert decoded[5] == b""
    assert int.from_bytes(decoded[6], "big") in (ETC_CHAIN_ID_V := 61 * 2 + 35, 61 * 2 + 36)
    assert Account.recover_transaction(raw_hex) == ETC_ADDRESS


def test_send_etc_pending_when_no_receipt(tmp_path):
    vault = make_vault(tmp_path)
    rpc, calls, sent, tx_hash = make_rpc(receipt=None)
    result = vh.send_etc_from_vault(
        vault,
        PASSWORD,
        "ethereum-classic",
        RECIPIENT,
        AMOUNT_WEI,
        rpc_call=rpc,
        receipt_attempts=0,
    )
    assert result["status"] == "pending"
    assert result["tx_hash"] == tx_hash
    assert "eth_sendRawTransaction" in [call[0] for call in calls]


def test_send_etc_wrong_password_or_missing_secret_or_mismatch(tmp_path):
    vault = make_vault(tmp_path)
    rpc, calls, _, _ = make_rpc()
    with pytest.raises(vh.VaultHelperError, match="Invalid vault password"):
        vh.send_etc_from_vault(
            vault, "Wrong-Password-123", "ethereum-classic", RECIPIENT, AMOUNT_WEI, rpc_call=rpc
        )
    assert calls == []

    no_secret_dir = tmp_path / "no-secret"
    no_secret_dir.mkdir()
    no_secret = make_vault(no_secret_dir, with_secret=False)
    with pytest.raises(vh.VaultHelperError, match="No recovery phrase is stored"):
        vh.send_etc_from_vault(
            no_secret, PASSWORD, "ethereum-classic", RECIPIENT, AMOUNT_WEI, rpc_call=rpc
        )
    assert calls == []

    mismatch_dir = tmp_path / "mismatch"
    mismatch_dir.mkdir()
    mismatch = make_vault(mismatch_dir, address="0x0000000000000000000000000000000000000001")
    with pytest.raises(vh.VaultHelperError, match="does not match"):
        vh.send_etc_from_vault(
            mismatch, PASSWORD, "ethereum-classic", RECIPIENT, AMOUNT_WEI, rpc_call=rpc
        )
    assert calls == []


def test_send_etc_validates_recipient_and_amount(tmp_path):
    vault = make_vault(tmp_path)
    rpc, calls, _, _ = make_rpc()
    with pytest.raises(vh.VaultHelperError, match="Invalid ETC recipient"):
        vh.send_etc_from_vault(vault, PASSWORD, "ethereum-classic", "not-an-address", 1, rpc_call=rpc)
    with pytest.raises(vh.VaultHelperError, match="zero address"):
        vh.send_etc_from_vault(vault, PASSWORD, "ethereum-classic", "0x" + "0" * 40, 1, rpc_call=rpc)
    with pytest.raises(vh.VaultHelperError, match="greater than zero"):
        vh.send_etc_from_vault(vault, PASSWORD, "ethereum-classic", RECIPIENT, 0, rpc_call=rpc)
    assert calls == []


def test_vault_client_send_etc_request_hides_secrets_from_argv():
    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "action": "send_etc", "tx_hash": "0xabc", "status": "confirmed"}),
            stderr="",
        )

    client = VaultClient(
        helper_python="helper-python",
        helper_script=Path("/opt/minerhub/vault_helper.py"),
        runner=runner,
        which=lambda name: "/usr/bin/pkexec" if name == "pkexec" else None,
    )
    response = client.send_etc(PASSWORD, "ethereum-classic", RECIPIENT, str(AMOUNT_WEI))
    assert response["tx_hash"] == "0xabc"
    command, kwargs = calls[0]
    assert command == ["/usr/bin/pkexec", "helper-python", "/opt/minerhub/vault_helper.py"]
    assert PASSWORD not in " ".join(command)
    request = json.loads(kwargs["input"])
    assert request == {
        "action": "send_etc",
        "vault_password": PASSWORD,
        "coin_id": "ethereum-classic",
        "to": RECIPIENT,
        "amount_wei": str(AMOUNT_WEI),
    }
