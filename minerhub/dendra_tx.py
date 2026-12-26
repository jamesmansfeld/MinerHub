from __future__ import annotations

import hashlib
from typing import Any

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
DENDRA_PREFIX = "dendra"
DENDRA_DENOM = "udndr"
DENDRA_CHAIN_ID = "dendra"
DENDRA_ACCOUNT_PATH = "m/44'/118'/0'/0/0"
DENDRA_DECIMALS = 6


class DendraTxError(Exception):
    pass


def _polymod(values: list[int]) -> int:
    chk = 1
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    for value in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ value
        for index, gen in enumerate(generator):
            if (top >> index) & 1:
                chk ^= gen
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _create_checksum(hrp: str, data: list[int]) -> list[int]:
    values = _hrp_expand(hrp) + data + [0, 0, 0, 0, 0, 0]
    polymod = _polymod(values) ^ 1
    return [(polymod >> (5 * (5 - index))) & 31 for index in range(6)]


def _convertbits(data: bytes | list[int], frombits: int, tobits: int, pad: bool = True) -> list[int]:
    accumulator = 0
    bits = 0
    result: list[int] = []
    max_value = (1 << tobits) - 1
    for value in data:
        if value < 0 or (value >> frombits):
            raise DendraTxError("Invalid bech32 data")
        accumulator = (accumulator << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            result.append((accumulator >> bits) & max_value)
    if pad:
        if bits:
            result.append((accumulator << (tobits - bits)) & max_value)
    elif bits >= frombits or ((accumulator << (tobits - bits)) & max_value):
        raise DendraTxError("Invalid bech32 padding")
    return result


def bech32_encode(hrp: str, data: bytes) -> str:
    if not hrp or any(ord(char) < 33 or ord(char) > 126 for char in hrp):
        raise DendraTxError("Invalid bech32 prefix")
    data5 = _convertbits(data, 8, 5)
    combined = data5 + _create_checksum(hrp, data5)
    return hrp + "1" + "".join(CHARSET[value] for value in combined)


def bech32_decode(address: str) -> tuple[str, bytes]:
    if not isinstance(address, str) or not address:
        raise DendraTxError("Invalid bech32 address")
    if any(ord(char) < 33 or ord(char) > 126 for char in address):
        raise DendraTxError("Invalid bech32 address")
    if address.lower() != address and address.upper() != address:
        raise DendraTxError("Invalid bech32 address")
    address = address.lower()
    separator = address.rfind("1")
    if separator < 1 or separator + 7 > len(address):
        raise DendraTxError("Invalid bech32 address")
    hrp = address[:separator]
    data5: list[int] = []
    for char in address[separator + 1 :]:
        try:
            data5.append(CHARSET.index(char))
        except ValueError as exc:
            raise DendraTxError("Invalid bech32 character") from exc
    if _polymod(_hrp_expand(hrp) + data5) != 1:
        raise DendraTxError("Invalid bech32 checksum")
    payload = data5[:-6]
    try:
        decoded = bytes(_convertbits(payload, 5, 8, pad=False))
    except DendraTxError as exc:
        raise DendraTxError("Invalid bech32 payload") from exc
    return hrp, decoded


def validate_dendra_address(address: str) -> str:
    hrp, data = bech32_decode(address)
    if hrp != DENDRA_PREFIX or len(data) != 20:
        raise DendraTxError("Invalid Dendra recipient address")
    return address.lower()


def _varint(value: int) -> bytes:
    if value < 0:
        raise DendraTxError("Negative protobuf varint")
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            break
    return bytes(out)


def _field_varint(number: int, value: int) -> bytes:
    if value == 0:
        return b""
    return _varint(number << 3) + _varint(value)


def _field_bytes(number: int, value: bytes) -> bytes:
    if not value:
        return b""
    return _varint((number << 3) | 2) + _varint(len(value)) + value


def _field_string(number: int, value: str) -> bytes:
    return _field_bytes(number, value.encode("utf-8"))


def derive_dendra_account(
    mnemonic: str, account_path: str = DENDRA_ACCOUNT_PATH, prefix: str = DENDRA_PREFIX
) -> dict[str, Any]:
    try:
        from eth_account import Account
        from eth_keys import keys
    except Exception as exc:
        raise DendraTxError("eth-account signing library is not available") from exc
    words = mnemonic.split()
    if len(words) not in (12, 15, 24):
        raise DendraTxError("Recovery phrase must contain 12, 15 or 24 words")
    Account.enable_unaudited_hdwallet_features()
    try:
        account = Account.from_mnemonic(mnemonic.strip(), account_path=account_path)
    except Exception as exc:
        raise DendraTxError("Recovery phrase is not a valid BIP39 mnemonic") from exc
    private_key = keys.PrivateKey(bytes(account.key))
    compressed_pubkey = private_key.public_key.to_compressed_bytes()
    address_hash = hashlib.new(
        "ripemd160", hashlib.sha256(compressed_pubkey).digest()
    ).digest()
    return {
        "private_key": private_key,
        "pubkey": compressed_pubkey,
        "address": bech32_encode(prefix, address_hash),
    }


def build_bank_send_tx(
    mnemonic: str,
    to_address: str,
    amount_udndr: int,
    fee_udndr: int,
    gas_limit: int,
    sequence: int,
    account_number: int,
    chain_id: str = DENDRA_CHAIN_ID,
    memo: str = "",
    account_path: str = DENDRA_ACCOUNT_PATH,
) -> dict[str, Any]:
    if amount_udndr <= 0:
        raise DendraTxError("Amount must be greater than zero")
    if fee_udndr < 0 or gas_limit <= 0:
        raise DendraTxError("Invalid fee or gas limit")
    try:
        recipient = validate_dendra_address(to_address)
    except DendraTxError:
        raise
    account = derive_dendra_account(mnemonic, account_path)
    from_address = account["address"]
    if recipient == from_address.lower():
        raise DendraTxError("Recipient must be a different Dendra address")
    msg_send = (
        _field_string(1, from_address)
        + _field_string(2, recipient)
        + _field_bytes(3, _field_string(1, DENDRA_DENOM) + _field_string(2, str(amount_udndr)))
    )
    any_message = _field_string(1, "/cosmos.bank.v1beta1.MsgSend") + _field_bytes(2, msg_send)
    tx_body = _field_bytes(1, any_message) + (_field_string(2, memo) if memo else b"")

    pubkey_any = _field_string(1, "/cosmos.crypto.secp256k1.PubKey") + _field_bytes(
        2, _field_bytes(1, account["pubkey"])
    )
    single_mode = _field_varint(1, 1)
    mode_info = _field_bytes(1, single_mode)
    signer_info = (
        _field_bytes(1, pubkey_any)
        + _field_bytes(2, mode_info)
        + _field_varint(3, sequence)
    )
    fee_coin = _field_string(1, DENDRA_DENOM) + _field_string(2, str(fee_udndr))
    fee = _field_bytes(1, fee_coin) + _field_varint(2, gas_limit)
    auth_info = _field_bytes(1, signer_info) + _field_bytes(2, fee)
    sign_doc = (
        _field_bytes(1, tx_body)
        + _field_bytes(2, auth_info)
        + _field_string(3, chain_id)
        + _field_varint(4, account_number)
    )
    digest = hashlib.sha256(sign_doc).digest()
    signature = bytes(account["private_key"].sign_msg_hash_non_recoverable(digest).to_bytes())
    if len(signature) != 64:
        raise DendraTxError("Unexpected secp256k1 signature length")
    tx_raw = (
        _field_bytes(1, tx_body)
        + _field_bytes(2, auth_info)
        + _field_bytes(3, signature)
    )
    tx_hash = hashlib.sha256(tx_raw).hexdigest().upper()
    return {
        "from": from_address,
        "to": recipient,
        "tx_raw": tx_raw,
        "tx_hash": tx_hash,
        "sign_doc": sign_doc,
        "digest": digest,
        "signature": signature,
        "pubkey": account["pubkey"],
        "amount_udndr": amount_udndr,
        "fee_udndr": fee_udndr,
        "gas_limit": gas_limit,
        "sequence": sequence,
        "account_number": account_number,
        "chain_id": chain_id,
        "tx_body": tx_body,
        "auth_info": auth_info,
    }
