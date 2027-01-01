# 更新记录

## 未发布（2027-01-01）

### 抖音网页版私信浏览器扩展（可选）

- 新增可选的 Edge/Chrome 扩展 `extension/douyin-assistant`：用户自行打开抖音网页版并进入私信页后，页面右侧自动显示悬浮面板；只读取**当前会话**可见消息，调用本机 WeChat Wingman 生成候选，点击「填入输入框」后由用户自行按回车发送。不自动打开/登录抖音、不读取 Cookie 或其他会话、不自动切换会话、不自动发送。
- 抖音扩展新增「主动开场」：即使最后一条是你发的或当前会话暂无历史，也能生成 3 条主动开场候选（无历史时为通用开场白）；仍只使用当前会话可见消息，不读取联系人主页/朋友圈，不自动切换会话或发送。本机桥 `/api/douyin/draft` 支持 `mode=opener`，`main.douyin_draft(mode="opener")` 复用 `draft_openers()`。扩展版本升至 `0.1.1`。
- 抖音扩展新增按相同备注共享微信记忆：扩展读取当前私信会话备注名并在请求中传 `contact`；`settings` 对微信/抖音的 `wechat:*`/`douyin:*` 配置键读写同步，读取时合并两边缺失的关键信息、关系阶段和目标关系（不影响 kakaotalk）；`main.douyin_draft` 使用共享关系/关键信息并按现有规则保守提取；`normalize_chat_title` 忽略零宽字符。
- 抖音扩展新增自动翻历史：点击「生成候选」或「主动开场」时自动向上滚动当前会话消息区加载历史（最多 30 步、保留最近 120 条），按消息重叠合并去重并在结束后恢复滚动位置；面板新增「翻历史」按钮、显示识别到的联系人备注和已缓存条数；本机桥消息上限提升到 120。扩展版本升至 `0.1.2`。
- 抖音扩展新增按备注手动开启的「自动发送」「自动回复」：开关保存在浏览器 `chrome.storage.local`（不保存消息文本），默认关闭；自动发送在生成候选/主动开场或点击填入输入框后发送第 1 条；自动回复只处理开启后收到的对方新消息，要求输入框为空、当前私信页是可见标签页，不可见期间收到的消息不会在切回后补发；发送通过点击抖音页面自身的发送按钮完成，不切换会话、不通过回车绕过页面限制；生成期间切换会话会丢弃本次结果；新增 `storage` 权限，扩展版本升至 `0.1.3`。同步更新 README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、扩展 README 及测试。
- 抖音扩展新增全局「自动回复全部私信（自动切换）」：默认关闭，保存在 `chrome.storage.local`；开启后记录会话列表与未读/预览快照，只处理开启后出现的新消息；检测到未选中会话有新消息、输入框为空、当前私信页为可见标签页时，自动点击会话并回复第 1 条候选，处理期间停留在该会话；全局开启时当前备注开关只读。扩展版本升至 `0.1.4`。同步更新 README、扩展 README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING 及测试。
- 修复抖音自动发送点击发送按钮时 `button.click is not a function`：发送按钮的匹配节点可能是 SVG 图标而非 HTML 按钮，新增 `clickControl` 兼容查找可点击父元素与派发 pointer/mouse 事件后点击；扩展版本升至 `0.1.5`。
- 修复全局自动回复的自触发、误切换与自动发送失败：会话标题节点只取第一行，避免把未读数和时间当成备注名；选中会话识别增加抖音实际使用的 `curConversation` 类名；发送按钮（SVG）直接派发 pointer/mouse/click 事件，不再先对无事件的父级提前返回。扩展版本升至 `0.1.6`。
- 新增 `app/local_bridge.py`：在 `127.0.0.1:18765` 提供只接受 `X-Wingman-Client: douyin-extension` 的本机桥（`/health`、`/api/douyin/draft`），限制 CORS 来源、请求体大小与消息条数/长度；`main.py` 增加 `douyin_draft()`，复用当前模型、Jev 判断、时间/天气、关系背景与风格设置。
- 新增扩展 README、主 README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 说明；新增 `app/test_local_bridge.py` 与 `app/test_douyin_extension.py`，覆盖本机桥来源/异常边界、候选过滤和扩展静态行为。

