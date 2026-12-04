from __future__ import annotations

import json

import pytest

from reach_mcp.credential_cli import (
    CredentialError,
    list_credentials,
    remove_credential,
    set_credential,
)
from reach_mcp.credentials import load_overlay, read_status, write_status


@pytest.fixture(autouse=True)
def _paths(tmp_path, monkeypatch):
    monkeypatch.setenv("REACH_MCP_CREDENTIALS_FILE", str(tmp_path / "credentials.json"))
    monkeypatch.setenv("REACH_MCP_CREDENTIAL_STATUS", str(tmp_path / "status.json"))
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    monkeypatch.delenv("ZHIHU_COOKIE", raising=False)
    yield


def test_set_credential_writes_and_redacts(tmp_path, capsys):
    path = tmp_path / "credentials.json"
    set_credential("XUEQIU_COOKIE", "xq_a_token=supersecret", path=path)
    assert load_overlay(path)["XUEQIU_COOKIE"] == "xq_a_token=supersecret"
    out = capsys.readouterr().out
    assert "supersecret" not in out
    assert "XUEQIU_COOKIE" in out


def test_set_credential_rejects_gate_only_env():
    with pytest.raises(CredentialError):
        set_credential("YTDLP_COOKIES", "/config/youtube_cookies.txt")
    with pytest.raises(CredentialError):
        set_credential("XHS_MCP_URL", "http://xiaohongshu-mcp:18060/mcp")


def test_set_credential_rejects_empty():
    with pytest.raises(CredentialError):
        set_credential("XUEQIU_COOKIE", "   ")


def test_set_credential_marks_status_unknown(tmp_path):
    status = tmp_path / "status.json"
    write_status(
        {
            "xueqiu": {
                "state": "expired",
                "checked_at": "2026-12-04T00:00:00+00:00",
                "last_ok_at": "2026-11-01T00:00:00+00:00",
                "detail": "400016",
                "next_probe_after": "2026-12-11T00:00:00+00:00",
            }
        },
        path=status,
    )
    set_credential("XUEQIU_COOKIE", "fresh", path=tmp_path / "credentials.json")
    rec = read_status(status)["credentials"]["xueqiu"]
    assert rec["state"] == "unknown"
    assert rec["last_ok_at"] == "2026-11-01T00:00:00+00:00"
    assert "next_probe_after" not in rec


def test_remove_credential_refuses_rotating(tmp_path):
    with pytest.raises(CredentialError):
        remove_credential("XIAOYUZHOU_REFRESH_TOKEN", path=tmp_path / "credentials.json")


def test_remove_credential_removes_non_rotating(tmp_path):
    path = tmp_path / "credentials.json"
    set_credential("XUEQIU_COOKIE", "v", path=path)
    remove_credential("XUEQIU_COOKIE", path=path)
    assert "XUEQIU_COOKIE" not in load_overlay(path)


def test_credential_list_no_values(tmp_path):
    set_credential("XUEQIU_COOKIE", "topsecret", path=tmp_path / "credentials.json")
    rows = list_credentials()
    assert any(row["group"] == "xueqiu" for row in rows)
    assert "topsecret" not in json.dumps(rows)
