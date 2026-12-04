from __future__ import annotations

import json
import os

import pytest

from reach_mcp.credentials import (
    CredentialFileError,
    SECRET_ENV,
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
