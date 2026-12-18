# 常见问题与排障

## 应用显示没有会话 / 读取失败

WeChat Wingman 现在完全依赖 WeFlow CLI 读取数据：

1. 确认 CLI 可用：在终端运行 `weflow-cli --version`、`weflow-cli check`。
2. 确认 WeFlow 已按它的文档完成初始化，并且与当前 Windows 用户是同一用户。
3. 如果报 `READ_FAILED`、`TALKER_RESOLUTION_FAILED` 或密钥相关错误，通常是微信升级后数据库密钥变化：按 WeFlow 文档重新执行密钥扫描（例如 `weflow-cli dbkey --scan --save --time-budget 25`），然后重启应用。
4. 如自动找不到 CLI，可设置环境变量 `WEFLOW_CLI` 指向 `weflow.cmd`。
5. 确认会话在 **分析白名单** 中。白名单为空或被忽略的会话不会读取。

## 应用不跟着微信当前会话走

这是设计如此。应用不监听微信窗口、不点击、不切换会话，因此不会跟随你在微信里的选择。请在应用自己的会话列表里选择要分析的聊天；微信当前显示哪个会话不影响读取。

## 会不会自动发消息或抢占鼠标

不会。当前版本没有自动回复、自动切换、点击或按键逻辑。你复制的候选文本需要自己在微信中发送。

## 界面打不开 / 闪退

1. 确认使用安装脚本创建的虚拟环境：`%LOCALAPPDATA%\WeChatWingman\venv\Scripts\pythonw.exe main.py`。
2. 查看 `logs\` 下的日志。
3. 重新运行 `install.ps1`，确认 `requirements.txt` 已完整安装。
4. 界面测试可在无显示器环境用 `QT_QPA_PLATFORM=offscreen` 运行；正常使用不需要该变量。

## 模型调用失败

- 在设置页检查 API Key、Base URL、模型名和额度。
- 检查当前用户环境变量中的 `LLM_API_KEY` 等是否有效。
- 429/限流时可稍后重试；错误信息只包含接口返回内容，不包含聊天正文。

## WeFlow 相关错误

- 先确认 WeFlow CLI 本身能读取：`weflow-cli messages <会话名> -n 2 --json`。
- WeChat Wingman 不负责导出、解密或修复微信数据库，也不负责安装 WeFlow。
- 微信升级后请按 WeFlow 文档更新并重新扫描密钥。

## 清理旧版本数据

新版不建立聊天数据库。旧版的 `messages.sqlite3` 可在设置页“清空全部本地聊天记录”或“删除本机记录”清理，也可直接删除该文件；不影响微信、WeFlow 和当前配置。模型密钥需单独从用户环境变量中移除。
