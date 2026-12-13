"""Site-data wipe lifecycle: schedule in the running app, erase at next start.

Regression coverage for the old behavior — deleting a live
QWebEngineProfile's storage directories from underneath it and
quitting immediately, which races Qt's own writes and can resurrect
the session the user just asked to sign out of.
"""

import pytest

from amazon_music_desktop.browser.profile import ProfileManager


def _manager(tmp_path) -> ProfileManager:
    pm = ProfileManager(profile_dir=tmp_path / "data")
    pm.ensure_dirs()
    return pm


def _seed(pm: ProfileManager) -> None:
    (pm.profile_path / "Cookies").write_text("session", encoding="utf-8")
    (pm.cache_path / "blob").write_text("cache", encoding="utf-8")


def test_request_wipe_only_schedules_it(tmp_path):
    pm = _manager(tmp_path)
    _seed(pm)
    marker = pm.request_wipe()
    assert marker.exists()
    assert pm.pending_wipe() is True
    # nothing owned by a (would-be) live profile is touched yet
    assert (pm.profile_path / "Cookies").read_text(encoding="utf-8") == "session"


def test_consume_pending_wipe_erases_profile_and_cache_only(tmp_path):
    pm = _manager(tmp_path)
    _seed(pm)
    keep = pm.profile_dir / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    pm.request_wipe()
    assert pm.consume_pending_wipe() is True
    assert list(pm.profile_path.iterdir()) == []
    assert list(pm.cache_path.iterdir()) == []
    # recreated with restrictive permissions, marker cleared, others kept
    assert (pm.profile_path.stat().st_mode & 0o777) == 0o700
    assert (pm.cache_path.stat().st_mode & 0o777) == 0o700
    assert pm.pending_wipe() is False
    assert keep.read_text(encoding="utf-8") == "keep"
    # idempotent: a second consume is a no-op
    assert pm.consume_pending_wipe() is False


def test_consume_without_marker_leaves_data(tmp_path):
    pm = _manager(tmp_path)
    _seed(pm)
    assert pm.consume_pending_wipe() is False
    assert (pm.profile_path / "Cookies").exists()


def test_wipe_does_not_follow_symlinked_storage_dir(tmp_path):
    pm = _manager(tmp_path)
    _seed(pm)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("precious", encoding="utf-8")
    # replace the cache dir with a symlink pointing outside the profile
    import shutil

    cache = pm.cache_path
    shutil.rmtree(cache)
    cache.symlink_to(outside, target_is_directory=True)
    pm.request_wipe()
    assert pm.consume_pending_wipe() is True
    assert (outside / "precious.txt").read_text(encoding="utf-8") == "precious"
    assert pm.cache_path.is_dir() and not pm.cache_path.is_symlink()


def test_failed_wipe_keeps_marker_for_retry(tmp_path, monkeypatch):
    pm = _manager(tmp_path)
    _seed(pm)
    pm.request_wipe()

    def boom(self, path):
        raise OSError("permission denied")

    monkeypatch.setattr(ProfileManager, "_remove_storage_dir", boom)
    with pytest.raises(OSError):
        pm.consume_pending_wipe()
    assert pm.pending_wipe() is True  # still scheduled: next start retries


def test_request_wipe_marker_is_private(tmp_path):
    pm = _manager(tmp_path)
    marker = pm.request_wipe()
    assert (marker.stat().st_mode & 0o777) == 0o600
    assert (pm.profile_dir.stat().st_mode & 0o777) == 0o700
