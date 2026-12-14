"""Allowlisting HTTPS egress proxy for eval sandboxes (stdlib only).

Accepts only `CONNECT host:443` for hosts in ALLOWED_HOSTS and answers 403 to
everything else, so an agent container on the internal network can reach the
model API and nothing more. If UPSTREAM_PROXY is set (`http://host:port`), the
tunnel is chained through it for hosts whose own egress goes via a proxy.
"""

from __future__ import annotations

import asyncio
import os
import sys
from urllib.parse import urlsplit

ALLOWED = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}
UPSTREAM = os.environ.get("UPSTREAM_PROXY", "").strip()
PORT = int(os.environ.get("PORT", "3128"))
MAX_HEADER_BYTES = 16 * 1024


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def is_allowed(host: str, port: int) -> bool:
    return port == 443 and host.lower().rstrip(".") in ALLOWED


async def read_head(reader: asyncio.StreamReader) -> bytes:
    return await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)


async def open_tunnel(host: str, port: int):
    if not UPSTREAM:
        return await asyncio.open_connection(host, port)
    upstream = urlsplit(UPSTREAM)
    reader, writer = await asyncio.open_connection(upstream.hostname, upstream.port or 3128)
    writer.write(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
    await writer.drain()
    head = await read_head(reader)
    if b" 200 " not in head.split(b"\r\n", 1)[0]:
        writer.close()
        raise ConnectionError(f"upstream refused tunnel to {host}")
    return reader, writer


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()


async def handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    try:
        head = await read_head(client_reader)
        if len(head) > MAX_HEADER_BYTES:
            raise ValueError("header too large")
        method, target, *_ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        host, _, port_text = target.rpartition(":")
        port = int(port_text) if port_text.isdigit() else 0
        if method != "CONNECT" or not is_allowed(host, port):
            log(f"DENY {method} {target}")
            client_writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return
        up_reader, up_writer = await open_tunnel(host, port)
        log(f"ALLOW {target}")
        client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await client_writer.drain()
        await asyncio.gather(pipe(client_reader, up_writer), pipe(up_reader, client_writer))
    except Exception as exc:  # noqa: BLE001 - a broken client must not stop the proxy
        log(f"ERROR {exc!r}")
        client_writer.close()


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", PORT)
    log(f"egress proxy listening on {PORT}; allowed: {sorted(ALLOWED)}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
