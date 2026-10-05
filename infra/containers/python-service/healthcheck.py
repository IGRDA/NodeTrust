"""Probe a service through its private loopback readiness endpoint."""

from __future__ import annotations

import argparse
from http.client import HTTPConnection


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--path", default="/readyz")
    args = parser.parse_args()

    connection = HTTPConnection("127.0.0.1", args.port, timeout=2)
    connection.request("GET", args.path)
    response = connection.getresponse()
    response.read()
    if response.status != 200:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
