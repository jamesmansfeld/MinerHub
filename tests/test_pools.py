from __future__ import annotations

from decimal import Decimal

import pytest

from minerhub import pools
from minerhub.config import CoinConfig, load_coins, save_coin
from tests.conftest import coin_data, write_config

HERO_PAYLOAD = {
    "pools": [
        {
            "id": "pearl",
            "coinUnits": 100000000,
            "averageReward": 207138115539,
            "blockTimeActual": 179.72,
            "blockTimeTarget": 194,
            "networkHashrate": 99551004622381500000,
            "feePercent": 1,
            "rewardScheme": "pps+",
            "poolHashrate": 4583208256783648300,
        }
    ]
}
TWOMINERS_PAYLOAD = {
    "hashrate": 57644511482085400,
    "luck": 39.37,
    "nodes": [
        {
            "name": "prl_pplns",
            "avgBlockTime": "189.76",
            "blockReward": "206922355766",
            "networkhashps": "99551187580406990000",
        }
    ],
}
PEARLFORTUNE_PAYLOAD = {
    "data": {
        "pool_stats": {
            "rolling_stats": [
                {
                    "hours": 24,
                    "yield": 7.59182290833902e-09,
                    "theoretical_yield": 9.308946691419219e-09,
                    "hashrate_str": "6.55 EH/s",
                }
            ]
        }
    }
}
AETHEL_PAYLOAD = {
    "pools": [
        {
            "id": "prl-pplns",
            "poolFeePercent": 1.0,
            "poolStats": {"poolHashrate": 137196367168452.2},
        }
    ]
}


class FakeHTTP:
    def __init__(self, responses: dict[str, object]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str):
        self.calls.append(url)
        for key, value in self.responses.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(f"unexpected URL: {url}")


def make_pearl(**overrides) -> CoinConfig:
    data = coin_data("pearl")
    data.update(
        {
            "pool": "global.pearlfortune.org:8888",
            "pool_id": "pearlfortune",
            "auto_pool": True,
        }
    )
    data.update(overrides)
    return CoinConfig(
        id="pearl",
        name="Pearl",
        ticker="PRL",
        runner="srbminer",
        wallet=str(data["wallet"]),
        options={
            "algorithm": "pearlhash",
            "pool": data["pool"],
            "pool_id": data["pool_id"],
            "auto_pool": data["auto_pool"],
        },
    )


def full_responses():
    return {
        "pearl.herominers.com/api/pools": HERO_PAYLOAD,
        "prl.2miners.com/api/stats": TWOMINERS_PAYLOAD,
        "pearlfortune.org/api/v1/summary": PEARLFORTUNE_PAYLOAD,
        "aethelblock.com/api/pools": AETHEL_PAYLOAD,
    }


def test_evaluate_pools_ranks_highest_known_return():
    http = FakeHTTP(full_responses())
    results = pools.evaluate_pools({"pearl": make_pearl()}, http)
    evaluation = results["pearl"]
    assert len(evaluation.pools) == 4
    assert evaluation.selected_id == "pearlfortune"
    assert evaluation.auto is True
    assert evaluation.recommended_id == "herominers"
    assert evaluation.effective_id == "herominers"

    reward = Decimal("207138115539") / Decimal("100000000")
    gross = (
        (reward / Decimal("179.72") / Decimal("99551004622381500000"))
        * Decimal(10) ** 15
        * Decimal(86400)
    )
    hero = evaluation.returns["herominers"]
    two = evaluation.returns["2miners"]
    fortune = evaluation.returns["pearlfortune"]
    aethel = evaluation.returns["aethelblock"]

    assert hero.net_prl_per_ph_day == gross * Decimal("0.99")
    assert two.net_prl_per_ph_day == gross * Decimal("0.99")
    assert hero.net_prl_per_ph_day > fortune.net_prl_per_ph_day
    assert hero.pool_hashrate == "4.58 EH/s"
    assert "PPS+" in hero.note and "1%" in hero.note
    assert two.pool_hashrate == "57.64 PH/s"
    assert "PPLNS" in two.note and "39%" in two.note
    assert fortune.net_prl_per_ph_day == Decimal("7.59182290833902e-09") * Decimal(10) ** 9
    assert fortune.pool_hashrate == "6.55 EH/s"
    assert aethel.net_prl_per_ph_day is None
    assert aethel.pool_hashrate == "137.20 TH/s"
    assert "excluded from auto-select" in aethel.note
    assert aethel.error is None
    assert set(http.calls) == {
        pools.HEROMINERS_POOLS_URL,
        pools.TWOMINERS_STATS_URL,
        pools.PEARLFORTUNE_SUMMARY_URL,
        pools.AETHELBLOCK_POOLS_URL,
    }
    assert len(http.calls) == 4


