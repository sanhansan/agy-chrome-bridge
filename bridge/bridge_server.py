#!/usr/bin/env python3
"""
Antigravity Chrome Bridge — Local HTTP + WebSocket Bridge Server (Zero Dependencies).

Listens strictly on 127.0.0.1:<port> and bridges local CLI/HTTP commands from
Antigravity to the Chrome MV3 extension over WebSocket (RFC 6455).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import secrets
import signal
import struct
import sys
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "bridge_config.json"
EXT_DEFAULT_CONFIG_PATH = PROJECT_ROOT / "extension" / "default_config.json"


def load_or_create_config(
    config_path: Path = DEFAULT_CONFIG_PATH,
    host: Optional[str] = None,
    port: Optional[int] = None,
    sync_extension_config: bool = True,
) -> Dict[str, Any]:
    if config_path.exists():
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        cfg = {
            "host": "127.0.0.1",
            "port": 19222,
            "token": secrets.token_hex(24),
        }
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    changed = False
    if host and cfg.get("host") != host:
        cfg["host"] = host
        changed = True
    if port and cfg.get("port") != port:
        cfg["port"] = port
        changed = True
    if not cfg.get("token"):
        cfg["token"] = secrets.token_hex(24)
        changed = True

    if changed:
        config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    if sync_extension_config and EXT_DEFAULT_CONFIG_PATH.parent.exists():
        ext_cfg = {"host": cfg["host"], "port": cfg["port"], "token": cfg["token"]}
        EXT_DEFAULT_CONFIG_PATH.write_text(json.dumps(ext_cfg, indent=2), encoding="utf-8")

    return cfg


def build_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 WebSocket frame."""
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))  # FIN=1 + opcode
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


async def read_ws_frame(reader: asyncio.StreamReader) -> Tuple[int, bytes]:
    """Read a single RFC 6455 WebSocket frame (handles fragmentation)."""
    fragments = bytearray()
    final_opcode: Optional[int] = None

    while True:
        first_two = await reader.readexactly(2)
        b1, b2 = first_two[0], first_two[1]
        fin = (b1 & 0x80) != 0
        opcode = b1 & 0x0F
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F

        if length == 126:
            length = struct.unpack("!H", await reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await reader.readexactly(8))[0]

        mask_key = await reader.readexactly(4) if masked else b""
        data = await reader.readexactly(length) if length > 0 else b""

        if masked and data:
            unmasked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
        else:
            unmasked = data

        # Control frames (close=0x8, ping=0x9, pong=0xA) are never fragmented
        if opcode >= 0x8:
            return opcode, unmasked

        if final_opcode is None:
            final_opcode = opcode
        fragments.extend(unmasked)
        if fin:
            return final_opcode, bytes(fragments)


