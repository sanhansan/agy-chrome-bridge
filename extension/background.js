// Antigravity Chrome Bridge — MV3 Background Service Worker
// Operates target Chrome tabs in the background via chrome.debugger (CDP)
// without stealing OS foreground focus or moving the system mouse/keyboard.

const MAX_LOGS = 60;
const HEARTBEAT_MS = 20000;
const AGY_GROUP_TITLE = "Antigravity";
const AGY_GROUP_COLOR = "blue";

let ws = null;
let wsState = "disconnected"; // disconnected | connecting | connected
let lastError = "";
let reconnectTimer = null;
let heartbeatTimer = null;
let reconnectAttempt = 0;

let config = {
  host: "127.0.0.1",
  port: 19222,
  token: "",
  paused: false,
};

const attachedTabs = new Set();
const actionLogs = [];

// Click extension icon -> open Side Panel directly
chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {});

function addLog(entry) {
  actionLogs.unshift({
    ts: new Date().toLocaleTimeString(),
    ...entry,
  });
  if (actionLogs.length > MAX_LOGS) {
    actionLogs.length = MAX_LOGS;
  }
  broadcastState();
}

function getPublicState() {
  return {
    wsState,
    lastError,
    paused: Boolean(config.paused),
    host: config.host,
    port: config.port,
    token: config.token,
    attachedTabs: Array.from(attachedTabs),
    logs: actionLogs,
  };
}

function broadcastState() {
  chrome.runtime
    .sendMessage({ type: "state_update", state: getPublicState() })
    .catch(() => {});
}

async function loadConfig() {
  const stored = await chrome.storage.local.get([
    "host",
    "port",
    "token",
    "paused",
  ]);
  let defaultCfg = { host: "127.0.0.1", port: 19222, token: "" };
  try {
    const resp = await fetch(chrome.runtime.getURL("default_config.json"));
    if (resp.ok) {
      defaultCfg = await resp.json();
    }
  } catch (_) {}

  config = {
    host: stored.host || defaultCfg.host || "127.0.0.1",
    port: Number(stored.port || defaultCfg.port || 19222),
    token: stored.token || defaultCfg.token || "",
    paused: Boolean(stored.paused),
  };
  return config;
}

function clearTimers() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  const delay = Math.min(5000, 1500 * Math.pow(1.4, reconnectAttempt));
  reconnectAttempt += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWS();
  }, delay);
}

async function connectWS(force = false) {
  if (force && ws) {
    try {
      ws.close();
    } catch (_) {}
    ws = null;
  }
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }

  await loadConfig();
  if (!config.token) {
    wsState = "disconnected";
    lastError = "未配置 Token（请先启动桥接服务并在侧边栏确认配置）";
    broadcastState();
    scheduleReconnect();
    return;
  }

  wsState = "connecting";
  lastError = "";
  broadcastState();

  const url = `ws://${config.host}:${config.port}/ws?token=${encodeURIComponent(config.token)}`;
  try {
    const socket = new WebSocket(url);
    ws = socket;

    socket.onopen = () => {
      if (ws !== socket) return;
      wsState = "connected";
      lastError = "";
      reconnectAttempt = 0;
      clearTimers();

      socket.send(
        JSON.stringify({
          type: "hello",
          info: {
            name: "Antigravity Chrome Bridge",
            version: chrome.runtime.getManifest().version,
            paused: Boolean(config.paused),
          },
        })
      );

      heartbeatTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping", ts: Date.now() }));
        }
      }, HEARTBEAT_MS);

      addLog({ action: "bridge", ok: true, summary: `已连接本地桥接 (${config.host}:${config.port})` });
      broadcastState();
    };

    socket.onmessage = async (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch (_) {
        return;
      }
      if (msg.type === "command") {
        await handleRemoteCommand(msg);
      }
    };

    socket.onerror = () => {
      if (ws !== socket) return;
      lastError = `无法连接到 ws://${config.host}:${config.port}`;
    };

    socket.onclose = () => {
      if (ws !== socket) return;
      ws = null;
      wsState = "disconnected";
      clearTimers();
      broadcastState();
      scheduleReconnect();
    };
  } catch (err) {
    ws = null;
    wsState = "disconnected";
    lastError = String(err);
    broadcastState();
    scheduleReconnect();
  }
}

