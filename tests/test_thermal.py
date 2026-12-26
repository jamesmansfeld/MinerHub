from __future__ import annotations

from minerhub.thermal import (
    RESUME_TEMP_C,
    THROTTLE_TEMP_C,
    ThermalThrottle,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_throttle():
    clock = FakeClock()
    paused: list[int] = []
    resumed: list[int] = []
    guard = ThermalThrottle(
        pause_fn=paused.append,
        resume_fn=resumed.append,
        clock=clock,
    )
    return guard, clock, paused, resumed


def test_thresholds():
    assert THROTTLE_TEMP_C == 70.0
    assert RESUME_TEMP_C == 60.0


def test_starts_throttling_at_70c_only():
    guard, _, paused, resumed = make_throttle()
    assert guard.update(69.9, 4000) is False
    assert paused == [] and resumed == []
    assert guard.throttled is False

    assert guard.update(70, 4000) is True
    assert guard.throttled is True
    assert guard.paused is True
    assert paused == [4000]
    assert resumed == []


def test_duty_cycle_toggles_pause_and_resume():
    guard, clock, paused, resumed = make_throttle()
    guard.update(72, 4000)
    assert paused == [4000]

    clock.advance(0.5)
    guard.tick()
    assert resumed == []
    assert guard.paused is True

    clock.advance(0.25)
    guard.tick()
    assert resumed == [4000]
    assert guard.paused is False

    clock.advance(0.24)
    guard.tick()
    assert paused == [4000]

    clock.advance(0.01)
    guard.tick()
    assert paused == [4000, 4000]
    assert guard.paused is True


def test_hysteresis_until_below_60c():
    guard, _, paused, resumed = make_throttle()
    guard.update(72, 4000)
    assert guard.update(65, 4000) is True
    assert guard.update(60.0, 4000) is True
    assert guard.throttled is True
    assert resumed == []

    assert guard.update(59.9, 4000) is False
    assert guard.throttled is False
    assert guard.paused is False
    assert resumed == [4000]


def test_release_during_active_phase_does_not_need_resume():
    guard, clock, paused, resumed = make_throttle()
    guard.update(72, 4000)
    clock.advance(0.75)
    guard.tick()
    assert guard.paused is False
    assert resumed == [4000]

    guard.update(55, 4000)
    assert guard.throttled is False
    assert resumed == [4000]


def test_missing_pid_or_temperature():
    guard, _, paused, resumed = make_throttle()
    assert guard.update(80, None) is False
    assert paused == []
    guard.update(72, 4000)
    assert guard.update(None, 4000) is True
    assert guard.paused is True
    assert guard.update(50, None) is False
    assert guard.paused is False
    assert resumed == [4000]


def test_pid_change_releases_old_and_throttles_new():
    guard, _, paused, resumed = make_throttle()
    guard.update(72, 4000)
    assert guard.update(72, 5000) is True
    assert resumed == [4000]
    assert paused == [4000, 5000]
    assert guard.pid == 5000
    assert guard.paused is True


def test_new_pid_below_threshold_is_not_throttled():
    guard, _, paused, resumed = make_throttle()
    guard.update(72, 4000)
    assert guard.update(50, 5000) is False
    assert resumed == [4000]
    assert paused == [4000]
    assert guard.throttled is False


def test_release_resumes_paused_process():
    guard, _, paused, resumed = make_throttle()
    guard.update(72, 4000)
    guard.release()
    assert resumed == [4000]
    assert guard.throttled is False
    assert guard.paused is False
    guard.release()
    assert resumed == [4000]
