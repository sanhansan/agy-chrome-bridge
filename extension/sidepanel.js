const statusBadge = document.getElementById("statusBadge");
const pauseBtn = document.getElementById("pauseBtn");
const detachAllBtn = document.getElementById("detachAllBtn");
const errorBar = document.getElementById("errorBar");
const tabsContainer = document.getElementById("tabsContainer");
const tabCount = document.getElementById("tabCount");
const logList = document.getElementById("logList");
const hostInput = document.getElementById("hostInput");
const portInput = document.getElementById("portInput");
const tokenInput = document.getElementById("tokenInput");
const saveBtn = document.getElementById("saveBtn");
const reconnectBtn = document.getElementById("reconnectBtn");

let initializedInputs = false;

function render(state) {
  if (!state) return;

  statusBadge.className = "badge " + (state.wsState || "disconnected");
  if (state.paused) {
    statusBadge.textContent = "已暂停";
    statusBadge.className = "badge connecting";
  } else if (state.wsState === "connected") {
    statusBadge.textContent = "已连接";
  } else if (state.wsState === "connecting") {
    statusBadge.textContent = "连接中...";
  } else {
    statusBadge.textContent = "未连接";
  }

  pauseBtn.textContent = state.paused ? "恢复远程操控" : "暂停远程操控";
  pauseBtn.className = state.paused ? "primary" : "warn";

  if (state.lastError && state.wsState !== "connected") {
    errorBar.style.display = "block";
    errorBar.textContent = state.lastError;
  } else {
    errorBar.style.display = "none";
  }

  if (!initializedInputs) {
    hostInput.value = state.host || "127.0.0.1";
    portInput.value = state.port || 19222;
    tokenInput.value = state.token || "";
    initializedInputs = true;
  }

  const tabs = state.attachedTabs || [];
  tabCount.textContent = String(tabs.length);
  if (tabs.length === 0) {
    tabsContainer.innerHTML = `<span style="color: var(--muted); font-size: 12px;">暂无接管中的标签页</span>`;
  } else {
    tabsContainer.innerHTML = "";
    tabs.forEach((id) => {
      const row = document.createElement("div");
      row.className = "tab-item";
      row.innerHTML = `<span>Tab #${id}</span>`;
      const btn = document.createElement("button");
      btn.textContent = "断开";
      btn.style.padding = "3px 8px";
      btn.onclick = () => chrome.runtime.sendMessage({ type: "detach_one", tabId: id }, render);
      row.appendChild(btn);
      tabsContainer.appendChild(row);
    });
  }

  const logs = state.logs || [];
  if (logs.length === 0) {
    logList.innerHTML = `<div style="color: var(--muted);">等待 Antigravity 指令...</div>`;
  } else {
    logList.innerHTML = "";
    logs.forEach((l) => {
      const row = document.createElement("div");
      row.className = "log-row";
      const tag = l.tabId ? `[#${l.tabId}] ` : "";
      row.innerHTML = `
        <span class="log-ts">${l.ts}</span>
        <span class="${l.ok ? "log-ok" : "log-err"}">${l.action}</span>
        <span class="log-summary">${tag}${escapeHtml(String(l.summary || ""))}</span>
      `;
      logList.appendChild(row);
    });
  }
}

function escapeHtml(str) {
  return str.replace(/[&<>"']/g, (m) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[m]));
}

pauseBtn.onclick = () => chrome.runtime.sendMessage({ type: "toggle_pause" }, render);
detachAllBtn.onclick = () => chrome.runtime.sendMessage({ type: "detach_all" }, render);
reconnectBtn.onclick = () => chrome.runtime.sendMessage({ type: "reconnect" }, render);
saveBtn.onclick = () => {
  chrome.runtime.sendMessage(
    {
      type: "save_config",
      host: hostInput.value,
      port: Number(portInput.value),
      token: tokenInput.value,
    },
    render
  );
};

chrome.runtime.onMessage.addListener((msg) => {
  if (msg.type === "state_update") {
    render(msg.state);
  }
});

chrome.runtime.sendMessage({ type: "get_state" }, render);
