# Antigravity Chrome Bridge

<p>
  <strong>简体中文</strong> | <a href="README.en.md">English</a>
</p>

> 让 **Antigravity**（或任意本地 AI Agent / 脚本）通过 Chrome/Edge 原生 `chrome.debugger`（CDP 协议）直接操控你本机浏览器的**后台标签页**——**零外部 API、零第三方依赖、复用本机登录态、不占用前台窗口与键鼠**。

---

## 核心特性

* **真·后台运行，不抢前台**：默认以 `active: false` 打开后台标签页；点击、输入、滚动、JS 求值与截图全部通过底层 **Chrome DevTools Protocol (CDP)** 定向派发给目标 `tabId`，不切换系统窗口焦点，不移动鼠标指针，不占用剪贴板。
* **复用本机登录态与插件**：直接连接你日常使用的 Chrome / Microsoft Edge（Chromium 内核），无需在无头浏览器里反复扫码或重新登录。
* **零外部 API、零第三方依赖**：
  * 桥接服务端 `bridge_server.py` 仅使用 Python 3.8+ 标准库（`asyncio` 自实现 HTTP REST + RFC 6455 WebSocket）。
  * 不需要额外填写 OpenAI / Gemini API Key，直接由本地 Antigravity 大脑下令驱动。
* **结构化 DOM 快照与精准操作**：
  * `snapshot` 自动索引页面所有可见可交互元素（按钮、链接、输入框、富文本 `contenteditable` 等）并分配 `data-agy-id`，大幅节省 Agent 上下文 Token。
  * `type` 基于 `Input.insertText`，原生兼容中文/Unicode、React/Vue 受控组件及主流富文本编辑器。
* **可视化侧边栏与一键急停**：内置 Chrome Side Panel 控制面板，实时查看连接状态、受控标签页与每一步操作日志，支持 **「一键暂停远程操控」** 与 **「断开全部调试」**。
* **本地安全边界**：
  * 仅绑定本机回环地址 `127.0.0.1`（拒绝非回环监听）。
  * 首次启动自动生成随机 48 位本地 Token 并同步给扩展；WebSocket 握手强制校验 Token 与 `chrome-extension://` Origin，阻断网页端跨站劫持。

---

## 工作原理

```mermaid
flowchart LR
    AGY["Antigravity / 本地 CLI (agy_chrome.py)"] -->|"HTTP REST + Bearer Token (127.0.0.1:19222)"| Server["bridge_server.py (零依赖 Python)"]
    Server <-->|"WebSocket + Token + Origin 校验"| SW["Chrome/Edge 扩展 background.js (MV3)"]
    SW -->|"chrome.debugger (CDP 协议)"| Tab["后台标签页 (不抢前台/键鼠)"]
    SW <--> Panel["Side Panel 实时日志与急停面板"]
```

---

## 目录结构

```text
agy-chrome-bridge/
├── bridge/
│   ├── bridge_server.py   # 零依赖本地 HTTP + WebSocket 桥接服务
│   └── agy_chrome.py      # 命令行控制端（供 Antigravity 或脚本调用）
├── extension/
│   ├── manifest.json      # Chrome/Edge MV3 扩展清单
│   ├── background.js      # Service Worker：WebSocket 保活重连 + CDP 执行引擎
│   ├── sidepanel.html     # 侧边栏控制面板 UI
│   └── sidepanel.js       # 侧边栏交互逻辑
├── tests/
│   └── test_bridge.py     # 协议、鉴权与大帧传输自动化测试
├── start_bridge.ps1       # Windows 一键后台静默启动脚本
└── README.md
```

---

## 快速开始（2 步上手）

### 环境要求
* **浏览器**：Google Chrome 或 Microsoft Edge（Chromium 内核，支持 MV3 与 `sidePanel`）
* **Python**：Python 3.8+（无需 `pip install` 任何第三方包）

### 第 1 步：启动本地桥接服务
首次运行会自动生成随机 Token 保存到 `bridge_config.json`，并同步写入 `extension/default_config.json`（两者均已列入 `.gitignore`，不会上传）：

* **Windows（推荐，后台静默运行）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\start_bridge.ps1
  ```
* **跨平台 / 前台运行**：
  ```bash
  python bridge/bridge_server.py
  ```

### 第 2 步：在 Chrome / Edge 中加载扩展
1. 打开扩展管理页：Chrome 访问 `chrome://extensions/`，Edge 访问 `edge://extensions/`；
2. 开启 **开发者模式 / 开发人员模式**；
3. 点击 **加载已解压的扩展程序 / 加载解压缩的扩展**，选择本项目的 `extension` 目录；
4. 点击浏览器右上角 **Antigravity Chrome Bridge** 图标打开侧边栏，看到绿色 **「已连接」** 即完成！

---

## CLI 命令参考

```bash
# 查看桥接服务与扩展连接状态
python bridge/agy_chrome.py status

# 列出当前浏览器所有标签页
python bridge/agy_chrome.py tabs

# 在后台打开新标签页（默认 active=false，不抢前台；加 --active 可切换前台）
python bridge/agy_chrome.py open "https://example.com"

# 后台导航指定标签页
python bridge/agy_chrome.py navigate --tab 123 "https://example.com"

# 获取结构化页面快照（可交互元素索引 + 正文摘要）
python bridge/agy_chrome.py snapshot --tab 123 --max-elements 150 --max-text 4000

# 后台点击（支持按 snapshot 返回的 id、CSS 选择器或坐标点击；支持 --double 双击）
python bridge/agy_chrome.py click --tab 123 --id 5
python bridge/agy_chrome.py click --tab 123 --selector "button.submit"

# 后台输入文本（支持中文、--clear 清空原内容、--enter 输入后回车）
python bridge/agy_chrome.py type --tab 123 --id 8 --text "你好世界" --clear --enter

# 发送特殊按键（Enter / Tab / Escape / Backspace / ArrowDown 等）
python bridge/agy_chrome.py key --tab 123 Enter

# 后台滚动页面
python bridge/agy_chrome.py scroll --tab 123 --dy 600
python bridge/agy_chrome.py scroll --tab 123 --to-bottom

# 在标签页上下文执行 JS（支持 Promise）
python bridge/agy_chrome.py eval --tab 123 "document.title"

# 等待选择器或文本出现
python bridge/agy_chrome.py wait --tab 123 --selector ".result" --wait-sec 10

# 后台截图（支持 --full-page 整页截图）
python bridge/agy_chrome.py screenshot --tab 123 --out page.png

# 断开 CDP 调试（消除浏览器顶部调试提示条）
python bridge/agy_chrome.py detach --tab 123
python bridge/agy_chrome.py detach --all

# 关闭指定标签页
python bridge/agy_chrome.py close --tab 123
```

---

## 运行测试

```bash
python tests/test_bridge.py
```

测试覆盖：
* HTTP Bearer Token 鉴权（401/200）
* WebSocket Origin 防跨站劫持校验（拒绝 `https://` 返回 403，仅放行 `chrome-extension://`）
* RFC 6455 掩码帧解析、UTF-8 中文消息、>70KB 大帧（截图）端到端传输

---

## 开源协议

[MIT License](LICENSE)
