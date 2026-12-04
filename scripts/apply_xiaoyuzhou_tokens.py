#!/usr/bin/env python3
"""One-off: write rotated Xiaoyuzhou tokens into mcpo's config.json.

Reads {"access_token": "...", "refresh_token": "..."} from stdin, updates only
the two env keys of the `reach` server, backs up the config, writes atomically
with 0600, and prints lengths (never values).

Usage:
    python3 apply_xiaoyuzhou_tokens.py --config /mnt/docker/mcpserver/config.json \
        < /tmp/xiaoyuzhou-spike.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--server", default="reach")
    args = parser.parse_args()

    payload = json.load(sys.stdin)
    access = str(payload.get("access_token") or "")
    refresh = str(payload.get("refresh_token") or "")
    if not access or not refresh:
        print("stdin JSON is missing access_token/refresh_token", file=sys.stderr)
        return 2

    path = Path(args.config)
    data = json.loads(path.read_text(encoding="utf-8"))
    servers = data.get("mcpServers", data)
    block = servers.get(args.server)
    if not isinstance(block, dict):
        print(f"server {args.server!r} not found in {path}", file=sys.stderr)
        return 2
    env = block.setdefault("env", {})
    env["XIAOYUZHOU_ACCESS_TOKEN"] = access
    env["XIAOYUZHOU_REFRESH_TOKEN"] = refresh

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(path.name + f".bak-xiaoyuzhou-{stamp}")
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)

    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    print(f"updated {args.server} tokens: access_len={len(access)} refresh_len={len(refresh)}")
    print(f"backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
