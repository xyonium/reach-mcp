from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from reach_mcp.credential_probes import ProbeResult
from reach_mcp.credentials import credential_fingerprint, read_status, write_status


@pytest.fixture(autouse=True)
def _paths(tmp_path, monkeypatch):
    monkeypatch.setenv("REACH_MCP_CREDENTIALS_FILE", str(tmp_path / "credentials.json"))
    monkeypatch.setenv("REACH_MCP_CREDENTIAL_STATUS", str(tmp_path / "status.json"))
    monkeypatch.delenv("XUEQIU_COOKIE", raising=False)
    monkeypatch.delenv("YTDLP_COOKIES", raising=False)
    monkeypatch.delenv("XHS_MCP_URL", raising=False)
    monkeypatch.delenv("XIAOYUZHOU_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("XIAOYUZHOU_REFRESH_TOKEN", raising=False)
    yield


def _mcpo_config(tmp_path, server="reach"):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"mcpServers": {server: {"env": {"XUEQIU_COOKIE": "secret-cookie"}}}}),
        encoding="utf-8",
    )
    return path


def test_load_mcpo_env_selects_server(tmp_path):
    from reach_mcp.doctor import load_mcpo_env

    env = load_mcpo_env(_mcpo_config(tmp_path), "reach")
    assert env == {"XUEQIU_COOKIE": "secret-cookie"}


def test_load_mcpo_env_missing_server_raises(tmp_path):
    from reach_mcp.doctor import DoctorError, load_mcpo_env

    with pytest.raises(DoctorError):
        load_mcpo_env(_mcpo_config(tmp_path), "nope")


def test_doctor_writes_status_and_exit_0(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    async def ok():
        return ProbeResult("ok", "fine")

    monkeypatch.setenv("ZHIHU_COOKIE", "z_c0=x")
    monkeypatch.setattr(doc, "PROBES", {"weibo": ok, "xueqiu": ok, "youtube": ok, "xiaohongshu": ok, "xiaoyuzhou": ok})
    status = tmp_path / "status.json"
    code = doc.run_doctor(["--json", str(status)])
    assert code == 0
    creds = read_status(status)["credentials"]
    assert set(creds) == {
        "weibo",
        "xueqiu",
        "zhihu",
        "linuxdo",
        "x",
        "truthsocial",
        "youtube",
        "xiaohongshu",
        "xiaoyuzhou",
    }
    assert creds["weibo"]["state"] == "ok"
    assert creds["zhihu"]["state"] == "unknown"


def test_doctor_exit_2_on_expired(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    async def expired():
        return ProbeResult("expired", "400016", error_code="400016")

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    monkeypatch.setattr(doc, "PROBES", {"xueqiu": expired})
    status = tmp_path / "status.json"
    code = doc.run_doctor(["--only", "xueqiu", "--json", str(status)])
    assert code == 2
    assert read_status(status)["credentials"]["xueqiu"]["error_code"] == "400016"


def test_doctor_skips_next_probe_after(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    write_status(
        {
            "xueqiu": {
                "state": "expired",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "detail": "400016",
                "fingerprint": credential_fingerprint(("XUEQIU_COOKIE",)),
                "next_probe_after": future,
            }
        },
        path=tmp_path / "status.json",
    )
    called = False

    async def should_not_run():
        nonlocal called
        called = True
        return ProbeResult("ok")

    monkeypatch.setattr(doc, "PROBES", {"xueqiu": should_not_run})
    code = doc.run_doctor(["--only", "xueqiu", "--json", str(tmp_path / "status.json")])
    assert code == 2
    assert called is False


def test_doctor_probe_always_rereads_youtube_file(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    monkeypatch.setenv("YTDLP_COOKIES", str(cookies))
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    write_status(
        {
            "youtube": {
                "state": "expired",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "detail": "old file",
                "fingerprint": credential_fingerprint(("YTDLP_COOKIES",)),
                "next_probe_after": future,
            }
        },
        path=tmp_path / "status.json",
    )
    called = False

    def run():
        nonlocal called
        called = True
        return ProbeResult("ok", "fresh file")

    monkeypatch.setattr(doc, "PROBES", {"youtube": run})
    code = doc.run_doctor(
        ["--only", "youtube", "--json", str(tmp_path / "status.json")]
    )
    assert code == 0
    assert called is True
    assert read_status(tmp_path / "status.json")["credentials"]["youtube"]["state"] == "ok"


def test_doctor_force_ignores_next_probe_after(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    monkeypatch.setenv("XUEQIU_COOKIE", "xq_a_token=abc")
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    write_status(
        {
            "xueqiu": {
                "state": "expired",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "fingerprint": credential_fingerprint(("XUEQIU_COOKIE",)),
                "next_probe_after": future,
            }
        },
        path=tmp_path / "status.json",
    )
    called = False

    async def run():
        nonlocal called
        called = True
        return ProbeResult("ok")

    monkeypatch.setattr(doc, "PROBES", {"xueqiu": run})
    code = doc.run_doctor(
        ["--only", "xueqiu", "--force", "--json", str(tmp_path / "status.json")]
    )
    assert code == 0
    assert called is True


def test_doctor_only_filter(tmp_path, monkeypatch):
    import reach_mcp.doctor as doc

    calls = []

    async def probe(name):
        calls.append(name)
        return ProbeResult("ok")

    monkeypatch.setattr(doc, "PROBES", {"weibo": lambda: probe("weibo"), "xueqiu": lambda: probe("xueqiu")})
    doc.run_doctor(["--only", "weibo", "--json", str(tmp_path / "status.json")])
    assert calls == ["weibo"]


def test_doctor_missing_mcpo_server_exit_1(tmp_path):
    from reach_mcp.doctor import run_doctor

    code = run_doctor(["--mcpo-config", str(_mcpo_config(tmp_path)), "--mcpo-server", "nope"])
    assert code == 1


def test_doctor_output_has_no_secret(tmp_path, monkeypatch, capsys):
    import reach_mcp.doctor as doc

    async def ok():
        return ProbeResult("ok", "fine")

    monkeypatch.setenv("XUEQIU_COOKIE", "supersecret-cookie")
    monkeypatch.setattr(doc, "PROBES", {"xueqiu": ok})
    doc.run_doctor(["--only", "xueqiu", "--json", str(tmp_path / "status.json")])
    out = capsys.readouterr().out
    assert "supersecret-cookie" not in out