// Keep MV3 Service Worker waking up periodically to reconnect if server starts later
chrome.alarms.create("agy_bridge_keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "agy_bridge_keepalive") {
    connectWS(false);
  }
});

chrome.runtime.onInstalled.addListener(() => {
  connectWS(true);
});

chrome.runtime.onStartup.addListener(() => {
  connectWS(true);
});

chrome.debugger.onDetach.addListener((source) => {
  if (source && typeof source.tabId === "number") {
    attachedTabs.delete(source.tabId);
    broadcastState();
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  attachedTabs.delete(tabId);
  broadcastState();
});

// ================= CDP Helpers =================

function cdpAttach(tabId) {
  return new Promise((resolve, reject) => {
    chrome.debugger.attach({ tabId }, "1.3", () => {
      if (chrome.runtime.lastError) {
        const msg = chrome.runtime.lastError.message || "attach failed";
        if (msg.includes("Another debugger is already attached")) {
          attachedTabs.add(tabId);
          resolve();
        } else {
          reject(new Error(msg));
        }
      } else {
        attachedTabs.add(tabId);
        broadcastState();
        resolve();
      }
    });
  });
}

function cdpDetach(tabId) {
  return new Promise((resolve) => {
    chrome.debugger.detach({ tabId }, () => {
      attachedTabs.delete(tabId);
      broadcastState();
      resolve();
    });
  });
}

function cdpSend(tabId, method, params = {}) {
  return new Promise((resolve, reject) => {
    chrome.debugger.sendCommand({ tabId }, method, params, (result) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message || `${method} failed`));
      } else {
        resolve(result || {});
      }
    });
  });
}

async function ensureAttached(tabId) {
  if (!attachedTabs.has(tabId)) {
    await cdpAttach(tabId);
    await cdpSend(tabId, "Runtime.enable");
    await cdpSend(tabId, "Page.enable");
  }
}

async function evalInTab(tabId, expression) {
  await ensureAttached(tabId);
  const res = await cdpSend(tabId, "Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (res.exceptionDetails) {
    const desc =
      res.exceptionDetails.exception?.description ||
      res.exceptionDetails.text ||
      "Evaluation exception";
    throw new Error(desc);
  }
  return res.result ? res.result.value : undefined;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function ensureAntigravityGroup(tabId, { collapseOnCreate = true } = {}) {
  if (!chrome.tabGroups || !chrome.tabs.group) return null;
  try {
    const tab = await chrome.tabs.get(tabId);
    const groups = await chrome.tabGroups.query({
      windowId: tab.windowId,
      title: AGY_GROUP_TITLE,
    });

    let groupId;
    if (groups && groups.length > 0) {
      groupId = groups[0].id;
      if (tab.groupId !== groupId) {
        await chrome.tabs.group({ tabIds: [tabId], groupId });
      }
      return groupId;
    }

    groupId = await chrome.tabs.group({ tabIds: [tabId] });
    try {
      await chrome.tabGroups.update(groupId, {
        title: AGY_GROUP_TITLE,
        color: AGY_GROUP_COLOR,
        collapsed: Boolean(collapseOnCreate && !tab.active),
      });
    } catch (_) {
      await chrome.tabGroups.update(groupId, {
        title: AGY_GROUP_TITLE,
        color: AGY_GROUP_COLOR,
      });
    }
    return groupId;
  } catch (err) {
    addLog({ action: "tabGroup", ok: false, tabId, summary: String(err) });
    return null;
  }
}

async function waitForTabComplete(tabId, maxWaitMs = 8000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab.status === "complete") return tab;
    } catch (_) {
      break;
    }
    await sleep(250);
  }
  return chrome.tabs.get(tabId);
}