### 取消公开账号检索

- 按用户要求移除公开账号检索功能：删除 `app/cn_lookup.py`、`app/wechat_contacts.py` 及对应测试；移除 `main.py` 检索线程/队列/缓存与 `on_chat_opened`/`retry_sherlock`；移除 `overlay.py` 结果框、设置开关和「重新检索」入口。
- 移除 `config.json` 的 `sherlock_auto` 与 `sherlock_lookups` 读写，并清理本机配置中的旧键；`requirements.txt` 删除 `sqlcipher3-wheels`、`cryptography` 等仅用于联系人检索的依赖；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 同步移除相关说明。

### 公开账号检索仅保留国内三平台并压缩结果区（已取消）

- 公开账号检索范围改为仅**抖音、快手、微博**三个国内平台：抖音、快手通过公开搜索索引定位主页，微博通过匿名访客资料接口并在必要时用公开搜索索引补查；只接受这三个平台的主页链接，不再检索 GitHub、Twitter、Instagram、YouTube、Reddit、TikTok、LinkedIn、Telegram、Pinterest、threads、Bluesky 及哔哩哔哩。
- 移除 `sherlock-project` 运行时依赖和旧的 `app/sherlock_lookup.py` 模块；`app/cn_lookup.py` 直接返回三平台结果，仍只处理白名单私聊，结果可能误报。
- 结果框改为紧凑可滚动区域（最高 96px）；旧版含海外平台/哔哩哔哩、乱码或按显示名保存的缓存会在自动检索开启时重查一次；界面、设置提示、README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 同步更新。
- 测试覆盖三平台解析、搜索回退、部分/全部失败、重试、缓存过滤和紧凑渲染。


### 自动回复发送修复

- 修复自动回复只写入候选、不实际发送的问题：微信 4.x 的「发送」按钮对 `InvokePattern` 是空操作。`app/wechat_input.py:send_wechat_message` 改为先回读输入框，确认微信窗口处于前台、当前会话标题一致且输入框为空，写入候选并校验，再通过 UI Automation 将焦点移到当前输入框并按一次 `{Enter}`，随后确认输入框清空。
- 新增 `_wechat_is_foreground` 守卫：微信不在前台时不写入输入框、不发送回车；不切换会话、不激活窗口、不点击、不移动鼠标，也不会向其他窗口发送按键。
- 更新 `app/test_wechat_input.py`，覆盖前台拦截、焦点失败、回车发送与清空校验；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、NOTICE 同步说明新的发送方式。

### emoji 表情开关

- 设置页「回复偏好」新增「回复中使用 emoji」开关（默认开启）。开启时，回复、开场和换话题候选中可以适量使用常见 emoji（每条 0-2 个，不每条都加，严肃或难过的话题少用或不用）；关闭时完全不用 emoji 或颜文字。
- `core/draft.py` 的 `draft_candidates`、`draft_openers`、`draft_topics` 和 `core/engine.py:analyze` 新增 `emoji` 参数，`main.py` 按设置传入；表情规则以系统提示词追加，不改变候选排序、自动回复守卫或数据读取边界。
- 新增 emoji 提示词、设置保存与关闭 emoji 测试；更新 README 与架构说明。

### 公开账号检索结果显示与乱码修复

