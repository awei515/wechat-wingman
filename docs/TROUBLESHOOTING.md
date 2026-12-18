# 排障指南

## 安装

### `install.ps1` 找不到 Python
- 安装 64 位 Python 3.12（python.org），安装时勾选 **Add python.exe to PATH**；或者安装 Python Launcher 后重试。
- 本项目要求 Python 3.10–3.12。3.13+ 与 `rapidocr-onnxruntime` 不兼容，不建议使用。

### PowerShell 提示禁止运行脚本
使用命令中的 `-ExecutionPolicy Bypass`，或只对当前进程放开：
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

### 下载的 `.ps1` 被标记为不安全
右键文件 → 属性 → 解除锁定；或在确认来源可信后运行：
```powershell
Get-ChildItem -Path . -Filter *.ps1 | Unblock-File
```

## 启动与输入

### 监视脚本起了又退
`start-local-ai-chat.ps1` 用了命名互斥量，只允许一个 watcher。确认没有旧的 `powershell.exe` 进程在运行；查看 `logs\watcher.log`。若日志出现 `python executable missing`，先运行 `install.ps1`，或设置环境变量 `WECHAT_WINGMAN_VENV` 指向有效虚拟环境。

### 应用自动消失 / 微信退出后不重启
这是预期行为：微信进程退出时监视脚本会结束应用，并在微信重新登录后再次启动。若应用被手动关闭（退出码 0），在本次微信登录期间不会强制重启；重新登录微信即可。

### 按钮没点到 / 发送失败
- 微信必须在前台且窗口尺寸不要最小化。
- 某些 Windows 安全策略会阻止位于非系统盘的 Python 注入输入事件（`SetCursorPos` / `SendInput` 静默失败）。请确认使用的是 `%LOCALAPPDATA%\WeChatWingman\venv` 下的 Python（`install.ps1` 的默认位置），而不是项目 `.venv` 或 D: / E: 盘上的 Python。
- `fill_and_send` 通过点击微信输入区的发送按钮发送，不使用回车；若微信界面更新导致按钮位置变化，可能提示点击失败而不会盲目发送。
- 非分析白名单会话不会分析、不会出现自动建议；手动“回复/发起聊天”按钮也只对白名单当前会话启用。

### 当前会话一直显示“当前会话”或标题未确认
- 让微信主窗口保持可见 1–2 秒后再切换聊天。
- 如果微信停在一个空会话、未命名的会话或特殊页面，标题可能无法确认；切回正常联系人再试。
- 部分系统 DPI 设置下，窗口位置识别依赖当前前台状态；不要在被其他应用完全遮挡时操作。

## OCR 与窗口采集

### 一直读取不到消息
- 先确认微信版本是 Windows 4.x（开发环境为 4.1.15.56）；不支持微信 3.x 的旧界面布局。
- 把微信窗口置于前台，避免悬浮窗/其它窗口遮挡聊天区。
- 查看 `log/` 或 `logs/` 中的 `capture.*` 错误。Windows Graphics Capture 失败时会自动尝试 GDI 回退；回退模式需要目标窗口处于前台可见状态。
- 若在远程桌面、虚拟显示器或极旧显卡驱动下 WGC 不可用，可尝试更新显卡驱动。

### 可见消息顺序/内容不对
- 助手读取的是截图 OCR 的**当前可见消息**；窗口滚动、动画、压缩转发卡片等都可能影响识别。
- 若消息明显不全，检查是否开启了“完整历史”所需的 WeFlow 配置；实时 OCR 不会读取屏幕外内容。
- 不要同时手动滚动微信聊天区，否则 OCR 与历史滚动定位可能错乱。

## WeFlow 完整历史与朋友圈

- 先验证 `weflow-cli --version` 和 `weflow-cli check` 正常。
- WeFlow 的 `init` 通常需要先退出微信并重新登录；按 WeFlow 文档提示操作，WeChat Wingman 不会替你完成这一步。
- 如提示找不到 WeFlow CLI：确认 `~/.weflow-cli/weflow.cmd` 或 PATH 中的 `weflow-cli` / `weflow` 存在，或设置 `WEFLOW_CLI` 环境变量。
- `sessions` / `messages` 报数据库连接失败：通常是 WeFlow 的配置路径与当前微信账号目录不一致，请重新执行 WeFlow 的初始化/配置步骤；不要把含个人信息的 WeFlow 配置贴到 Issue。
- 朋友圈或 `sns` 相关失败时，应用会退回只使用聊天与实时 OCR；这不影响回复建议的生成。

## 模型与密钥

- 密钥通过当前用户环境变量（`HKCU\Environment`）保存；修改后请重启 WeChat Wingman。
- 在设置页点击“测试模型”确认 Base URL、模型名与额度；DeepSeek 等 OpenAI 兼容接口的 Base URL 通常以 `/v1` 结尾。
- 配置里不保存 API Key；若误把密钥贴到聊天/Issue/仓库，请立刻在服务商处吊销并更换。

## 数据与重置

- 界面“设置 → 清空全部本地聊天记录”只删除助手 SQLite 中的消息与归档；白名单、关系、关键信息、模型配置保留。
- 个别会话的异常快照可在主页聊天记录区域“删除当前会话记录”。
- 测试或开发时不要把真实 `config.json` / `messages.sqlite3` 提交到 Git；`.gitignore` 已排除它们。
- 如需完全重置设置：退出应用后备份/删除项目目录的 `config.json` 与 `messages.sqlite3*`。删除前先确认路径，操作不可恢复。
