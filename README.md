# WeChat Wingman

**本地优先的微信聊天副驾。** 它在你的 Windows 桌面上读取当前可见的微信聊天，给出有依据的回复建议，也可以按会话授权自动回复。

[![tests](https://github.com/awei515/wechat-wingman/actions/workflows/tests.yml/badge.svg)](https://github.com/awei515/wechat-wingman/actions/workflows/tests.yml)

> 只处理你自己设备上、自己有权查看的聊天。截图不落盘，聊天记录只保存在本机；只有你明确开启分析的会话，才会把上下文发送给你配置的模型。

## 能做什么

- **实时建议**：在微信旁悬浮显示，读取当前会话的新消息，生成 3 条候选回复并排序，一键填入输入框。
- **只分析白名单**：只有加入分析白名单的会话会被读取、分析或触发模型；其他会话只显示“已跳过”。
- **回复 / 发起聊天**：当前会话最后一条是对方消息时显示“回复”按钮；你想主动开场时用“发起聊天”按钮生成开场白。
- **未回消息提醒**：检测到对方的消息还没有回复时给出提示；尚未回完的消息会在下次回复时一起参考。
- **关系与关键信息**：每个会话单独设置目标关系（普通朋友、暧昧、恋爱等）；年龄、生日、所在地、职业、喜好等关键信息会自动从聊天中保守提取，也可以手动修改。
- **朋友圈与互动信号**（需安装可选的 WeFlow CLI）：读取对方近期朋友圈，结合回复速度、主动发起、提问比例、消息长度等给出**参考性**互动信号和 1–100 分。这个分数是规则提示，不是“好感度真相”。
- **自我蒸馏**：从你在白名单会话里的发言提炼一份说话风格卡，让建议更接近你自己的口吻；可随时重新生成或手动修改。
- **完整历史**：可选通过 WeFlow CLI 读取微信数据库中的完整聊天历史，分析时与实时 OCR 合并；不安装时只使用屏幕上能看到的会话片段。
- **按会话自动回复**：每个会话独立开关；默认关闭。发送前会二次校验会话标题、候选文本、回复版本，默认还要由你确认。
- **窗口管理**：可调整大小的悬浮窗、窗口置顶开关、紧凑模式；关闭时不影响微信使用。
- **本机数据管理**：可删除单个会话的本地记录，也可一键清空全部本地记录；不会删除微信或 WeFlow 的原始数据，也不会清空设置。

## 截图

界面会随版本变化，建议安装后直接查看应用。旧版截图已移除，避免与实际界面不一致。

## 前置条件

- Windows 10 1903+ / Windows 11；微信 Windows 版 4.x（在 4.1.15.56 上开发与测试）。
- **Python 3.10–3.12（推荐 3.12，64 位）**，需要 `python.exe` 在 PATH 中，或安装 `py` 启动器。
- 可选：[WeFlow CLI](https://github.com/zhuobichen/weflow-cli)（Node.js 22.13+、Python 3.10+），用于完整聊天历史、朋友圈和更准确的回复时间信号。
- 可选：一个 OpenAI 兼容 / DeepSeek / Anthropic / Gemini 模型 API Key。没有 Key 时无法生成 AI 建议。

> 关于 WeFlow：WeChat Wingman 不直接解密微信数据库。完整历史与朋友圈功能由你本机运行的 WeFlow CLI 提供；WeChat Wingman 只调用它的命令行接口，不修改微信数据。未安装 WeFlow 时，实时 OCR、白名单、关系、关键信息、手动回复和发起聊天仍然可用。

## 安装

### 1. 获取代码

```powershell
git clone https://github.com/awei515/wechat-wingman.git
cd wechat-wingman
```

### 2. 安装 Python 依赖

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

脚本会：

- 选择一个 Python 3.10–3.12；
- 在 `%LOCALAPPDATA%\WeChatWingman\venv` 创建独立虚拟环境；
- 安装 `requirements.txt` 中的依赖。

默认把虚拟环境放在系统盘（`LOCALAPPDATA`），因为部分 Windows 安全策略会阻止位于其他磁盘的 Python 向微信注入输入事件；这不是 WeChat Wingman 的硬性限制，但这是更稳妥的默认值。可通过 `WECHAT_WINGMAN_VENV` 覆盖。

### 3. 启动

```powershell
powershell -ExecutionPolicy Bypass -File .\start-local-ai-chat.ps1
```

启动后它会在后台等待微信主窗口出现，再启动应用；微信退出时自动退出。日志在 `logs\watcher.log`。

> 第一次手动运行也可以直接运行 `%LOCALAPPDATA%\WeChatWingman\venv\Scripts\pythonw.exe main.py`；但日常使用推荐由上面的脚本托管。

### 4. 可选：登录后自动启动

```powershell
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1
```

这会在当前用户的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 中写入 `WeChatWingmanAutoStart`，不需要管理员权限。取消：

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall-autostart.ps1
```

效果是：**登录 Windows 后自动运行监视脚本；只要微信打开，助手就自动启动。** 关闭应用窗口不会让它重新弹出；需要完全退出时同时停止监视脚本。

### 5. 可选：安装 WeFlow CLI（完整历史 / 朋友圈）

完整历史与朋友圈需要你本机已安装 WeFlow CLI 并完成它自己的初始化。WeChat Wingman 不包含、也不替你运行需要交互授权或关闭微信的步骤。

```powershell
npm install -g weflow-cli
weflow-cli setup
# 下面两步请按 WeFlow CLI 文档执行：init 通常需要先退出微信再重新登录
weflow-cli init
weflow-cli dbkey --scan --save
```

WeChat Wingman 会自动寻找 `~/.weflow-cli/weflow.cmd`、PATH 中的 `weflow-cli` / `weflow`，也可以设置环境变量 `WEFLOW_CLI` 指向可执行文件。WeFlow 的聊天/朋友圈数据目录、账号与密钥配置由 WeFlow CLI 自己管理。

## 首次配置

1. 打开微信并登录，再启动 WeChat Wingman。
2. 悬浮窗会显示“当前会话”；若未识别到标题，先点击一下微信聊天窗口，让聊天内容可见。
3. 点击左上角的刷新按钮 → **分析白名单**：
   - 白名单决定哪些会话**可以**被分析、调用模型或进入回复流程。
   - 不在白名单的会话，即使你点进去看，也不会被分析。
4. 在主页选择目标关系并保存（这是每个会话独立的“目标关系”）。
5. 在设置页填写模型/API Key，或使用环境变量中的 `LLM_API_KEY`。推荐配置：
   - `LLM_API_KEY`：你的模型密钥（只保存在当前 Windows 用户环境变量/注册表，不写入 `config.json`）。
   - 模型协议、Base URL、模型名和 context 长度按需设置。
6. 打开“生成回复建议”；需要让 AI 读取历史或朋友圈时，确认 WeFlow 已初始化。
7. 需要自动回复时，只对当前会话打开“自动回复”开关并确认；否则建议只会填入输入框，由你手动发送。

### 关键使用边界

- **你点击发送才算发送**，除非你在该会话上明确开启自动回复。
- 自动回复只对“分析白名单中、且单独开启自动回复”的会话生效；两个开关相互独立。
- 微信窗口必须位于前台、消息可见，OCR 才能读到；被遮挡时助手会暂停读取，而不是截取其他窗口。
- 首次识别聊天标题或消息时可能有 1–2 秒延迟；标题未确认时不会分析。
- 切换会话后如果显示“暂无新增”，说明读取到的可见消息与本地历史一致，并不表示程序坏掉。
- 自动发送通过点击微信界面完成，绝不使用回车快捷键；界面改版可能让它失败，失败时不会强行重试。

## 数据与隐私

- 本机 SQLite 默认保存在项目目录的 `messages.sqlite3`（已加入 `.gitignore`），保存消息文本、回复建议、历史归档和会话元信息；**截图始终只在内存中处理，不写入磁盘**。
- `config.json` 保存白名单、关系、关键信息、窗口状态、模型配置等；同样不提交到 Git。
- 只有分析白名单中的会话在生成建议/回复时会发送到你所选的模型服务；请阅读对应模型服务商的隐私政策。
- 使用 WeFlow 时，聊天、朋友圈和联系人数据由本机的 WeFlow 数据库提供；WeChat Wingman 不会上传这些数据库本身。
- **不读取语音、不操作转账/红包/收款，不自动添加好友或拉群。**
- 关系分、好感度提示、回复速度推断都是基于规则的参考信号，不是对真实心理的判定；请勿把它们当作事实或用来施压。
- 完整说明见 [docs/PRIVACY.md](docs/PRIVACY.md)。

## 卸载 / 清理

- 关闭自动启动：`uninstall-autostart.ps1`（或删除注册表项 `WeChatWingmanAutoStart`）。
- 删除本地聊天记录：设置页底部有“清空全部本地聊天记录”，主页聊天记录区域还有“删除当前会话记录”。只清 WeChat Wingman 的本地数据，不影响微信或 WeFlow。
- 删除模型密钥：删除当前 Windows 用户环境变量中的 `LLM_API_KEY`（以及你设置过的 `JEV_API_KEY` / `JUDGE_API_KEY` / `VISION_API_KEY` / `WEFLOW_CLI`）。
- 卸载程序：停止 `start-local-ai-chat.ps1` / `pythonw.exe main.py` 相关进程，删除项目目录和 `%LOCALAPPDATA%\WeChatWingman` 虚拟环境即可。

## 常见问题

**安装脚本提示找不到 Python？** 安装 64 位 Python 3.12，并勾选“Add python.exe to PATH”；或安装 Python Launcher（`py`）。

**缺少 WebView/插件加载失败？** 本应用使用 Qt，不依赖 WebView。请确认运行的是 `%LOCALAPPDATA%\WeChatWingman\venv\Scripts\pythonw.exe`，且已完整安装依赖。

**OCR 不工作或一直显示“读取中”？**
1. 确认微信窗口没有被其他窗口遮挡。
2. 尝试把微信窗口调整到合适大小（不要最小化）。
3. 查看 `logs\` 或应用日志中是否有 `capture.*` 错误；若显卡驱动/远程桌面禁用了 Windows Graphics Capture，程序会尝试回退到 GDI 截图。
4. Windows 10 1903 以下的系统不在支持范围内。

**应用能打开但微信没有反应？** 检查当前会话是否在分析白名单中；非白名单会话不会调用模型。检查是否启用了“生成回复建议”。

**WeFlow 相关错误？** 先确认 `weflow-cli --version` 可用、`weflow-cli check` 正常、并且 WeChat Wingman 与 WeFlow 使用同一个 Windows 用户。WeChat Wingman 不负责导出或解密微信数据库；`WEFLOW_CLI` 可以手动指向 `weflow.cmd`。

**模型返回错误 / 429？** 在设置页检查 API Key、Base URL、模型名和额度；可用“测试模型”确认连接。

**更多排障**：[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。

## 开发

```powershell
# 统一从系统盘虚拟环境运行（本机已由 install.ps1 安装）
& "$env:LOCALAPPDATA\WeChatWingman\venv\Scripts\python.exe" -m unittest discover -s app -t .
& "$env:LOCALAPPDATA\WeChatWingman\venv\Scripts\python.exe" -m unittest discover -s core -t .
```

- 界面预览图：`python tools/preview_ui.py --state ready --screenshot docs/ui_home.png`（画面内是合成数据；提交前请重新生成并确认没有真实信息）。
- 架构说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 变更记录：[CHANGELOG.md](CHANGELOG.md)

目录结构：

```text
app/            悬浮窗、微信采集/OCR、历史读取、SQLite、WeFlow 适配
core/           提示词、模型调用、关系信号、关键信息提取、自我蒸馏
docs/           架构、隐私和排障文档
probe/          早期 UI/OCR 探测脚本（开发用，非运行入口）
tools/          界面预览与图标工具
tests           位于 app/test_*.py 和 core/test_*.py
main.py         应用入口与控制器
install.ps1     安装 Python 依赖
start-local-ai-chat.ps1    监视微信并托管应用
install-autostart.ps1      注册登录自启动
```

### 为什么默认把 Python 放在 `%LOCALAPPDATA%`？

开发中发现：在部分 Windows 安全环境中，位于非系统盘的 Python 进程调用 `SetCursorPos` / `SendInput` 会被静默拒绝，导致回复按钮、自动发送等 UI 操作无效；同一份代码换到系统盘的虚拟环境后正常。`install.ps1` 和 `start-local-ai-chat.ps1` 因此优先使用 `%LOCALAPPDATA%\WeChatWingman\venv`。这不是微信或程序本身的能力限制，但能避开一类难排查的问题。`WECHAT_WINGMAN_VENV` 可覆盖该路径。

## 许可证与致谢

本项目自身代码以 **MIT** 协议开源，保留以下来源与声明：

- [jev-chat-windows](https://github.com/jev-chat/jev-chat-windows) — Jev 判断内核与原始窗口采集/OCR 架构；
- [LACERBA/local-ai-chat](https://github.com/LACERBA/local-ai-chat) — 本项目基于其本地化分支继续发展；
- [Jev 聊天助手](https://github.com/jev-chat/jev-chat-JARVIS) — 问题口径与判断思路来源；
- WeFlow CLI 与 rapidocr-onnxruntime 等第三方组件，详见 [NOTICE](NOTICE)。

发布包内打包的 `PySide6-Fluent-Widgets` 采用 GPLv3 许可（非商用免费；商用需向作者购买商业许可），因此**发布包整体的再分发受 GPLv3 约束**。许可证与第三方声明全文见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。请勿使用上游项目名称或域名暗示由其作者出品或背书。
