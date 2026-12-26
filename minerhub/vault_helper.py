#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

try:
    from .process_utils import hidden_process_kwargs
except ImportError:
    from process_utils import hidden_process_kwargs

if os.name == "nt":
    VAULT_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "MinerHub"
else:
    VAULT_DIR = Path("/var/lib/minerhub")
VAULT_PATH = VAULT_DIR / "vault.json"
VAULT_FORMAT = "minerhub-vault"
VAULT_VERSION = 1
SCRYPT_N = 1 << 17
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 256 * 1024 * 1024
KEY_BYTES = 32
MIN_PASSWORD_LENGTH = 12
WRAP_AAD = b"minerhub-vault-key-v1"
PAYLOAD_AAD = b"minerhub-vault-payload-v1"
ETC_RPC_URLS = (
    "https://geth-at.etc-network.info",
    "https://erigon-at.etc-network.info",
    "https://besu-de.etc-network.info",
    "https://geth-de.etc-network.info",
    "https://rpc.etcplanets.com",
    "https://etc.rivet.link",
)
ETC_CHAIN_ID = 61
ETC_ACCOUNT_PATH = "m/44'/61'/0'/0/0"
ZERO_ADDRESS = "0x" + "0" * 40
DENDRA_REST_BASE = "https://api.dendranetwork.com/rest"
DENDRA_GAS_LIMIT = 200000
DENDRA_FEE_UDNDR = 500


class VaultHelperError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text.encode("ascii"))
    except Exception as exc:
        raise VaultHelperError("Invalid base64 in vault file") from exc


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception as exc:
        raise VaultHelperError(
            "Python cryptography library is required in the system Python used by the vault helper"
        ) from exc
    return AESGCM


def _validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise VaultHelperError(
            f"Vault password must be at least {MIN_PASSWORD_LENGTH} characters long"
        )


def _derive_key(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if n < (1 << 14) or n > (1 << 20) or r < 8 or r > 32 or p < 1 or p > 16:
        raise VaultHelperError("Unsupported or unsafe vault KDF parameters")
    if (n & (n - 1)) != 0:
        raise VaultHelperError("Vault KDF n must be a power of two")
    try:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=SCRYPT_MAXMEM,
            dklen=KEY_BYTES,
        )
    except (ValueError, MemoryError) as exc:
        raise VaultHelperError(f"Vault password derivation failed: {exc}") from exc


def _password_key(password: str, kdf: dict[str, Any]) -> bytes:
    try:
        salt = _unb64(str(kdf["salt"]))
        n = int(kdf["n"])
        r = int(kdf["r"])
        p = int(kdf["p"])
    except (KeyError, TypeError, ValueError) as exc:
        raise VaultHelperError("Invalid KDF metadata in vault file") from exc
    if str(kdf.get("algorithm")) != "scrypt" or len(salt) < 16:
        raise VaultHelperError("Unsupported vault KDF")
    return _derive_key(password, salt, n, r, p)


def _is_admin() -> bool:
    if os.name == "nt":
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def _windows_acl(path: Path, directory: bool = False) -> None:
    if os.name != "nt":
        return
    inheritance = "(OI)(CI)F" if directory else "F"
    try:
        subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                f"*S-1-5-18:{inheritance}",
                f"*S-1-5-32-544:{inheritance}",
            ],
            capture_output=True,
            timeout=20,
            check=False,
            **hidden_process_kwargs(),
        )
    except Exception:
        pass


