# 架构说明

## 总览

WeChat Wingman 是本地运行的 PySide6 悬浮窗应用，由三部分组成：

```text
WeFlow CLI（只读）→ app/worker.py（数据子进程）→ main.py（控制器/队列）
                                                   ├─ core/（模型与分析）
                                                   └─ app/overlay.py（悬浮窗）
```

**没有截图、OCR、鼠标模拟、窗口激活、自动切换或微信数据库写入。** 应用调用本机 WeFlow CLI 获取聊天数据。Windows UI Automation 用于：每秒读取当前聊天输入框标题让悬浮窗跟随；用户点击「填入」时读取/写入当前输入框（不发送）；用户为某会话手动开启自动回复且条件满足时写入候选、聚焦当前输入框并按一次回车发送。后两项由 `app/wechat_input.py` 封装，发送前必须校验当前会话标题、微信处于前台、输入框为空、生成与自动回复开启、会话在白名单且悬浮窗也查看同一会话。WeFlow 联系人库只由 `app/wechat_contacts.py` 以只读 SQLCipher 连接查询昵称和微信号。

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
- **公开账号自动检索**：`Overlay._switch_to` 调用 `on_chat_opened(title)`；主进程检查白名单、自动检索开关和会话是否为群聊，从 `sessions` 取该联系人的 `username`（wxid），在后台线程中调用 `wechat_contacts.resolve_identity(username)`：只读打开 WeFlow 配置指向的加密联系人库 `contact.db`，用 `cryptography` 解密 WeFlow 配置里的 `contactKey`（PBKDF2-HMAC-SHA256 + AES-GCM），再 `SELECT nick_name, alias ... WHERE username=?`。只把**微信昵称**和**微信号**作为查询词，`remark`/会话显示名不参与；每个词调用一次 `sherlock_lookup.lookup()`，命令通过多个 `--site` 参数限定为 `MAINSTREAM_SITES` 中的 11 个主流平台（GitHub、Twitter、Instagram、YouTube、Reddit、TikTok、LinkedIn、Telegram、Pinterest、threads、Bluesky），不再扫描 Sherlock 默认的数百个站点；`lookup()` 捕获原始字节并按 UTF-8/系统编码/GB18030/CP936 兼容解码，同时给子进程设置 UTF-8 输出环境，避免 Windows 中文 stdout 乱码；同时调用 `cn_lookup.lookup()` 查询微博与哔哩哔哩公开接口：微博通过匿名访客 cookie 查 `screen_name` 资料，哔哩哔哩获取基础 cookie 后搜索 `bili_user`，只保留昵称完全一致的用户。两路结果按站点和 URL 合并去重并标注来源（`via`），国内平台结果通过稳定排序置顶；某一平台失败写入 `warnings`，只有某查询词的 Sherlock 与国内平台都失败才计入该词失败，所有查询词都失败才显示错误。没有可用查询词时直接提示，不回退到显示名。结果通过线程安全队列回到 `tick`，写入 `config.json` 的 `sherlock_lookups` 并刷新 `Overlay`；`_render_sherlock` 过滤含 U+FFFD 的旧条目，将有效的国内/海外结果分组后全部写入可滚动的 `QTextBrowser`，仅点击链接时用系统浏览器打开。同一会话同时只运行一次；自动打开时已有带 `queries` 的结果不会重跑，旧版按显示名保存或含 U+FFFD 乱码的结果在自动检索开启时会重查一次。用户点结果下方「重新检索」时，`Overlay._retry_sherlock` 调用 `main.retry_sherlock(title)`：重新校验标题属于白名单私聊、`sessions` 已加载且有该联系人的 `username`，不受自动检索开关和已有结果限制，加入 `_sherlock_running` 后再次运行同样的联系人身份解析与 11 站及国内平台查询，结果显示为「检索中…」并禁用按钮，完成后覆盖保存并刷新；正在运行时再次点击不会启动第二个线程。该线程不操作微信、不移动鼠标。
- **悬浮窗 `app/overlay.py`**：Qt 界面、会话列表、白名单、设置、回复卡片、关系雷达。它不依赖已删除的 capture/fill/ocr 模块；填入委托给 `app.wechat_input`。
- **模型调用 `core/`**：提示词组装、Jev 判断、候选起草、排序、关系信号和关键信息提取、自我蒸馏。模型密钥优先读取环境变量。`core/time_context.py` 在每次调用时提供本机日期、星期、时间和 UTC 偏移；Jev 的 `chat.current_time` 与通用模型/起草系统提示词都会携带它，不落盘。回复、开场和换话题按设置追加适量或禁用 emoji 的表情规则。
- **对方所在地天气 `core/weather_context.py`**：`main.weather_for_model()` 在 `analyze_bg` 和 `opener_bg` 中按 `weather_enabled` 读取天气。先用 `infer_weather_location()` 从对方消息（只取 `who=="her"`，需要定位动词线索）、对方朋友圈定位/文本、用户填写的关键信息备注中识别城市；识别不到时才用 `weather_city` 作为备用城市；两者都没有则不查询，不再按本机网络出口自动定位。城市非空时才调用公开 JSON 接口 `https://wttr.in/<城市>?format=j1&lang=zh`，只取当前天气、体感温度、湿度、风速与当天高低温/降水概率。结果按城市在进程内缓存约 30 分钟，失败缓存 5 分钟并返回空字符串；天气文本由 `with_current_time(..., weather=...)` 注入系统提示词，Jev 通用判断通过 `state.chat.weather` 读取，起草和开场也走同一入口。不会发送聊天内容，也不写入配置或日志正文。`full_history` 统一返回内部格式 `(who, sender, text)`，进入模型前再转成 `(who, text, name)`。

