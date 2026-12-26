from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from .config import CoinConfig, ConfigError, save_coin
from .executor import read_tail
from .wallet import COIN_DECIMALS, PEARL_DECIMALS, http_get_json

HEROMINERS_POOLS_URL = "https://pearl.herominers.com/api/pools"
TWOMINERS_STATS_URL = "https://prl.2miners.com/api/stats"
PEARLFORTUNE_SUMMARY_URL = "https://pearlfortune.org/api/v1/summary?hours=24"
AETHELBLOCK_POOLS_URL = "https://aethelblock.com/api/pools"

ATOMIC_PEARL = Decimal(10) ** PEARL_DECIMALS


@dataclass(frozen=True)
class PoolDef:
    id: str
    name: str
    endpoint: str
    fee_percent: Decimal
    scheme: str
    provider: str
    min_payout: str
    url: str
    notes: str = ""


@dataclass
class PoolReturn:
    pool_id: str
    net_prl_per_ph_day: Decimal | None = None
    pool_hashrate: str | None = None
    note: str = ""
    error: str | None = None
    updated_at: float | None = None


@dataclass
class PoolEvaluation:
    coin_id: str
    pools: tuple[PoolDef, ...]
    returns: dict[str, PoolReturn] = field(default_factory=dict)
    recommended_id: str | None = None
    selected_id: str = ""
    auto: bool = True
    updated_at: float = 0.0

    @property
    def effective_id(self) -> str:
        if self.auto and self.recommended_id:
            return self.recommended_id
        return self.selected_id

    def pool(self, pool_id: str) -> PoolDef | None:
        return next((pool for pool in self.pools if pool.id == pool_id), None)


PEARL_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="pearl.herominers.com:1200",
        fee_percent=Decimal("1.0"),
        scheme="PPS+",
        provider="herominers",
        min_payout="1 PRL",
        url="https://pearl.herominers.com/",
        notes="PPS+ pays every share at a fixed rate; global endpoint, regional servers available.",
    ),
    PoolDef(
        id="2miners",
        name="2Miners",
        endpoint="prl.2miners.com:1818",
        fee_percent=Decimal("1.0"),
        scheme="PPLNS",
        provider="2miners",
        min_payout="1 PRL",
        url="https://pearl.2miners.com/",
        notes="PPLNS pool; EU endpoint (US and Asia servers also listed).",
    ),
    PoolDef(
        id="pearlfortune",
        name="Pearl Fortune",
        endpoint="global.pearlfortune.org:8888",
        fee_percent=Decimal("2.0"),
        scheme="PPLNS",
        provider="pearlfortune",
        min_payout="1 PRL",
        url="https://pearlfortune.org/pearl/",
        notes="API publishes 24h realized PPLNS yield.",
    ),
    PoolDef(
        id="aethelblock",
        name="AethelBlock",
        endpoint="prl-pool.aethelblock.com:3333",
        fee_percent=Decimal("1.0"),
        scheme="PPLNS",
        provider="aethelblock",
        min_payout="1 PRL",
        url="https://www.aethelblock.com/pearl?lang=en",
        notes="New, very small pool; blocks are extremely rare and no yield history is published.",
    ),
)

XELIS_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="xelis.herominers.com:1225",
        fee_percent=Decimal("0.9"),
        scheme="PROP",
        provider="herominers",
        min_payout="0.1 XEL",
        url="https://xelis.herominers.com/",
        notes="HeroMiners Xelis pool (low-end port 1225).",
    ),
)

ZANO_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="zano.herominers.com:1110",
        fee_percent=Decimal("0.9"),
        scheme="PROP",
        provider="herominers",
        min_payout="0.2 ZANO",
        url="https://zano.herominers.com/",
        notes="HeroMiners Zano ProgPowZ pool.",
    ),
)

ERGO_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="ergo.herominers.com:1180",
        fee_percent=Decimal("0.9"),
        scheme="PROP",
        provider="herominers",
        min_payout="0.5 ERG",
        url="https://ergo.herominers.com/",
        notes="HeroMiners Ergo Autolykos2 pool.",
    ),
)

QUAI_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="quai.herominers.com:1185",
        fee_percent=Decimal("0.9"),
        scheme="PROP",
        provider="herominers",
        min_payout="5 QUAI",
        url="https://quai.herominers.com/",
        notes="HeroMiners Quai KawPow pool (low-end port 1185).",
    ),
)

