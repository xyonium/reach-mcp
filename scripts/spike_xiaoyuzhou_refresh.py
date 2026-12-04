#!/usr/bin/env python3
"""One-off: verify the Xiaoyuzhou refresh endpoint and print rotated tokens.

Reads the refresh token from stdin (never argv/env, so it does not show up in
`ps`), POSTs to app_auth_tokens.refresh, and prints a JSON object with the new
access/refresh tokens to stdout. Status/header names go to stderr; tokens are
never logged.

Usage:
    python3 spike_xiaoyuzhou_refresh.py < /path/to/refresh_token
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

API = "https://api.xiaoyuzhoufm.com/app_auth_tokens.refresh"
UA = "Xiaoyuzhou/2.57.1 (build:1576; iOS 17.4.1)"


def main() -> int:
    token = sys.stdin.read().strip()
    if not token:
        print("no refresh token on stdin", file=sys.stderr)
        return 2
    req = urllib.request.Request(
        API,
        method="POST",
        data=b"",
        headers={
            "Host": "api.xiaoyuzhoufm.com",
            "User-Agent": UA,
            "Accept": "*/*",
            "x-jike-refresh-token": token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            headers = resp.headers
            resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()[:300]
        print(f"status={exc.code} body={body!r}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"request failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    access = headers.get("x-jike-access-token", "")
    refresh = headers.get("x-jike-refresh-token", "")
    print(
        f"status={status} access_len={len(access)} refresh_len={len(refresh)}",
        file=sys.stderr,
    )
    print("headers=" + ",".join(sorted(k.lower() for k in headers.keys())), file=sys.stderr)
    if not access or not refresh:
        print("missing rotated token headers; refusing to print JSON", file=sys.stderr)
        return 1
    print(json.dumps({"access_token": access, "refresh_token": refresh}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