class BridgeServer:
    def __init__(self, host: str, port: int, token: str):
        self.host = host
        self.port = port
        self.token = token
        self.ws_writer: Optional[asyncio.StreamWriter] = None
        self.ws_lock = asyncio.Lock()
        self.extension_info: Dict[str, Any] = {}
        self.connected_at: Optional[float] = None
        self.last_heartbeat: Optional[float] = None
        self.pending: Dict[str, asyncio.Future] = {}
        self.server: Optional[asyncio.AbstractServer] = None
        self.shutdown_event = asyncio.Event()

    async def start(self) -> None:
        self.server = await asyncio.start_server(
            self._handle_client,
            host=self.host,
            port=self.port,
            limit=32 * 1024 * 1024,  # 32 MiB buffer for large screenshots/DOMs
        )
        addr = self.server.sockets[0].getsockname()
        print(f"[agy-chrome-bridge] Listening on http://{addr[0]}:{addr[1]} (ws://.../ws)", flush=True)

    async def stop(self) -> None:
        if self.ws_writer and not self.ws_writer.is_closing():
            try:
                self.ws_writer.write(build_ws_frame(b"", opcode=0x8))
                await self.ws_writer.drain()
                self.ws_writer.close()
            except Exception:
                pass
        for fut in list(self.pending.values()):
            if not fut.done():
                fut.set_exception(ConnectionError("Bridge server shutting down"))
        self.pending.clear()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    def _check_token(self, headers: Dict[str, str], query: Dict[str, list[str]]) -> bool:
        auth = headers.get("authorization", "")
        if auth.startswith("Bearer ") and secrets.compare_digest(auth[7:].strip(), self.token):
            return True
        q_tokens = query.get("token", [])
        if q_tokens and secrets.compare_digest(q_tokens[0], self.token):
            return True
        return False

    async def _send_http_json(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        reason: str,
        payload: Dict[str, Any],
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        resp = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        ).encode("ascii") + body
        writer.write(resp)
        await writer.drain()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
        except Exception:
            writer.close()
            return

        try:
            lines = raw_head.decode("iso-8859-1").split("\r\n")
            request_line = lines[0].split(" ")
            if len(request_line) < 2:
                await self._send_http_json(writer, 400, "Bad Request", {"ok": False, "error": "Malformed request"})
                writer.close()
                return

            method, raw_target = request_line[0].upper(), request_line[1]
            parsed = urllib.parse.urlsplit(raw_target)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            headers: Dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            # WebSocket endpoint for Chrome extension
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self._handle_ws(reader, writer, headers, query)
                return

            # Auth check for all REST API endpoints
            if not self._check_token(headers, query):
                await self._send_http_json(writer, 401, "Unauthorized", {"ok": False, "error": "Invalid or missing token"})
                writer.close()
                return

            content_length = int(headers.get("content-length", "0") or "0")
            body_bytes = await reader.readexactly(content_length) if content_length > 0 else b""

            if method == "GET" and path == "/api/status":
                await self._send_http_json(
                    writer,
                    200,
                    "OK",
                    {
                        "ok": True,
                        "connected": self.ws_writer is not None and not self.ws_writer.is_closing(),
                        "connected_at": self.connected_at,
                        "last_heartbeat": self.last_heartbeat,
                        "extension_info": self.extension_info,
                        "pending_requests": len(self.pending),
                        "host": self.host,
                        "port": self.port,
                    },
                )
            elif method == "POST" and path == "/api/command":
                try:
                    req = json.loads(body_bytes.decode("utf-8") or "{}")
                except json.JSONDecodeError as e:
                    await self._send_http_json(writer, 400, "Bad Request", {"ok": False, "error": f"Invalid JSON: {e}"})
                    writer.close()
                    return

                action = req.get("action")
                params = req.get("params") or {}
                timeout = float(req.get("timeout", 30))
                if not action:
                    await self._send_http_json(writer, 400, "Bad Request", {"ok": False, "error": "Missing 'action'"})
                    writer.close()
                    return

                result = await self.dispatch_command(action, params, timeout)
                status = 200 if result.get("ok") else 502
                await self._send_http_json(writer, status, "OK" if status == 200 else "Bad Gateway", result)
            elif method == "POST" and path == "/api/shutdown":
                await self._send_http_json(writer, 200, "OK", {"ok": True, "message": "Shutting down"})
                self.shutdown_event.set()
            else:
                await self._send_http_json(writer, 404, "Not Found", {"ok": False, "error": f"Unknown route: {method} {path}"})
        except Exception as exc:
            try:
                await self._send_http_json(writer, 500, "Internal Server Error", {"ok": False, "error": str(exc)})
            except Exception:
                pass
        finally:
            if writer is not self.ws_writer and not writer.is_closing():
                writer.close()

    async def _handle_ws(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: Dict[str, str],
        query: Dict[str, list[str]],
    ) -> None:
        # Strict Origin check: prevent arbitrary web pages from connecting to local bridge
        origin = headers.get("origin", "")
        if not origin.startswith("chrome-extension://"):
            await self._send_http_json(
                writer,
                403,
                "Forbidden",
                {"ok": False, "error": "WebSocket Origin must be chrome-extension://"},
            )
            writer.close()
            return

        if not self._check_token(headers, query):
            await self._send_http_json(writer, 401, "Unauthorized", {"ok": False, "error": "Invalid token"})
            writer.close()
            return

        ws_key = headers.get("sec-websocket-key", "")
        if not ws_key:
            await self._send_http_json(writer, 400, "Bad Request", {"ok": False, "error": "Missing Sec-WebSocket-Key"})
            writer.close()
            return

        accept = base64.b64encode(hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n"
            "\r\n"
        ).encode("ascii")
        writer.write(handshake)
        await writer.drain()

        # Replace any previous stale extension connection
        old_writer = self.ws_writer
        self.ws_writer = writer
        self.connected_at = time.time()
        self.last_heartbeat = self.connected_at
        if old_writer and old_writer is not writer and not old_writer.is_closing():
            try:
                old_writer.close()
            except Exception:
                pass

        print(f"[agy-chrome-bridge] Extension connected from {origin}", flush=True)

        try:
            while True:
                opcode, payload = await read_ws_frame(reader)
                if opcode == 0x8:  # Close
                    break
                elif opcode == 0x9:  # Ping
                    async with self.ws_lock:
                        writer.write(build_ws_frame(payload, opcode=0xA))
                        await writer.drain()
                    self.last_heartbeat = time.time()
                elif opcode == 0xA:  # Pong
                    self.last_heartbeat = time.time()
                elif opcode == 0x1:  # Text JSON
                    self.last_heartbeat = time.time()
                    await self._handle_ws_message(payload.decode("utf-8", errors="replace"), writer)
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            print(f"[agy-chrome-bridge] WS error: {exc}", flush=True)
        finally:
            if self.ws_writer is writer:
                self.ws_writer = None
                self.connected_at = None
                for req_id, fut in list(self.pending.items()):
                    if not fut.done():
                        fut.set_result({"ok": False, "error": "Chrome extension disconnected"})
                self.pending.clear()
                print("[agy-chrome-bridge] Extension disconnected", flush=True)
            if not writer.is_closing():
                writer.close()

    async def _handle_ws_message(self, text: str, writer: asyncio.StreamWriter) -> None:
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            return

        msg_type = msg.get("type")
        if msg_type == "hello":
            self.extension_info = msg.get("info") or {}
            async with self.ws_lock:
                writer.write(build_ws_frame(json.dumps({"type": "hello_ack", "ts": time.time()}).encode("utf-8")))
                await writer.drain()
        elif msg_type == "ping":
            async with self.ws_lock:
                writer.write(build_ws_frame(json.dumps({"type": "pong", "ts": time.time()}).encode("utf-8")))
                await writer.drain()
        elif msg_type == "response":
            req_id = msg.get("id")
            fut = self.pending.pop(req_id, None)
            if fut and not fut.done():
                fut.set_result(
                    {
                        "ok": bool(msg.get("ok")),
                        "data": msg.get("data"),
                        "error": msg.get("error"),
                    }
                )

    async def dispatch_command(self, action: str, params: Dict[str, Any], timeout: float = 30.0) -> Dict[str, Any]:
        if self.ws_writer is None or self.ws_writer.is_closing():
            return {
                "ok": False,
                "error": "Chrome extension is not connected. Please ensure the extension is loaded and enabled in Chrome.",
            }

        req_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending[req_id] = fut

        frame = build_ws_frame(
            json.dumps(
                {"type": "command", "id": req_id, "action": action, "params": params},
                ensure_ascii=False,
            ).encode("utf-8")
        )

        try:
            async with self.ws_lock:
                self.ws_writer.write(frame)
                await self.ws_writer.drain()
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self.pending.pop(req_id, None)
            return {"ok": False, "error": f"Command '{action}' timed out after {timeout}s"}
        except Exception as exc:
            self.pending.pop(req_id, None)
            return {"ok": False, "error": str(exc)}


async def run_server(host: str, port: int, token: str) -> None:
    bridge = BridgeServer(host, port, token)
    await bridge.start()

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, bridge.shutdown_event.set)
            except NotImplementedError:
                pass

    try:
        await bridge.shutdown_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        await bridge.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Chrome Bridge local server")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to bridge_config.json")
    parser.add_argument("--host", default=None, help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default 19222)")
    args = parser.parse_args()

    cfg = load_or_create_config(args.config, host=args.host, port=args.port, sync_extension_config=True)
    if cfg["host"] not in ("127.0.0.1", "localhost", "::1"):
        print("[agy-chrome-bridge] Refusing to bind to non-loopback address for security.", file=sys.stderr)
        sys.exit(2)

    try:
        asyncio.run(run_server(cfg["host"], int(cfg["port"]), cfg["token"]))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