NEURAI_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="2miners",
        name="2Miners",
        endpoint="xna.2miners.com:6060",
        fee_percent=Decimal("1.0"),
        scheme="PPLNS",
        provider="2miners",
        min_payout="1,000 XNA",
        url="https://xna.2miners.com/",
        notes="2Miners Neurai KawPow pool (GPU port 6060).",
    ),
)

RAVENCOIN_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="ravencoin.herominers.com:1140",
        fee_percent=Decimal("0.9"),
        scheme="PROP",
        provider="herominers",
        min_payout="5 RVN",
        url="https://ravencoin.herominers.com/",
        notes="HeroMiners Ravencoin KawPow pool (low-end port 1140).",
    ),
)

ETC_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="etc.herominers.com:1150",
        fee_percent=Decimal("1.0"),
        scheme="PROP",
        provider="herominers",
        min_payout="0.01 ETC",
        url="https://etc.herominers.com/",
        notes="HeroMiners Ethereum Classic Etchash pool.",
    ),
)

QUANTUS_POOLS: tuple[PoolDef, ...] = (
    PoolDef(
        id="herominers",
        name="HeroMiners",
        endpoint="quantus.herominers.com:1155",
        fee_percent=Decimal("1.0"),
        scheme="PROP",
        provider="herominers",
        min_payout="0.11 QTC",
        url="https://quantus.herominers.com/",
        notes="HeroMiners Quantus QPoW pool.",
    ),
)

POOL_CATALOGS: dict[str, tuple[PoolDef, ...]] = {
    "pearl": PEARL_POOLS,
    "xelis": XELIS_POOLS,
    "zano": ZANO_POOLS,
    "ergo": ERGO_POOLS,
    "quai": QUAI_POOLS,
    "neurai": NEURAI_POOLS,
    "ravencoin": RAVENCOIN_POOLS,
    "ethereum-classic": ETC_POOLS,
    "quantus": QUANTUS_POOLS,
}

HEROMINERS_COIN_IDS = {
    "pearl": "pearl",
    "xelis": "xelis",
    "zano": "zano",
    "ergo": "ergo",
    "quai": "quai",
    "ravencoin": "ravencoin",
    "ethereum-classic": "etc",
    "quantus": "quantus",
}

TWOMINERS_COIN_HOSTS = {"pearl": "prl", "neurai": "xna"}


def coin_pools(coin: CoinConfig) -> tuple[PoolDef, ...]:
    if coin.runner != "srbminer":
        return ()
    return POOL_CATALOGS.get(coin.id, ())


def pool_by_id(pool_id: str, coin: CoinConfig | None = None) -> PoolDef | None:
    if coin is not None:
        return next((pool for pool in coin_pools(coin) if pool.id == pool_id), None)
    return next((pool for pool in PEARL_POOLS if pool.id == pool_id), None)


def _decimal(value: Any, field_name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid {field_name} in pool response") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError(f"invalid {field_name} in pool response")
    return number


def format_pool_yield(net_per_ph_day: Decimal | None, ticker: str) -> str:
    if net_per_ph_day is None:
        return "—"
    factors = (
        ("PH/s", Decimal(1)),
        ("TH/s", Decimal("1e-3")),
        ("GH/s", Decimal("1e-6")),
        ("MH/s", Decimal("1e-9")),
        ("KH/s", Decimal("1e-12")),
        ("H/s", Decimal("1e-15")),
    )
    unit, factor = factors[-1]
    for candidate_unit, candidate_factor in factors:
        scaled = net_per_ph_day * candidate_factor
        if abs(scaled) <= Decimal("1000"):
            unit, factor = candidate_unit, candidate_factor
            break
    scaled = net_per_ph_day * factor
    return f"{scaled:,.3f} {ticker}/{unit}/day"


def format_hashrate(hashrate_hs: float | Decimal) -> str:
    value = float(hashrate_hs)
    for unit, scale in (
        ("EH/s", 1e18),
        ("PH/s", 1e15),
        ("TH/s", 1e12),
        ("GH/s", 1e9),
        ("MH/s", 1e6),
        ("KH/s", 1e3),
        ("H/s", 1.0),
    ):
        if value >= scale or unit == "H/s":
            return f"{value / scale:.2f} {unit}"
    return f"{value:.2f} H/s"


def _herominers_pool_entry(payload: Any, pool_key: str = "pearl") -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("pools"), list):
        raise ValueError("HeroMiners response missing pools list")
    entry = next(
        (
            pool
            for pool in payload["pools"]
            if isinstance(pool, dict) and pool.get("id") == pool_key
        ),
        None,
    )
    if entry is None:
        raise ValueError(f"HeroMiners response has no {pool_key} pool")
    return entry