## 数据来源与失败处理

- WeFlow CLI 的位置顺序：`WEFLOW_CLI` 环境变量 → `~/.weflow-cli/weflow.cmd` → PATH 中的 `weflow-cli` / `weflow`。
- 每次 CLI 调用带超时；输出按 JSON 解析。任何失败都转为 `WeFlowError`，由 worker 以 `reader` 事件把可读错误发到界面，不静默崩溃。
- 会话读取失败不会影响其他白名单会话；恢复后发送 `reader` 成功状态。
- 微信升级导致的 `READ_FAILED` / 密钥错误会提示用户运行 `weflow-cli dbkey --scan --save --time-budget 25` 后重试。应用不自行扫描密钥。
- 联系人库读取失败（配置缺失、`lock:` 无法解密、数据库不存在或无该联系人）会在该会话的 Sherlock 提示中显示原因；应用不会回退到备注或显示名检索。

## 本地数据

- 不创建聊天数据库；不截图、不缓存消息图片。
- 手动「填入」或自动回复时只在内存中临时读取微信当前会话标题和输入框草稿（用于防止串会话、保留原草稿/确认输入框为空），写入并回读校验后不保存、不上传；不调用微信数据库。
- 当前会话跟随线程只读取微信输入框控件的标题（`Name`）用于匹配白名单会话，不保存标题历史。
- 联系人解析只读打开 WeFlow 的 `contact.db`（`mode=ro` + `PRAGMA query_only=ON`），只取 `nick_name`、`alias`，不复制、不修改数据库，也不读取备注用于查询。
- `config.json` 保存白名单、忽略列表、目标关系、用户填写/提取的关键信息、窗口与模型设置等配置；`sherlock_lookups` 还会保存 wxid、昵称/微信号查询词、结果 URL 与时间，供再次打开时展示。
- 旧版可能遗留 `messages.sqlite3`；`delete_local_chat` / `clear_all_local_history` 只清理该遗留缓存，不影响微信、WeFlow 或当前配置。
- 日志记录运行状态、会话标题和错误类型，不记录聊天正文或模型密钥。

## 依赖边界

- 运行依赖：PySide6-Fluent-Widgets、pillow、sherlock-project、uiautomation（及传递依赖 comtypes）、sqlcipher3-wheels、cryptography 和模型 SDK（openai、typesafe-sdk、anthropic、google-genai）。
- 外部依赖：用户自行安装的 WeFlow CLI（不随项目分发）。
- 已移除：RapidOCR、onnxruntime、windows-capture、winsdk、app.capture、app.ocr、app.fill、app.media、app.history_reader、app.debugwin、app.chatapps 及鼠标/窗口探针。`app.fill` 的鼠标模拟不再存在；`app.wechat_input` 只通过 UI Automation 做用户点击后的输入框写入，以及用户显式开启自动回复且微信在前台时的受保护回车发送。
