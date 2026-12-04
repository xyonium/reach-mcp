from __future__ import annotations

import sys


def test_main_installs_overlay_and_runs_stdio(monkeypatch):
    import reach_mcp.__main__ as entry

    calls = {}

    def fake_install(**kwargs):
        calls.update(kwargs)
        return True

    class FakeMCP:
        def run(self, transport):
            calls["transport"] = transport

    class FakeApp:
        def __init__(self):
            self.state = type("State", (), {})()

    app = FakeApp()
    app.state.mcp = FakeMCP()

    monkeypatch.setattr(entry, "install_overlay", fake_install)
    monkeypatch.setattr(entry, "build_app", lambda settings: app)
    monkeypatch.setattr(sys, "argv", ["reach-mcp", "--transport", "stdio"])

    entry.main()

    assert calls["watch"] is True
    assert calls["transport"] == "stdio"