def test_evaluate_pools_skips_unknown_and_handles_errors():
    responses = full_responses()
    responses["pearl.herominers.com/api/pools"] = ValueError("HTTP 503 from pearl.herominers.com")
    http = FakeHTTP(responses)
    evaluation = pools.evaluate_pools({"pearl": make_pearl()}, http)["pearl"]
    assert "HTTP 503" in evaluation.returns["herominers"].error
    assert evaluation.returns["herominers"].net_prl_per_ph_day is None
    assert evaluation.recommended_id == "2miners"
    assert evaluation.returns["2miners"].net_prl_per_ph_day is not None


def test_evaluate_pools_no_returns():
    http = FakeHTTP({})
    evaluation = pools.evaluate_pools({"pearl": make_pearl()}, http)["pearl"]
    assert evaluation.recommended_id is None
    assert evaluation.effective_id == "pearlfortune"
    for ret in evaluation.returns.values():
        assert ret.net_prl_per_ph_day is None
        assert ret.error


def test_evaluate_pools_ignores_coins_without_pools():
    dendra = CoinConfig(
        id="dendra",
        name="Dendra",
        ticker="DNDR",
        runner="dendra",
        options={
            "network": "mainnet",
            "model": "text-8gb",
            "judge": "off",
            "project": "p",
            "install_script": "i",
        },
    )
    assert pools.coin_pools(dendra) == ()
    assert pools.evaluate_pools({"dendra": dendra}, FakeHTTP({})) == {}


def test_parsers_reject_bad_payloads():
    with pytest.raises(ValueError):
        pools.parse_herominers_pearl({})
    with pytest.raises(ValueError):
        pools.parse_twominers_pearl({}, Decimal("1"))
    with pytest.raises(ValueError):
        pools.parse_pearlfortune_pearl({})
    with pytest.raises(ValueError):
        pools.parse_aethelblock_pearl({})


def test_manual_and_auto_pool_choice_persist(tmp_path):
    config = write_config(tmp_path, dry_run=True)
    coin = load_coins(config)["pearl"]
    updated = pools.apply_pool_choice(config, coin, "2miners", False)
    assert updated.options["pool"] == "prl.2miners.com:1818"
    reloaded = load_coins(config)["pearl"]
    assert reloaded.options["pool_id"] == "2miners"
    assert reloaded.options["auto_pool"] is False
    assert pools.configured_pool_id(reloaded, pools.PEARL_POOLS) == "2miners"

    auto_coin = pools.apply_pool_choice(config, reloaded, "2miners", True)
    evaluation = pools.evaluate_pools({"pearl": make_pearl()}, FakeHTTP(full_responses()))["pearl"]
    applied = pools.auto_apply_pool(config, auto_coin, evaluation)
    assert applied is not None
    reloaded = load_coins(config)["pearl"]
    assert reloaded.options["pool"] == "pearl.herominers.com:1200"
    assert reloaded.options["pool_id"] == "herominers"
    assert reloaded.options["auto_pool"] is True
    assert pools.auto_apply_pool(config, reloaded, evaluation) is None


def test_auto_apply_skips_when_auto_disabled(tmp_path):
    config = write_config(tmp_path, dry_run=True)
    coin = load_coins(config)["pearl"]
    manual = pools.apply_pool_choice(config, coin, "pearlfortune", False)
    evaluation = pools.evaluate_pools({"pearl": make_pearl()}, FakeHTTP(full_responses()))["pearl"]
    assert pools.auto_apply_pool(config, manual, evaluation) is None


def make_new_coin(coin_id, name, ticker, algorithm, pool, pool_id):
    return CoinConfig(
        id=coin_id,
        name=name,
        ticker=ticker,
        runner="srbminer",
        wallet="testwallet",
        options={"algorithm": algorithm, "pool": pool, "pool_id": pool_id, "auto_pool": True},
    )


