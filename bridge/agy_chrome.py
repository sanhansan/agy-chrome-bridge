#!/usr/bin/env python3
"""
Antigravity Chrome Bridge CLI (Zero Dependencies).

Allows Antigravity (or local scripts) to inspect and operate Chrome tabs
in the background via the local bridge_server.py without occupying the foreground.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "bridge_config.json"


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(
            f"Bridge config not found at {config_path}. Start bridge_server.py first."
        )
    return json.loads(config_path.read_text(encoding="utf-8"))


def api_request(
    cfg: Dict[str, Any],
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 35.0,
) -> Dict[str, Any]:
    url = f"http://{cfg['host']}:{cfg['port']}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {cfg['token']}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}: {raw}"}
    except urllib.error.URLError as e:
        return {"ok": False, "error": f"Cannot reach bridge server at {url}: {e.reason}"}


def send_command(
    cfg: Dict[str, Any],
    action: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    return api_request(
        cfg,
        "POST",
        "/api/command",
        {"action": action, "params": params or {}, "timeout": timeout},
        timeout=timeout + 5.0,
    )


def print_result(res: Dict[str, Any]) -> int:
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Control Chrome background tabs via Antigravity Chrome Bridge")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    p.add_argument("--timeout", type=float, default=30.0)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Check bridge server & Chrome extension connection status")
    sub.add_parser("shutdown", help="Stop the local bridge server")

    sub.add_parser("tabs", help="List open Chrome tabs")

    p_open = sub.add_parser("open", help="Open a URL (background tab by default)")
    p_open.add_argument("url")
    p_open.add_argument("--active", action="store_true", help="Focus the newly opened tab")

    p_nav = sub.add_parser("navigate", help="Navigate an existing tab in background")
    p_nav.add_argument("--tab", type=int, required=True)
    p_nav.add_argument("url")

    p_snap = sub.add_parser("snapshot", help="Get structured DOM & interactive elements of a tab")
    p_snap.add_argument("--tab", type=int, required=True)
    p_snap.add_argument("--max-elements", type=int, default=150)
    p_snap.add_argument("--max-text", type=int, default=4000)

    p_click = sub.add_parser("click", help="Click element or coordinates via CDP")
    p_click.add_argument("--tab", type=int, required=True)
    p_click.add_argument("--id", type=int, dest="agy_id", help="Element agy_id from snapshot")
    p_click.add_argument("--selector", help="CSS selector")
    p_click.add_argument("--x", type=float)
    p_click.add_argument("--y", type=float)
    p_click.add_argument("--double", action="store_true")

    p_type = sub.add_parser("type", help="Focus and type text via CDP Input.insertText")
    p_type.add_argument("--tab", type=int, required=True)
    p_type.add_argument("--id", type=int, dest="agy_id", help="Element agy_id from snapshot")
    p_type.add_argument("--selector", help="CSS selector")
    p_type.add_argument("--text", required=True)
    p_type.add_argument("--clear", action="store_true", help="Clear existing content first")
    p_type.add_argument("--enter", action="store_true", help="Press Enter after typing")

    p_key = sub.add_parser("key", help="Send a special key (Enter, Tab, Escape, Backspace, etc.)")
    p_key.add_argument("--tab", type=int, required=True)
    p_key.add_argument("key")

    p_scroll = sub.add_parser("scroll", help="Scroll tab via CDP")
    p_scroll.add_argument("--tab", type=int, required=True)
    p_scroll.add_argument("--dy", type=int, default=600)
    p_scroll.add_argument("--dx", type=int, default=0)
    p_scroll.add_argument("--to-top", action="store_true")
    p_scroll.add_argument("--to-bottom", action="store_true")

    p_eval = sub.add_parser("eval", help="Evaluate JS expression in tab")
    p_eval.add_argument("--tab", type=int, required=True)
    p_eval.add_argument("expression")

    p_wait = sub.add_parser("wait", help="Wait for selector or text in tab")
    p_wait.add_argument("--tab", type=int, required=True)
    p_wait.add_argument("--selector")
    p_wait.add_argument("--text")
    p_wait.add_argument("--wait-sec", type=float, default=10.0)

    p_shot = sub.add_parser("screenshot", help="Capture tab screenshot via CDP")
    p_shot.add_argument("--tab", type=int, required=True)
    p_shot.add_argument("--out", type=Path, required=True)
    p_shot.add_argument("--full-page", action="store_true")

    p_det = sub.add_parser("detach", help="Detach chrome.debugger from tab(s)")
    p_det.add_argument("--tab", type=int)
    p_det.add_argument("--all", action="store_true")

    p_close = sub.add_parser("close", help="Close a tab")
    p_close.add_argument("--tab", type=int, required=True)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    cfg = load_config(args.config)

    if args.cmd == "status":
        sys.exit(print_result(api_request(cfg, "GET", "/api/status", timeout=args.timeout)))
    if args.cmd == "shutdown":
        sys.exit(print_result(api_request(cfg, "POST", "/api/shutdown", {}, timeout=args.timeout)))

    if args.cmd == "tabs":
        res = send_command(cfg, "list_tabs", {}, args.timeout)
    elif args.cmd == "open":
        res = send_command(cfg, "open_tab", {"url": args.url, "active": args.active}, args.timeout)
    elif args.cmd == "navigate":
        res = send_command(cfg, "navigate", {"tabId": args.tab, "url": args.url}, args.timeout)
    elif args.cmd == "snapshot":
        res = send_command(
            cfg,
            "snapshot",
            {"tabId": args.tab, "maxElements": args.max_elements, "maxText": args.max_text},
            args.timeout,
        )
    elif args.cmd == "click":
        params: Dict[str, Any] = {"tabId": args.tab, "double": args.double}
        if args.agy_id is not None:
            params["agyId"] = args.agy_id
        if args.selector:
            params["selector"] = args.selector
        if args.x is not None and args.y is not None:
            params["x"] = args.x
            params["y"] = args.y
        res = send_command(cfg, "click", params, args.timeout)
    elif args.cmd == "type":
        params = {
            "tabId": args.tab,
            "text": args.text,
            "clear": args.clear,
            "enter": args.enter,
        }
        if args.agy_id is not None:
            params["agyId"] = args.agy_id
        if args.selector:
            params["selector"] = args.selector
        res = send_command(cfg, "type", params, args.timeout)
    elif args.cmd == "key":
        res = send_command(cfg, "key", {"tabId": args.tab, "key": args.key}, args.timeout)
    elif args.cmd == "scroll":
        res = send_command(
            cfg,
            "scroll",
            {
                "tabId": args.tab,
                "dx": args.dx,
                "dy": args.dy,
                "toTop": args.to_top,
                "toBottom": args.to_bottom,
            },
            args.timeout,
        )
    elif args.cmd == "eval":
        res = send_command(cfg, "eval", {"tabId": args.tab, "expression": args.expression}, args.timeout)
    elif args.cmd == "wait":
        res = send_command(
            cfg,
            "wait",
            {
                "tabId": args.tab,
                "selector": args.selector,
                "text": args.text,
                "timeoutMs": int(args.wait_sec * 1000),
            },
            timeout=max(args.timeout, args.wait_sec + 5.0),
        )
    elif args.cmd == "screenshot":
        res = send_command(
            cfg,
            "screenshot",
            {"tabId": args.tab, "fullPage": args.full_page},
            args.timeout,
        )
        if res.get("ok") and isinstance(res.get("data"), dict) and res["data"].get("base64"):
            img_bytes = base64.b64decode(res["data"]["base64"])
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(img_bytes)
            res["data"] = {"saved_to": str(args.out.resolve()), "bytes": len(img_bytes)}
    elif args.cmd == "detach":
        res = send_command(cfg, "detach", {"tabId": args.tab, "all": args.all}, args.timeout)
    elif args.cmd == "close":
        res = send_command(cfg, "close_tab", {"tabId": args.tab}, args.timeout)
    else:
        res = {"ok": False, "error": f"Unknown command: {args.cmd}"}

    sys.exit(print_result(res))


if __name__ == "__main__":
    main()
