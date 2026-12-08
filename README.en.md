# Antigravity Chrome Bridge

<p>
  <a href="README.md">简体中文</a> | <strong>English</strong>
</p>

> Let **Antigravity** (or any local AI Agent / script) control **background tabs** in your local Chrome or Microsoft Edge via native `chrome.debugger` (CDP) — **zero external APIs, zero third-party dependencies, full reuse of your existing browser logins, and zero foreground window or mouse/keyboard takeover**.

---

## Key Features

* **True Background Execution (No Foreground Takeover)**: Opens new tabs in the background (`active: false`) by default. Clicks, text input, scrolling, JavaScript evaluation, and screenshots are dispatched directly to the target `tabId` over **Chrome DevTools Protocol (CDP)** without stealing OS window focus, moving your mouse cursor, or touching your clipboard.
* **Reuse Existing Browser Sessions & Extensions**: Connects directly to your daily Chrome / Microsoft Edge (Chromium) profile — no need to re-login or scan QR codes in an isolated headless browser.
* **Zero External APIs & Zero Third-Party Dependencies**:
  * `bridge/bridge_server.py` uses only the Python 3.8+ standard library (`asyncio` HTTP REST + RFC 6455 WebSocket server).
  * No extra OpenAI / Gemini API keys required — Antigravity drives your browser directly through the local bridge.
* **Token-Efficient DOM Snapshots & Reliable Input**:
  * `snapshot` indexes all visible interactive elements (buttons, links, inputs, textareas, `contenteditable` editors) with stable `data-agy-id` handles and returns a compact page excerpt.
  * `type` uses CDP `Input.insertText`, natively supporting Unicode/CJK text, React/Vue controlled inputs, and rich-text editors.
* **Side Panel Monitor & Instant Emergency Stop**: Built-in Chrome/Edge Side Panel displays live connection status, attached tabs, and real-time action logs, with one-click **Pause Remote Control** and **Detach All** buttons.
* **Local-Only Security Boundary**:
  * Binds strictly to loopback `127.0.0.1` (refuses non-loopback hosts).
  * Auto-generates a random 48-char local Bearer token on first launch and enforces `chrome-extension://` Origin checks on WebSocket handshakes to prevent Cross-Site WebSocket Hijacking.

---

## Architecture

```mermaid
flowchart LR
    AGY["Antigravity / Local CLI (agy_chrome.py)"] -->|"HTTP REST + Bearer Token (127.0.0.1:19222)"| Server["bridge_server.py (Zero-Dep Python)"]
    Server <-->|"WebSocket + Token + Origin Check"| SW["Chrome/Edge Extension background.js (MV3)"]
    SW -->|"chrome.debugger (CDP)"| Tab["Background Tab (No Focus / Mouse Stealing)"]
    SW <--> Panel["Side Panel Logs & Emergency Stop"]
```

---

## Project Structure

```text
agy-chrome-bridge/
├── bridge/
│   ├── bridge_server.py   # Zero-dependency local HTTP + WebSocket bridge server
│   └── agy_chrome.py      # CLI client for Antigravity or local automation scripts
├── extension/
│   ├── manifest.json      # Chrome/Edge MV3 manifest
│   ├── background.js      # Service Worker: WebSocket keepalive + CDP action engine
│   ├── sidepanel.html     # Side Panel UI
│   └── sidepanel.js       # Side Panel logic
├── tests/
│   └── test_bridge.py     # Protocol, auth, and large-frame automated tests
├── start_bridge.ps1       # Windows silent background launcher
├── README.md              # Chinese documentation
└── README.en.md           # English documentation
```

---

## Quick Start (2 Steps)

### Prerequisites
* **Browser**: Google Chrome or Microsoft Edge (Chromium-based, supporting MV3 & `sidePanel`)
* **Python**: Python 3.8+ (no `pip install` needed)

### Step 1: Start the Local Bridge Server
On first run, a random token is automatically generated in `bridge_config.json` and synced to `extension/default_config.json` (both are git-ignored):

* **Windows (recommended, runs silently in the background)**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\start_bridge.ps1
  ```
* **Cross-platform / Foreground**:
  ```bash
  python bridge/bridge_server.py
  ```

### Step 2: Load the Unpacked Extension in Chrome / Edge
1. Open the Extensions page: `chrome://extensions/` (Chrome) or `edge://extensions/` (Edge);
2. Enable **Developer mode**;
3. Click **Load unpacked** and select this repository's `extension` folder (or extract `agy-chrome-bridge-extension-v1.0.0.zip` from Releases);
4. Click the **Antigravity Chrome Bridge** toolbar icon to open the Side Panel and confirm the green **Connected** status.

---

## CLI Reference

```bash
# Check bridge server & extension connection status
python bridge/agy_chrome.py status

# List all open browser tabs
python bridge/agy_chrome.py tabs

# Open a URL in a background tab (active=false by default; pass --active to focus)
python bridge/agy_chrome.py open "https://example.com"

# Navigate an existing tab in the background
python bridge/agy_chrome.py navigate --tab 123 "https://example.com"

# Capture a structured DOM snapshot (interactive element IDs + visible text excerpt)
python bridge/agy_chrome.py snapshot --tab 123 --max-elements 150 --max-text 4000

# Click by snapshot ID, CSS selector, or coordinates (supports --double)
python bridge/agy_chrome.py click --tab 123 --id 5
python bridge/agy_chrome.py click --tab 123 --selector "button.submit"

# Focus and type text via CDP Input.insertText (supports --clear and --enter)
python bridge/agy_chrome.py type --tab 123 --id 8 --text "Hello World" --clear --enter

# Send a special key (Enter / Tab / Escape / Backspace / ArrowDown, etc.)
python bridge/agy_chrome.py key --tab 123 Enter

# Scroll a tab in the background
python bridge/agy_chrome.py scroll --tab 123 --dy 600
python bridge/agy_chrome.py scroll --tab 123 --to-bottom

# Evaluate a JavaScript expression in the tab context (supports Promises)
python bridge/agy_chrome.py eval --tab 123 "document.title"

# Wait for a CSS selector or text to appear
python bridge/agy_chrome.py wait --tab 123 --selector ".result" --wait-sec 10

# Capture a screenshot in the background (supports --full-page)
python bridge/agy_chrome.py screenshot --tab 123 --out page.png

# Detach chrome.debugger (dismisses the browser debugging banner)
python bridge/agy_chrome.py detach --tab 123
python bridge/agy_chrome.py detach --all

# Close a tab
python bridge/agy_chrome.py close --tab 123
```

---

## Running Tests

```bash
python tests/test_bridge.py
```

Test coverage:
* HTTP Bearer token authentication (`401` / `200`)
* WebSocket Origin enforcement (blocks `https://` with `403`, allows `chrome-extension://`)
* RFC 6455 masked frame decoding, UTF-8 payloads, and >70 KB large-frame screenshot round-trips

---

## License

[MIT License](LICENSE)
