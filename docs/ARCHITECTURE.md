# 架构说明

## 总览

WeChat Wingman 是本地运行的 PySide6 悬浮窗应用，由三部分组成：

```text
WeFlow CLI（只读）→ app/worker.py（数据子进程）→ main.py（控制器/队列）
                                                   ├─ core/（模型与分析）
                                                   └─ app/overlay.py（悬浮窗）
```

**没有截图、OCR、鼠标/键盘模拟、窗口激活、自动切换、自动发送或微信数据库写入。** 应用只调用本机 WeFlow CLI 获取数据，所有聊天正文只用于当前进程内存中的展示和分析。

## 进程与线程

- **数据子进程 `app/worker.py`**：由 main 用 `python -m app.worker` 启动，通过 `multiprocessing` 队列与父进程通信。每 1–60 秒（默认 5 秒，`WECHAT_WINGMAN_POLL_INTERVAL` 可覆盖）轮询一次。
  - 读取 `settings.whitelist_chats("wechat")`，去掉忽略聊天后得到标题列表。
  - 调用 `app.wechat_data.fetch_sessions` 获取 WeFlow 会话列表；只上报白名单标题对应的会话。
  - 对每个白名单会话调用 `fetch_chat(title, limit=120)`，使用最近 3 条消息的签名去重，变化时发送 `("chat", title, data)`。
  - 只读取；不调用 `fill`、`capture`、`ocr`、`history_reader` 或任何输入模拟模块。
- **主进程 `main.py`**：启动 worker、消费事件队列、维护每会话内存状态、触发模型分析和 UI 更新。UI 操作都在主线程的 `tick` 中进行。
  - 会话列表来自 worker 的 `sessions` 事件；非白名单会话不会进入 `chats` 状态。
  - 收到 `chat` 数据后更新该会话的历史与版本号；同一数据签名去重，不重复触发。
  - 用户选择悬浮窗里的会话时只改变界面视角，不激活或切换微信。
  - 「回复」「发起聊天」由用户显式点击触发；结果只显示在界面上，由用户复制，不自动填入微信。
  - 长上下文分析通过 `full_history` 调用 WeFlow 完整历史，并用 `app.message_store.align_messages` 对齐去重。
- **Sherlock 自动检索**：`Overlay._switch_to` 在用户界面切换到某个会话时调用 `on_chat_opened(title)`；主进程检查白名单、自动检索开关和会话是否为群聊，确认该会话没有保存过结果后，用后台线程调用 `app.sherlock_lookup.lookup(title)`。结果通过线程安全队列回到 `tick`，写入 `config.json` 的 `sherlock_lookups` 并刷新 `Overlay`。同一会话同时只运行一次，已有结果不会重跑。该线程不操作微信、不移动鼠标、不打开浏览器。
- **悬浮窗 `app/overlay.py`**：Qt 界面、会话列表、白名单、设置、回复卡片、关系雷达。它不依赖已删除的 capture/fill/ocr 模块。
- **模型调用 `core/`**：提示词组装、Jev 判断、候选起草、排序、关系信号和关键信息提取、自我蒸馏。模型密钥优先读取环境变量。

## 数据来源与失败处理

- WeFlow CLI 的位置顺序：`WEFLOW_CLI` 环境变量 → `~/.weflow-cli/weflow.cmd` → PATH 中的 `weflow-cli` / `weflow`。
- 每次 CLI 调用带超时；输出按 JSON 解析。任何失败都转为 `WeFlowError`，由 worker 以 `reader` 事件把可读错误发到界面，不静默崩溃。
- 会话读取失败不会影响其他白名单会话；恢复后发送 `reader` 成功状态。
- 微信升级导致的 `READ_FAILED` / 密钥错误会提示用户运行 `weflow-cli dbkey --scan --save --time-budget 25` 后重试。应用不自行扫描密钥。

## 本地数据

- 不创建聊天数据库；不截图、不缓存消息图片。
- `config.json` 只保存白名单、忽略列表、目标关系、用户填写/提取的关键信息、窗口与模型设置等配置。
- 旧版可能遗留 `messages.sqlite3`；`delete_local_chat` / `clear_all_local_history` 只清理该遗留缓存，不影响微信、WeFlow 或当前配置。
- 日志记录运行状态、会话标题和错误类型，不记录聊天正文或模型密钥。

## 依赖边界

- 运行依赖：PySide6-Fluent-Widgets、pillow、sherlock-project 和模型 SDK（openai、typesafe-sdk、anthropic、google-genai）。
- 外部依赖：用户自行安装的 WeFlow CLI（不随项目分发）。
- 已移除：RapidOCR、onnxruntime、windows-capture、winsdk、app.capture、app.ocr、app.fill、app.media、app.history_reader、app.debugwin、app.chatapps 及鼠标/窗口探针。