- `Overlay._render_sherlock` 不再只显示前 8 条：全部结果放入可滚动的 `QTextBrowser` 中，微博、哔哩哔哩等国内平台结果置顶并分为「国内平台」「海外平台」两组；链接仅在用户点击时由系统浏览器打开。
- 修复 Windows 中文环境下 Sherlock 子进程按 GBK/CP936 写 stdout、应用却按 UTF-8 解码导致的 U+FFFD 乱码：`sherlock_lookup.lookup` 改为捕获原始字节，优先 UTF-8，回退系统编码/GB18030/CP936，并给子进程设置 `PYTHONIOENCODING=utf-8`/`PYTHONUTF8=1`；解析与合并时跳过含替换符的条目。
- 旧缓存中含 U+FFFD 的结果在界面隐藏且不计入数量；自动检索开启时，`on_chat_opened` 会对这类旧缓存重查一次，也可手动点「重新检索」覆盖。
- 新增 GBK 输出解码、解析过滤、国内结果置顶/全部展示、乱码旧缓存重查与隐藏测试；更新 README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING 说明。

### 按会话自动回复与「换个话题」

- 聊天页新增「换个话题」按钮：通过 `core/draft.py` 的 `draft_topics` 生成 3 条候选，要求先轻轻接住对方上一句，再自然转向新话题；保留关系、关键信息、风格、时间和天气上下文，不自动发送，手动生成请求不触发自动回复。
- 聊天页新增按会话的「自动回复」开关，默认关闭，持久化在 `config.json` 的 `auto_reply_permissions`，不会打开或修改白名单；开关状态、不可用原因和发送结果在聊天页显示。
- 自动回复只处理自动生成的新消息建议：`start_analyze(..., automatic=True)` 记录请求版本，`drain` 在结果到达后调用 `maybe_auto_send`；只有生成建议开启、会话在白名单且未忽略、该会话已开启自动回复、悬浮窗与微信当前会话一致、输入框为空、结果非手动请求且不需要「本轮无需回复」时才发送。
- `app/wechat_input.py` 新增 `send_wechat_message`：用 UI Automation 校验微信 `chat_input_field` 的标题与输入框为空，写入推荐候选并回读校验，再聚焦输入框发送一次回车（早期尝试的发送按钮 `InvokePattern` 在微信 4.x 为空操作，修复见顶部）；发送成功前会等待并回读输入框清空；输入框已有草稿或微信不在前台时绝不覆盖。不切换会话、不激活窗口、不点击、不移动鼠标。
- 新增自动回复发送守卫、drain 集成、UIA 发送拒绝条件、`draft_topics` 提示与候选测试；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、NOTICE 同步说明新的默认边界与受保护自动发送条件。

### 国内平台公开账号检索

- 新增 `app/cn_lookup.py`：在原有 11 个主流平台之外，用同一组微信昵称/微信号查询微博与哔哩哔哩公开账号。微博通过匿名访客 cookie 查询 `screen_name` 公开资料；哔哩哔哩获取基础 cookie 后使用公开搜索接口，只保留昵称完全一致的用户。不登录账号、不保存 cookie、不访问微信。
- `main._sherlock_record` 同时调用 Sherlock 与国内平台并按站点/URL 合并去重；某一平台失败保留其他结果并写入 `warnings`，查询词的 Sherlock 与国内平台都失败才计入失败，所有查询词均失败才报错。国内结果同样标明来源和查询词，保存在 `sherlock_lookups`。
- 设置页、搜索结果和「重新检索」说明同步标注微博/B站；仍只处理白名单私聊，旧版结果与重新检索逻辑不变。
- 新增 `app/test_cn_lookup.py` 及国内平台合并/部分失败测试；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 同步更新。

### Sherlock 只查主流平台

- 自动 Sherlock 公开账号检索不再使用默认全量站点列表，而是通过多个 `--site` 参数限定为 11 个主流平台：GitHub、Twitter、Instagram、YouTube、Reddit、TikTok、LinkedIn、Telegram、Pinterest、threads、Bluesky；减少等待时间与误报噪音。
- 同步更新设置页提示、Sherlock 结果提示、README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES 与 NOTICE；新增命令构造测试。

### 天气感知

