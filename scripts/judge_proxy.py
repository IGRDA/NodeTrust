"""Restricted CONNECT proxy for the sandboxed workbench committer's judge.

The committer's sandbox (infra/sandbox/workbench-committer.sb) denies all network access except
PostgreSQL and this proxy. The judge is the logged-in Claude Code CLI, so the subscription is
reused unchanged; this proxy only decides where that CLI may connect: TLS tunnels to the frozen
judge provider's endpoint, nothing else. It never sees request content (TLS is end to end) and
logs only host decisions.

    python scripts/judge_proxy.py [--port 18089] [--allow api.anthropic.com:443]
"""

from __future__ import annotations

import argparse
import asyncio
import logging

log = logging.getLogger("judge-proxy")


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def _handle(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, allowed: frozenset[str]
) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
        writer.close()
        return
    method, target, *_ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
    if method == "GET" and target == "/health":
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
        await writer.drain()
        writer.close()
        return
    if method != "CONNECT" or target.casefold() not in allowed:
        log.warning("refused %s %s", method, target)
        writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        return
    host, _, port = target.rpartition(":")
    try:
        upstream_reader, upstream_writer = await asyncio.wait_for(
            asyncio.open_connection(host, int(port)), timeout=15
        )
    except (OSError, TimeoutError):
        log.warning("upstream unavailable %s", target)
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        return
    log.info("tunnel %s", target)
    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    await writer.drain()
    await asyncio.gather(_pipe(reader, upstream_writer), _pipe(upstream_reader, writer))


async def _serve(port: int, allowed: frozenset[str]) -> None:
    server = await asyncio.start_server(
        lambda r, w: _handle(r, w, allowed), host="127.0.0.1", port=port
    )
    log.info("listening on 127.0.0.1:%d, allowing %s", port, ", ".join(sorted(allowed)))
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=18089)
    parser.add_argument("--allow", action="append", default=[], metavar="HOST:PORT")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    allowed = frozenset(item.casefold() for item in args.allow or ["api.anthropic.com:443"])
    asyncio.run(_serve(args.port, allowed))


if __name__ == "__main__":
    main()
