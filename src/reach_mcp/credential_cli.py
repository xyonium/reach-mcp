"""`reach-mcp credential` — write session secrets into the hot-reload overlay."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from pathlib import Path

from reach_mcp.credentials import (
    REGISTRY,
    CredentialFileError,
    CredentialSpec,
    auth_for,
    drop_overlay_key,
    is_secret_env,
    persist,
    read_status,
    write_status,
)

log = logging.getLogger(__name__)


class CredentialError(Exception):
    """Bad credential name/value, or an overlay that could not be written."""


def _spec_for_env(name: str) -> CredentialSpec | None:
    for spec in REGISTRY.values():
        if name in spec.env:
            return spec
    return None


def _fingerprint(spec: CredentialSpec, name: str, value: str) -> str:
    current = {env: os.environ.get(env, "") for env in spec.env}
    current[name] = value
    raw = "\x00".join(f"{env}={current[env]}" for env in sorted(spec.env))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def set_credential(name: str, value: str, path: Path | None = None) -> None:
    value = (value or "").strip()
    if not is_secret_env(name):
        raise CredentialError(
            f"{name} is not an overlay secret; use the file/companion path documented "
            "in docs/CREDENTIALS.md"
        )
    if not value:
        raise CredentialError(f"{name} is empty")
    if "\x00" in value:
        raise CredentialError(f"{name} contains a NUL byte")
    spec = _spec_for_env(name)
    if spec is None:
        raise CredentialError(f"{name} has no credential group")
    if not persist({name: value}, path=path):
        raise CredentialError(f"could not write the credentials overlay for {name}")

    existing = read_status().get("credentials", {}).get(spec.group, {})
    record = dict(existing) if isinstance(existing, dict) else {}
    record.update(
        {
            "state": "unknown",
            "checked_at": None,
            "detail": "credential updated; awaiting probe",
            "fingerprint": _fingerprint(spec, name, value),
        }
    )
    record.pop("next_probe_after", None)
    write_status({spec.group: record})
    print(f"updated {name} (len={len(value)}); effective within 5s")


def remove_credential(name: str, path: Path | None = None) -> None:
    spec = _spec_for_env(name)
    if not is_secret_env(name) or spec is None:
        raise CredentialError(f"{name} is not an overlay secret")
    if spec.rotates:
        raise CredentialError(
            f"{name} belongs to rotating group {spec.group}: removing it would leave "
            "no usable token. Re-login and set a new value instead."
        )
    if not drop_overlay_key(name, path=path):
        print(f"{name} was not present in the overlay")
        return
    existing = read_status().get("credentials", {}).get(spec.group, {})
    record = dict(existing) if isinstance(existing, dict) else {}
    record.update(
        {
            "state": "unknown",
            "checked_at": None,
            "detail": "credential removed; using config baseline",
        }
    )
    record.pop("fingerprint", None)
    record.pop("next_probe_after", None)
    write_status({spec.group: record})
    print(f"removed {name}; running reach falls back to config within 5s")


def list_credentials() -> list[dict]:
    rows = []
    for group in sorted(REGISTRY):
        spec = REGISTRY[group]
        auth = auth_for(group)
        rows.append(
            {
                "group": group,
                "env": list(spec.env),
                "tier": spec.tier,
                "rotates": spec.rotates,
                "state": auth.get("state", "unknown"),
                "checked_at": auth.get("checked_at"),
                "detail": auth.get("detail", ""),
            }
        )
    return rows


def credential_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="reach-mcp credential")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="show credential groups and last probe state")
    set_p = sub.add_parser("set", help="write a secret to the hot-reload overlay (stdin)")
    set_p.add_argument("name")
    rem_p = sub.add_parser("remove", help="remove a non-rotating secret")
    rem_p.add_argument("name")
    args = parser.parse_args(argv)

    try:
        if args.action == "list":
            print(json.dumps(list_credentials(), ensure_ascii=False, indent=2))
        elif args.action == "set":
            set_credential(args.name, sys.stdin.read())
        elif args.action == "remove":
            remove_credential(args.name)
    except (CredentialError, CredentialFileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
