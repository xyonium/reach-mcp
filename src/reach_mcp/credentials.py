"""Credential lifecycle: registry, overlay hot-reload, and status storage.

The overlay file is the authoritative source for *session* secrets (cookies /
tokens). It is applied to ``os.environ`` so every source keeps reading env as
before; the watcher re-applies it within a few seconds after an edit, which is
what removes the "edit config.json + restart mcpo" loop.

Design: docs/superpowers/specs/2026-12-03-credential-lifecycle-design.md
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_OVERLAY = Path("/config/credentials.json")
DEFAULT_STATUS = Path("/config/credential-status.json")

OVERLAY_ENV = "REACH_MCP_CREDENTIALS_FILE"
STATUS_ENV = "REACH_MCP_CREDENTIAL_STATUS"


class CredentialFileError(Exception):
    """The overlay/status file exists but cannot be parsed or read."""


@dataclass(frozen=True)
class CredentialSpec:
    """One credential group (a single env var or a paired set)."""

    group: str
    env: tuple[str, ...]
    probe_gate: tuple[str, ...]
    sources: tuple[str, ...]
    tier: str  # refresh | remint | manual | static
    required: bool
    rotates: bool
    docs: str
    probe: str | None = None
    refresh: str | None = None


REGISTRY: dict[str, CredentialSpec] = {
    "weibo": CredentialSpec(
        group="weibo",
        env=(),
        probe_gate=(),
        sources=("weibo",),
        tier="remint",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#微博",
        probe="weibo",
    ),
    "xueqiu": CredentialSpec(
        group="xueqiu",
        env=("XUEQIU_COOKIE",),
        probe_gate=("XUEQIU_COOKIE",),
        sources=("xueqiu",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#雪球",
        probe="xueqiu",
    ),
    "zhihu": CredentialSpec(
        group="zhihu",
        env=("ZHIHU_COOKIE",),
        probe_gate=("ZHIHU_COOKIE",),
        sources=("zhihu",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#知乎",
    ),
    "linuxdo": CredentialSpec(
        group="linuxdo",
        env=("LINUXDO_COOKIE",),
        probe_gate=("LINUXDO_COOKIE",),
        sources=("linuxdo",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#linuxdo",
    ),
    "x": CredentialSpec(
        group="x",
        env=("AUTH_TOKEN", "CT0"),
        probe_gate=("AUTH_TOKEN", "CT0"),
        sources=("x",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#x--twitter",
    ),
    "truthsocial": CredentialSpec(
        group="truthsocial",
        env=("TRUTHSOCIAL_TOKEN",),
        probe_gate=("TRUTHSOCIAL_TOKEN",),
        sources=("truthsocial",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#truth-social",
    ),
    "youtube": CredentialSpec(
        group="youtube",
        env=(),
        probe_gate=("YTDLP_COOKIES",),
        sources=("youtube",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#youtube",
        probe="youtube",
    ),
    "xiaohongshu": CredentialSpec(
        group="xiaohongshu",
        env=(),
        probe_gate=("XHS_MCP_URL",),
        sources=("xiaohongshu",),
        tier="manual",
        required=False,
        rotates=False,
        docs="docs/CREDENTIALS.md#小红书",
        probe="xiaohongshu",
    ),
    "xiaoyuzhou": CredentialSpec(
        group="xiaoyuzhou",
        env=("XIAOYUZHOU_ACCESS_TOKEN", "XIAOYUZHOU_REFRESH_TOKEN"),
        probe_gate=("XIAOYUZHOU_ACCESS_TOKEN", "XIAOYUZHOU_REFRESH_TOKEN"),
        sources=("xiaoyuzhou",),
        tier="refresh",
        required=False,
        rotates=True,
        docs="docs/CREDENTIALS.md#小宇宙",
        probe="xiaoyuzhou",
        refresh="xiaoyuzhou",
    ),
}

SECRET_ENV: frozenset[str] = frozenset(env for spec in REGISTRY.values() for env in spec.env)
_ROTATING_ENV: frozenset[str] = frozenset(
    env for spec in REGISTRY.values() if spec.rotates for env in spec.env
)

# Values as they were before the overlay first touched them. None means the
# key was absent. Only used to restore non-rotating keys (and test cleanup).
_BASELINE: dict[str, str | None] = {}
_APPLIED: set[str] = set()


def is_secret_env(name: str) -> bool:
    return name in SECRET_ENV


def overlay_path() -> Path:
    raw = os.environ.get(OVERLAY_ENV, "").strip()
    return Path(raw) if raw else DEFAULT_OVERLAY


def status_path() -> Path:
    raw = os.environ.get(STATUS_ENV, "").strip()
    return Path(raw) if raw else DEFAULT_STATUS


def load_overlay(path: Path | None = None) -> dict[str, str]:
    """Read ``{"credentials": {...}}`` (or a flat map); missing → ``{}``."""
    target = Path(path) if path is not None else overlay_path()
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CredentialFileError(f"cannot read credentials overlay {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise CredentialFileError(f"credentials overlay {target} is not a JSON object")
    values = raw.get("credentials", raw)
    if not isinstance(values, dict):
        raise CredentialFileError(f"credentials overlay {target} has no credentials object")
    return {str(k): str(v) for k, v in values.items() if isinstance(v, str)}


def apply_overlay(values: dict[str, str]) -> list[str]:
    """Apply allowlisted values to ``os.environ``; return the changed keys.

    Unknown keys are ignored (the overlay must never be able to inject PATH or
    other process-wide settings). Removing a key restores its pre-overlay value,
    except for rotating credentials: their old value is already dead.
    """
    changed: list[str] = []
    for key, value in values.items():
        if key not in SECRET_ENV:
            log.warning("credentials: ignoring unknown overlay key %s", key)
            continue
        if key not in _BASELINE:
            _BASELINE[key] = os.environ.get(key)
        if os.environ.get(key) != value:
            os.environ[key] = value
            changed.append(key)
        _APPLIED.add(key)

    for key in sorted(_APPLIED - set(values)):
        if key in _ROTATING_ENV:
            # Rotating tokens cannot be rolled back: the previous value is
            # invalidated server-side. Keep the current value in place.
            continue
        _restore_key(key)

    return changed


def _restore_key(key: str) -> None:
    baseline = _BASELINE.pop(key, None)
    if baseline is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = baseline
    _APPLIED.discard(key)


def restore_baseline() -> None:
    """Restore every key the overlay touched (test cleanup / full unload)."""
    for key in list(_BASELINE):
        _restore_key(key)
    _APPLIED.clear()
