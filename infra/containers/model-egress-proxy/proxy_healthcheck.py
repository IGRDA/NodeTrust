"""Readiness probe for the local restricted model egress proxy."""

from __future__ import annotations

from http.client import HTTPConnection

connection = HTTPConnection("127.0.0.1", 8080, timeout=2)
connection.request("GET", "/health")
response = connection.getresponse()
response.read()
if response.status != 200:
    raise SystemExit(1)