- 新增 `core/weather_context.py`：通过公开接口 `wttr.in` 获取当前天气、体感温度、湿度、风速与当天高低温/降水概率，按城市缓存约 30 分钟；获取失败缓存 5 分钟并安全退回为不带天气，不阻塞建议生成。
- 天气文本在一次请求中与当前时间一起注入 Jev 通用判断、候选排序、回复起草、开场起草的系统提示词；Jev 状态增加 `chat.weather`。提示词明确要求没有天气信息时不得编造。
- 设置页新增「生成建议时参考对方所在地天气」开关与可选的**备用城市**输入；城市优先从对方消息、对方朋友圈定位/文本和你填写的“关键信息”备注识别，识别不到时才使用备用城市，备用城市也留空则不查询，不再按本机网络出口自动定位。配置写入 `weather_enabled` / `weather_city`；只发送城市名给 wttr.in，不发送聊天内容，不把天气写入配置或日志正文。
- 修复 WeFlow 历史消息在分析与开场请求中的格式错位：`full_history` 统一返回内部 `(who, sender, text)`，进入模型/起草前再转为 `(who, text, name)`；聊天正文不再落入 `name` 字段。
- 天气相关测试共 26 项（含对方消息/朋友圈/关键信息/备用城市/历史格式集成），并更新只读模式测试；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 同步说明。

### 当前时间感知

- 新增 `core/time_context.py`：每次判断、排序、起草回复/开场时，把本机当前日期、星期、时间和 UTC 偏移加入默认提示词；Jev state 增加 `chat.current_time`，通用判断、候选排序与 Jev 都能正确理解“今天/明天/周末/星期几”。
- 时间只在请求内按需生成，不保存到配置、日志或聊天记录；新增 7 项时间上下文、Jev state、起草/判断提示词测试，README、ARCHITECTURE、PRIVACY 同步说明。

### 新消息自动生成回复建议

- 当前在微信打开的白名单会话收到对方新消息，且悬浮窗也在查看同一会话时，自动在后台生成回复建议；仍只在白名单、最后一条为对方消息且生成开关、模型就绪时触发，同一版本不重复，忙时不排队。
- 后台会话、悬浮窗手动查看的其他会话、最后一条是自己发的消息都不会触发模型；自动生成只更新界面，不发送、不切换会话、不移动鼠标、不激活微信。
- 新增 `main.maybe_auto_analyze()` 与 7 项单元测试；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING 与界面文案同步说明自动生成与不自动发送的边界。

### 候选「填入」按钮

- 回复/开场候选卡片新增「填入」按钮：用户主动点击时，通过 Windows UI Automation 找到微信当前聊天输入框，并仅在微信当前会话标题与悬浮窗选中会话一致时，把候选追加到原有草稿并写回；不发送、不切换会话、不移动鼠标、不激活窗口。
- 输入框不可用、只读、会话标题不一致或回读校验失败时会拒绝填入并提示，避免把候选串到别的聊天；原有草稿会保留并另起一行追加。
- 新增 `app/wechat_input.py`、`uiautomation` 运行依赖和 14 项填入逻辑测试；README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING、REFERENCES、NOTICE 同步说明这条边界。

### 只读跟随当前微信会话

- 新增后台线程 `current_chat_watch`：每秒通过 Windows UI Automation 只读当前聊天输入框的标题（`chat_input_field.Name`），只在该标题属于 WeFlow 会话列表中的白名单会话时，让悬浮窗的查看对象跟随过去；不激活、不点击、不切换微信窗口，也不移动鼠标。
- 悬浮窗新增 `Overlay.follow_chat()`，只更新下拉框与页面内容；用户在悬浮窗里手动查看其他白名单会话时不会被覆盖，直到微信切换到新的白名单会话。
- 当前会话标题只在内存中使用，不写入数据库或日志正文。

### 自动 Sherlock 公开账号检索

