from __future__ import annotations

from decimal import Decimal

from minerhub.session import SessionMinedStore


def test_session_mined_tracks_balance_increases_and_withdrawals(tmp_path):
    path = tmp_path / "state" / "session_mined.json"
    store = SessionMinedStore(path)
    assert store.sync("dendra", "pid:100", None) is None
    assert store.sync("dendra", "pid:100", Decimal("10")) == Decimal("0")
    assert store.sync("dendra", "pid:100", Decimal("12.5")) == Decimal("2.5")
    assert store.sync("dendra", "pid:100", Decimal("11")) == Decimal("2.5")
    assert store.sync("dendra", "pid:100", Decimal("11.5")) == Decimal("3.0")

    reloaded = SessionMinedStore(path)
    assert reloaded.get("dendra", "pid:100") == Decimal("3.0")
    assert reloaded.sync("dendra", "pid:100", Decimal("13")) == Decimal("4.5")


def test_session_key_change_resets_and_prune_removes_stopped(tmp_path):
    path = tmp_path / "session_mined.json"
    store = SessionMinedStore(path)
    assert store.sync("pearl", "100:5.000", Decimal("1")) == Decimal("0")
    assert store.sync("pearl", "100:5.000", Decimal("1.25")) == Decimal("0.25")
    assert store.sync("pearl", "101:8.000", Decimal("2")) == Decimal("0")
    assert store.sync("pearl", "101:8.000", Decimal("2.1")) == Decimal("0.1")
    store.prune({"dendra"})
    assert store.get("pearl", "101:8.000") is None
    assert store.sync("pearl", "101:8.000", Decimal("2.2")) == Decimal("0")


def test_session_store_tolerates_corrupt_file(tmp_path):
    path = tmp_path / "session_mined.json"
    path.write_text("{bad", encoding="utf-8")
    store = SessionMinedStore(path)
    assert store.sync("pearl", "key", Decimal("5")) == Decimal("0")
