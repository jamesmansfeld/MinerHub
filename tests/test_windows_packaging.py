from __future__ import annotations

from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def test_windows_build_embeds_manifest_and_version_metadata():
    spec = (PROJECT / "windows" / "MinerHubOneFile.spec").read_text(encoding="utf-8")
    assert "version_info.txt" in spec
    assert "MinerHub.manifest" in spec
    manifest = (PROJECT / "windows" / "MinerHub.manifest").read_text(encoding="utf-8")
    assert 'level="asInvoker"' in manifest
    assert "PerMonitorV2" in manifest
    version = (PROJECT / "windows" / "version_info.txt").read_text(encoding="utf-8")
    assert "FileDescription" in version
    assert "ProductName" in version
    assert "1.1.3" in version


def test_windows_build_script_supports_authenticode_signing():
    script = (PROJECT / "windows" / "build.ps1").read_text(encoding="utf-8")
    assert "MINERHUB_SIGN_CERT" in script
    assert "MINERHUB_SIGN_PASSWORD" in script
    assert "signtool" in script
    assert "timestamp.digicert.com" in script
