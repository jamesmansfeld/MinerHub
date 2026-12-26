from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from minerhub.power import (
    EnergyStore,
    PowerError,
    PowerSample,
    parse_nvidia_smi_power,
    sample_nvidia_smi_power,
)

SAMPLE_OUTPUT = """==============NVSMI LOG==============

    GPU Power Readings
        Average Power Draw                             : N/A
        Instantaneous Power Draw                       : N/A
        Current Power Limit                            : 115.00 W
    Power Samples
        Duration                                       : 2.40 sec
        Number of Samples                              : 119
        Max                                            : 116.01 W
        Min                                            : 54.92 W
        Avg                                            : 102.55 W
    GPU Memory Power Readings
        Average Power Draw                             : N/A
"""


def test_parse_nvidia_smi_power():
    sample = parse_nvidia_smi_power(SAMPLE_OUTPUT)
    assert sample == PowerSample(power_w=102.55, duration_s=2.40)


def test_parse_nvidia_smi_power_missing_section():
    with pytest.raises(PowerError, match="Power Samples section not found"):
        parse_nvidia_smi_power("NVIDIA GeForce RTX 4060\n")


def test_parse_nvidia_smi_power_not_available():
    text = """    Power Samples
        Duration                                       : N/A
        Avg                                            : N/A
"""
    with pytest.raises(PowerError):
        parse_nvidia_smi_power(text)


def test_sample_nvidia_smi_power(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=SAMPLE_OUTPUT, stderr="")

    monkeypatch.setattr("minerhub.power.subprocess.run", fake_run)
    power, duration = sample_nvidia_smi_power()
    assert power == 102.55
    assert duration == 2.40
    assert calls[0][0] == ["nvidia-smi", "-q", "-d", "POWER"]
    assert calls[0][1]["timeout"] == 10
    assert calls[0][1]["env"]["LC_ALL"] == "C"


def test_sample_nvidia_smi_power_failures(monkeypatch):
    monkeypatch.setattr(
        "minerhub.power.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="error"),
    )
    with pytest.raises(PowerError, match="exited 1"):
        sample_nvidia_smi_power()

    def missing(*args, **kwargs):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr("minerhub.power.subprocess.run", missing)
    with pytest.raises(PowerError, match="not found"):
        sample_nvidia_smi_power()


def test_energy_store_accumulates_and_persists(tmp_path):
    path = tmp_path / "state" / "energy.json"
    store = EnergyStore(path)
    assert store.get("pearl") == 0.0
    store.add("pearl", 0.001)
    store.add("pearl", 0.002)
    store.add("dendra", 0.5)
    store.add("pearl", -1)
    store.add("pearl", float("nan"))
    assert store.get("pearl") == pytest.approx(0.003)
    assert store.get("dendra") == pytest.approx(0.5)
    store.flush(force=True)
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["coins"]["pearl"]["kwh"] == pytest.approx(0.003)
    assert data["coins"]["dendra"]["kwh"] == pytest.approx(0.5)

    reloaded = EnergyStore(path)
    assert reloaded.get("pearl") == pytest.approx(0.003)
    assert reloaded.get("dendra") == pytest.approx(0.5)


def test_energy_store_is_per_session(tmp_path):
    path = tmp_path / "energy.json"
    store = EnergyStore(path)
    assert store.sync("pearl", "100:1000.000") == 0.0
    store.add("pearl", 0.1, session_key="100:1000.000")
    store.add("pearl", 0.2, session_key="100:1000.000")
    assert store.get("pearl", "100:1000.000") == pytest.approx(0.3)
    assert store.get("pearl", "200:2000.000") == 0.0
    assert store.sync("pearl", "200:2000.000") == 0.0
    assert store.get("pearl", "200:2000.000") == 0.0
    store.add("pearl", 0.05, session_key="200:2000.000")
    assert store.get("pearl", "200:2000.000") == pytest.approx(0.05)
    store.flush(force=True)
    reloaded = EnergyStore(path)
    assert reloaded.get("pearl", "200:2000.000") == pytest.approx(0.05)
    assert reloaded.get("pearl", "100:1000.000") == 0.0
    store.prune(set())
    assert store.get("pearl") == 0.0


def test_energy_store_ignores_invalid_file(tmp_path):
    path = tmp_path / "energy.json"
    path.write_text("{broken", encoding="utf-8")
    store = EnergyStore(path)
    assert store.totals == {}
    path.write_text(json.dumps({"coins": {"pearl": "bad", "dendra": -2}}), encoding="utf-8")
    store = EnergyStore(path)
    assert store.totals == {}
