#!/usr/bin/env python3
"""Automated protocol & security verification for Antigravity Chrome Bridge."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))

import bridge_server  # noqa: E402


def build_masked_client_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    mask_key = b"\x12\x34\x56\x78"
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask_key)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


async def ws_connect_raw(host: str, port: int, token: str, origin: str):
    reader, writer = await asyncio.open_connection(host, port)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET /ws?token={token} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Origin: {origin}\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"\r\n"
    ).encode("ascii")
    writer.write(req)
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    return reader, writer, head.decode("iso-8859-1"), key


class BridgeProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.token = "test-secret-token-12345"
        self.bridge = bridge_server.BridgeServer("127.0.0.1", 0, self.token)
        await self.bridge.start()
        self.port = self.bridge.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        await self.bridge.stop()

    async def test_http_auth_and_origin_enforcement(self):
        # 1. HTTP without token -> 401
        def fetch_status(token_hdr=None):
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/status")
            if token_hdr:
                req.add_header("Authorization", token_hdr)
            return urllib.request.urlopen(req, timeout=5)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            await asyncio.to_thread(fetch_status)
        self.assertEqual(ctx.exception.code, 401)

        # 2. HTTP with valid token -> 200 & connected=False
        resp = await asyncio.to_thread(fetch_status, f"Bearer {self.token}")
        data = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertFalse(data["connected"])

        # 3. WS with malicious web origin -> 403
        _, w_evil, head_evil, _ = await ws_connect_raw(
            "127.0.0.1", self.port, self.token, "https://evil.example.com"
        )
        self.assertIn("403 Forbidden", head_evil)
        w_evil.close()

        # 4. WS with wrong token -> 401
        _, w_bad, head_bad, _ = await ws_connect_raw(
            "127.0.0.1", self.port, "wrong-token", "chrome-extension://abcdefghijklmnop"
        )
        self.assertIn("401 Unauthorized", head_bad)
        w_bad.close()

    async def test_ws_command_roundtrip_and_large_payload(self):
        reader, writer, head, key = await ws_connect_raw(
            "127.0.0.1", self.port, self.token, "chrome-extension://abcdefghijklmnop"
        )
        self.assertIn("101 Switching Protocols", head)
        expected_accept = base64.b64encode(
            hashlib.sha1((key + bridge_server.WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        self.assertIn(expected_accept, head)

        # Send hello
        hello = json.dumps({"type": "hello", "info": {"name": "mock-ext"}}).encode("utf-8")
        writer.write(build_masked_client_frame(hello))
        await writer.drain()
        op, ack_bytes = await bridge_server.read_ws_frame(reader)
        self.assertEqual(op, 0x1)
        self.assertEqual(json.loads(ack_bytes.decode("utf-8"))["type"], "hello_ack")

        # Background mock extension responder handling both UTF-8 and >70KB screenshot payload
        large_b64 = base64.b64encode(b"\x89PNG" + b"A" * 70000).decode("ascii")

        async def mock_ext_loop():
            for _ in range(2):
                opcode, payload = await bridge_server.read_ws_frame(reader)
                self.assertEqual(opcode, 0x1)
                msg = json.loads(payload.decode("utf-8"))
                if msg["action"] == "list_tabs":
                    reply = {
                        "type": "response",
                        "id": msg["id"],
                        "ok": True,
                        "data": {"tabs": [{"id": 7, "title": "测试中文标签页", "active": False}]},
                    }
                else:
                    reply = {
                        "type": "response",
                        "id": msg["id"],
                        "ok": True,
                        "data": {"base64": large_b64},
                    }
                writer.write(build_masked_client_frame(json.dumps(reply).encode("utf-8")))
                await writer.drain()

        ext_task = asyncio.create_task(mock_ext_loop())

        # Invoke CLI end-to-end against live bridge!
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "bridge_config.json"
            cfg_path.write_text(
                json.dumps({"host": "127.0.0.1", "port": self.port, "token": self.token}),
                encoding="utf-8",
            )
            shot_path = Path(tmp) / "shot.png"

            proc1 = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, str(ROOT / "bridge" / "agy_chrome.py"), "--config", str(cfg_path), "tabs"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            tabs_res = json.loads(proc1.stdout)
            self.assertTrue(tabs_res["ok"])
            self.assertEqual(tabs_res["data"]["tabs"][0]["title"], "测试中文标签页")

            proc2 = await asyncio.to_thread(
                subprocess.run,
                [
                    sys.executable,
                    str(ROOT / "bridge" / "agy_chrome.py"),
                    "--config",
                    str(cfg_path),
                    "screenshot",
                    "--tab",
                    "7",
                    "--out",
                    str(shot_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            shot_res = json.loads(proc2.stdout)
            self.assertTrue(shot_res["ok"])
            self.assertTrue(shot_path.exists())
            self.assertEqual(shot_path.stat().st_size, 70004)

        await ext_task
        writer.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
