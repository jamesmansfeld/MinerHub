from __future__ import annotations

from types import SimpleNamespace

from minerhub import process_utils


def test_hidden_process_kwargs_empty_on_posix(monkeypatch):
    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="posix"))
    assert process_utils.hidden_process_kwargs() == {}


def test_hidden_process_kwargs_windows_uses_no_window_and_hidden_startup(monkeypatch):
    class FakeStartupInfo:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = 1

    fake_subprocess = SimpleNamespace(
        CREATE_NO_WINDOW=0x08000000,
        CREATE_NEW_PROCESS_GROUP=0x00000200,
        DETACHED_PROCESS=0x00000008,
        STARTF_USESHOWWINDOW=1,
        SW_HIDE=0,
        STARTUPINFO=FakeStartupInfo,
    )
    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(process_utils, "subprocess", fake_subprocess)
    options = process_utils.hidden_process_kwargs(create_process_group=True, detached=True)
    assert options["creationflags"] & 0x08000000
    assert options["creationflags"] & 0x00000200
    assert options["creationflags"] & 0x00000008
    assert options["startupinfo"].dwFlags == 1
    assert options["startupinfo"].wShowWindow == 0
