from __future__ import annotations

from pathlib import Path

from minerhub import changelog


def test_fresh_install_shows_current_release_once(tmp_path):
    releases = changelog.pending_releases(tmp_path, "1.1.1")
    assert [release.version for release in releases] == ["1.1.1"]
    text = changelog.format_release_notes(releases)
    assert "MinerHub 1.1.1 - Windows hotfix" in text
    assert "wallet address configured" in text
    assert "LIVE label" in text
    changelog.mark_version_seen(tmp_path, "1.1.1")
    assert changelog.pending_releases(tmp_path, "1.1.1") == ()


def test_upgrade_shows_only_new_changes(tmp_path):
    changelog.mark_version_seen(tmp_path, "1.1.0")
    releases = changelog.pending_releases(tmp_path, "1.1.1")
    assert [release.version for release in releases] == ["1.1.1"]

    changelog.mark_version_seen(tmp_path, "1.0.0")
    releases = changelog.pending_releases(tmp_path, "1.1.1")
    assert [release.version for release in releases] == ["1.1.0", "1.1.1"]
    text = changelog.format_release_notes(releases)
    assert text.index("MinerHub 1.1.1") < text.index("MinerHub 1.1.0")
    assert "Automatic updates" in text


def test_upgrade_to_windows_only_hotfix(tmp_path):
    changelog.mark_version_seen(tmp_path, "1.1.1")
    releases = changelog.pending_releases(tmp_path, "1.1.2")
    assert [release.version for release in releases] == ["1.1.2"]
    text = changelog.format_release_notes(releases)
    assert "MinerHub 1.1.2 - Windows-only hotfix" in text
    assert "CREATE_NO_WINDOW" in text
    assert "1.1.1" not in text


def test_upgrade_to_1_1_3_shows_detailed_platform_release_changelog(tmp_path):
    changelog.mark_version_seen(tmp_path, "1.1.2")
    releases = changelog.pending_releases(tmp_path, "1.1.3")
    assert [release.version for release in releases] == ["1.1.3"]
    text = changelog.format_release_notes(releases)
    assert "MinerHub 1.1.3 - Separate platform releases and background updates" in text
    assert "v1.1.3-windows" in text
    assert "v1.1.3-linux" in text
    assert "Background auto-updates" in text
    assert "Active mining sessions are preserved" in text
    assert "1.1.2" not in text


def test_same_or_newer_seen_version_shows_nothing(tmp_path):
    changelog.mark_version_seen(tmp_path, "1.1.1")
    assert changelog.pending_releases(tmp_path, "1.1.1") == ()
    changelog.mark_version_seen(tmp_path, "2.0.0")
    assert changelog.pending_releases(tmp_path, "1.1.1") == ()


def test_corrupt_seen_file_is_tolerated(tmp_path):
    (tmp_path / changelog.SEEN_FILE_NAME).write_text("{broken", encoding="utf-8")
    assert changelog.read_seen_version(tmp_path) is None
    releases = changelog.pending_releases(tmp_path, "1.1.1")
    assert [release.version for release in releases] == ["1.1.1"]
