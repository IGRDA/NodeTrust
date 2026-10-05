"""CONNECT proxy that reaches only explicitly configured model API hosts."""

from __future__ import annotations

import os
import re
import selectors
import socket
import socketserver
from http import HTTPStatus
from typing import cast
from urllib.parse import urlsplit

MAX_HEADER_BYTES = 16_384
BUFFER_BYTES = 65_536
_DNS_HOST = re.compile(
    r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z"
)
_INVALID_ALLOWLIST = "invalid model endpoint allowlist"


def _endpoint_host(endpoint: str) -> str:
    value = endpoint.strip()
    if not value:
        raise SystemExit(_INVALID_ALLOWLIST)
    if "://" not in value:
        host = value.rstrip(".").lower()
    else:
        try:
            parsed = urlsplit(value)
            scheme = parsed.scheme
            hostname = parsed.hostname
            username = parsed.username
            password = parsed.password
            port = parsed.port
            authority = parsed.netloc
            query = parsed.query
            fragment = parsed.fragment
        except Exception:
            raise SystemExit(_INVALID_ALLOWLIST) from None
        if (
            scheme != "https"
            or hostname is None
            or username is not None
            or password is not None
            or port not in (None, 443)
            or authority.endswith(":")
            or bool(query)
            or bool(fragment)
        ):
            raise SystemExit(_INVALID_ALLOWLIST)
        host = hostname.rstrip(".").lower()
    if _DNS_HOST.fullmatch(host) is None:
        raise SystemExit(_INVALID_ALLOWLIST)
    return host


def _allowlist() -> frozenset[str]:
    configured = os.environ.get("NODETRUST_MODEL_ENDPOINT_ALLOWLIST", "")
    endpoints = tuple(item for item in configured.split(",") if item.strip())
    if not endpoints:
        raise SystemExit("NODETRUST_MODEL_ENDPOINT_ALLOWLIST must not be empty")
    return frozenset(_endpoint_host(endpoint) for endpoint in endpoints)


ALLOWED_HOSTS = _allowlist()


def _response(status: HTTPStatus) -> bytes:
    reason = status.phrase.encode("ascii")
    return (
        b"HTTP/1.1 "
        + str(status.value).encode("ascii")
        + b" "
        + reason
        + b"\r\nConnection: close\r\n\r\n"
    )


class RestrictedConnectHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(5)
        request = bytearray()
        while b"\r\n\r\n" not in request and len(request) < MAX_HEADER_BYTES:
            chunk = self.request.recv(min(4096, MAX_HEADER_BYTES - len(request)))
            if not chunk:
                return
            request.extend(chunk)

        first_line = bytes(request).partition(b"\r\n")[0]
        if first_line == b"GET /health HTTP/1.1":
            self.request.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
            )
            return

        parts = first_line.split(b" ")
        if len(parts) != 3 or parts[0] != b"CONNECT":
            self.request.sendall(_response(HTTPStatus.METHOD_NOT_ALLOWED))
            return
        try:
            authority = parts[1].decode("ascii")
            host, separator, raw_port = authority.rpartition(":")
            port = int(raw_port) if separator else 443
        except (UnicodeDecodeError, ValueError):
            self.request.sendall(_response(HTTPStatus.BAD_REQUEST))
            return

        host = host.rstrip(".").lower()
        if host not in ALLOWED_HOSTS or port != 443:
            self.request.sendall(_response(HTTPStatus.FORBIDDEN))
            return

        try:
            upstream = socket.create_connection((host, port), timeout=10)
        except OSError:
            self.request.sendall(_response(HTTPStatus.BAD_GATEWAY))
            return

        with upstream:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self.request.setblocking(False)
            upstream.setblocking(False)
            selector = selectors.DefaultSelector()
            selector.register(self.request, selectors.EVENT_READ, upstream)
            selector.register(upstream, selectors.EVENT_READ, self.request)
            while True:
                events = selector.select(timeout=30)
                if not events:
                    return
                for key, _ in events:
                    source = cast(socket.socket, key.fileobj)
                    destination = cast(socket.socket, key.data)
                    try:
                        data = source.recv(BUFFER_BYTES)
                    except OSError:
                        return
                    if not data:
                        return
                    try:
                        destination.sendall(data)
                    except OSError:
                        return


class ThreadingProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    with ThreadingProxy(("0.0.0.0", 8080), RestrictedConnectHandler) as server:
        server.serve_forever(poll_interval=0.25)


if __name__ == "__main__":
    main()
