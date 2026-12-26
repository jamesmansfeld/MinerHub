from __future__ import annotations

import re

DENDRA_ADDRESS_RE = re.compile(r"^dendra1[02-9ac-hj-np-z]{38,90}$")
PRIVATE_KEY_RE = re.compile(r"^(0[xX])?[0-9a-fA-F]{64}$")


def validate_wallet_value(runner: str, value: str) -> str:
    address = value.strip()
    if not address:
        raise ValueError("Enter a public wallet address.")
    if address.lower() == "new":
        raise ValueError(
            "MinerHub never creates wallets or handles seed phrases. Enter an existing public address."
        )
    if any(character.isspace() for character in address):
        raise ValueError(
            "That looks like a recovery phrase. MinerHub never accepts seed phrases or private keys."
        )
    if PRIVATE_KEY_RE.fullmatch(address):
        raise ValueError(
            "That looks like a private key. MinerHub never accepts seed phrases or private keys."
        )
    if runner == "dendra":
        if not address.startswith("dendra1"):
            raise ValueError("Dendra addresses start with dendra1.")
        if not DENDRA_ADDRESS_RE.fullmatch(address):
            raise ValueError(
                "Enter a Dendra address: dendra1 followed by 38 to 90 bech32 characters. "
                "The official installer verifies the checksum."
            )
    return address