def _secure_dir(directory: Path, enforce_root: bool = False) -> None:
    directory = Path(directory)
    if os.name == "nt":
        if enforce_root and not _is_admin():
            raise VaultHelperError("Administrator privileges are required to access the custody vault")
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise VaultHelperError(f"Cannot create vault directory: {exc}") from exc
        if not directory.is_dir():
            raise VaultHelperError("Vault directory path is not a directory")
        if enforce_root:
            _windows_acl(directory, directory=True)
        return
    try:
        st = os.lstat(directory)
    except FileNotFoundError:
        directory.mkdir(parents=True, mode=0o711)
        try:
            if enforce_root:
                os.chown(directory, 0, 0)
        except OSError as exc:
            raise VaultHelperError(f"Cannot set vault directory ownership: {exc}") from exc
        st = os.lstat(directory)
    if not stat.S_ISDIR(st.st_mode):
        raise VaultHelperError("Vault directory path is not a directory")
    if enforce_root and st.st_uid != 0:
        raise VaultHelperError("Vault directory is not owned by root")
    try:
        os.chmod(directory, 0o711)
    except OSError as exc:
        raise VaultHelperError(f"Cannot secure vault directory permissions: {exc}") from exc


def _write_vault(path: Path, envelope: dict[str, Any], enforce_root: bool = False) -> None:
    path = Path(path)
    _secure_dir(path.parent, enforce_root=enforce_root)
    try:
        target_st = os.lstat(path)
        if stat.S_ISLNK(target_st.st_mode) or not stat.S_ISREG(target_st.st_mode):
            raise VaultHelperError("Vault path is not a regular file")
        if enforce_root and os.name != "nt" and target_st.st_uid != 0:
            raise VaultHelperError("Vault file is not owned by root")
    except FileNotFoundError:
        pass
    payload = (json.dumps(envelope, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".vault-", suffix=".tmp", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        if enforce_root and hasattr(os, "fchown"):
            try:
                os.fchown(fd, 0, 0)
            except OSError as exc:
                raise VaultHelperError(f"Cannot set vault file ownership: {exc}") from exc
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if enforce_root and os.name == "nt":
            _windows_acl(Path(tmp_name), directory=False)
        os.replace(tmp_name, path)
        if enforce_root and os.name == "nt":
            _windows_acl(path, directory=False)
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_envelope(path: Path) -> dict[str, Any]:
    path = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise VaultHelperError(f"Cannot open vault file: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise VaultHelperError("Vault file is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            data = stream.read(4 * 1024 * 1024)
    finally:
        pass
    if len(data) >= 4 * 1024 * 1024:
        raise VaultHelperError("Vault file is too large")
    try:
        envelope = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VaultHelperError("Vault file is not valid JSON") from exc
    if not isinstance(envelope, dict):
        raise VaultHelperError("Vault file is malformed")
    if envelope.get("format") != VAULT_FORMAT or envelope.get("version") != VAULT_VERSION:
        raise VaultHelperError("Unsupported vault format")
    return envelope


def _new_envelope(password: str, payload: dict[str, Any]) -> dict[str, Any]:
    AESGCM = _aesgcm()
    _validate_password(password)
    salt = secrets.token_bytes(16)
    kdf_key = _derive_key(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    master_key = secrets.token_bytes(KEY_BYTES)
    wrap_nonce = secrets.token_bytes(12)
    wrapped = AESGCM(kdf_key).encrypt(wrap_nonce, master_key, WRAP_AAD)
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_nonce = secrets.token_bytes(12)
    encrypted_payload = AESGCM(master_key).encrypt(payload_nonce, payload_bytes, PAYLOAD_AAD)
    now = time.time()
    envelope = {
        "format": VAULT_FORMAT,
        "version": VAULT_VERSION,
        "created_at": now,
        "updated_at": now,
        "kdf": {
            "algorithm": "scrypt",
            "n": SCRYPT_N,
            "r": SCRYPT_R,
            "p": SCRYPT_P,
            "salt": _b64(salt),
            "dklen": KEY_BYTES,
        },
        "key_wrap": {
            "algorithm": "AES-256-GCM",
            "nonce": _b64(wrap_nonce),
            "ciphertext": _b64(wrapped),
        },
        "payload": {
            "algorithm": "AES-256-GCM",
            "nonce": _b64(payload_nonce),
            "ciphertext": _b64(encrypted_payload),
        },
    }
    del kdf_key, master_key
    return envelope


def _decrypt_envelope(password: str, envelope: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    AESGCM = _aesgcm()
    if str(envelope.get("key_wrap", {}).get("algorithm")) != "AES-256-GCM" or str(
        envelope.get("payload", {}).get("algorithm")
    ) != "AES-256-GCM":
        raise VaultHelperError("Unsupported vault cipher")
    kdf_key = _password_key(password, envelope.get("kdf", {}))
    try:
        wrap_nonce = _unb64(str(envelope["key_wrap"]["nonce"]))
        wrapped = _unb64(str(envelope["key_wrap"]["ciphertext"]))
    except (KeyError, TypeError) as exc:
        raise VaultHelperError("Vault key wrap metadata is missing") from exc
    try:
        master_key = AESGCM(kdf_key).decrypt(wrap_nonce, wrapped, WRAP_AAD)
    except Exception as exc:
        raise VaultHelperError("Invalid vault password or corrupted vault") from exc
    finally:
        del kdf_key
    try:
        payload_nonce = _unb64(str(envelope["payload"]["nonce"]))
        encrypted_payload = _unb64(str(envelope["payload"]["ciphertext"]))
        payload_bytes = AESGCM(master_key).decrypt(payload_nonce, encrypted_payload, PAYLOAD_AAD)
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:
        raise VaultHelperError("Invalid vault password or corrupted vault payload") from exc
    if not isinstance(payload, dict):
        raise VaultHelperError("Vault payload is malformed")
    return payload, master_key


def create_vault_file(
    path: Path, password: str, payload: dict[str, Any], overwrite: bool = False
) -> dict[str, Any]:
    path = Path(path)
    if path.exists() and not overwrite:
        raise VaultHelperError("Vault already exists")
    envelope = _new_envelope(password, payload)
    _write_vault(path, envelope)
    return {"created_at": envelope["created_at"], "updated_at": envelope["updated_at"]}


def unlock_vault_file(path: Path, password: str) -> dict[str, Any]:
    envelope = _read_envelope(Path(path))
    payload, master_key = _decrypt_envelope(password, envelope)
    del master_key
    return payload


def update_vault_file(path: Path, password: str, payload: dict[str, Any]) -> dict[str, Any]:
    path = Path(path)
    envelope = _read_envelope(path)
    _, master_key = _decrypt_envelope(password, envelope)
    try:
        AESGCM = _aesgcm()
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_nonce = secrets.token_bytes(12)
        encrypted_payload = AESGCM(master_key).encrypt(payload_nonce, payload_bytes, PAYLOAD_AAD)
    finally:
        del master_key
    envelope = dict(envelope)
    envelope["updated_at"] = time.time()
    envelope["payload"] = {
        "algorithm": "AES-256-GCM",
        "nonce": _b64(payload_nonce),
        "ciphertext": _b64(encrypted_payload),
    }
    _write_vault(path, envelope)
    return {"created_at": envelope.get("created_at"), "updated_at": envelope["updated_at"]}


def _derive_etc_account(phrase: str, account_path: str = ETC_ACCOUNT_PATH):
    try:
        from eth_account import Account
    except Exception as exc:
        raise VaultHelperError("eth-account signing library is not available to the vault helper") from exc
    words = phrase.split()
    if len(words) not in (12, 15, 24):
        raise VaultHelperError("Stored recovery phrase must contain 12, 15 or 24 words")
    Account.enable_unaudited_hdwallet_features()
    try:
        return Account.from_mnemonic(phrase.strip(), account_path=account_path)
    except Exception as exc:
        raise VaultHelperError("Stored recovery phrase is not a valid BIP39 mnemonic") from exc


def _rpc_request(url: str, method: str, params: list[Any], timeout: float = 25.0) -> Any:
    host = url.split("//", 1)[-1].split("/", 1)[0]
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MinerHub/0.1",
            "Connection": "close",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raise VaultHelperError(f"ETC RPC HTTP {exc.code} from {host}") from exc
    except urllib.error.URLError as exc:
        raise VaultHelperError(f"cannot reach ETC RPC {host}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VaultHelperError(f"ETC RPC {host} timed out") from exc
    except OSError as exc:
        raise VaultHelperError(f"ETC RPC error from {host}: {exc}") from exc
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VaultHelperError(f"ETC RPC {host} returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise VaultHelperError(f"ETC RPC {host} returned an invalid response")
    if data.get("error"):
        error = data["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        raise VaultHelperError(f"ETC RPC error: {message}")
    return data.get("result")


def _etc_rpc_client() -> Callable[[str, list[Any]], Any]:
    errors: list[str] = []
    for url in ETC_RPC_URLS:
        try:
            chain_hex = _rpc_request(url, "eth_chainId", [])
            if not isinstance(chain_hex, str):
                raise VaultHelperError("eth_chainId returned no result")
            if int(chain_hex, 16) != ETC_CHAIN_ID:
                raise VaultHelperError(f"unexpected chain id {chain_hex}")

            def call(method: str, params: list[Any], _url: str = url) -> Any:
                return _rpc_request(_url, method, params)

            return call
        except (VaultHelperError, ValueError) as exc:
            errors.append(f"{url}: {exc}")
    raise VaultHelperError("No working ETC RPC endpoint: " + "; ".join(errors))


def _hex_to_int(value: Any, label: str) -> int:
    if not isinstance(value, str) or not value.lower().startswith("0x"):
        raise VaultHelperError(f"ETC RPC returned invalid {label}")
    try:
        return int(value, 16)
    except ValueError as exc:
        raise VaultHelperError(f"ETC RPC returned invalid {label}") from exc


def send_etc_from_vault(
    vault_path: Path,
    password: str,
    coin_id: str,
    to_address: str,
    amount_wei: int,
    rpc_call: Callable[[str, list[Any]], Any] | None = None,
    receipt_attempts: int = 12,
    receipt_interval: float = 5.0,
) -> dict[str, Any]:
    if amount_wei <= 0:
        raise VaultHelperError("Amount must be greater than zero")
    if not isinstance(to_address, str):
        raise VaultHelperError("Invalid ETC recipient address")
    try:
        from eth_utils import is_address, to_checksum_address
    except Exception as exc:
        raise VaultHelperError("eth-utils signing library is not available to the vault helper") from exc
    if not is_address(to_address):
        raise VaultHelperError("Invalid ETC recipient address")
    to_checksum = to_checksum_address(to_address)
    if to_checksum.lower() == ZERO_ADDRESS:
        raise VaultHelperError("Refusing to send to the zero address")

    payload = unlock_vault_file(Path(vault_path), password)
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise VaultHelperError("Vault payload has no tables")
    secrets = tables.get("wallet_secrets")
    if not isinstance(secrets, dict) or coin_id not in secrets:
        raise VaultHelperError(
            f"No recovery phrase is stored in the vault for {coin_id}. Add it on the Vault page first."
        )
    entry = secrets[coin_id]
    if not isinstance(entry, dict) or entry.get("kind") != "mnemonic" or not isinstance(
        entry.get("phrase"), str
    ):
        raise VaultHelperError(f"Stored secret for {coin_id} is not a recovery phrase")
    account = _derive_etc_account(entry["phrase"])
    coins_table = tables.get("coins")
    configured_address = ""
    if isinstance(coins_table, dict) and isinstance(coins_table.get(coin_id), dict):
        configured_address = str(coins_table[coin_id].get("address") or "").strip()
    if configured_address and configured_address.lower() != account.address.lower():
        raise VaultHelperError(
            "Stored recovery phrase does not match the receiving address configured for this wallet"
        )

    call = rpc_call or _etc_rpc_client()
    nonce = _hex_to_int(call("eth_getTransactionCount", [account.address, "pending"]), "nonce")
    gas_price = _hex_to_int(call("eth_gasPrice", []), "gas price")
    if gas_price <= 0:
        raise VaultHelperError("ETC RPC returned a non-positive gas price")
    estimate = _hex_to_int(
        call(
            "eth_estimateGas",
            [
                {
                    "from": account.address,
                    "to": to_checksum,
                    "value": hex(amount_wei),
                }
            ],
        ),
        "gas estimate",
    )
    gas_limit = max(21000, estimate)
    fee_wei = gas_limit * gas_price
    transaction = {
        "nonce": nonce,
        "gasPrice": gas_price,
        "gas": gas_limit,
        "to": to_checksum,
        "value": amount_wei,
        "chainId": ETC_CHAIN_ID,
    }
    try:
        from eth_account import Account
    except Exception as exc:
        raise VaultHelperError("eth-account signing library is not available to the vault helper") from exc
    try:
        signed = Account.sign_transaction(transaction, account.key)
        raw_hex = signed.raw_transaction.hex()
        if not raw_hex.startswith("0x"):
            raw_hex = "0x" + raw_hex
    except Exception as exc:
        raise VaultHelperError("Failed to sign the ETC transaction") from exc
    tx_hash = call("eth_sendRawTransaction", [raw_hex])
    if not isinstance(tx_hash, str) or not tx_hash.startswith("0x"):
        raise VaultHelperError("ETC RPC returned no transaction hash")

    receipt = None
    for attempt in range(max(0, receipt_attempts)):
        result = call("eth_getTransactionReceipt", [tx_hash])
        if isinstance(result, dict):
            receipt = result
            break
        if attempt + 1 < receipt_attempts:
            time.sleep(receipt_interval)
    status = "pending"
    block_number = None
    if isinstance(receipt, dict):
        receipt_status = receipt.get("status")
        if receipt_status in ("0x1", 1, True, "1"):
            status = "confirmed"
        elif receipt_status in ("0x0", 0, False, "0"):
            status = "failed"
        if receipt.get("blockNumber") is not None:
            try:
                block_number = _hex_to_int(receipt.get("blockNumber"), "block number")
            except VaultHelperError:
                block_number = None
    return {
        "tx_hash": tx_hash,
        "from": account.address,
        "to": to_checksum,
        "amount_wei": str(amount_wei),
        "nonce": nonce,
        "gas_limit": gas_limit,
        "gas_price_wei": str(gas_price),
        "fee_wei": str(fee_wei),
        "status": status,
        "block_number": block_number,
    }


def _dendra_tx_module():
    try:
        from minerhub import dendra_tx

        return dendra_tx
    except Exception:
        parent = str(Path(__file__).resolve().parent.parent)
        if parent not in sys.path:
            sys.path.insert(0, parent)
        try:
            from minerhub import dendra_tx

            return dendra_tx
        except Exception as exc:
            raise VaultHelperError("Dendra signing module is not available") from exc


def _rest_request(
    url: str, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 25.0
) -> tuple[int, Any]:
    host = url.split("//", 1)[-1].split("/", 1)[0]
    headers = {
        "Accept": "application/json",
        "User-Agent": "MinerHub/0.1",
        "Connection": "close",
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            raw = response.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            raw = exc.read(1024 * 1024)
        except Exception:
            raw = b""
    except urllib.error.URLError as exc:
        raise VaultHelperError(f"cannot reach Dendra REST {host}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VaultHelperError(f"Dendra REST {host} timed out") from exc
    except OSError as exc:
        raise VaultHelperError(f"Dendra REST error from {host}: {exc}") from exc
    if not raw:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        if status >= 400:
            return status, {"message": raw[:300].decode("utf-8", errors="replace")}
        raise VaultHelperError(f"Dendra REST {host} returned invalid JSON") from exc


def send_dendra_from_vault(
    vault_path: Path,
    password: str,
    coin_id: str,
    to_address: str,
    amount_udndr: int,
    rest_call: Callable[[str, str, dict[str, Any] | None], tuple[int, Any]] | None = None,
    receipt_attempts: int = 8,
    receipt_interval: float = 2.0,
) -> dict[str, Any]:
    if amount_udndr <= 0:
        raise VaultHelperError("Amount must be greater than zero")
    dt = _dendra_tx_module()
    try:
        recipient = dt.validate_dendra_address(to_address)
    except dt.DendraTxError as exc:
        raise VaultHelperError("Invalid Dendra recipient address") from exc

    payload = unlock_vault_file(Path(vault_path), password)
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise VaultHelperError("Vault payload has no tables")
    secrets = tables.get("wallet_secrets")
    if not isinstance(secrets, dict) or coin_id not in secrets:
        raise VaultHelperError(
            f"No recovery phrase is stored in the vault for {coin_id}. Add it on the Vault page first."
        )
    entry = secrets[coin_id]
    if not isinstance(entry, dict) or entry.get("kind") != "mnemonic" or not isinstance(
        entry.get("phrase"), str
    ):
        raise VaultHelperError(f"Stored secret for {coin_id} is not a recovery phrase")
    try:
        account = dt.derive_dendra_account(entry["phrase"])
    except dt.DendraTxError as exc:
        raise VaultHelperError(str(exc)) from exc
    coins_table = tables.get("coins")
    configured_address = ""
    if isinstance(coins_table, dict) and isinstance(coins_table.get(coin_id), dict):
        configured_address = str(coins_table[coin_id].get("address") or "").strip()
    if configured_address and configured_address.lower() != account["address"].lower():
        raise VaultHelperError(
            "Stored recovery phrase does not match the receiving address configured for this wallet"
        )
    if recipient == account["address"].lower():
        raise VaultHelperError("Recipient must be a different Dendra address")

    if rest_call is None:

        def rest_call(
            method: str, path: str, body: dict[str, Any] | None = None
        ) -> tuple[int, Any]:
            return _rest_request(DENDRA_REST_BASE + path, method, body)

    status, node_info = rest_call("GET", "/cosmos/base/tendermint/v1beta1/node_info", None)
    if status != 200 or not isinstance(node_info, dict):
        raise VaultHelperError("Dendra node_info request failed")
    network = ((node_info.get("default_node_info") or {}) if isinstance(node_info, dict) else {}).get(
        "network"
    )
    if network != dt.DENDRA_CHAIN_ID:
        raise VaultHelperError(f"Unexpected Dendra chain id: {network!r}")
    chain_id = str(network)

    status, account_response = rest_call(
        "GET", f"/cosmos/auth/v1beta1/accounts/{account['address']}", None
    )
    if status == 404:
        raise VaultHelperError(
            "Dendra account does not exist on chain yet. Receive DNDR first to open this account."
        )
    if status != 200 or not isinstance(account_response, dict) or not isinstance(
        account_response.get("account"), dict
    ):
        raise VaultHelperError("Dendra account lookup failed")
    account_data = account_response["account"]
    base = account_data.get("base_account") if isinstance(account_data.get("base_account"), dict) else account_data
    try:
        account_number = int(base["account_number"])
        sequence = int(base["sequence"])
    except (KeyError, TypeError, ValueError) as exc:
        raise VaultHelperError("Dendra account response is missing account_number or sequence") from exc

    status, balance_response = rest_call(
        "GET", f"/cosmos/bank/v1beta1/balances/{account['address']}", None
    )
    if status != 200 or not isinstance(balance_response, dict):
        raise VaultHelperError("Dendra balance lookup failed")
    balance_udndr = 0
    for coin in balance_response.get("balances") or []:
        if isinstance(coin, dict) and coin.get("denom") == dt.DENDRA_DENOM:
            try:
                balance_udndr += int(coin.get("amount", "0"))
            except (TypeError, ValueError) as exc:
                raise VaultHelperError("Dendra balance response contains an invalid amount") from exc
    fee_udndr = DENDRA_FEE_UDNDR
    gas_limit = DENDRA_GAS_LIMIT
    if balance_udndr < amount_udndr + fee_udndr:
        raise VaultHelperError(
            f"Insufficient DNDR balance: have {balance_udndr} udndr, need {amount_udndr + fee_udndr} udndr "
            f"including the {fee_udndr} udndr network fee"
        )

    try:
        transaction = dt.build_bank_send_tx(
            entry["phrase"],
            recipient,
            amount_udndr,
            fee_udndr,
            gas_limit,
            sequence,
            account_number,
            chain_id=chain_id,
        )
    except dt.DendraTxError as exc:
        raise VaultHelperError(str(exc)) from exc
    tx_bytes_b64 = base64.b64encode(transaction["tx_raw"]).decode("ascii")
    status, broadcast = rest_call(
        "POST",
        "/cosmos/tx/v1beta1/txs",
        {"tx_bytes": tx_bytes_b64, "mode": "BROADCAST_MODE_SYNC"},
    )
    if status != 200 or not isinstance(broadcast, dict) or not isinstance(
        broadcast.get("tx_response"), dict
    ):
        message = None
        if isinstance(broadcast, dict):
            message = broadcast.get("message") or broadcast.get("error")
        raise VaultHelperError(f"Dendra broadcast failed: {message or status}")
    tx_response = broadcast["tx_response"]
    try:
        broadcast_code = int(tx_response.get("code", 0) or 0)
    except (TypeError, ValueError):
        broadcast_code = -1
    if broadcast_code != 0:
        raise VaultHelperError(
            f"Dendra transaction rejected (code {broadcast_code}): "
            f"{tx_response.get('raw_log') or 'unknown error'}"
        )
    tx_hash = tx_response.get("txhash") or transaction["tx_hash"]
    if not isinstance(tx_hash, str) or not tx_hash:
        raise VaultHelperError("Dendra broadcast returned no transaction hash")

    receipt = None
    for attempt in range(max(0, receipt_attempts)):
        status, tx_data = rest_call("GET", f"/cosmos/tx/v1beta1/txs/{tx_hash}", None)
        if status == 200 and isinstance(tx_data, dict) and isinstance(
            tx_data.get("tx_response"), dict
        ):
            receipt = tx_data["tx_response"]
            break
        if status not in (200, 404):
            break
        if attempt + 1 < receipt_attempts and receipt_interval > 0:
            time.sleep(receipt_interval)
    final_status = "pending"
    block_height = None
    if isinstance(receipt, dict):
        try:
            receipt_code = int(receipt.get("code", 0) or 0)
        except (TypeError, ValueError):
            receipt_code = -1
        final_status = "confirmed" if receipt_code == 0 else "failed"
        try:
            block_height = int(receipt.get("height", "0") or 0) or None
        except (TypeError, ValueError):
            block_height = None
    return {
        "tx_hash": tx_hash,
        "from": account["address"],
        "to": recipient,
        "amount_udndr": str(amount_udndr),
        "fee_udndr": str(fee_udndr),
        "gas_limit": gas_limit,
        "sequence": sequence,
        "account_number": str(account_number),
        "status": final_status,
        "block_height": block_height,
    }


def _prepare_root_vault_path() -> Path:
    _secure_dir(VAULT_DIR, enforce_root=True)
    return VAULT_PATH


def handle_request(request: dict[str, Any], *, enforce_root: bool = True) -> dict[str, Any]:
    if enforce_root and not _is_admin():
        raise VaultHelperError("Administrator privileges are required to access the custody vault")
    action = request.get("action")
    if action == "create":
        if enforce_root and VAULT_PATH.exists():
            raise VaultHelperError("Vault already exists")
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        password = request.get("password")
        payload = request.get("payload")
        if not isinstance(password, str) or not isinstance(payload, dict):
            raise VaultHelperError("Invalid create request")
        meta = create_vault_file(path, password, payload)
        return {"ok": True, "action": "create", "created_at": meta["created_at"]}
    if action == "unlock":
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        password = request.get("password")
        if not isinstance(password, str):
            raise VaultHelperError("Invalid unlock request")
        payload = unlock_vault_file(path, password)
        return {"ok": True, "action": "unlock", "payload": payload}
    if action == "update":
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        password = request.get("password")
        payload = request.get("payload")
        if not isinstance(password, str) or not isinstance(payload, dict):
            raise VaultHelperError("Invalid update request")
        meta = update_vault_file(path, password, payload)
        return {"ok": True, "action": "update", "updated_at": meta["updated_at"]}
    if action == "status":
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        return {"ok": True, "action": "status", "exists": path.exists()}
    if action == "send_etc":
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        password = request.get("vault_password")
        coin_id = request.get("coin_id")
        to_address = request.get("to")
        amount_raw = request.get("amount_wei")
        if not isinstance(password, str) or not password:
            raise VaultHelperError("Vault password is required")
        if not isinstance(coin_id, str) or not coin_id:
            raise VaultHelperError("Coin is required")
        if not isinstance(to_address, str) or not isinstance(amount_raw, (str, int)):
            raise VaultHelperError("Invalid send request")
        try:
            amount_wei = int(str(amount_raw))
        except ValueError as exc:
            raise VaultHelperError("Invalid amount") from exc
        result = send_etc_from_vault(path, password, coin_id, to_address, amount_wei)
        return {"ok": True, "action": "send_etc", **result}
    if action == "send_dendra":
        path = _prepare_root_vault_path() if enforce_root else VAULT_PATH
        password = request.get("vault_password")
        coin_id = request.get("coin_id")
        to_address = request.get("to")
        amount_raw = request.get("amount_udndr")
        if not isinstance(password, str) or not password:
            raise VaultHelperError("Vault password is required")
        if not isinstance(coin_id, str) or not coin_id:
            raise VaultHelperError("Coin is required")
        if not isinstance(to_address, str) or not isinstance(amount_raw, (str, int)):
            raise VaultHelperError("Invalid send request")
        try:
            amount_udndr = int(str(amount_raw))
        except ValueError as exc:
            raise VaultHelperError("Invalid amount") from exc
        result = send_dendra_from_vault(path, password, coin_id, to_address, amount_udndr)
        return {"ok": True, "action": "send_dendra", **result}
    raise VaultHelperError("Unknown vault action")


def _arg_value(argv: list[str], flag: str) -> str | None:
    if flag in argv:
        index = argv.index(flag)
        if index + 1 < len(argv):
            return argv[index + 1]
    return None


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    request_file = _arg_value(args, "--request-file")
    response_file = _arg_value(args, "--response-file")
    try:
        if request_file:
            raw = Path(request_file).read_text(encoding="utf-8", errors="replace")[: 2 * 1024 * 1024]
        else:
            raw = sys.stdin.read(2 * 1024 * 1024)
        request = json.loads(raw) if raw.strip() else {}
        if not isinstance(request, dict):
            raise VaultHelperError("Request must be a JSON object")
        response = handle_request(request, enforce_root=True)
    except VaultHelperError as exc:
        response = {"ok": False, "error": str(exc)}
    except Exception:
        response = {"ok": False, "error": "Vault helper failed safely; see administrator logs"}
    payload = json.dumps(response)
    if response_file:
        try:
            destination = Path(response_file)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(payload, encoding="utf-8")
            try:
                os.chmod(destination, 0o600)
            except OSError:
                pass
        except OSError:
            if sys.stdout is not None:
                sys.stdout.write(payload)
                sys.stdout.flush()
    elif sys.stdout is not None:
        sys.stdout.write(payload)
        sys.stdout.flush()
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
