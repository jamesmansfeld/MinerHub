from __future__ import annotations

from dataclasses import dataclass


class GpuError(Exception):
    pass


@dataclass(frozen=True)
class GpuStats:
    index: int
    name: str
    utilization: int
    memory_used_mb: int
    memory_total_mb: int
    temperature_c: int | None = None
    fans: tuple[int, ...] = ()
    power_w: float | None = None
    power_limit_w: float | None = None

    @property
    def memory_used_gb(self) -> float:
        return self.memory_used_mb / 1024.0

    @property
    def memory_total_gb(self) -> float:
        return self.memory_total_mb / 1024.0


def format_gpu_memory(used_mb: int, total_mb: int) -> str:
    def fmt(mb: int) -> str:
        if mb >= 1024:
            return f"{mb / 1024:.1f} GB"
        return f"{mb} MB"

    return f"{fmt(used_mb)} / {fmt(total_mb)}"


def format_fans(fans: tuple[int, ...]) -> str:
    if not fans:
        return ""
    if len(fans) == 1:
        return f"Fan {fans[0]}%"
    return "Fans " + " / ".join(f"{speed}%" for speed in fans)


def read_gpu_stats(nvml_module=None) -> GpuStats:
    if nvml_module is None:
        try:
            import pynvml as nvml_module
        except Exception as exc:
            raise GpuError("NVIDIA NVML library is not available") from exc
    nvml = nvml_module
    initialized = False
    try:
        nvml.nvmlInit()
        initialized = True
        try:
            count = int(nvml.nvmlDeviceGetCount())
        except Exception as exc:
            raise GpuError(f"Cannot count NVIDIA GPUs: {exc}") from exc
        if count <= 0:
            raise GpuError("No NVIDIA GPU detected")
        try:
            handle = nvml.nvmlDeviceGetHandleByIndex(0)
            name = nvml.nvmlDeviceGetName(handle)
            if isinstance(name, (bytes, bytearray)):
                name = name.decode("utf-8", errors="replace")
            utilization = int(nvml.nvmlDeviceGetUtilizationRates(handle).gpu)
            memory = nvml.nvmlDeviceGetMemoryInfo(handle)
            used_mb = int(memory.used // (1024 * 1024))
            total_mb = int(memory.total // (1024 * 1024))
        except GpuError:
            raise
        except Exception as exc:
            raise GpuError(f"Cannot read NVIDIA GPU usage: {exc}") from exc

        temperature = None
        try:
            temperature = int(nvml.nvmlDeviceGetTemperature(handle, nvml.NVML_TEMPERATURE_GPU))
        except Exception:
            pass
        power = None
        try:
            power = round(float(nvml.nvmlDeviceGetPowerUsage(handle)) / 1000.0, 1)
        except Exception:
            pass
        power_limit = None
        try:
            power_limit = round(float(nvml.nvmlDeviceGetEnforcedPowerLimit(handle)) / 1000.0, 1)
        except Exception:
            pass
        fans: list[int] = []
        fan_count = 0
        try:
            fan_count = int(nvml.nvmlDeviceGetNumFans(handle))
        except Exception:
            pass
        fan_v2 = getattr(nvml, "nvmlDeviceGetFanSpeed_v2", None)
        if fan_count > 0 and callable(fan_v2):
            for fan_index in range(fan_count):
                try:
                    fans.append(int(fan_v2(handle, fan_index)))
                except Exception:
                    pass
        if not fans:
            try:
                fans.append(int(nvml.nvmlDeviceGetFanSpeed(handle)))
            except Exception:
                pass
        fans_tuple = tuple(max(0, min(100, value)) for value in fans)
        return GpuStats(
            index=0,
            name=str(name).strip(),
            utilization=max(0, min(100, utilization)),
            memory_used_mb=max(0, used_mb),
            memory_total_mb=max(0, total_mb),
            temperature_c=temperature,
            fans=fans_tuple,
            power_w=power,
            power_limit_w=power_limit,
        )
    except GpuError:
        raise
    except Exception as exc:
        raise GpuError(f"NVIDIA GPU stats unavailable: {exc}") from exc
    finally:
        if initialized:
            try:
                nvml.nvmlShutdown()
            except Exception:
                pass
