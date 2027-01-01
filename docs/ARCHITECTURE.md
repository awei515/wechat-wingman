# 架构说明

## 总览

WeChat Wingman 是本地运行的 PySide6 悬浮窗应用，由三部分组成（另有可选的抖音网页版私信浏览器扩展）：

```text
WeFlow CLI（只读）→ app/worker.py（数据子进程）→ main.py（控制器/队列）
                                                   ├─ core/（模型与分析）
                                                   ├─ app/overlay.py（悬浮窗）
                                                   └─ app/local_bridge.py（127.0.0.1:18765，可选抖音扩展桥）
                                                              ↑
                                                   浏览器扩展（用户自行打开抖音私信页）
```

**没有截图、OCR、鼠标模拟、窗口激活、自动切换或微信数据库写入。** 应用调用本机 WeFlow CLI 获取聊天数据。抖音扩展默认也不自动切换会话；只有用户手动开启全局自动回复时，才会在检测到其他会话新消息且条件满足时切换当前抖音会话（微信始终不切换）。Windows UI Automation 用于：每秒读取当前聊天输入框标题让悬浮窗跟随；用户点击「填入」时读取/写入当前输入框（不发送）；用户为某会话手动开启自动回复且条件满足时写入候选、聚焦当前输入框并按一次回车发送。后两项由 `app/wechat_input.py` 封装，发送前必须校验当前会话标题、微信处于前台、输入框为空、生成与自动回复开启、会话在白名单且悬浮窗也查看同一会话。

## 进程与线程

- **数据子进程 `app/worker.py`**：由 main 用 `python -m app.worker` 启动，通过 `multiprocessing` 队列与父进程通信。每 1–60 秒（默认 5 秒，`WECHAT_WINGMAN_POLL_INTERVAL` 可覆盖）轮询一次。
  - 读取 `settings.whitelist_chats("wechat")`，去掉忽略聊天后得到标题列表。
  - 调用 `app.wechat_data.fetch_sessions` 获取 WeFlow 会话列表；只上报白名单标题对应的会话。
  - 对每个白名单会话调用 `fetch_chat(title, limit=120)`，使用最近 3 条消息的签名去重，变化时发送 `("chat", title, data)`。
  - 只读取；不调用 `fill`、`capture`、`ocr`、`history_reader` 或任何输入模拟模块。
- **主进程 `main.py`**：启动 worker、消费事件队列、维护每会话内存状态、触发模型分析和 UI 更新。UI 操作都在主线程的 `tick` 中进行。
  - 会话列表来自 worker 的 `sessions` 事件；非白名单会话不会进入 `chats` 状态。
  - 收到 `chat` 数据后更新该会话的历史与版本号；同一数据签名去重，不重复触发。`tick()` 末尾调用 `maybe_auto_analyze()`：只有当前微信会话与悬浮窗正在查看的会话一致、该会话在白名单、最后一条是对方消息、分析开关开启、模型就绪且当前版本尚未分析时，才调用 `start_analyze(..., manual=False)`；同一版本不会重复，忙时不排队。不会为后台会话自动调用模型。
  - 用户选择悬浮窗里的会话时只改变界面视角，不激活或切换微信。后台线程 `current_chat_watch` 每秒调用 `wechat_input.current_wechat_chat_title()` 读取微信当前聊天输入框的标题，通过 `current_chat_queue` 回到主线程；标题属于 WeFlow `sessions` 白名单时，`_follow_current_chat()` 调用 `Overlay.follow_chat()`，只切换悬浮窗的查看对象。标题为空、不在白名单或不在会话列表时不跟随。整个流程不激活、不点击、不切换微信。