def _herominers_gross(payload: Any, pool_key: str = "pearl") -> Decimal:
    entry = _herominers_pool_entry(payload, pool_key)
    coin_units = _decimal(entry.get("coinUnits", 100000000), "coin units")
    reward = _decimal(entry.get("averageReward"), "average reward") / coin_units
    block_time = _decimal(entry.get("blockTimeActual") or entry.get("blockTimeTarget"), "block time")
    network_hash = _decimal(entry.get("networkHashrate"), "network hashrate")
    return (reward / block_time / network_hash) * Decimal(10) ** 15 * Decimal(86400)


def parse_herominers_coin(
    payload: Any,
    pool_key: str,
    baseline_gross: Decimal | None = None,
) -> tuple[Decimal, str, str]:
    entry = _herominers_pool_entry(payload, pool_key)
    fee_percent = Decimal(str(entry.get("feePercent", 0)))
    fee = fee_percent / Decimal("100")
    if fee < 0 or fee >= 1:
        raise ValueError("invalid pool fee")
    gross = baseline_gross if baseline_gross is not None else _herominers_gross(payload, pool_key)
    net = gross * (Decimal("1") - fee)
    scheme = str(entry.get("rewardScheme", "prop")).upper()
    note = f"{scheme} expected net after {fee_percent.normalize()}% fee"
    pool_hashrate = entry.get("poolHashrate")
    hashrate_text = format_hashrate(pool_hashrate) if pool_hashrate else "—"
    return net, hashrate_text, note


def parse_herominers_pearl(
    payload: Any, baseline_gross: Decimal | None = None
) -> tuple[Decimal, str, str]:
    return parse_herominers_coin(payload, "pearl", baseline_gross)


