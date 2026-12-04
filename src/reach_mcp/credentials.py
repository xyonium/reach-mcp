"""Credential lifecycle: registry, overlay hot-reload, and status storage.

The overlay file is the authoritative source for *session* secrets (cookies /
tokens). It is applied to ``os.environ`` so every source keeps reading env as
before; the watcher re-applies it within a few seconds after an edit, which is
what removes the "edit config.json + restart mcpo" loop.

Design: docs/superpowers/specs/2026-12-03-credential-lifecycle-design.md
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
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
    probe_always: bool = False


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
        probe_always=True,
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


def restore_baseline(include_rotating: bool = True) -> None:
    """Restore keys the overlay touched; rotating tokens have no valid baseline."""
    for key in list(_BASELINE):
        if not include_rotating and key in _ROTATING_ENV:
            continue
        _restore_key(key)
    if include_rotating:
        _APPLIED.clear()


# --- hot reload -------------------------------------------------------------

_WATCHER: threading.Thread | None = None
_STOP = threading.Event()
_INSTALLED_PATH: Path | None = None
_LAST_MTIME_NS: int | None = None


def install_overlay(
    path: str | Path | None = None, watch: bool = True, interval: float = 5.0
) -> bool:
    """Apply the overlay once and optionally watch it for edits."""
    global _INSTALLED_PATH, _LAST_MTIME_NS
    stop_watcher()
    target = Path(path) if path is not None else overlay_path()
    if not target.exists():
        return False
    _INSTALLED_PATH = target
    try:
        _LAST_MTIME_NS = target.stat().st_mtime_ns
        apply_overlay(load_overlay(target))
    except (OSError, CredentialFileError) as exc:
        log.warning("credentials: cannot apply %s (%s); will retry on change", target, exc)
    if watch:
        _STOP.clear()
        _WATCHER = threading.Thread(
            target=_watch_loop, args=(interval,), name="credentials-watcher", daemon=True
        )
        _WATCHER.start()
    return True


def _watch_loop(interval: float) -> None:
    while not _STOP.wait(interval):
        try:
            reload_if_changed()
        except Exception:  # noqa: BLE001 - a watcher must never kill the server
            log.warning("credentials: watcher reload failed", exc_info=True)


def reload_if_changed() -> list[str]:
    """Re-read the installed overlay if its mtime changed; keep last good on error."""
    global _LAST_MTIME_NS
    target = _INSTALLED_PATH
    if target is None:
        return []
    if not target.exists():
        # The operator removed the overlay: fall back to config env for
        # non-rotating keys (rotating tokens must stay as-is).
        restore_baseline(include_rotating=False)
        return []
    try:
        mtime = target.stat().st_mtime_ns
    except OSError:
        return []
    if mtime == _LAST_MTIME_NS:
        return []
    _LAST_MTIME_NS = mtime
    try:
        values = load_overlay(target)
    except CredentialFileError as exc:
        log.warning("credentials: keeping last good overlay (%s)", exc)
        return []
    changed = apply_overlay(values)
    if changed:
        log.info("credentials: applied %s", ", ".join(changed))
    return changed


def stop_watcher() -> None:
    global _WATCHER
    thread, _WATCHER = _WATCHER, None
    if thread is not None:
        _STOP.set()
        thread.join(timeout=1.0)
    _STOP.clear()


def persist(values: dict[str, str], path: Path | None = None) -> bool:
    """Merge values into the overlay atomically (0600, flock, tmp+replace)."""
    target = Path(path) if path is not None else overlay_path()
    unknown = [key for key in values if key not in SECRET_ENV]
    if unknown:
        raise CredentialFileError(f"not an overlay credential: {', '.join(unknown)}")
    if not target.parent.exists():
        log.warning("credentials: overlay directory %s does not exist", target.parent)
        return False

    lock_path = target.with_name(target.name + ".lock")
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        log.warning("credentials: cannot open lock %s (%s)", lock_path, exc)
        return False
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            existing = load_overlay(target)
        except CredentialFileError:
            existing = {}
        merged = {**existing, **values}
        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix=".credentials.", suffix=".tmp"
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(
                    {"schema_version": 1, "credentials": merged},
                    fh,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        _chown_like_config(target)
        return True
    except OSError as exc:
        log.warning("credentials: cannot write %s (%s)", target, exc)
        return False
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _chown_like_config(target: Path) -> None:
    """Best-effort: match config.json's owner so the host user can back it up."""
    ref = target.parent / "config.json"
    try:
        st = ref.stat()
    except OSError:
        return
    try:
        os.chown(target, st.st_uid, st.st_gid)
    except OSError:
        log.warning("credentials: could not chown %s (host backup may need root)", target)


# --- status -----------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_status(path: Path | None = None) -> dict:
    target = Path(path) if path is not None else status_path()
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("credentials: ignoring unreadable status %s (%s)", target, exc)
        return {}
    return data if isinstance(data, dict) else {}


def write_status(records: dict[str, dict], path: Path | None = None) -> None:
    """Merge group records into the status file (read-modify-write under flock)."""
    target = Path(path) if path is not None else status_path()
    if not target.parent.exists():
        log.warning("credentials: status directory %s does not exist", target.parent)
        return
    lock_path = target.with_name(target.name + ".lock")
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        log.warning("credentials: cannot open status lock %s (%s)", lock_path, exc)
        return
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        existing = read_status(target)
        credentials = dict(existing.get("credentials") or {})
        credentials.update(records)
        payload = {
            "schema_version": 1,
            "checked_at": now_iso(),
            "credentials": credentials,
        }
        _write_json_atomic(target, payload)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _write_json_atomic(target: Path, payload: dict) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".status.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    _chown_like_config(target)


def auth_for(group: str, path: Path | None = None, max_age_days: int = 10) -> dict:
    """Public, redacted auth state for ``list_sources``."""
    data = read_status(path)
    record = (data.get("credentials") or {}).get(group)
    if not isinstance(record, dict):
        return {"state": "unknown"}
    state = str(record.get("state") or "unknown")
    if state == "unknown":
        return {"state": "unknown"}
    checked_at = record.get("checked_at")
    if checked_at and _is_stale(str(checked_at), max_age_days):
        return {"state": "unknown"}
    return {
        "state": state,
        "checked_at": checked_at,
        "detail": str(record.get("detail") or ""),
    }


def _is_stale(checked_at: str, max_age_days: int) -> bool:
    try:
        parsed = datetime.fromisoformat(checked_at)
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - parsed
    return age.total_seconds() > max_age_days * 86400


def credential_fingerprint(names: tuple[str, ...]) -> str:
    raw = "\x00".join(f"{name}={os.environ.get(name, '')}" for name in sorted(names))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def drop_overlay_key(name: str, path: Path | None = None) -> bool:
    """Remove one key from the overlay (rotating keys must go through re-login)."""
    if name not in SECRET_ENV:
        raise CredentialFileError(f"not an overlay credential: {name}")
    target = Path(path) if path is not None else overlay_path()
    if not target.exists():
        return False
    lock_path = target.with_name(target.name + ".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        existing = load_overlay(target)
        if name not in existing:
            return False
        existing.pop(name)
        _write_json_atomic(target, {"schema_version": 1, "credentials": existing})
        return True
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
