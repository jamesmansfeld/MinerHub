from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable

from .config import CoinConfig
from .walletcheck import validate_wallet_value

PEARL_BLOCKBOOK_BASE = "https://blockbook.pearlnetwork.net"
DENDRA_API_BASE = "https://api.dendranetwork.com"
PEARL_PRICE_URL = "https://pearlfortune.org/api/v1/market/price"
KRAKEN_PEARL_URL = "https://api.kraken.com/0/public/Ticker?pair=PEARLUSD"
FRANKFURTER_AUD_URL = "https://api.frankfurter.app/latest?from=USD&to=AUD"
COINGECKO_SIMPLE_PRICE_URL = "https://api.coingecko.com/api/v3/simple/price"
NEURAI_EXPLORER_BASE = "https://explorer.neurai.org"
ERGO_API_BASE = "https://api.ergoplatform.com"
QUAI_EXPLORER_BASE = "https://explorer.qu.ai"
RAVENCOIN_EXPLORER_BASE = "https://api.ravencoinexplorer.com"
QUANTUS_GRAPHQL_URL = "https://sqm.quantus.com/v1/graphql"
ETC_RPC_URLS = (
    "https://geth-at.etc-network.info",
    "https://erigon-at.etc-network.info",
    "https://besu-de.etc-network.info",
    "https://geth-de.etc-network.info",
    "https://rpc.etcplanets.com",
    "https://etc.rivet.link",
)
COINGECKO_IDS = {
    "xelis": "xelis",
    "zano": "zano",
    "ergo": "ergo",
    "quai": "quai-network",
    "neurai": "neurai",
    "ravencoin": "ravencoin",
    "ethereum-classic": "ethereum-classic",
    "quantus": "quantus",
}

PEARL_DECIMALS = 8
DENDRA_DECIMALS = 6
RUNNER_DECIMALS = {"srbminer": PEARL_DECIMALS, "dendra": DENDRA_DECIMALS}
COIN_DECIMALS = {
    "pearl": 8,
    "xelis": 8,
    "zano": 12,
    "ergo": 9,
    "quai": 18,
    "neurai": 8,
    "ravencoin": 8,
    "ethereum-classic": 18,
    "quantus": 12,
    "dendra": 6,
}


def crypto_decimals(coin_or_runner) -> int:
    if hasattr(coin_or_runner, "id"):
        coin_id = getattr(coin_or_runner, "id")
        runner = getattr(coin_or_runner, "runner", "")
        if coin_id in COIN_DECIMALS:
            return COIN_DECIMALS[coin_id]
        return RUNNER_DECIMALS.get(runner, PEARL_DECIMALS)
    if isinstance(coin_or_runner, str):
        if coin_or_runner in COIN_DECIMALS:
            return COIN_DECIMALS[coin_or_runner]
        return RUNNER_DECIMALS.get(coin_or_runner, PEARL_DECIMALS)
    return PEARL_DECIMALS


class WalletError(Exception):
    pass


@dataclass
class WalletValue:
    coin_id: str
    address: str
    balance: Decimal | None = None
    price_aud: Decimal | None = None
    value_aud: Decimal | None = None
    price_source: str | None = None
    fx_rate: Decimal | None = None
    fx_source: str | None = None
    balance_error: str | None = None
    price_error: str | None = None
    updated_at: float | None = None