def _twominers_node(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("2Miners response is not an object")
    nodes = payload.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("2Miners response missing nodes")
    node = next(
        (
            item
            for item in nodes
            if isinstance(item, dict) and "pplns" in str(item.get("name", "")).lower()
        ),
        nodes[0],
    )
    if not isinstance(node, dict):
        raise ValueError("2Miners response has an invalid node")
    return node


def _twominers_gross(payload: Any, decimals: int = PEARL_DECIMALS) -> Decimal:
    node = _twominers_node(payload)
    reward = _decimal(node.get("blockReward"), "block reward") / (Decimal(10) ** decimals)
    block_time = _decimal(node.get("avgBlockTime"), "average block time")
    network_hash = _decimal(node.get("networkhashps"), "network hashrate")
    return (reward / block_time / network_hash) * Decimal(10) ** 15 * Decimal(86400)


def parse_twominers_coin(
    payload: Any,
    fee_percent: Decimal,
    decimals: int = PEARL_DECIMALS,
    baseline_gross: Decimal | None = None,
) -> tuple[Decimal, str, str]:
    _twominers_node(payload)
    gross = baseline_gross if baseline_gross is not None else _twominers_gross(payload, decimals)
    net = gross * (Decimal("1") - fee_percent / Decimal("100"))
    luck = payload.get("luck") if isinstance(payload, dict) else None
    note = f"PPLNS expected net after {fee_percent.normalize()}% fee"
    try:
        note += f"; recent luck {float(luck):.0f}%"
    except (TypeError, ValueError):
        pass
    pool_hashrate = payload.get("hashrate") if isinstance(payload, dict) else None
    hashrate_text = format_hashrate(pool_hashrate) if pool_hashrate else "—"
    return net, hashrate_text, note


def parse_twominers_pearl(
    payload: Any,
    fee_percent: Decimal,
    baseline_gross: Decimal | None = None,
) -> tuple[Decimal, str, str]:
    return parse_twominers_coin(payload, fee_percent, PEARL_DECIMALS, baseline_gross)


def parse_pearlfortune_pearl(payload: Any) -> tuple[Decimal, str, str]:
    if not isinstance(payload, dict):
        raise ValueError("Pearl Fortune response is not an object")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    pool_stats = data.get("pool_stats") if isinstance(data, dict) else None
    if not isinstance(pool_stats, dict):
        raise ValueError("Pearl Fortune response missing pool_stats")
    rolling = pool_stats.get("rolling_stats")
    if not isinstance(rolling, list):
        raise ValueError("Pearl Fortune response missing rolling_stats")
    entry = next(
        (
            item
            for item in rolling
            if isinstance(item, dict) and int(item.get("hours", -1)) == 24
        ),
        None,
    )
    if entry is None:
        raise ValueError("Pearl Fortune response missing 24h rolling stats")
    yield_value = entry.get("yield")
    theoretical = entry.get("theoretical_yield")
    try:
        yield_decimal = Decimal(str(yield_value))
    except (InvalidOperation, TypeError, ValueError):
        yield_decimal = Decimal(0)
    if yield_decimal <= 0:
        yield_decimal = _decimal(theoretical, "24h theoretical yield")
        note = "24h theoretical PPLNS yield"
    else:
        note = "24h realized PPLNS yield"
    per_ph_day = yield_decimal * (Decimal(10) ** 9)
    hashrate_text = str(entry.get("hashrate_str") or "—")
    return per_ph_day, hashrate_text, note


def parse_aethelblock_pearl(payload: Any) -> tuple[None, str, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("pools"), list):
        raise ValueError("AethelBlock response missing pools list")
    entry = next(
        (
            pool
            for pool in payload["pools"]
            if isinstance(pool, dict) and pool.get("id") == "prl-pplns"
        ),
        None,
    )
    if entry is None:
        raise ValueError("AethelBlock response has no Pearl PPLNS pool")
    pool_hash_rate = (entry.get("poolStats") or {}).get("poolHashrate") or 0
    hashrate_text = format_hashrate(pool_hash_rate) if pool_hash_rate else "—"
    note = "No yield or block history published; excluded from auto-select"
    return None, hashrate_text, note


def configured_pool_id(coin: CoinConfig, catalog: tuple[PoolDef, ...]) -> str:
    endpoint = str(coin.options.get("pool", "")).strip()
    configured = coin.options.get("pool_id")
    by_id = {pool.id: pool for pool in catalog}
    if isinstance(configured, str) and configured in by_id and by_id[configured].endpoint == endpoint:
        return configured
    for pool in catalog:
        if pool.endpoint == endpoint:
            return pool.id
    if isinstance(configured, str) and configured in by_id:
        return configured
    return catalog[0].id


def _pool_provider_url(coin_id: str, provider: str) -> str | None:
    if provider == "herominers":
        return HEROMINERS_POOLS_URL
    if provider == "2miners":
        host = TWOMINERS_COIN_HOSTS.get(coin_id)
        return f"https://{host}.2miners.com/api/stats" if host else None
    if provider == "pearlfortune":
        return PEARLFORTUNE_SUMMARY_URL if coin_id == "pearl" else None
    if provider == "aethelblock":
        return AETHELBLOCK_POOLS_URL if coin_id == "pearl" else None
    return None


def evaluate_pools(
    coins: dict[str, CoinConfig],
    http_get: Callable[[str], Any] | None = None,
) -> dict[str, PoolEvaluation]:
    get = http_get or http_get_json
    results: dict[str, PoolEvaluation] = {}
    response_cache: dict[str, tuple[Any, str | None]] = {}

    def load(url: str) -> tuple[Any, str | None]:
        if url not in response_cache:
            try:
                response_cache[url] = (get(url), None)
            except Exception as exc:
                response_cache[url] = (None, str(exc))
        return response_cache[url]

    for coin_id, coin in coins.items():
        catalog = coin_pools(coin)
        if not catalog:
            continue
        returns: dict[str, PoolReturn] = {}
        now = time.time()
        payloads: dict[str, Any] = {}
        payload_errors: dict[str, str] = {}
        for provider in {pool.provider for pool in catalog}:
            url = _pool_provider_url(coin_id, provider)
            if url is None:
                payload_errors[provider] = f"unknown pool provider {provider} for {coin_id}"
                continue
            payload, error = load(url)
            if error is not None:
                payload_errors[provider] = error
            else:
                payloads[provider] = payload

        baseline_gross: Decimal | None = None
        if coin_id == "pearl":
            if "herominers" in payloads:
                try:
                    baseline_gross = _herominers_gross(payloads["herominers"], "pearl")
                except Exception:
                    baseline_gross = None
            if baseline_gross is None and "2miners" in payloads:
                try:
                    baseline_gross = _twominers_gross(payloads["2miners"], PEARL_DECIMALS)
                except Exception:
                    baseline_gross = None

        for pool in catalog:
            try:
                if pool.provider in payload_errors:
                    raise ValueError(payload_errors[pool.provider])
                payload = payloads.get(pool.provider)
                if pool.provider == "herominers":
                    pool_key = HEROMINERS_COIN_IDS.get(coin_id)
                    if pool_key is None:
                        raise ValueError(f"no HeroMiners mapping for {coin_id}")
                    net, hashrate, note = parse_herominers_coin(
                        payload,
                        pool_key,
                        baseline_gross if coin_id == "pearl" else None,
                    )
                elif pool.provider == "2miners":
                    decimals = COIN_DECIMALS.get(coin_id, PEARL_DECIMALS)
                    net, hashrate, note = parse_twominers_coin(
                        payload,
                        pool.fee_percent,
                        decimals,
                        baseline_gross if coin_id == "pearl" else None,
                    )
                elif pool.provider == "pearlfortune":
                    net, hashrate, note = parse_pearlfortune_pearl(payload)
                elif pool.provider == "aethelblock":
                    net, hashrate, note = parse_aethelblock_pearl(payload)
                else:
                    raise ValueError(f"unknown pool provider {pool.provider}")
                returns[pool.id] = PoolReturn(
                    pool_id=pool.id,
                    net_prl_per_ph_day=net,
                    pool_hashrate=hashrate,
                    note=note,
                    updated_at=time.time(),
                )
            except Exception as exc:
                returns[pool.id] = PoolReturn(
                    pool_id=pool.id,
                    error=str(exc),
                    updated_at=time.time(),
                )
        candidates = [
            (pool, returns[pool.id])
            for pool in catalog
            if returns[pool.id].net_prl_per_ph_day is not None
        ]
        recommended = None
        if candidates:
            best_pool, best_return = max(
                candidates,
                key=lambda item: (
                    item[1].net_prl_per_ph_day,
                    Decimal(1) if item[0].scheme.upper().startswith("PPS") else Decimal(0),
                    -item[0].fee_percent,
                ),
            )
            recommended = best_pool.id
        auto = coin.options.get("auto_pool", True)
        if not isinstance(auto, bool):
            auto = True
        results[coin_id] = PoolEvaluation(
            coin_id=coin_id,
            pools=catalog,
            returns=returns,
            recommended_id=recommended,
            selected_id=configured_pool_id(coin, catalog),
            auto=auto,
            updated_at=now,
        )
    return results


def apply_pool_choice(config_dir: Path, coin: CoinConfig, pool_id: str, auto: bool) -> CoinConfig:
    pool = pool_by_id(pool_id, coin)
    if pool is None:
        raise ConfigError(f"unknown pool for {coin.name}: {pool_id}")
    data = coin.to_dict()
    data["pool"] = pool.endpoint
    data["pool_id"] = pool.id
    data["auto_pool"] = bool(auto)
    return save_coin(config_dir, data)


def auto_apply_pool(
    config_dir: Path, coin: CoinConfig, evaluation: PoolEvaluation
) -> CoinConfig | None:
    coin_auto = coin.options.get("auto_pool", True)
    if coin_auto is not True or not evaluation.recommended_id:
        return None
    pool = evaluation.pool(evaluation.recommended_id)
    if pool is None:
        return None
    current_endpoint = str(coin.options.get("pool", "")).strip()
    current_id = coin.options.get("pool_id")
    current_auto = coin.options.get("auto_pool")
    if current_endpoint == pool.endpoint and current_id == pool.id and current_auto is True:
        return None
    return apply_pool_choice(config_dir, coin, pool.id, True)


_HASHRATE_UNIT_PH = {
    "H/s": Decimal("1e-15"),
    "KH/s": Decimal("1e-12"),
    "MH/s": Decimal("1e-9"),
    "GH/s": Decimal("1e-6"),
    "TH/s": Decimal("1e-3"),
    "PH/s": Decimal("1"),
    "EH/s": Decimal("1000"),
}

_HASHRATE_RE = re.compile(
    r"Average hashrate:\s*1m\s*([0-9.]+)\s*([KMGTPE]?H/s)\s*\|\s*"
    r"15m\s*([0-9.]+)\s*([KMGTPE]?H/s)\s*\|\s*"
    r"1h\s*([0-9.]+)\s*([KMGTPE]?H/s)"
)


def latest_hashrate_ph(log_path: Path) -> Decimal | None:
    text = read_tail(log_path, lines=200, max_bytes=32768)
    matches = _HASHRATE_RE.findall(text)
    if not matches:
        return None
    one_hour_value, one_hour_unit = matches[-1][4], matches[-1][5]
    try:
        value = Decimal(one_hour_value)
    except InvalidOperation:
        return None
    scale = _HASHRATE_UNIT_PH.get(one_hour_unit)
    if scale is None:
        return None
    return value * scale
