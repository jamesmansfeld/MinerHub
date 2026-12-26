from __future__ import annotations

from decimal import Decimal

import pytest

from minerhub.config import CoinConfig
from minerhub.wallet import (
    WalletError,
    WalletService,
    crypto_decimals,
    format_aud,
    format_crypto,
    parse_aud_rate,
    parse_dendra_balance,
    parse_kraken_pearl_price,
    parse_pearl_balance,
    parse_pearl_price,
)
from tests.conftest import DENDRA_WALLET, PEARL_WALLET

AUD_RATE = Decimal("1.5345")
FRANKFURTER_RESPONSE = {
    "amount": 1.0,
    "base": "USD",
    "date": "2026-12-24",
    "rates": {"AUD": float(AUD_RATE)},
}

PEARL = CoinConfig(
    id="pearl",
    name="Pearl",
    ticker="PRL",
    runner="srbminer",
    wallet=PEARL_WALLET,
    options={"algorithm": "pearlhash", "pool": "global.pearlfortune.org:8888"},
)
DENDRA = CoinConfig(
    id="dendra",
    name="Dendra",
    ticker="DNDR",
    runner="dendra",
    wallet=DENDRA_WALLET,
    options={
        "network": "mainnet",
        "model": "text-8gb",
        "judge": "off",
        "project": "dendra-miner-mainnet",
        "install_script": "deploy/mainnet-miner/install.sh",
    },
)


class FakeHTTP:
    def __init__(
        self,
        responses: dict[str, object],
        post_responses: dict[str, object] | None = None,
        text_responses: dict[str, object] | None = None,
    ) -> None:
        self.responses = responses
        self.post_responses = post_responses or {}
        self.text_responses = text_responses or {}
        self.calls: list[str] = []

    def __call__(self, url: str):
        self.calls.append(url)
        for key, value in self.responses.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(f"unexpected URL: {url}")

    def post(self, url: str, payload):
        self.calls.append(url)
        for key, value in self.post_responses.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(f"unexpected POST URL: {url}")

    def text(self, url: str) -> str:
        self.calls.append(url)
        for key, value in self.text_responses.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return str(value)
        raise AssertionError(f"unexpected text URL: {url}")


def test_fetch_all_pearl_and_dendra():
    http = FakeHTTP(
        {
            "blockbook.pearlnetwork.net/api/v2/address/prl1testwallet?details=basic": {
                "address": PEARL_WALLET,
                "balance": "123456789",
            },
            "api.dendranetwork.com/rest/cosmos/bank/v1beta1/balances/": {
                "balances": [
                    {"denom": "udndr", "amount": "1234567890"},
                    {"denom": "uatom", "amount": "999999"},
                ]
            },
            "pearlfortune.org/api/v1/market/price": {
                "data": {"symbol": "PRL", "price_usd": 1.47, "source": "kraken", "fetched_at": 1}
            },
            "api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE,
        }
    )
    service = WalletService(http)
    values = service.fetch_all({"pearl": PEARL, "dendra": DENDRA})

    pearl = values["pearl"]
    assert pearl.balance == Decimal("1.23456789")
    assert pearl.price_aud == Decimal("1.47") * AUD_RATE
    assert pearl.value_aud == Decimal("1.23456789") * pearl.price_aud
    assert pearl.price_source == "kraken (Pearl Fortune)"
    assert pearl.fx_rate == AUD_RATE
    assert pearl.fx_source == "Frankfurter"
    assert pearl.balance_error is None
    assert pearl.price_error is None
    assert pearl.updated_at is not None

    dendra = values["dendra"]
    assert dendra.balance == Decimal("1234.567890")
    assert dendra.price_aud is None
    assert dendra.value_aud is None
    assert dendra.price_source is None
    assert dendra.fx_source is None
    assert dendra.balance_error is None
    assert dendra.price_error == "No documented DNDR price source yet."

    assert http.calls == [
        "https://blockbook.pearlnetwork.net/api/v2/address/prl1testwallet?details=basic",
        "https://pearlfortune.org/api/v1/market/price",
        "https://api.frankfurter.app/latest?from=USD&to=AUD",
        f"https://api.dendranetwork.com/rest/cosmos/bank/v1beta1/balances/{DENDRA_WALLET}",
    ]


