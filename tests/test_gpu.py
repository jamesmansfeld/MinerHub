from __future__ import annotations

from types import SimpleNamespace

import pytest

from minerhub.gpu import GpuError, format_fans, format_gpu_memory, read_gpu_stats


class FakeNVML:
    NVML_TEMPERATURE_GPU = 0

    def __init__(
        self,
        *,
        count: int = 1,
        name: object = b"NVIDIA GeForce RTX 4060",
        utilization: int = 87,
        memory_used: int = 1536 * 1024 * 1024,
        memory_total: int = 8192 * 1024 * 1024,
        temperature: int | None = 57,
        power_mw: int | None = None,
        limit_mw: int | None = None,
        init_error: Exception | None = None,
        fan_speed: int | None = 96,
        num_fans: int | None = 1,
        fan_speeds_v2: list[int] | None = None,
    ) -> None:
        self.count = count
        self.name = name
        self.utilization = utilization
        self.memory_used = memory_used
        self.memory_total = memory_total
        self.temperature = temperature
        self.power_mw = power_mw
        self.limit_mw = limit_mw
        self.init_error = init_error
        self.fan_speed = fan_speed
        self.num_fans = num_fans
        self.fan_speeds_v2 = fan_speeds_v2
        self.init_calls = 0
        self.shutdown_calls = 0

    def nvmlInit(self):
        self.init_calls += 1
        if self.init_error:
            raise self.init_error

    def nvmlShutdown(self):
        self.shutdown_calls += 1

    def nvmlDeviceGetCount(self):
        return self.count

    def nvmlDeviceGetHandleByIndex(self, index):
        return f"handle-{index}"

    def nvmlDeviceGetName(self, handle):
        return self.name

    def nvmlDeviceGetUtilizationRates(self, handle):
        return SimpleNamespace(gpu=self.utilization)

    def nvmlDeviceGetMemoryInfo(self, handle):
        return SimpleNamespace(used=self.memory_used, total=self.memory_total)

    def nvmlDeviceGetTemperature(self, handle, sensor):
        if self.temperature is None:
            raise RuntimeError("temperature not supported")
        return self.temperature

    def nvmlDeviceGetPowerUsage(self, handle):
        if self.power_mw is None:
            raise RuntimeError("power not supported")
        return self.power_mw

    def nvmlDeviceGetEnforcedPowerLimit(self, handle):
        if self.limit_mw is None:
            raise RuntimeError("limit not supported")
        return self.limit_mw

    def nvmlDeviceGetNumFans(self, handle):
        if self.num_fans is None:
            raise RuntimeError("fan count not supported")
        return self.num_fans

    def nvmlDeviceGetFanSpeed(self, handle):
        if self.fan_speed is None:
            raise RuntimeError("fan speed not supported")
        return self.fan_speed

    def nvmlDeviceGetFanSpeed_v2(self, handle, fan):
        if self.fan_speeds_v2 is None:
            raise RuntimeError("fan v2 not supported")
        return self.fan_speeds_v2[fan]


def test_read_gpu_stats_parses_nvml():
    nvml = FakeNVML()
    stats = read_gpu_stats(nvml)
    assert stats.index == 0
    assert stats.name == "NVIDIA GeForce RTX 4060"
    assert stats.utilization == 87
    assert stats.memory_used_mb == 1536
    assert stats.memory_total_mb == 8192
    assert stats.temperature_c == 57
    assert stats.fans == (96,)
    assert stats.power_w is None
    assert stats.power_limit_w is None
    assert nvml.init_calls == 1
    assert nvml.shutdown_calls == 1


def test_read_gpu_stats_accepts_string_name_and_power():
    nvml = FakeNVML(name="NVIDIA GeForce RTX 4060", power_mw=52000, limit_mw=115000)
    stats = read_gpu_stats(nvml)
    assert stats.name == "NVIDIA GeForce RTX 4060"
    assert stats.power_w == 52.0
    assert stats.power_limit_w == 115.0


def test_read_gpu_stats_tolerates_missing_temp_and_power():
    nvml = FakeNVML(temperature=None, power_mw=52000, limit_mw=None)
    stats = read_gpu_stats(nvml)
    assert stats.temperature_c is None
    assert stats.power_w == 52.0
    assert stats.power_limit_w is None


def test_read_gpu_stats_no_devices():
    nvml = FakeNVML(count=0)
    with pytest.raises(GpuError, match="No NVIDIA GPU detected"):
        read_gpu_stats(nvml)
    assert nvml.shutdown_calls == 1


def test_read_gpu_stats_init_failure():
    nvml = FakeNVML(init_error=OSError("driver missing"))
    with pytest.raises(GpuError, match="NVIDIA GPU stats unavailable"):
        read_gpu_stats(nvml)
    assert nvml.shutdown_calls == 0


def test_read_gpu_stats_clamps_utilization():
    nvml = FakeNVML(utilization=150)
    assert read_gpu_stats(nvml).utilization == 100


def test_read_gpu_stats_multiple_fans():
    nvml = FakeNVML(num_fans=2, fan_speeds_v2=[45, 46], fan_speed=50)
    assert read_gpu_stats(nvml).fans == (45, 46)


def test_read_gpu_stats_fan_fallback_and_missing():
    nvml = FakeNVML(num_fans=None, fan_speed=80)
    assert read_gpu_stats(nvml).fans == (80,)
    nvml = FakeNVML(num_fans=None, fan_speed=None)
    assert read_gpu_stats(nvml).fans == ()


def test_format_gpu_memory():
    assert format_gpu_memory(1536, 8192) == "1.5 GB / 8.0 GB"
    assert format_gpu_memory(512, 8192) == "512 MB / 8.0 GB"
    assert format_gpu_memory(0, 512) == "0 MB / 512 MB"


def test_format_fans():
    assert format_fans(()) == ""
    assert format_fans((96,)) == "Fan 96%"
    assert format_fans((45, 46)) == "Fans 45% / 46%"