def _http_body(url: str, data: bytes | None = None, timeout: float = 12.0) -> bytes:
    host = urllib.parse.urlsplit(url).hostname or "server"
    headers = {
        "User-Agent": "MinerHub/0.1",
        "Accept": "application/json",
        "Connection": "close",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise WalletError(f"HTTP {exc.code} from {host}") from exc
    except urllib.error.URLError as exc:
        raise WalletError(f"cannot reach {host}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise WalletError(f"timed out reading {host}") from exc
    except OSError as exc:
        raise WalletError(f"network error reading {host}: {exc}") from exc


def http_get_json(url: str, timeout: float = 12.0) -> Any:
    host = urllib.parse.urlsplit(url).hostname or "server"
    body = _http_body(url, timeout=timeout)
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WalletError(f"{host} returned invalid JSON") from exc


def http_get_text(url: str, timeout: float = 12.0) -> str:
    return _http_body(url, timeout=timeout).decode("utf-8", errors="replace")


def http_post_json(url: str, payload: Any, timeout: float = 12.0) -> Any:
    host = urllib.parse.urlsplit(url).hostname or "server"
    body = _http_body(url, data=json.dumps(payload).encode("utf-8"), timeout=timeout)
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WalletError(f"{host} returned invalid JSON") from exc


def _to_decimal(value: Any, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise WalletError(f"invalid {field} in response") from exc
    if not number.is_finite():
        raise WalletError(f"invalid {field} in response")
    return number


def parse_pearl_balance(payload: Any) -> Decimal:
    if not isinstance(payload, dict) or "balance" not in payload:
        raise WalletError("Pearl balance response missing balance")
    atomic = _to_decimal(payload["balance"], "Pearl balance")
    if atomic < 0:
        raise WalletError("Pearl balance is negative")
    return atomic / (Decimal(10) ** PEARL_DECIMALS)


def parse_dendra_balance(payload: Any) -> Decimal:
    if not isinstance(payload, dict):
        raise WalletError("Dendra balance response is not an object")
    balances = payload.get("balances", [])
    if not isinstance(balances, list):
        raise WalletError("Dendra balance response missing balances")
    total = Decimal(0)
    for item in balances:
        if not isinstance(item, dict):
            continue
        if item.get("denom") == "udndr":
            total += _to_decimal(item.get("amount", "0"), "Dendra balance")
    if total < 0:
        raise WalletError("Dendra balance is negative")
    return total / (Decimal(10) ** DENDRA_DECIMALS)


def parse_pearl_price(payload: Any) -> tuple[Decimal, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise WalletError("Pearl price response missing data")
    data = payload["data"]
    price = _to_decimal(data.get("price_usd"), "Pearl price")
    if price <= 0:
        raise WalletError("Pearl price is not positive")
    source = data.get("source")
    label = f"{source} (Pearl Fortune)" if isinstance(source, str) and source.strip() else "Pearl Fortune"
    return price, label


def parse_kraken_pearl_price(payload: Any) -> tuple[Decimal, str]:
    if not isinstance(payload, dict):
        raise WalletError("Kraken price response is not an object")
    if payload.get("error"):
        raise WalletError("Kraken returned an error")
    result = payload.get("result")
    if not isinstance(result, dict) or not result:
        raise WalletError("Kraken price response is empty")
    ticker = result.get("PEARLUSD") or next(iter(result.values()))
    if not isinstance(ticker, dict):
        raise WalletError("Kraken price response missing ticker")
    close = ticker.get("c")
    if not isinstance(close, list) or not close:
        raise WalletError("Kraken price response missing last trade")
    price = _to_decimal(close[0], "Kraken price")
    if price <= 0:
        raise WalletError("Kraken price is not positive")
    return price, "Kraken"


def parse_aud_rate(payload: Any) -> Decimal:
    if not isinstance(payload, dict) or not isinstance(payload.get("rates"), dict):
        raise WalletError("exchange-rate response missing rates")
    rate = _to_decimal(payload["rates"].get("AUD"), "AUD rate")
    if rate <= 0:
        raise WalletError("AUD rate is not positive")
    return rate


def format_crypto(value: Decimal | None, decimals: int) -> str:
    if value is None:
        return "—"
    quantum = Decimal(1).scaleb(-decimals)
    quantized = value.quantize(quantum)
    return f"{quantized:,.{decimals}f}"


def format_aud(value: Decimal | None) -> str:
    if value is None:
        return "—"
    sign = "-" if value < 0 else ""
    absolute = abs(value)
    quantized = absolute.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    if value != 0 and quantized == 0:
        return "-A$<0.001" if value < 0 else "<A$0.001"
    text = f"{quantized:,.3f}"
    if text.endswith("0"):
        text = text[:-1]
    return f"{sign}A${text}"


class WalletService:
    def __init__(
        self,
        http_get: Callable[[str], Any] | None = None,
        http_post_fn: Callable[[str, Any], Any] | None = None,
        http_text_fn: Callable[[str], str] | None = None,
    ) -> None:
        self.http_get = http_get or http_get_json
        self.http_post = http_post_fn or http_post_json
        self.http_get_text = http_text_fn or http_get_text

    def fetch_pearl_balance(self, address: str) -> Decimal:
        encoded = urllib.parse.quote(address, safe="")
        url = f"{PEARL_BLOCKBOOK_BASE}/api/v2/address/{encoded}?details=basic"
        return parse_pearl_balance(self.http_get(url))

    def fetch_dendra_balance(self, address: str) -> Decimal:
        encoded = urllib.parse.quote(address, safe="")
        url = f"{DENDRA_API_BASE}/rest/cosmos/bank/v1beta1/balances/{encoded}"
        return parse_dendra_balance(self.http_get(url))

    def fetch_neurai_balance(self, address: str) -> Decimal:
        encoded = urllib.parse.quote(address, safe="")
        text = self.http_get_text(f"{NEURAI_EXPLORER_BASE}/api/getbalance/{encoded}").strip()
        if not text:
            raise WalletError("Neurai explorer returned an empty balance")
        value = _to_decimal(text, "Neurai balance")
        if value < 0:
            raise WalletError("Neurai balance is negative")
        return value

    def fetch_ergo_balance(self, address: str) -> Decimal:
        if re.fullmatch(r"[0-9a-fA-F]{64,}", address):
            raise WalletError(
                "That value is raw hex key data, not an Ergo receiving address. "
                "Enter the public base58 address from your Ergo wallet."
            )
        encoded = urllib.parse.quote(address, safe="")
        payload = self.http_get(
            f"{ERGO_API_BASE}/api/v1/addresses/{encoded}/balance/total"
        )
        if not isinstance(payload, dict):
            raise WalletError("Ergo balance response is not an object")
        confirmed = payload.get("confirmed")
        if not isinstance(confirmed, dict) or confirmed.get("nanoErgs") is None:
            raise WalletError("Ergo balance response missing confirmed nanoErgs")
        nano = _to_decimal(confirmed["nanoErgs"], "Ergo balance")
        unconfirmed = payload.get("unconfirmed")
        if isinstance(unconfirmed, dict) and unconfirmed.get("nanoErgs") is not None:
            nano += _to_decimal(unconfirmed["nanoErgs"], "Ergo unconfirmed balance")
        if nano < 0:
            raise WalletError("Ergo balance is negative")
        return nano / (Decimal(10) ** 9)

    def fetch_quai_balance(self, address: str) -> Decimal:
        encoded = urllib.parse.quote(address, safe="")
        payload = self.http_get(
            f"{QUAI_EXPLORER_BASE}/api/address/{encoded}?includeTransactions=false"
        )
        if not isinstance(payload, dict):
            raise WalletError("Quai balance response is not an object")
        info = payload.get("info")
        if info is None:
            reason = payload.get("balanceUnavailableReason")
            if reason:
                raise WalletError(f"Quai balance unavailable: {reason}")
            return Decimal(0)
        if not isinstance(info, dict) or info.get("balance_quai") is None:
            raise WalletError("Quai balance response missing balance_quai")
        value = _to_decimal(info["balance_quai"], "Quai balance")
        if value < 0:
            raise WalletError("Quai balance is negative")
        return value / (Decimal(10) ** 18)

    def fetch_ravencoin_balance(self, address: str) -> Decimal:
        encoded = urllib.parse.quote(address, safe="")
        payload = self.http_get(f"{RAVENCOIN_EXPLORER_BASE}/api/v1/address/{encoded}")
        if not isinstance(payload, dict):
            raise WalletError("Ravencoin balance response is not an object")
        if payload.get("ok") is not True:
            error = payload.get("error")
            message = error.get("message") if isinstance(error, dict) else str(error or "request failed")
            raise WalletError(f"Ravencoin explorer error: {message}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise WalletError("Ravencoin balance response missing data")
        if data.get("balance_rvn") is not None:
            value = _to_decimal(data["balance_rvn"], "Ravencoin balance")
            if value < 0:
                raise WalletError("Ravencoin balance is negative")
            return value
        if data.get("balance_sats") is not None:
            value = _to_decimal(data["balance_sats"], "Ravencoin balance")
            if value < 0:
                raise WalletError("Ravencoin balance is negative")
            return value / (Decimal(10) ** 8)
        raise WalletError("Ravencoin balance response missing balance")

    def fetch_ethereum_classic_balance(self, address: str) -> Decimal:
        errors: list[str] = []
        for rpc_url in ETC_RPC_URLS:
            try:
                payload = self.http_post(
                    rpc_url,
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "eth_getBalance",
                        "params": [address, "latest"],
                    },
                )
                if not isinstance(payload, dict):
                    raise WalletError("ETC RPC response is not an object")
                if payload.get("error"):
                    error = payload["error"]
                    message = error.get("message") if isinstance(error, dict) else str(error)
                    raise WalletError(f"ETC RPC error: {message}")
                result = payload.get("result")
                if not isinstance(result, str) or not result.lower().startswith("0x"):
                    raise WalletError("ETC RPC returned no balance")
                try:
                    wei = int(result, 16)
                except ValueError as exc:
                    raise WalletError("ETC RPC returned an invalid balance") from exc
                return Decimal(wei) / (Decimal(10) ** 18)
            except WalletError as exc:
                errors.append(f"{rpc_url}: {exc}")
        raise WalletError("; ".join(errors) or "ETC RPC endpoints unavailable")

    def fetch_quantus_balance(self, address: str) -> Decimal:
        query = "query($id: String!){account_by_pk(id:$id){free reserved}}"
        payload = self.http_post(
            QUANTUS_GRAPHQL_URL,
            {"query": query, "variables": {"id": address}},
        )
        if not isinstance(payload, dict):
            raise WalletError("Quantus balance response is not an object")
        if payload.get("errors"):
            raise WalletError("Quantus GraphQL returned an error")
        data = payload.get("data")
        account = data.get("account_by_pk") if isinstance(data, dict) else None
        if not isinstance(account, dict):
            raise WalletError("Quantus account not found on chain yet")
        free = _to_decimal(account.get("free", "0"), "Quantus free balance")
        reserved = _to_decimal(account.get("reserved", "0"), "Quantus reserved balance")
        total = free + reserved
        if total < 0:
            raise WalletError("Quantus balance is negative")
        return total / (Decimal(10) ** 12)

    def fetch_pearl_price(self) -> tuple[Decimal, str]:
        errors: list[str] = []
        try:
            return parse_pearl_price(self.http_get(PEARL_PRICE_URL))
        except WalletError as exc:
            errors.append(str(exc))
        try:
            return parse_kraken_pearl_price(self.http_get(KRAKEN_PEARL_URL))
        except WalletError as exc:
            errors.append(str(exc))
        raise WalletError("; ".join(errors))

    def fetch_aud_rate(self) -> tuple[Decimal, str]:
        return parse_aud_rate(self.http_get(FRANKFURTER_AUD_URL)), "Frankfurter"

    def fetch_coingecko_prices(self, ids: list[str]) -> dict[str, Decimal]:
        query = urllib.parse.urlencode({"ids": ",".join(ids), "vs_currencies": "usd"})
        payload = self.http_get(f"{COINGECKO_SIMPLE_PRICE_URL}?{query}")
        if not isinstance(payload, dict):
            raise WalletError("CoinGecko price response is not an object")
        prices: dict[str, Decimal] = {}
        for coin_gecko_id in ids:
            entry = payload.get(coin_gecko_id)
            if not isinstance(entry, dict) or "usd" not in entry:
                continue
            try:
                price = _to_decimal(entry["usd"], "CoinGecko price")
            except WalletError:
                continue
            if price > 0:
                prices[coin_gecko_id] = price
        if not prices:
            raise WalletError("CoinGecko returned no usable prices")
        return prices

    def _fetch_coin(
        self,
        coin: CoinConfig,
        cg_context: dict[str, Any] | None = None,
    ) -> WalletValue:
        value = WalletValue(coin_id=coin.id, address=coin.wallet, updated_at=time.time())
        raw_address = coin.wallet.strip()
        if not raw_address:
            value.balance_error = "Wallet not set — add a public address in Wallet settings."
            return value
        try:
            address = validate_wallet_value(coin.runner, raw_address)
        except ValueError as exc:
            value.balance_error = str(exc)
            return value
        value.address = address

        is_pearl = coin.runner == "srbminer" and coin.id == "pearl"
        is_dendra = coin.runner == "dendra"
        is_coingecko = coin.runner == "srbminer" and coin.id in COINGECKO_IDS

        try:
            if is_pearl:
                value.balance = self.fetch_pearl_balance(address)
            elif is_dendra:
                value.balance = self.fetch_dendra_balance(address)
            elif is_coingecko:
                if coin.id == "neurai":
                    value.balance = self.fetch_neurai_balance(address)
                elif coin.id == "ergo":
                    value.balance = self.fetch_ergo_balance(address)
                elif coin.id == "quai":
                    value.balance = self.fetch_quai_balance(address)
                elif coin.id == "ravencoin":
                    value.balance = self.fetch_ravencoin_balance(address)
                elif coin.id == "ethereum-classic":
                    value.balance = self.fetch_ethereum_classic_balance(address)
                elif coin.id == "quantus":
                    value.balance = self.fetch_quantus_balance(address)
                elif coin.id == "xelis":
                    value.balance_error = (
                        "Xelis hides balances on-chain; public address-only lookup is unavailable. "
                        "Check the balance in your Xelis wallet."
                    )
                elif coin.id == "zano":
                    value.balance_error = (
                        "Zano is privacy-preserving; public address-only balance lookup is unavailable "
                        "without a view/audit key."
                    )
                else:
                    value.balance_error = f"Balance lookup is not configured for {coin.name} yet."
            else:
                value.balance_error = f"Unknown runner: {coin.runner}"
        except WalletError as exc:
            value.balance_error = f"Balance unavailable: {exc}"

        if is_dendra:
            value.price_error = "No documented DNDR price source yet."
        elif is_pearl:
            try:
                usd_price, price_source = self.fetch_pearl_price()
                fx_rate, fx_source = self.fetch_aud_rate()
                value.price_aud = usd_price * fx_rate
                value.price_source = price_source
                value.fx_rate = fx_rate
                value.fx_source = fx_source
            except WalletError as exc:
                value.price_error = f"Price unavailable: {exc}"
        elif is_coingecko:
            self._fill_coingecko_price(coin, value, cg_context)
        else:
            value.price_error = f"Price unavailable: unknown runner {coin.runner}"

        if value.balance is not None and value.price_aud is not None:
            value.value_aud = value.balance * value.price_aud
        return value

    def _fill_coingecko_price(
        self,
        coin: CoinConfig,
        value: WalletValue,
        cg_context: dict[str, Any] | None = None,
    ) -> None:
        gecko_id = COINGECKO_IDS[coin.id]
        try:
            if cg_context is not None:
                price_error = cg_context.get("price_error")
                fx_error = cg_context.get("fx_error")
                if price_error:
                    raise WalletError(price_error)
                if fx_error:
                    raise WalletError(fx_error)
                usd_price = cg_context.get("prices", {}).get(gecko_id)
                if usd_price is None:
                    raise WalletError(f"no CoinGecko price for {gecko_id}")
                fx_rate = cg_context.get("fx_rate")
                fx_source = cg_context.get("fx_source")
                if fx_rate is None:
                    raise WalletError("AUD exchange rate is not available")
            else:
                prices = self.fetch_coingecko_prices([gecko_id])
                if gecko_id not in prices:
                    raise WalletError(f"no CoinGecko price for {gecko_id}")
                usd_price = prices[gecko_id]
                fx_rate, fx_source = self.fetch_aud_rate()
            value.price_aud = usd_price * fx_rate
            value.price_source = "CoinGecko"
            value.fx_rate = fx_rate
            value.fx_source = fx_source
        except WalletError as exc:
            value.price_error = f"Price unavailable: {exc}"

    def fetch_coin(self, coin: CoinConfig) -> WalletValue:
        return self._fetch_coin(coin)

    def fetch_all(self, coins: dict[str, CoinConfig]) -> dict[str, WalletValue]:
        cg_coins = {
            coin_id: coin
            for coin_id, coin in coins.items()
            if coin.runner == "srbminer" and coin_id in COINGECKO_IDS
        }
        context: dict[str, Any] | None = None
        if cg_coins:
            context = {"prices": {}, "fx_rate": None, "fx_source": None}
            gecko_ids = sorted(COINGECKO_IDS[coin_id] for coin_id in cg_coins)
            try:
                context["prices"] = self.fetch_coingecko_prices(gecko_ids)
            except WalletError as exc:
                context["price_error"] = str(exc)
            try:
                fx_rate, fx_source = self.fetch_aud_rate()
                context["fx_rate"] = fx_rate
                context["fx_source"] = fx_source
            except WalletError as exc:
                context["fx_error"] = str(exc)
        return {
            coin_id: self._fetch_coin(coin, context if coin_id in cg_coins else None)
            for coin_id, coin in coins.items()
        }
