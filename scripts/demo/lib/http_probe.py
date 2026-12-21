#!/usr/bin/env python3
"""Tiny HTTP probe that replaces curl in the scripts and the container health checks.

    http_probe.py URL [-H "Name: value"]... [--data JSON] [--any] [--insecure] [--timeout S]

Sends GET (POST when --data is given). Exit 0 and print the status code when the server
answered with 2xx; with --any every HTTP answer counts (a 401 still proves the server is up).
Exit 1 when it did not answer or the status was not accepted.
"""
import argparse
import ssl
import sys
import urllib.error
import urllib.request


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url")
    ap.add_argument("-H", "--header", action="append", default=[])
    ap.add_argument("--data")
    ap.add_argument("--any", action="store_true", help="any HTTP status counts as success")
    ap.add_argument("--insecure", action="store_true", help="do not verify the TLS certificate")
    ap.add_argument("--timeout", type=float, default=3.0)
    args = ap.parse_args(argv)

    req = urllib.request.Request(
        args.url,
        data=args.data.encode() if args.data is not None else None,
        method="POST" if args.data is not None else "GET",
    )
    for h in args.header:
        name, _, value = h.partition(":")
        req.add_header(name.strip(), value.strip())
    ctx = ssl._create_unverified_context() if args.insecure else None
    try:
        with urllib.request.urlopen(req, timeout=args.timeout, context=ctx) as resp:
            status = resp.status
    except urllib.error.HTTPError as e:
        status = e.code
    except (urllib.error.URLError, OSError, ValueError):
        return 1
    print(status)
    return 0 if args.any or 200 <= status < 300 else 1


if __name__ == "__main__":
    sys.exit(main())