const KEY_DEFS = {
  Enter: { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" },
  Tab: { key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 },
  Escape: { key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 },
  Backspace: { key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 },
  Delete: { key: "Delete", code: "Delete", windowsVirtualKeyCode: 46 },
  ArrowUp: { key: "ArrowUp", code: "ArrowUp", windowsVirtualKeyCode: 38 },
  ArrowDown: { key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 },
  ArrowLeft: { key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 },
  ArrowRight: { key: "ArrowRight", code: "ArrowRight", windowsVirtualKeyCode: 39 },
  Space: { key: " ", code: "Space", windowsVirtualKeyCode: 32, text: " " },
};

async function dispatchSpecialKey(tabId, keyName, modifiers = 0) {
  await ensureAttached(tabId);
  const def = KEY_DEFS[keyName] || {
    key: keyName,
    code: keyName,
    windowsVirtualKeyCode: keyName.length === 1 ? keyName.toUpperCase().charCodeAt(0) : 0,
  };
  await cdpSend(tabId, "Input.dispatchKeyEvent", {
    type: "rawKeyDown",
    key: def.key,
    code: def.code,
    windowsVirtualKeyCode: def.windowsVirtualKeyCode,
    nativeVirtualKeyCode: def.windowsVirtualKeyCode,
    modifiers,
  });
  if (def.text) {
    await cdpSend(tabId, "Input.dispatchKeyEvent", {
      type: "char",
      text: def.text,
      unmodifiedText: def.text,
      modifiers,
    });
  }
  await cdpSend(tabId, "Input.dispatchKeyEvent", {
    type: "keyUp",
    key: def.key,
    code: def.code,
    windowsVirtualKeyCode: def.windowsVirtualKeyCode,
    nativeVirtualKeyCode: def.windowsVirtualKeyCode,
    modifiers,
  });
}

async function resolveElementCenter(tabId, { agyId, selector }) {
  const sel = agyId !== undefined && agyId !== null
    ? `[data-agy-id="${Number(agyId)}"]`
    : selector;
  if (!sel) throw new Error("Provide agyId, selector, or (x, y)");

  const script = `(() => {
    const el = document.querySelector(${JSON.stringify(sel)});
    if (!el) return { found: false };
    el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    const r = el.getBoundingClientRect();
    return {
      found: true,
      x: Math.round(r.left + r.width / 2),
      y: Math.round(r.top + r.height / 2),
      width: Math.round(r.width),
      height: Math.round(r.height),
      tag: el.tagName.toLowerCase(),
      isContentEditable: Boolean(el.isContentEditable)
    };
  })()`;

  const info = await evalInTab(tabId, script);
  if (!info || !info.found) {
    throw new Error(`Element not found: ${sel}`);
  }
  return { ...info, selector: sel };
}

// ================= Command Handlers =================

async function executeAction(action, params) {
  switch (action) {
    case "list_tabs": {
      const tabs = await chrome.tabs.query({});
      return {
        tabs: tabs.map((t) => ({
          id: t.id,
          windowId: t.windowId,
          title: t.title || "",
          url: t.url || "",
          active: Boolean(t.active),
          attached: attachedTabs.has(t.id),
        })),
      };
    }

    case "open_tab": {
      const url = params.url || "about:blank";
      const active = Boolean(params.active); // default false -> background tab!
      const tab = await chrome.tabs.create({ url, active });
      const groupId = params.ungrouped
        ? null
        : await ensureAntigravityGroup(tab.id, { collapseOnCreate: !active });
      const loaded = await waitForTabComplete(tab.id, 8000);
      return {
        tabId: loaded.id,
        groupId,
        title: loaded.title || "",
        url: loaded.url || url,
        active: Boolean(loaded.active),
      };
    }

    case "set_group_collapsed": {
      const collapsed = Boolean(params.collapsed);
      const groups = await chrome.tabGroups.query({ title: AGY_GROUP_TITLE });
      for (const g of groups) {
        await chrome.tabGroups.update(g.id, { collapsed });
      }
      return { updated: groups.length, collapsed };
    }

    case "navigate": {
      const tabId = Number(params.tabId);
      const url = params.url;
      await ensureAttached(tabId);
      await cdpSend(tabId, "Page.navigate", { url });
      await sleep(300);
      const loaded = await waitForTabComplete(tabId, 10000);
      return { tabId, title: loaded.title || "", url: loaded.url || url };
    }

    case "snapshot": {
      const tabId = Number(params.tabId);
      const maxElements = Number(params.maxElements || 150);
      const maxText = Number(params.maxText || 4000);
      const script = `(() => {
        const isVisible = (el) => {
          const style = window.getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
          const r = el.getBoundingClientRect();
          return r.width > 1 && r.height > 1;
        };
        const selector = 'a, button, input, textarea, select, [role="button"], [role="link"], [role="textbox"], [role="menuitem"], [role="tab"], [contenteditable="true"], [onclick]';
        const nodes = Array.from(document.querySelectorAll(selector));
        const elements = [];
        let id = 1;
        for (const el of nodes) {
          if (elements.length >= ${maxElements}) break;
          if (!isVisible(el)) continue;
          el.setAttribute('data-agy-id', String(id));
          const r = el.getBoundingClientRect();
          const text = (el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 120);
          elements.push({
            id,
            tag: el.tagName.toLowerCase(),
            type: el.getAttribute('type') || undefined,
            role: el.getAttribute('role') || undefined,
            text: text || undefined,
            placeholder: el.getAttribute('placeholder') || undefined,
            value: ('value' in el && typeof el.value === 'string' && el.type !== 'password') ? el.value.slice(0, 120) : undefined,
            href: el.getAttribute('href') || undefined,
            rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]
          });
          id += 1;
        }
        const bodyText = (document.body ? document.body.innerText : '').replace(/\\n{3,}/g, '\\n\\n').trim().slice(0, ${maxText});
        return {
          title: document.title,
          url: location.href,
          scrollY: Math.round(window.scrollY),
          scrollHeight: document.documentElement.scrollHeight,
          innerHeight: window.innerHeight,
          elementCount: elements.length,
          elements,
          textExcerpt: bodyText
        };
      })()`;
      return await evalInTab(tabId, script);
    }

    case "click": {
      const tabId = Number(params.tabId);
      await ensureAttached(tabId);
      let x = params.x;
      let y = params.y;
      if (x === undefined || y === undefined) {
        const center = await resolveElementCenter(tabId, params);
        x = center.x;
        y = center.y;
      }
      const clickCount = params.double ? 2 : 1;
      await cdpSend(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
      for (let i = 1; i <= clickCount; i++) {
        await cdpSend(tabId, "Input.dispatchMouseEvent", {
          type: "mousePressed",
          x,
          y,
          button: "left",
          clickCount: i,
        });
        await cdpSend(tabId, "Input.dispatchMouseEvent", {
          type: "mouseReleased",
          x,
          y,
          button: "left",
          clickCount: i,
        });
      }
      return { tabId, x, y, clickCount };
    }

    case "type": {
      const tabId = Number(params.tabId);
      const text = String(params.text ?? "");
      await ensureAttached(tabId);

      if (params.agyId !== undefined || params.selector) {
        const info = await resolveElementCenter(tabId, params);
        await cdpSend(tabId, "Input.dispatchMouseEvent", { type: "mouseMoved", x: info.x, y: info.y });
        await cdpSend(tabId, "Input.dispatchMouseEvent", { type: "mousePressed", x: info.x, y: info.y, button: "left", clickCount: 1 });
        await cdpSend(tabId, "Input.dispatchMouseEvent", { type: "mouseReleased", x: info.x, y: info.y, button: "left", clickCount: 1 });
        await evalInTab(
          tabId,
          `(() => {
            const el = document.querySelector(${JSON.stringify(info.selector)});
            if (el) el.focus();
            ${params.clear ? `
            if (el) {
              if ('value' in el && !el.isContentEditable) {
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) setter.call(el, ''); else el.value = '';
                el.dispatchEvent(new Event('input', { bubbles: true }));
              } else if (el.isContentEditable) {
                el.innerText = '';
                el.dispatchEvent(new Event('input', { bubbles: true }));
              }
            }` : ""}
          })()`
        );
      }

      if (text.length > 0) {
        await cdpSend(tabId, "Input.insertText", { text });
      }
      if (params.enter) {
        await dispatchSpecialKey(tabId, "Enter");
      }
      return { tabId, typedLength: text.length, enter: Boolean(params.enter) };
    }

    case "key": {
      const tabId = Number(params.tabId);
      await dispatchSpecialKey(tabId, String(params.key || "Enter"));
      return { tabId, key: params.key };
    }

    case "scroll": {
      const tabId = Number(params.tabId);
      const dx = Number(params.dx || 0);
      const dy = Number(params.dy || 600);
      const script = params.toTop
        ? `window.scrollTo(0, 0); ({ scrollY: window.scrollY })`
        : params.toBottom
        ? `window.scrollTo(0, document.documentElement.scrollHeight); ({ scrollY: window.scrollY })`
        : `window.scrollBy(${dx}, ${dy}); ({ scrollY: window.scrollY })`;
      return await evalInTab(tabId, script);
    }

    case "eval": {
      const tabId = Number(params.tabId);
      const value = await evalInTab(tabId, String(params.expression || ""));
      return { value };
    }

    case "wait": {
      const tabId = Number(params.tabId);
      const selector = params.selector || null;
      const text = params.text || null;
      const timeoutMs = Number(params.timeoutMs || 10000);
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        const matched = await evalInTab(
          tabId,
          `(() => {
            const selOk = ${selector ? `Boolean(document.querySelector(${JSON.stringify(selector)}))` : "true"};
            const txtOk = ${text ? `(document.body?.innerText || '').includes(${JSON.stringify(text)})` : "true"};
            return selOk && txtOk;
          })()`
        );
        if (matched) return { matched: true };
        await sleep(300);
      }
      throw new Error(`Wait timed out after ${timeoutMs}ms`);
    }

    case "screenshot": {
      const tabId = Number(params.tabId);
      await ensureAttached(tabId);
      const res = await cdpSend(tabId, "Page.captureScreenshot", {
        format: "png",
        captureBeyondViewport: Boolean(params.fullPage),
      });
      return { base64: res.data };
    }

    case "detach": {
      if (params.all) {
        const ids = Array.from(attachedTabs);
        for (const id of ids) {
          await cdpDetach(id);
        }
        return { detached: ids };
      }
      const tabId = Number(params.tabId);
      await cdpDetach(tabId);
      return { detached: [tabId] };
    }

    case "close_tab": {
      const tabId = Number(params.tabId);
      if (attachedTabs.has(tabId)) {
        await cdpDetach(tabId);
      }
      await chrome.tabs.remove(tabId);
      return { closed: tabId };
    }

    default:
      throw new Error(`Unsupported action: ${action}`);
  }
}