- 新增 `app/sherlock_lookup.py` 与 `sherlock-project` 依赖：首次打开一个白名单私聊会话时，通过 `app/wechat_contacts.py` 只读打开 WeFlow 的加密联系人库，用微信昵称和微信号（不使用备注/会话显示名）分别运行 Sherlock，合并去重并标明来源（微信昵称/微信号）。结果以可点击链接显示在悬浮窗中，群聊自动跳过。
- 每个会话只自动检索一次：结果、错误、查询来源、相关 wxid/昵称/微信号和时间保存到 `config.json` 的 `sherlock_lookups`，再次打开只显示已有结果；旧版按显示名保存的结果会按新规则重查一次。设置页有自动检索开关（`sherlock_auto`）。
- 结果下方新增「重新检索」按钮：手动用同一组微信昵称/微信号重跑 11 个主流平台及国内微博、哔哩哔哩并覆盖当前结果，不受自动检索开关和已有结果限制，仍只允许白名单私聊；检索中按钮禁用，失败/无会话信息会显示具体原因。
- 没有可用微信昵称/微信号时提示并跳过，不回退到备注或显示名；部分查询失败保留其他结果并显示警告，全部失败显示错误。不自动打开链接，只有用户单击结果时用系统浏览器打开；不发送聊天正文或备注。
- 新增 `sqlcipher3-wheels` 与 `cryptography` 运行依赖，用于只读连接联系人库与解密 WeFlow 配置里的本地密钥；新增联系人库、当前会话跟随、Sherlock 解析/触发/持久化/界面测试。

### 只读 WeFlow 与无鼠标模式

- **移除截图、OCR、鼠标/键盘模拟与窗口激活**：删除 `app.capture`、`app.ocr`、`app.ocr_windows`、`app.fill`、`app.history_reader`、`app.debugwin`、`app.chatapps`、`app.media` 及旧探针/预览工具；不再随应用安装 RapidOCR、onnxruntime、windows-capture、winsdk。
- **聊天数据只从 WeFlow 只读读取**：数据子进程按白名单轮询 `fetch_sessions` 和 `fetch_chat`，主进程不再自动切换会话、不再检测可见窗口，也不会抢占鼠标。
- **移除自动回复能力**：用户需在悬浮窗里选择会话并主动点击「回复」或「发起聊天」；候选文本由用户自行复制或手动填入后发送（手动「填入」见本页顶部）。移除自动发送、自动化填充和 OCR 相关界面。
- **清理旧版缓存**：不再创建聊天 SQLite；旧的 `messages.sqlite3` 可通过设置页清理，不影响当前配置、微信或 WeFlow 数据。
- 新增 WeFlow 会话轮询去重、只读错误提示与逐会话刷新。
- 重写 README、ARCHITECTURE、PRIVACY、TROUBLESHOOTING 与 CHANGELOG，使其与只读实现一致。
- 测试更新为只读模式、白名单、会话过滤与文本对齐；CI 继续运行 app 与 core 测试。

### 文档与维护

- 新增 `REFERENCES.md`，完整记录直接上游、方法与技能参考、只读数据依赖和早期调研项目；同步更新 README 与 NOTICE 的参考项目清单。
- 新增 `AGENTS.md`，约定每次修改测试通过后提交并推送 `origin main`，并禁止提交本地配置、聊天数据库、日志和密钥。
- 自动 Sherlock 现在只使用 WeFlow 联系人库的微信昵称和微信号；相关依赖与来源已同步登记到 `REFERENCES.md`、`README.md` 和 `NOTICE`。

### 之前已完成的功能

- 项目更名为 **WeChat Wingman**，更新应用标题、更新检查地址、User-Agent、打包名称与文档。
- 分析白名单、每会话目标关系、关键信息自动/手动维护、自我蒸馏风格卡。
- 通过 WeFlow CLI 读取完整聊天历史、朋友圈与规则互动信号（回复速度、主动发起、提问比例、消息长度等；均为参考信号）。
- 悬浮窗支持调整大小、窗口置顶；新增安装、启动、自启脚本与 CI 测试。

### 上游基础

基于 [LACERBA/local-ai-chat](https://github.com/LACERBA/local-ai-chat) 与 [jev-chat-windows](https://github.com/jev-chat/jev-chat-windows) 发展，保留原始 MIT 许可证、NOTICE 与第三方许可说明。
