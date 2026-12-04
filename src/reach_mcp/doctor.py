"""`reach-mcp doctor` — one cheap credential health sweep per day."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from reach_mcp.credential_probes import PROBES, ProbeResult
from reach_mcp.credentials import (
    REGISTRY,
    credential_fingerprint,
    install_overlay,
    now_iso,
    read_status,
    status_path,
    write_status,
)

FAIL_STATES = {"expired", "blocked"}


class DoctorError(Exception):
    """The doctor cannot run (bad config path/server, unknown group)."""


def load_mcpo_env(config_path: str | Path, server: str = "reach") -> dict[str, str]:
    path = Path(config_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DoctorError(f"cannot read mcpo config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise DoctorError(f"mcpo config {path} is not a JSON object")
    servers = data.get("mcpServers", data)
    block = servers.get(server) if isinstance(servers, dict) else None
    if not isinstance(block, dict):
        raise DoctorError(f"server {server!r} not found in {path}")
    env = block.get("env") or {}
    if not isinstance(env, dict):
        raise DoctorError(f"server {server!r} has no env object")
    return {str(k): str(v) for k, v in env.items() if isinstance(v, (str, int, float, bool))}


def _is_future(value: object) -> bool:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed > datetime.now(timezone.utc)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reach-mcp doctor")
    parser.add_argument("--mcpo-config", help="mcpo config.json to read the server env from")
    parser.add_argument("--mcpo-server", default="reach", help="server key in the mcpo config")
    parser.add_argument("--json", dest="json_path", help="status file path override")
    parser.add_argument("--only", action="append", metavar="GROUP", help="probe one group (repeatable)")
    parser.add_argument("--no-probe", action="store_true", help="report cached status only")
    parser.add_argument("--force", action="store_true", help="ignore next_probe_after")
    parser.add_argument("--quiet", action="store_true", help="only print failing groups")
    return parser


async def _run_doctor(argv: list[str] | None) -> int:
    args = _build_parser().parse_args(argv)

    if args.mcpo_config:
        try:
            os.environ.update(load_mcpo_env(args.mcpo_config, args.mcpo_server))
        except DoctorError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    install_overlay(watch=False)

    groups = args.only or list(REGISTRY)
    unknown = [g for g in groups if g not in REGISTRY]
    if unknown:
        print(f"error: unknown credential group(s): {', '.join(unknown)}", file=sys.stderr)
        return 1

    status_file = Path(args.json_path) if args.json_path else status_path()
    existing = read_status(status_file).get("credentials", {})
    records: dict[str, dict] = {}

    for group in groups:
        spec = REGISTRY[group]
        previous = existing.get(group) if isinstance(existing.get(group), dict) else {}
        if spec.probe_gate and not any(
            os.environ.get(name, "").strip() for name in spec.probe_gate
        ):
            records[group] = {
                "state": "missing",
                "checked_at": now_iso(),
                "detail": "not configured",
            }
            continue
        if spec.probe is None:
            records[group] = {
                "state": "unknown",
                "checked_at": now_iso(),
                "detail": "manual tier; not probed",
            }
            continue
        if args.no_probe:
            records[group] = previous or {"state": "unknown", "detail": "no probe"}
            continue

        fingerprint = credential_fingerprint(spec.probe_gate or spec.env)
        if (
            not args.force
            and not spec.probe_always
            and previous.get("state") in FAIL_STATES
            and previous.get("fingerprint") == fingerprint
            and _is_future(previous.get("next_probe_after"))
        ):
            records[group] = dict(previous)
            continue

        probe = PROBES.get(spec.probe)
        if probe is None:
            records[group] = {
                "state": "unknown",
                "checked_at": now_iso(),
                "detail": f"no probe registered for {spec.probe}",
            }
            continue
        try:
            result = probe()
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=30)
        except Exception as exc:  # noqa: BLE001 - a probe failure is a status row
            result = ProbeResult("error", f"{type(exc).__name__}: {exc}")

        record = {
            "state": result.state,
            "checked_at": now_iso(),
            "detail": result.detail,
            "fingerprint": fingerprint,
        }
        if result.http_status is not None:
            record["http_status"] = result.http_status
        if result.error_code:
            record["error_code"] = result.error_code
        if result.state == "ok":
            record["last_ok_at"] = record["checked_at"]
        elif previous.get("last_ok_at"):
            record["last_ok_at"] = previous["last_ok_at"]
        if result.state in FAIL_STATES:
            record["next_probe_after"] = (
                datetime.now(timezone.utc) + timedelta(days=7)
            ).isoformat()
        elif result.state == "error":
            record["next_probe_after"] = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).isoformat()
        records[group] = record

    write_status(records, path=status_file)

    for group in groups:
        record = records[group]
        state = str(record.get("state", "unknown"))
        if args.quiet and state not in FAIL_STATES | {"error"}:
            continue
        print(f"{group:<12} {state:<8} {record.get('detail', '')}")

    return 2 if any(r.get("state") in FAIL_STATES for r in records.values()) else 0


def run_doctor(argv: list[str] | None = None) -> int:
    return asyncio.run(_run_doctor(argv))


def doctor_main(argv: list[str]) -> int:
    return run_doctor(argv)