async function handleRemoteCommand(msg) {
  const { id, action, params } = msg;
  const reply = (ok, data, error) => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "response", id, ok, data, error }));
    }
  };

  if (config.paused) {
    addLog({ action, tabId: params?.tabId, ok: false, summary: "已暂停：拦截远程指令" });
    reply(false, null, "Paused by user in Antigravity Chrome Bridge panel");
    return;
  }

  try {
    const data = await executeAction(action, params || {});
    addLog({
      action,
      tabId: params?.tabId ?? data?.tabId,
      ok: true,
      summary: params?.url || params?.selector || (params?.agyId ? `id=${params.agyId}` : "ok"),
    });
    reply(true, data, null);
  } catch (err) {
    const errMsg = err instanceof Error ? err.message : String(err);
    addLog({ action, tabId: params?.tabId, ok: false, summary: errMsg });
    reply(false, null, errMsg);
  }
}

// ================= Side Panel UI Messaging =================

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (msg.type === "get_state") {
      sendResponse(getPublicState());
    } else if (msg.type === "toggle_pause") {
      config.paused = !config.paused;
      await chrome.storage.local.set({ paused: config.paused });
      addLog({
        action: "control",
        ok: true,
        summary: config.paused ? "用户已开启暂停/急停" : "用户已恢复远程操控",
      });
      broadcastState();
      sendResponse(getPublicState());
    } else if (msg.type === "detach_all") {
      const ids = Array.from(attachedTabs);
      for (const id of ids) await cdpDetach(id);
      addLog({ action: "detach", ok: true, summary: `已断开 ${ids.length} 个标签页调试` });
      sendResponse(getPublicState());
    } else if (msg.type === "detach_one") {
      await cdpDetach(Number(msg.tabId));
      sendResponse(getPublicState());
    } else if (msg.type === "save_config") {
      config.host = (msg.host || "127.0.0.1").trim();
      config.port = Number(msg.port || 19222);
      config.token = (msg.token || "").trim();
      await chrome.storage.local.set({
        host: config.host,
        port: config.port,
        token: config.token,
      });
      connectWS(true);
      sendResponse(getPublicState());
    } else if (msg.type === "reconnect") {
      connectWS(true);
      sendResponse(getPublicState());
    }
  })();
  return true;
});

// Boot
connectWS(false);
