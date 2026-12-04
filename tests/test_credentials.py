from __future__ import annotations

import json
import os

import pytest

from reach_mcp.credentials import (
    SECRET_ENV,
    CredentialFileError,
    apply_overlay,
    is_secret_env,
    load_overlay,
    restore_baseline,
)


@pytest.fixture(autouse=True)
def _clean_env():
    restore_baseline()
    yield
    restore_baseline()


def _write_overlay(tmp_path, payload):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_overlay_returns_credentials_map(tmp_path):
    path = _write_overlay(tmp_path, {"credentials": {"XUEQIU_COOKIE": "xq_a_token=abc"}})
    assert load_overlay(path) == {"XUEQIU_COOKIE": "xq_a_token=abc"}


def test_load_overlay_missing_file_returns_empty(tmp_path):
    assert load_overlay(tmp_path / "nope.json") == {}


def test_load_overlay_bad_json_raises(tmp_path):
    path = tmp_path / "credentials.json"
    path.write_text("{bad", encoding="utf-8")
    with pytest.raises(CredentialFileError):
        load_overlay(path)


def test_apply_overlay_sets_only_allowlisted_env(monkeypatch):
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    before_path = os.environ.get("PATH")
    changed = apply_overlay({"XUEQIU_COOKIE": "v", "PATH": "evil"})
    assert changed == ["XUEQIU_COOKIE"]
    assert os.environ["XUEQIU_COOKIE"] == "v"
    assert os.environ.get("PATH") == before_path


def test_apply_overlay_ignores_unknown_key():
    assert apply_overlay({"NOT_A_CREDENTIAL": "x"}) == []
    assert "NOT_A_CREDENTIAL" not in os.environ


def test_apply_overlay_restores_baseline(monkeypatch):
    monkeypatch.setenv("ZHIHU_COOKIE", "old")
    apply_overlay({"ZHIHU_COOKIE": "new"})
    assert os.environ["ZHIHU_COOKIE"] == "new"
    apply_overlay({})
    assert os.environ["ZHIHU_COOKIE"] == "old"


def test_apply_overlay_does_not_restore_rotating_key(monkeypatch):
    monkeypatch.setenv("XIAOYUZHOU_REFRESH_TOKEN", "old")
    apply_overlay({"XIAOYUZHOU_REFRESH_TOKEN": "new"})
    apply_overlay({})
    assert os.environ["XIAOYUZHOU_REFRESH_TOKEN"] == "new"


def test_is_secret_env():
    assert is_secret_env("XUEQIU_COOKIE") is True
    assert is_secret_env("YTDLP_COOKIES") is False
    assert is_secret_env("XHS_MCP_URL") is False
    assert "XUEQIU_COOKIE" in SECRET_ENV


def test_install_overlay_missing_file_returns_false(tmp_path):
    from reach_mcp.credentials import install_overlay, stop_watcher

    stop_watcher()
    try:
        assert install_overlay(tmp_path / "nope.json", watch=False) is False
    finally:
        stop_watcher()


def test_reload_if_changed_applies_new_value(tmp_path):
    import time

    from reach_mcp.credentials import install_overlay, reload_if_changed, stop_watcher

    path = _write_overlay(tmp_path, {"credentials": {"XUEQIU_COOKIE": "one"}})
    stop_watcher()
    try:
        assert install_overlay(path, watch=False) is True
        assert os.environ["XUEQIU_COOKIE"] == "one"
        time.sleep(0.01)
        path.write_text(json.dumps({"credentials": {"XUEQIU_COOKIE": "two"}}), encoding="utf-8")
        assert reload_if_changed() == ["XUEQIU_COOKIE"]
        assert os.environ["XUEQIU_COOKIE"] == "two"
    finally:
        stop_watcher()


def test_reload_if_changed_keeps_last_good_on_bad_json(tmp_path):
    import time

    from reach_mcp.credentials import install_overlay, reload_if_changed, stop_watcher

    path = _write_overlay(tmp_path, {"credentials": {"XUEQIU_COOKIE": "good"}})
    stop_watcher()
    try:
        install_overlay(path, watch=False)
        time.sleep(0.01)
        path.write_text("{bad", encoding="utf-8")
        assert reload_if_changed() == []
        assert os.environ["XUEQIU_COOKIE"] == "good"
    finally:
        stop_watcher()