- 当前白名单会话收到对方新消息时自动生成建议；「回复」「发起聊天」「换个话题」可由用户显式点击触发。候选卡片提供「复制」「填入」两个按钮。自动生成不是自动发送；「换个话题」通过 `draft_topics` 用同一套时间/天气/关系/风格上下文生成 3 条先接住对方再自然转向的候选，不改变自动生成逻辑。
- 手动「填入」：`Overlay._fill` → `main.fill_reply(text, title)` → `app.wechat_input.fill_wechat_input`。它用 Windows UI Automation 找到微信窗口中的 `chat_input_field`，先核对输入框 `Name` 与悬浮窗正在展示的会话标题一致，再读取当前草稿、换行追加候选、写回并回读校验。不激活窗口、不移动鼠标、不按键、不切换会话、不发送；标题不一致、输入框只读或不可用时拒绝并提示，避免把候选填到别的会话。
- 自动回复：聊天页 `autoReplySwitch` 只修改当前会话的 `auto_reply_permissions`，默认关闭。`maybe_auto_analyze` 以 `automatic=True` 启动分析并记录 `chat["auto_request_rev"]`；`drain` 收到自动结果后调用 `main.maybe_auto_send`，要求结果不是手动触发、生成建议开启、会话在白名单且未忽略、`auto_reply_allowed(title)` 为真、悬浮窗当前会话与标题一致、`reply_required` 非假，才把 `best_index` 对应的候选交给 `app.wechat_input.send_wechat_message`：先校验微信窗口处于前台、当前输入框 `Name` 与标题一致且内容为空，写入候选并回读校验，再通过 `SetFocus()` 聚焦输入框并发送一次 `{Enter}`；成功后确认输入框已清空。任何前置条件不满足都跳过，不切会话、不激活窗口、不点击、不移动鼠标，也不会向其他窗口发送按键；输入框已有草稿或微信不在前台时绝不写入。
  - 长上下文分析通过 `full_history` 调用 WeFlow 完整历史，并用 `app.message_store.align_messages` 对齐去重。
- **悬浮窗 `app/overlay.py`**：Qt 界面、会话列表、白名单、设置、回复卡片、关系雷达。它不依赖已删除的 capture/fill/ocr 模块；填入委托给 `app.wechat_input`。
- **可选抖音网页版私信扩展**：`extension/douyin-assistant` 是 Manifest V3 浏览器扩展；只有用户在浏览器打开抖音私信页（`/chat`）时才注入悬浮面板。扩展每 1.5 秒读取当前会话可见 DOM 文本（面板显示最近 40 条），并从聊天标题/页面标题读取联系人备注名。点击「生成候选」或「主动开场」时，扩展先在当前会话消息容器内自动向上滚动加载历史，按消息内容重叠合并去重、最多保留 120 条，并在结束后恢复原滚动位置；随后通过后台 service worker 向本机 `app/local_bridge.py` 发送 `{messages, mode, contact}`。本机桥校验 `X-Wingman-Client: douyin-extension`、回环地址、CORS 扩展来源、请求大小（512KB）、消息条数/长度和 contact 后调用 `main.douyin_draft(messages, mode, contact)`。`reply` 走 `analyze()`，`opener` 走 `draft_openers()`，主动开场允许没有历史消息；有 contact 时，关系、目标关系、关键信息通过 `settings` 的相同备注映射与微信互通（`wechat:*` 与 `douyin:*` 键读写同步），本机桥也会按现有规则保守提取关键信息。扩展默认把候选填入当前输入框，由用户自行按回车；另提供按当前备注保存的「自动发送」「自动回复」开关（默认关闭）：自动发送在生成候选/主动开场或点击「填入输入框」后选中并发送第 1 条候选；自动回复在检测到开启后收到的对方新消息、输入框为空、当前私信页为可见标签页时自动生成并发送第 1 条候选，不可见期间收到的消息不会在切回后补发；生成期间切换会话会丢弃本次结果。扩展还提供默认关闭的全局「自动回复全部私信（自动切换）」开关（与按备注开关同存于 `chrome.storage.local`）：开启时记录会话列表与未读/预览快照，只处理开启后出现的新消息；检测到未选中会话有新消息且输入框为空、当前私信页为可见标签页时，扩展自动点击该会话并回复第 1 条候选，处理期间停留在该会话；全局开启时按备注开关为只读。按备注模式不切换会话；全局模式是唯一会切换抖音会话的模式。发送通过点击抖音页面自身的发送按钮完成，不插入 KeyboardEvent；输入框已有内容时不发送，发送后检查输入框是否清空，未清空时不会重复点击。扩展默认不读取 Cookie、其他会话或其他网站，只有全局自动回复会切换并读取实际会话的可见文本；本机桥不保存聊天正文，只记录运行状态与错误，关键信息/关系等配置保存在本机 `config.json`。
- **模型调用 `core/`**：提示词组装、Jev 判断、候选起草、排序、关系信号和关键信息提取、自我蒸馏。模型密钥优先读取环境变量。`core/time_context.py` 在每次调用时提供本机日期、星期、时间和 UTC 偏移；Jev 的 `chat.current_time` 与通用模型/起草系统提示词都会携带它，不落盘。回复、开场和换话题按设置追加适量或禁用 emoji 的表情规则。
- **对方所在地天气 `core/weather_context.py`**：`main.weather_for_model()` 在 `analyze_bg` 和 `opener_bg` 中按 `weather_enabled` 读取天气。先用 `infer_weather_location()` 从对方消息（只取 `who=="her"`，需要定位动词线索）、对方朋友圈定位/文本、用户填写的关键信息备注中识别城市；识别不到时才用 `weather_city` 作为备用城市；两者都没有则不查询，不再按本机网络出口自动定位。城市非空时才调用公开 JSON 接口 `https://wttr.in/<城市>?format=j1&lang=zh`，只取当前天气、体感温度、湿度、风速与当天高低温/降水概率。结果按城市在进程内缓存约 30 分钟，失败缓存 5 分钟并返回空字符串；天气文本由 `with_current_time(..., weather=...)` 注入系统提示词，Jev 通用判断通过 `state.chat.weather` 读取，起草和开场也走同一入口。不会发送聊天内容，也不写入配置或日志正文。`full_history` 统一返回内部格式 `(who, sender, text)`，进入模型前再转成 `(who, text, name)`。