def test_pearl_price_falls_back_to_kraken():
    http = FakeHTTP(
        {
            "pearlfortune.org/api/v1/market/price": WalletError("HTTP 503 from pearlfortune.org"),
            "api.kraken.com/0/public/Ticker": {
                "error": [],
                "result": {"PEARLUSD": {"c": ["1.5000", "2.0"], "b": ["1.49", "1"], "a": ["1.51", "1"]}},
            },
        }
    )
    service = WalletService(http)
    price, source = service.fetch_pearl_price()
    assert price == Decimal("1.5000")
    assert source == "Kraken"
    assert len(http.calls) == 2


def test_pearl_price_reports_both_failures():
    http = FakeHTTP(
        {
            "pearlfortune.org/api/v1/market/price": WalletError("HTTP 503 from pearlfortune.org"),
            "api.kraken.com/0/public/Ticker": WalletError("timed out reading api.kraken.com"),
        }
    )
    service = WalletService(http)
    with pytest.raises(WalletError) as info:
        service.fetch_pearl_price()
    assert "HTTP 503" in str(info.value)
    assert "timed out" in str(info.value)


def test_fetch_aud_rate():
    http = FakeHTTP({"api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE})
    rate, source = WalletService(http).fetch_aud_rate()
    assert rate == AUD_RATE
    assert source == "Frankfurter"


def test_missing_or_invalid_wallet_makes_no_network_calls():
    http = FakeHTTP({})
    service = WalletService(http)
    for wallet in ("", "new", "one two three four five six", "ab" * 32):
        coin = CoinConfig(
            id="pearl",
            name="Pearl",
            ticker="PRL",
            runner="srbminer",
            wallet=wallet,
            options={"algorithm": "pearlhash", "pool": "x:1"},
        )
        value = service.fetch_coin(coin)
        assert value.balance is None
        assert value.balance_error
        assert value.value_aud is None
    assert http.calls == []


def test_balance_error_is_captured_but_price_still_loaded():
    http = FakeHTTP(
        {
            "blockbook.pearlnetwork.net": WalletError("HTTP 500 from blockbook.pearlnetwork.net"),
            "pearlfortune.org/api/v1/market/price": {
                "data": {"symbol": "PRL", "price_usd": 1.47, "source": "kraken"}
            },
            "api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE,
        }
    )
    service = WalletService(http)
    value = service.fetch_coin(PEARL)
    assert value.balance is None
    assert "Balance unavailable: HTTP 500" in value.balance_error
    assert value.price_aud == Decimal("1.47") * AUD_RATE
    assert value.value_aud is None
    assert value.price_source == "kraken (Pearl Fortune)"
    assert value.fx_source == "Frankfurter"


def test_price_error_is_captured_but_balance_still_loaded():
    http = FakeHTTP(
        {
            "blockbook.pearlnetwork.net": {"balance": "100000000"},
            "pearlfortune.org": WalletError("cannot reach pearlfortune.org: offline"),
            "api.kraken.com": WalletError("cannot reach api.kraken.com: offline"),
        }
    )
    service = WalletService(http)
    value = service.fetch_coin(PEARL)
    assert value.balance == Decimal("1")
    assert value.price_aud is None
    assert value.value_aud is None
    assert "Price unavailable:" in value.price_error


def test_fx_error_is_captured_but_balance_still_loaded():
    http = FakeHTTP(
        {
            "blockbook.pearlnetwork.net": {"balance": "100000000"},
            "pearlfortune.org/api/v1/market/price": {
                "data": {"symbol": "PRL", "price_usd": 1.47, "source": "kraken"}
            },
            "api.frankfurter.app": WalletError("HTTP 500 from api.frankfurter.app"),
        }
    )
    service = WalletService(http)
    value = service.fetch_coin(PEARL)
    assert value.balance == Decimal("1")
    assert value.price_aud is None
    assert value.value_aud is None
    assert "Price unavailable: HTTP 500" in value.price_error


def test_parsers_reject_bad_payloads():
    with pytest.raises(WalletError):
        parse_pearl_balance({})
    with pytest.raises(WalletError):
        parse_pearl_balance({"balance": "abc"})
    with pytest.raises(WalletError):
        parse_dendra_balance({"balances": "not-a-list"})
    with pytest.raises(WalletError):
        parse_pearl_price({"data": {"price_usd": 0, "source": "x"}})
    with pytest.raises(WalletError):
        parse_kraken_pearl_price({"error": ["bad"], "result": {}})
    with pytest.raises(WalletError):
        parse_kraken_pearl_price({"error": [], "result": {"PEARLUSD": {"c": []}}})
    with pytest.raises(WalletError):
        parse_aud_rate({"rates": {}})
    with pytest.raises(WalletError):
        parse_aud_rate({"rates": {"AUD": 0}})
    with pytest.raises(WalletError):
        parse_aud_rate({})


def test_dendra_zero_when_no_udndr():
    assert parse_dendra_balance({"balances": []}) == Decimal(0)
    assert parse_dendra_balance({"balances": [{"denom": "udndr", "amount": "0"}]}) == Decimal(0)


def test_new_coin_price_from_coingecko_without_pearl_balance_call():
    http = FakeHTTP(
        {
            "api.coingecko.com/api/v3/simple/price": {"xelis": {"usd": 0.12}},
            "api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE,
        }
    )
    coin = CoinConfig(
        id="xelis",
        name="Xelis",
        ticker="XEL",
        runner="srbminer",
        wallet="xel1testwallet",
        options={"algorithm": "xelishashv3", "pool": "xelis.herominers.com:1225"},
    )
    values = WalletService(http).fetch_all({"xelis": coin})
    value = values["xelis"]
    assert value.balance is None
    assert "Xelis hides balances on-chain" in value.balance_error
    assert value.price_aud == Decimal("0.12") * AUD_RATE
    assert value.price_source == "CoinGecko"
    assert value.fx_source == "Frankfurter"
    assert value.value_aud is None
    assert value.price_error is None
    assert http.calls == [
        "https://api.coingecko.com/api/v3/simple/price?ids=xelis&vs_currencies=usd",
        "https://api.frankfurter.app/latest?from=USD&to=AUD",
    ]


def test_coingecko_batches_multiple_coins():
    http = FakeHTTP(
        {
            "api.coingecko.com/api/v3/simple/price": {
                "xelis": {"usd": 0.12},
                "zano": {"usd": 2.16},
            },
            "api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE,
        }
    )
    coins = {
        "xelis": CoinConfig(
            id="xelis",
            name="Xelis",
            ticker="XEL",
            runner="srbminer",
            wallet="xel1testwallet",
            options={"algorithm": "xelishashv3", "pool": "xelis.herominers.com:1225"},
        ),
        "zano": CoinConfig(
            id="zano",
            name="Zano",
            ticker="ZANO",
            runner="srbminer",
            wallet="zano1testwallet",
            options={"algorithm": "progpow_zano", "pool": "zano.herominers.com:1110"},
        ),
    }
    values = WalletService(http).fetch_all(coins)
    assert values["xelis"].price_aud == Decimal("0.12") * AUD_RATE
    assert values["zano"].price_aud == Decimal("2.16") * AUD_RATE
    assert len(http.calls) == 2
    assert "ids=xelis%2Czano" in http.calls[0]


def new_coin(coin_id, name, ticker, algorithm, wallet):
    return CoinConfig(
        id=coin_id,
        name=name,
        ticker=ticker,
        runner="srbminer",
        wallet=wallet,
        options={"algorithm": algorithm, "pool": "pool.example:1"},
    )


def test_all_new_coin_balances_and_privacy_messages():
    gecko_ids = [
        "ethereum-classic",
        "ergo",
        "neurai",
        "quai-network",
        "quantus",
        "ravencoin",
        "xelis",
        "zano",
    ]
    gecko_response = {gecko_id: {"usd": 1.0} for gecko_id in gecko_ids}
    http = FakeHTTP(
        {
            "api.coingecko.com/api/v3/simple/price": gecko_response,
            "api.frankfurter.app/latest?from=USD&to=AUD": FRANKFURTER_RESPONSE,
            "api.ergoplatform.com/api/v1/addresses/": {
                "confirmed": {"nanoErgs": 1500000000},
                "unconfirmed": {"nanoErgs": 500000000},
            },
            "explorer.qu.ai/api/address/": {
                "info": {"balance_quai": "2500000000000000000"}
            },
            "api.ravencoinexplorer.com/api/v1/address/": {
                "ok": True,
                "data": {"balance_rvn": "4250.19701351", "balance_sats": 425019701351},
            },
        },
        post_responses={
            "geth-at.etc-network.info": {
                "jsonrpc": "2.0",
                "id": 1,
                "result": "0x1158e460913d00000",
            },
            "sqm.quantus.com/v1/graphql": {
                "data": {"account_by_pk": {"free": "10000000000", "reserved": "5000000000"}}
            },
        },
        text_responses={"explorer.neurai.org/api/getbalance/": "397500"},
    )
    coins = {
        "xelis": new_coin("xelis", "Xelis", "XEL", "xelishashv3", "xel:testwallet"),
        "zano": new_coin("zano", "Zano", "ZANO", "progpow_zano", "zano:testwallet"),
        "ergo": new_coin("ergo", "Ergo", "ERG", "autolykos2", "9testwallet"),
        "quai": new_coin("quai", "Quai", "QUAI", "kawpow", "0xtestwallet"),
        "neurai": new_coin("neurai", "Neurai", "XNA", "kawpow", "Ntestwallet"),
        "ravencoin": new_coin("ravencoin", "Ravencoin", "RVN", "kawpow", "Rtestwallet"),
        "ethereum-classic": new_coin(
            "ethereum-classic", "Ethereum Classic", "ETC", "etchash", "0xtestwallet"
        ),
        "quantus": new_coin("quantus", "Quantus", "QTC", "quantus", "qzotestwallet"),
    }
    service = WalletService(http, http_post_fn=http.post, http_text_fn=http.text)
    values = service.fetch_all(coins)

    assert values["xelis"].balance is None
    assert "Xelis hides balances on-chain" in values["xelis"].balance_error
    assert values["xelis"].price_aud == AUD_RATE
    assert values["xelis"].value_aud is None
    assert "Zano is privacy-preserving" in values["zano"].balance_error
    assert values["zano"].price_aud == AUD_RATE

    assert values["ergo"].balance == Decimal("2.0")
    assert values["quai"].balance == Decimal("2.5")
    assert values["neurai"].balance == Decimal("397500")
    assert values["ravencoin"].balance == Decimal("4250.19701351")
    assert values["ethereum-classic"].balance == Decimal("20")
    assert values["quantus"].balance == Decimal("0.015")
    for coin_id in (
        "ergo",
        "quai",
        "neurai",
        "ravencoin",
        "ethereum-classic",
        "quantus",
    ):
        value = values[coin_id]
        assert value.price_source == "CoinGecko"
        assert value.price_aud == AUD_RATE
        assert value.value_aud == value.balance * AUD_RATE
        assert value.balance_error is None
        assert value.price_error is None

    assert "api.coingecko.com/api/v3/simple/price" in " ".join(http.calls)
    assert any("explorer.neurai.org/api/getbalance/" in url for url in http.calls)
    assert "https://geth-at.etc-network.info" in http.calls
    assert "https://sqm.quantus.com/v1/graphql" in http.calls


def test_quai_unfunded_address_returns_zero_balance():
    http = FakeHTTP(
        {
            "explorer.qu.ai/api/address/": {
                "address": "0x00530e7f3e10be738031029a3a395e7f08aafcd5",
                "info": None,
                "txs": [],
            }
        }
    )
    service = WalletService(http)
    assert service.fetch_quai_balance("0x00530e7f3e10be738031029a3a395e7f08aafcd5") == Decimal(0)


def test_ergo_rejects_raw_hex_key_data():
    http = FakeHTTP({})
    service = WalletService(http)
    with pytest.raises(WalletError, match="raw hex key data"):
        service.fetch_ergo_balance("0488b21e" + "ab" * 74)
    assert http.calls == []


def test_etc_rpc_falls_back_to_next_endpoint():
    http = FakeHTTP(
        {},
        post_responses={
            "geth-at.etc-network.info": WalletError("cannot reach geth-at.etc-network.info"),
            "erigon-at.etc-network.info": {
                "jsonrpc": "2.0",
                "id": 1,
                "result": "0xde0b6b3a7640000",
            },
        },
    )
    service = WalletService(http, http_post_fn=http.post)
    assert service.fetch_ethereum_classic_balance("0xtestwallet") == Decimal("1")


def test_new_coin_decimal_places():
    assert crypto_decimals("xelis") == 8
    assert crypto_decimals("zano") == 12
    assert crypto_decimals("ergo") == 9
    assert crypto_decimals("quai") == 18
    assert crypto_decimals("neurai") == 8
    assert crypto_decimals("ravencoin") == 8
    assert crypto_decimals("ethereum-classic") == 18
    assert crypto_decimals("quantus") == 12
    xelis = CoinConfig(
        id="xelis",
        name="Xelis",
        ticker="XEL",
        runner="srbminer",
        options={"algorithm": "xelishashv3", "pool": "x"},
    )
    zano = CoinConfig(
        id="zano",
        name="Zano",
        ticker="ZANO",
        runner="srbminer",
        options={"algorithm": "progpow_zano", "pool": "x"},
    )
    assert crypto_decimals(xelis) == 8
    assert crypto_decimals(zano) == 12


def test_formatting_helpers():
    assert format_crypto(Decimal("109713.57284097"), 8) == "109,713.57284097"
    assert format_crypto(Decimal("1.5"), 8) == "1.50000000"
    assert format_crypto(Decimal("0.00000001"), 8) == "0.00000001"
    assert format_crypto(Decimal(0), 8) == "0.00000000"
    assert format_crypto(Decimal("1234.56789"), 6) == "1,234.567890"
    assert format_crypto(Decimal("0.000001"), 6) == "0.000001"
    assert format_crypto(None, 8) == "—"

    assert format_aud(Decimal("1234.5")) == "A$1,234.50"
    assert format_aud(Decimal("2.255715")) == "A$2.256"
    assert format_aud(Decimal("0.834")) == "A$0.834"
    assert format_aud(Decimal("0.830")) == "A$0.83"
    assert format_aud(Decimal("0.005")) == "A$0.005"
    assert format_aud(Decimal("0.0004")) == "<A$0.001"
    assert format_aud(Decimal("0.0005")) == "A$0.001"
    assert format_aud(Decimal("12.3456")) == "A$12.346"
    assert format_aud(Decimal(0)) == "A$0.00"
    assert format_aud(None) == "—"
    assert crypto_decimals("srbminer") == 8
    assert crypto_decimals("dendra") == 6
    assert crypto_decimals("unknown") == 8