def test_watcher_applies_within_timeout(tmp_path):
    import time

    from reach_mcp.credentials import install_overlay, stop_watcher

    path = _write_overlay(tmp_path, {"credentials": {"XUEQIU_COOKIE": "one"}})
    stop_watcher()
    try:
        install_overlay(path, watch=True, interval=0.02)
        path.write_text(json.dumps({"credentials": {"XUEQIU_COOKIE": "two"}}), encoding="utf-8")
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and os.environ.get("XUEQIU_COOKIE") != "two":
            time.sleep(0.01)
        assert os.environ["XUEQIU_COOKIE"] == "two"
    finally:
        stop_watcher()


def test_persist_writes_0600_and_merges(tmp_path):
    from reach_mcp.credentials import load_overlay, persist

    path = tmp_path / "credentials.json"
    assert persist({"XUEQIU_COOKIE": "one"}, path=path) is True
    assert (path.stat().st_mode & 0o777) == 0o600
    assert persist({"ZHIHU_COOKIE": "two"}, path=path) is True
    assert load_overlay(path) == {"XUEQIU_COOKIE": "one", "ZHIHU_COOKIE": "two"}


def test_auth_for_missing_status_is_unknown(tmp_path):
    from reach_mcp.credentials import auth_for

    assert auth_for("xueqiu", path=tmp_path / "missing.json") == {"state": "unknown"}


def test_auth_for_expired_record(tmp_path):
    from datetime import datetime, timezone

    from reach_mcp.credentials import auth_for, write_status

    path = tmp_path / "status.json"
    now = datetime.now(timezone.utc).isoformat()
    write_status(
        {"xueqiu": {"state": "expired", "checked_at": now, "detail": "400016"}}, path=path
    )
    assert auth_for("xueqiu", path=path) == {
        "state": "expired",
        "checked_at": now,
        "detail": "400016",
    }


def test_auth_for_stale_record_is_unknown(tmp_path):
    from datetime import datetime, timedelta, timezone

    from reach_mcp.credentials import auth_for, write_status

    path = tmp_path / "status.json"
    old = (datetime.now(timezone.utc) - timedelta(days=11)).isoformat()
    write_status({"xueqiu": {"state": "expired", "checked_at": old, "detail": "400016"}}, path=path)
    assert auth_for("xueqiu", path=path) == {"state": "unknown"}


def test_write_status_merges_groups(tmp_path):
    from datetime import datetime, timezone

    from reach_mcp.credentials import read_status, write_status

    path = tmp_path / "status.json"
    now = datetime.now(timezone.utc).isoformat()
    write_status({"xueqiu": {"state": "expired", "checked_at": now}}, path=path)
    write_status({"zhihu": {"state": "ok", "checked_at": now}}, path=path)
    data = read_status(path)
    assert set(data["credentials"]) == {"xueqiu", "zhihu"}


def test_credential_fingerprint_changes_with_value(monkeypatch):
    from reach_mcp.credentials import credential_fingerprint

    monkeypatch.setenv("XUEQIU_COOKIE", "one")
    first = credential_fingerprint(("XUEQIU_COOKIE",))
    monkeypatch.setenv("XUEQIU_COOKIE", "two")
    assert first != credential_fingerprint(("XUEQIU_COOKIE",))


def test_reload_restores_baseline_when_file_deleted(tmp_path, monkeypatch):
    import time

    from reach_mcp.credentials import install_overlay, reload_if_changed, stop_watcher

    monkeypatch.setenv("XUEQIU_COOKIE", "old")
    path = _write_overlay(tmp_path, {"credentials": {"XUEQIU_COOKIE": "new"}})
    stop_watcher()
    try:
        install_overlay(path, watch=False)
        assert os.environ["XUEQIU_COOKIE"] == "new"
        time.sleep(0.01)
        path.unlink()
        reload_if_changed()
        assert os.environ["XUEQIU_COOKIE"] == "old"
    finally:
        stop_watcher()
