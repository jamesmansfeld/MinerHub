from __future__ import annotations

import os
import subprocess


def hidden_process_kwargs(
    *,
    create_process_group: bool = False,
    detached: bool = False,
) -> dict:
    if os.name != "nt":
        return {}
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if create_process_group:
        creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if detached:
        creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0)
    startupinfo_class = getattr(subprocess, "STARTUPINFO", None)
    startupinfo = startupinfo_class() if startupinfo_class is not None else None
    if startupinfo is not None:
        startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    options = {"creationflags": creationflags}
    if startupinfo is not None:
        options["startupinfo"] = startupinfo
    return options
