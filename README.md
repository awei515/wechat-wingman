# WeChat Wingman

**聊天数据只读的微信聊天副驾。** 它通过本机 [WeFlow CLI](https://github.com/zhuobichen/weflow-cli) 读取你指定的会话，给出有依据的回复建议和关系参考，**不截图、不 OCR、不移动鼠标、不切换微信窗口；默认不自动发送消息**；只读跟随你当前在微信里打开的白名单会话，并只切换悬浮窗自己的显示内容；只有你点「填入」时写入微信当前会话的输入框，或为某个白名单会话手动开启「自动回复」后由 UI Automation 写入候选，并在微信已在前台时聚焦输入框发送回车。

另有一个可选的**抖音网页版私信浏览器扩展**：由你自己打开并登录抖音，进入私信页后扩展自动在页面右侧显示面板，只读取当前会话（生成时会自动向上翻该会话的历史消息），按相同备注共享微信/抖音的关键信息和关系记忆，生成回复候选或主动开场并填入输入框，由你自行按回车发送；它不会自动打开浏览器、读取其他会话或自动发送。

[![tests](https://github.com/awei515/wechat-wingman/actions/workflows/tests.yml/badge.svg)](https://github.com/awei515/wechat-wingman/actions/workflows/tests.yml)

> 只处理你自己设备上、自己有权查看的聊天。聊天正文只存在 WeFlow 与内存中；WeChat Wingman 不建立聊天数据库。只有你加入分析白名单，并且当前微信会话出现对方新消息、或你点了「回复」/「发起聊天」时，才会把该会话的上下文发送给你配置的模型服务。

## 能做什么

- **WeFlow 只读读取**：从本机 WeFlow CLI 读取会话列表和聊天记录，不再依赖屏幕截图或微信窗口是否可见。
- **只分析白名单**：只有加入白名单的会话才会被读取、分析或发送给模型；其他会话直接跳过。
- **新消息自动生成建议，也可手动生成**：当前在微信打开的白名单会话收到对方新消息，且悬浮窗也在查看同一会话时，自动生成 3 条候选回复并排序；也可随时点「回复」或「发起聊天」。你可以复制，或在微信当前打开同一会话时点「填入」写进输入框，再自行检查发送。
- **换个话题、按会话自动回复**：聊天页的「换个话题」生成 3 条先轻轻接住对方、再自然转向的候选；「自动回复」可按当前会话单独开启（默认关闭）。开启后，只有生成建议和自动回复都开启、会话在白名单、微信当前打开的是同一会话、微信处于前台且输入框为空时，才会由 UI Automation 写入推荐候选并聚焦输入框发送回车；标题不一致、微信不在前台、输入框已有草稿、权限不够或关闭生成时都不会发送；不切换会话、不抢鼠标、不点击发送按钮。
- **不抢鼠标、不操作微信**：不激活窗口、不滚动、不点击、不抢占鼠标；应用只读当前聊天输入框的会话标题，让悬浮窗的查看对象跟随到对应白名单会话，不会切换你在微信里看到的会话。只有你点「填入」或开启该会话自动回复且满足条件时，才用 Windows UI Automation 写入输入框；自动回复发送时只会在微信已是当前前台窗口时把键盘焦点移到当前输入框并按一次回车，不会切换会话、点击或把按键送到其他窗口。
- **关系与关键信息**：每个会话单独设置目标关系；年龄、生日、所在地、职业等关键信息可从聊天中保守提取，也可手动修改。关键信息属于配置，不是聊天数据库。微信与抖音使用相同联系人备注时，两边的关键信息、关系阶段和目标关系互通（仅在本机配置中共享）。
- **朋友圈与互动信号**：通过 WeFlow 读取缓存朋友圈，结合回复速度、主动发起、提问比例、消息长度等给出参考性互动信号和 1–100 分。这是规则提示，不是“好感度真相”。
- **自我蒸馏与 emoji 开关**：从你在白名单会话里的发言提炼说话风格卡，让建议更接近你自己的口吻；可重新生成或手动修改。设置里可开关「回复中使用 emoji」（默认开启）：开启时回复、开场和换话题候选可适量使用常见 emoji，关闭时完全不使用。
- **当前时间感知**：每次判断、排序、起草回复/开场以及 Jev 状态里，都会带上本机当前日期、星期和 UTC 偏移，模型能正确理解“今天、明天、周末、周几”等相对时间；不会保存进配置或聊天记录。
- **对方所在地天气（可选）**：开启后，每次判断、排序、起草回复/开场都会带上对方所在地的天气、当天高低温与降水概率。应用优先从对方的聊天消息（如“我在成都”）、对方朋友圈定位和你填写的“关键信息”备注中识别城市，不会用你的消息或本机网络出口推断；识别不到时才使用设置中的备用城市，备用城市也留空则不参考天气。天气结果只缓存在内存约 30 分钟，获取失败时不会让模型凭空猜天气。会向公开服务 wttr.in 发送识别出的城市名（不发送聊天内容），可在设置中关闭。
- **抖音网页版私信（可选浏览器扩展）**：在 Edge/Chrome 中加载 `extension/douyin-assistant` 后，你自行打开抖音私信页，页面右侧会自动出现悬浮面板；它只读取当前会话，生成时会自动向上翻当前会话的历史消息（最多保留 120 条，并恢复原来的滚动位置），并按相同备注复用微信侧的关键信息、关系阶段和目标关系；调用本机 Wingman 生成回复候选或主动开场，点击「填入输入框」后由你自行按回车发送。不会自动打开/登录抖音、切换会话或自动发送。详见 [extension/douyin-assistant/README.md](extension/douyin-assistant/README.md)。
- **窗口管理**：可调整大小、置顶开关、紧凑模式；关闭悬浮窗不会影响微信使用。
- **清理旧版缓存**：保留“删除本机记录 / 清空全部本地聊天记录”按钮，仅用于清理旧版本可能遗留的 `messages.sqlite3`，不会碰微信、WeFlow 或当前设置。

## 使用方式

1. 打开微信并登录，启动 WeChat Wingman。应用启动后不会点击或切换微信。
2. 在悬浮窗里打开 **分析白名单**，勾选你允许读取的会话，保存。
3. 在悬浮窗的会话列表里选择要分析的会话；应用也会只读发现你在微信里当前打开的白名单会话，并只切换悬浮窗的查看对象。
4. 当前微信会话收到对方新消息、且悬浮窗正在查看同一白名单会话时，会自动生成建议；也可在需要时点 **回复**；想主动开场时点 **发起聊天**；想自然转向时点 **换个话题**。建议生成后可以复制；把微信切到对应会话后点 **填入**，候选会追加到当前输入框，检查后再发送。需要自动发送时，在聊天页开启当前会话的 **自动回复**；应用只会在微信仍打开该会话、输入框为空且你已授权时发送推荐候选。
5. 如需完整历史、朋友圈或互动信号，请确认 WeFlow CLI 已安装并完成初始化；否则相关读取会失败并显示错误。
6. 如需抖音网页版私信：启动本机 Wingman，按下方说明在浏览器加载扩展，然后自己打开 `https://www.douyin.com/chat` 并进入会话；面板会在页面右侧自动出现。需要回复时点「生成候选」，想主动开场时点「主动开场」；生成前会自动向上翻当前会话历史并恢复位置，也可点「翻历史」手动加载。面板会显示识别到的联系人备注，与微信备注相同时共享关键信息、关系阶段和目标关系。生成后点击「填入输入框」，检查后由你按回车发送。

### 不会做的事

- 不截屏、不做 OCR、不读取剪贴板、不模拟鼠标、不自动切换会话；除只读当前会话标题，以及点击「填入」/自动回复时读取输入框草稿外，不读取微信窗口内容。只读读取白名单会话，并只为当前会话（收到对方新消息或你手动触发时）调用模型。
- 默认不自动发送消息；自动回复必须由你在具体白名单会话里手动开启，且必须同时满足生成建议开启、悬浮窗与微信当前会话一致、微信处于前台、输入框为空等条件，才会发送推荐候选。不切换会话、不激活窗口、不抢占鼠标；自动回复发送时仅在微信已在前台时聚焦当前输入框并按一次回车，不会向其他窗口发送按键。
- 不修改微信数据库；只在你点击「填入」时写入当前会话的输入框，或在你开启该会话自动回复且条件满足时通过 UI Automation 写入候选并聚焦输入框发送回车；不操作语音、转账、红包、好友或群聊管理。
- 不导入或导出聊天记录文件；WeFlow 的数据库和密钥由 WeFlow 自己管理。
- 抖音网页版私信由独立浏览器扩展处理：只读取你**当前打开的当前会话**可见文本，并在生成时自动向上滚动该会话的消息区加载历史（最多保留 120 条）；把当前会话备注名和消息发送到本机 `127.0.0.1:18765`，用于按同名备注匹配微信/抖音共享记忆。不读取 Cookie、其他会话或其他网站，不自动发送。填入输入框后需要你检查并自行按回车。

## 前置条件

- Windows 10/11。
- Python 3.10–3.12（推荐 64 位 Python 3.12）。
- **必需：**本机已安装并初始化 [WeFlow CLI](https://github.com/zhuobichen/weflow-cli)（其自身需要 Node.js 和 Python）。WeChat Wingman 通过 `weflow.cmd` / `weflow-cli` 调用它。
- 一个 OpenAI 兼容 / DeepSeek / Anthropic / Gemini 模型 API Key。没有 Key 时无法生成 AI 建议，但仍可查看会话和关系页面。
- 可选：Edge 或 Chrome 浏览器，用于抖音网页版私信扩展。

> WeChat Wingman 不直接解密微信聊天数据库，也不负责安装、初始化或重新扫描 WeFlow 密钥。如果会话读取报错，请在微信升级后按 WeFlow 文档重新扫描密钥。

## 安装

```powershell
git clone https://github.com/awei515/wechat-wingman.git
cd wechat-wingman
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`install.ps1` 会选择 Python 3.10–3.12，在 `%LOCALAPPDATA%\WeChatWingman\venv` 创建独立虚拟环境并安装 `requirements.txt` 中的依赖。可用环境变量 `WECHAT_WINGMAN_VENV` 覆盖虚拟环境路径。

启动：

```powershell
powershell -ExecutionPolicy Bypass -File .\start-local-ai-chat.ps1
```

脚本等待微信主窗口出现后再启动应用；微信退出时自动结束。应用本身不会激活、点击或切换微信窗口；它会只读跟随当前白名单会话来更新自己的显示，只有你点「填入」时才写入当前会话输入框。

可选：登录后自动启动。

```powershell
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1
```

取消：

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall-autostart.ps1
```

也可以直接手动运行：

```powershell
& "$env:LOCALAPPDATA\WeChatWingman\venv\Scripts\pythonw.exe" main.py
```

### 安装抖音网页版私信扩展（可选）

1. 先启动 WeChat Wingman（本机桥监听 `127.0.0.1:18765`）。
2. 在浏览器打开 `edge://extensions/` 或 `chrome://extensions/`，开启开发人员模式。
3. 点击「加载解压缩的扩展」，选择本仓库的 `extension/douyin-assistant` 文件夹。
4. 自己打开 `https://www.douyin.com/chat` 并进入私信会话；页面右侧会自动显示助手面板。
5. 生成候选前可点「翻历史」测试；点「生成候选」或「主动开场」时会自动向上翻当前会话历史并恢复滚动位置。生成后点击「填入输入框」，检查内容后自行按回车发送。

扩展的安装、隐私边界与排障见 [extension/douyin-assistant/README.md](extension/douyin-assistant/README.md)。

### 配置 WeFlow CLI

请先按 WeFlow CLI 文档完成它自己的初始化（通常包含 `weflow-cli setup`、`init`、`dbkey --scan --save` 等步骤；具体以该工具说明为准）。WeChat Wingman 会寻找：

- `~/.weflow-cli/weflow.cmd`
- PATH 中的 `weflow-cli` / `weflow`
- 环境变量 `WEFLOW_CLI` 指定的路径

如果会话读取时报 `READ_FAILED` 或密钥错误，先确认 `weflow-cli check` 正常，并在微信升级后按 WeFlow 文档重新扫描数据库密钥。

## 首次配置

1. 打开悬浮窗，进入设置填写模型 API Key 与模型名称；也可以使用环境变量 `LLM_API_KEY` / `JEV_API_KEY` 等。需要天气感知时，应用会优先按对方消息、朋友圈和关键信息里的城市识别；识别不到时可在设置中填写备用城市（留空则不参考天气），也可关闭该功能。
2. 打开 **分析白名单**，从 WeFlow 会话列表中勾选允许读取的会话。
3. 在主页或关系页为会话设置目标关系、关键信息和背景。
4. 选择会话；当前微信会话收到对方新消息时会自动生成建议，也可随时点 **回复** / **发起聊天**。

## 数据与隐私

- **不保存聊天数据库。** 应用只把 WeFlow 返回的消息放在内存中用于当前会话分析与显示；重启后重新从 WeFlow 读取。当前白名单会话收到对方新消息时，会自动把该会话上下文发送给模型生成建议；这项自动分析可在设置页关闭。
- `config.json` 保存白名单、目标关系、用户填写的关键信息、窗口状态和模型配置等；请勿提交到 Git。
- **天气**：开启天气感知时，应用会从对方消息、对方朋友圈定位和你填写的“关键信息”备注中识别城市并发送给公开服务 wttr.in 获取天气；识别不到时才发送你填写的备用城市，不按本机网络出口定位，不发送聊天内容、联系人、账号或密钥。结果只在进程内存中缓存约 30 分钟，不写入配置或日志；天气会随日期时间一起发送给模型服务，可在设置中关闭。天气数据来自第三方，仅供参考。
- 模型密钥推荐存放在当前 Windows 用户环境变量中，不写入 `config.json`。
- 旧版本可能遗留 `messages.sqlite3`；新版不再写入它，设置页的清理按钮只删除该旧缓存，不会删除微信、WeFlow 或当前配置。
- 日志只记录运行状态、会话标题和错误信息，不记录聊天正文（除非你主动在排查时提供）。
- 只有白名单会话在你手动生成建议，或当前会话收到对方新消息触发自动生成时，才会发送上下文到所配置的模型服务；发送内容还包括本机当前日期、星期、时间、UTC 偏移，以及开启时的对方所在地/备用城市天气。请阅读对应服务商隐私政策。自动生成只在微信和悬浮窗当前都指向同一白名单会话、且最后一条是对方消息时触发，不会为后台会话调用模型。
- **自动回复**：按会话保存在 `config.json` 的 `auto_reply_permissions`，默认关闭；只对白名单会话、你手动开启自动回复且生成建议开启时生效，并需要微信当前会话与悬浮窗一致、微信处于前台、输入框为空。发送由 Windows UI Automation 完成：写入候选、把焦点移到当前输入框并按一次回车；不切换会话、不激活窗口、不点击、不移动鼠标，也不会向其他窗口发送按键；候选会先写入输入框，发送后仍会检查输入框是否清空。
- **抖音网页版私信扩展**：扩展只在你打开的抖音私信页读取**当前会话**的消息文本（生成时自动向上滚动的也是该会话历史，最多保留 120 条），并把当前会话备注名一起通过本机回环地址 `http://127.0.0.1:18765` 交给 WeChat Wingman，用于匹配相同备注的微信/抖音共享记忆（关键信息、关系阶段、目标关系）；本机桥要求请求带 `X-Wingman-Client: douyin-extension`，只监听 `127.0.0.1`，不接受其他来源。扩展不读取 Cookie、登录凭证、其他会话或其他网站，不保存数据；生成回复候选或主动开场后需要你点击「填入输入框」并自行按回车发送。扩展请求会使用你当前配置的模型服务，聊天上下文发送行为遵循本说明中的模型隐私边界。
- 关系分、好感度提示、回复速度推断都是基于规则的参考信号，不是对真实心理的判定。

完整说明见 [docs/PRIVACY.md](docs/PRIVACY.md)。

## 卸载 / 清理

- 关闭自动启动：运行 `uninstall-autostart.ps1`，或删除注册表项 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\WeChatWingmanAutoStart`。
- 清理旧版缓存：设置页底部「清空全部本地聊天记录」，或主页「删除本机记录」。
- 删除模型密钥：删除当前用户环境变量里的 `LLM_API_KEY`、`JEV_API_KEY`、`JUDGE_API_KEY`、`VISION_API_KEY`、`WEFLOW_CLI` 等。
- 卸载程序：结束监视脚本与 `main.py` 进程，删除项目目录和 `%LOCALAPPDATA%\WeChatWingman` 虚拟环境即可。

## 常见问题

**应用显示没有会话或读取失败？** 确认 WeFlow CLI 可用：`weflow-cli --version`、`weflow-cli check`；确认 WeFlow 的聊天数据目录和密钥有效。微信或 WeFlow 升级后可能需要重新运行 `weflow-cli dbkey --scan --save`（具体以 WeFlow 文档为准）。

**应用会跟着我在微信里切换的会话吗？** 会，但只切换悬浮窗的查看对象：应用每秒只读当前聊天输入框的标题，发现它是白名单会话时，让悬浮窗只读跟随过去，不点击、不切换微信。若没有跟随，请确认会话在白名单里、显示标题非空且与 WeFlow 会话标题一致；你也可以随时在悬浮窗自己的列表里手动选择。

**消息会自动发出去吗？** 默认不会。你可以在某个白名单会话的聊天页开启「自动回复」，开启后应用会在微信当前仍打开该会话、微信处于前台、输入框为空、生成建议开启且悬浮窗也显示同一会话时，通过 UI Automation 写入候选、聚焦输入框并按一次回车发送该次自动生成建议中排序第一的候选；其他情况仍需要你复制，或点击「填入」写进当前微信输入框后手动发送。切换会话、微信不在前台、输入框已有草稿、微信标题不一致或权限关闭时会拒绝发送。

**界面会遮挡微信或抢焦点吗？** 悬浮窗可以置顶、调整大小或关闭；它不会移动鼠标、切换会话或主动激活微信。「填入」通过 UI Automation 写入当前会话输入框；若微信当前不是悬浮窗选中的会话，会拒绝填入并提示，避免串会话。开启自动回复时也会先校验微信当前会话标题、微信是否在前台与输入框为空；只有微信本来就是当前前台窗口时，才会聚焦输入框并按一次回车，悬浮窗自己不会把微信拉到前台。安装时可选的自启动只会启动应用本身。

**抖音扩展面板不出现 / 提示无法连接本机助手 / 没共享到微信记忆？** 确认 WeChat Wingman 正在运行、扩展已启用、地址是 `https://www.douyin.com/chat` 下的具体私信会话，并检查 `http://127.0.0.1:18765/health` 是否返回 `"ok":true`；修改扩展后需在扩展管理页重新加载并刷新页面。共享记忆要求微信和抖音两边的备注名去掉首尾空格和零宽字符后完全一致；面板会显示识别到的备注名。详见 [extension/douyin-assistant/README.md](extension/douyin-assistant/README.md) 与 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

**WeFlow 提示 `READ_FAILED` / 密钥错误？** 先查看 `weflow-cli check`，并在微信升级后重新扫描密钥；本应用不会自动执行扫描或修改微信数据。

**模型返回错误 / 429？** 在设置页检查 API Key、Base URL、模型名和额度；可用“测试模型”确认连接。

更多排障：[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

## 开发

```powershell
# 统一从系统盘虚拟环境运行
& "$env:LOCALAPPDATA\WeChatWingman\venv\Scripts\python.exe" -m unittest discover -s app -t .
& "$env:LOCALAPPDATA\WeChatWingman\venv\Scripts\python.exe" -m unittest discover -s core -t .
```

界面测试可设置 `QT_QPA_PLATFORM=offscreen`。测试使用 mock，不读取真实聊天数据库。

目录结构：

```text
app/            只读 WeFlow 适配、当前会话跟随、悬浮窗、设置、文本对齐、手动填入输入框
core/           提示词、模型调用、关系信号、关键信息提取、自我蒸馏
docs/           架构、隐私和排障文档
extension/      可选浏览器扩展（抖音网页版私信；只填入输入框，不自动发送）
tools/          图标与模型接线示例
main.py         应用入口与控制器（WeFlow 只读；手动填入不发送；按会话手动开启自动回复后受保护发送）
install.ps1     安装 Python 依赖
start-local-ai-chat.ps1    监视微信并托管应用
install-autostart.ps1      注册登录自启动
```

架构说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
变更记录：[CHANGELOG.md](CHANGELOG.md)

## 参考项目与许可证

本项目参考或使用了以下公开项目；完整清单、用途说明与未直接集成代码的调研对象见 [REFERENCES.md](REFERENCES.md)。

- **直接上游**：[LACERBA/local-ai-chat](https://github.com/LACERBA/local-ai-chat)、[jev-chat-windows](https://github.com/jev-chat/jev-chat-windows)、[jev-chat-JARVIS](https://github.com/jev-chat/jev-chat-JARVIS)、[LACERBA/jev-chat-windows-hzh-20260928](https://github.com/LACERBA/jev-chat-windows-hzh-20260928)
- **方法与技能参考**：[goutoujunshi](https://github.com/shengjidaguai-china/goutoujunshi)、[goutoujunshi-chat](https://github.com/shengjidaguai-china/goutoujunshi-chat)、[ChatLab](https://github.com/ChatLab/ChatLab)、[relationship-candlestick-lab](https://github.com/ZhenyuanPAN822/relationship-candlestick-lab)
- **数据与运行依赖**：[weflow-cli](https://github.com/zhuobichen/weflow-cli)、[WeFlow](https://github.com/hicccc77/WeFlow)
- **输入框/自动回复依赖**：[uiautomation](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows)（Windows UI Automation 封装；点「填入」时只写入输入框；按会话手动开启自动回复且条件满足时写入候选、聚焦输入框并发送回车）
- **抖音网页版私信调研**：[douyin-ai-bot](https://github.com/hty666-blip/douyin-ai-bot)（MIT；调研抖音网页版私信 DOM、消息项/输入框选择器与人工确认边界；本扩展未拷贝其代码）
- **早期调研（未直接集成）**：[WeChat-ClaudeCode-MCP](https://github.com/SsssssSynqa/WeChat-ClaudeCode-MCP)、[wxauto](https://github.com/cluic/wxauto)

> 说明：`LACERBA/local-ai-chat` 是历史署名上游，目前公开访问返回 404；其可公开访问的 Jev Windows 分支见上方 `LACERBA/jev-chat-windows-hzh-20260928`。

本项目自身代码以 **MIT** 协议开源，上游原始版权、许可证和第三方声明保留在 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。

发布包内打包的 `PySide6-Fluent-Widgets` 采用 GPLv3 许可（非商用免费；商用需向作者购买商业许可），因此**发布包整体的再分发受 GPLv3 约束**。许可证与第三方声明全文见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。请勿使用上游项目名称或域名暗示由其作者出品或背书。