## 数据来源与失败处理

- WeFlow CLI 的位置顺序：`WEFLOW_CLI` 环境变量 → `~/.weflow-cli/weflow.cmd` → PATH 中的 `weflow-cli` / `weflow`。
- 每次 CLI 调用带超时；输出按 JSON 解析。任何失败都转为 `WeFlowError`，由 worker 以 `reader` 事件把可读错误发到界面，不静默崩溃。
- 会话读取失败不会影响其他白名单会话；恢复后发送 `reader` 成功状态。
- 微信升级导致的 `READ_FAILED` / 密钥错误会提示用户运行 `weflow-cli dbkey --scan --save --time-budget 25` 后重试。应用不自行扫描密钥。
- 可选扩展通过本机回环 HTTP 桥 `127.0.0.1:18765` 工作：`GET /health` 返回运行状态，`POST /api/douyin/draft` 只接受带 `X-Wingman-Client: douyin-extension` 的 JSON（`mode` 为 `reply` 或 `opener`，缺省 `reply`，可选 `contact` 为当前会话备注名）；端口被占用时主程序记录警告但不影响微信功能。扩展发送当前会话消息（生成时自动加载并最多保留 120 条）和备注名；本机桥失败时返回脱敏错误，不把模型密钥或微信数据写入扩展。

## 本地数据

- 不创建聊天数据库；不截图、不缓存消息图片。
- 手动「填入」或自动回复时只在内存中临时读取微信当前会话标题和输入框草稿（用于防止串会话、保留原草稿/确认输入框为空），写入并回读校验后不保存、不上传；不调用微信数据库。
- 当前会话跟随线程只读取微信输入框控件的标题（`Name`）用于匹配白名单会话，不保存标题历史。
- `config.json` 保存白名单、忽略列表、目标关系、用户填写/提取的关键信息、窗口与模型设置等配置。
- 旧版可能遗留 `messages.sqlite3`；`delete_local_chat` / `clear_all_local_history` 只清理该遗留缓存，不影响微信、WeFlow 或当前配置。
- 日志记录运行状态、会话标题和错误类型，不记录聊天正文或模型密钥。
- 抖音扩展只在浏览器 `chrome.storage.local` 保存按备注区分的「自动发送」「自动回复」开关和全局「自动回复全部私信（自动切换）」开关，不保存消息文本；本机桥只在内存中处理扩展发来的当前会话消息与候选，不保存聊天正文。相同备注的微信/抖音共享关键信息、关系阶段和目标关系保存在本机 `config.json` 的现有配置键中（联系人备注本身也会作为这些配置的键名）。

## 依赖边界

- 运行依赖：PySide6-Fluent-Widgets、pillow、uiautomation（及传递依赖 comtypes）和模型 SDK（openai、typesafe-sdk、anthropic、google-genai）。
- 可选扩展依赖：Edge/Chrome（Manifest V3）；本机桥使用 Python 标准库 `ThreadingHTTPServer`，不新增 Python 依赖。
- 外部依赖：用户自行安装的 WeFlow CLI（不随项目分发）。
- 已移除：RapidOCR、onnxruntime、windows-capture、winsdk、app.capture、app.ocr、app.fill、app.media、app.history_reader、app.debugwin、app.chatapps 及鼠标/窗口探针。`app.fill` 的鼠标模拟不再存在；`app.wechat_input` 只通过 UI Automation 做用户点击后的输入框写入，以及用户显式开启自动回复且微信在前台时的受保护回车发送。