def test_evaluate_pools_for_new_coins():
    hero_payload = {
        "pools": [
            {
                "id": "xelis",
                "coinUnits": 100000000,
                "averageReward": 29798794,
                "blockTimeActual": 4.74,
                "networkHashrate": 21960452.76470588,
                "feePercent": 0.9,
                "rewardScheme": "prop",
                "poolHashrate": 16720852,
            }
        ]
    }
    xna_payload = {
        "hashrate": 20597001036.21,
        "luck": 9.73,
        "nodes": [
            {
                "name": "xna_pplns",
                "avgBlockTime": "58.77",
                "blockReward": "300000000000",
                "networkhashps": "28000508587.2023",
            }
        ],
    }
    http = FakeHTTP(
        {
            "pearl.herominers.com/api/pools": hero_payload,
            "xna.2miners.com/api/stats": xna_payload,
        }
    )
    coins = {
        "xelis": make_new_coin(
            "xelis", "Xelis", "XEL", "xelishashv3", "xelis.herominers.com:1225", "herominers"
        ),
        "neurai": make_new_coin("neurai", "Neurai", "XNA", "kawpow", "xna.2miners.com:6060", "2miners"),
    }
    results = pools.evaluate_pools(coins, http)
    xel = results["xelis"]
    assert xel.recommended_id == "herominers"
    assert xel.effective_id == "herominers"
    expected_xel = (
        (Decimal("29798794") / Decimal("100000000") / Decimal("4.74") / Decimal("21960452.76470588"))
        * Decimal(10) ** 15
        * Decimal(86400)
        * Decimal("0.991")
    )
    assert xel.returns["herominers"].net_prl_per_ph_day == expected_xel
    assert xel.returns["herominers"].pool_hashrate == "16.72 MH/s"
    assert "PROP" in xel.returns["herominers"].note

    xna = results["neurai"]
    assert xna.recommended_id == "2miners"
    expected_xna = (
        (Decimal("3000") / Decimal("58.77") / Decimal("28000508587.2023"))
        * Decimal(10) ** 15
        * Decimal(86400)
        * Decimal("0.99")
    )
    assert xna.returns["2miners"].net_prl_per_ph_day == expected_xna
    assert xna.returns["2miners"].pool_hashrate == "20.60 GH/s"
    assert "PPLNS" in xna.returns["2miners"].note
    assert set(http.calls) == {
        "https://pearl.herominers.com/api/pools",
        "https://xna.2miners.com/api/stats",
    }


def test_latest_hashrate_ph(tmp_path):
    log = tmp_path / "pearl.log"
    assert pools.latest_hashrate_ph(log) is None
    log.write_text(
        "[2026-12-26 13:30:39] Average hashrate: 1m 56.10 TH/s | 15m 61.69 TH/s | 1h 62.02 TH/s | 6h 62.02 TH/s\n",
        encoding="utf-8",
    )
    assert pools.latest_hashrate_ph(log) == Decimal("62.02") * Decimal("1e-3")
    log.write_text(
        "Average hashrate: 1m 900.00 GH/s | 15m 950.00 GH/s | 1h 1.20 TH/s | 6h 1.10 TH/s\n",
        encoding="utf-8",
    )
    assert pools.latest_hashrate_ph(log) == Decimal("1.20") * Decimal("1e-3")


def test_format_pool_yield():
    assert pools.format_pool_yield(Decimal("9.9"), "PRL") == "9.900 PRL/PH/s/day"
    assert pools.format_pool_yield(Decimal("5717339"), "ERG") == "5.717 ERG/GH/s/day"
    assert pools.format_pool_yield(Decimal("218192091815"), "XEL") == "218.192 XEL/MH/s/day"
    assert pools.format_pool_yield(None, "XEL") == "—"


def test_format_hashrate():
    assert pools.format_hashrate(4583208256783648300) == "4.58 EH/s"
    assert pools.format_hashrate(57644511482085400) == "57.64 PH/s"
    assert pools.format_hashrate(137196367168452.2) == "137.20 TH/s"
    assert pools.format_hashrate(500) == "500.00 H/s"
