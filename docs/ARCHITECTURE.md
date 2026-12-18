# 架构说明

WeChat Wingman 是一个本地 Windows 桌面程序，围绕“只读可见聊天 → 本地 OCR → 按会话决定是否分析 → 显示建议/允许手动填入或授权回复”组织。

```text
main.py (Qt 主进程 / Overlay)
   │ 只负责 UI、设置与流程编排
   ├── app/worker.py (Windows 采集 + OCR 子进程)
   │      ├── app/capture.py       窗口截图（WGC，失败时 GDI 回退）
   │      ├── app/ocr.py           本地 OCR 与消息/标题解析
   │      └── app/history_reader.py 可选：向上滚动读取更早的可见消息
   ├── app/message_store.py        SQLite：会话、消息、历史归档、媒体占位
   ├── app/wechat_data.py          可选 WeFlow CLI 适配：完整历史/朋友圈/发言样本
   ├── app/fill.py                 激活窗口、点击、填字、点击发送按钮
   └── app/settings.py             config.json 与 Windows 注册表中的密钥引用
core/
   ├── engine.py / questions.py / judge.py   判断与提示词状态
   ├── draft.py / llm.py / providers.py      候选回复、开场白与模型协议
   ├── relationship.py                       回复速度等规则信号（非心理判定）
   ├── keyinfo.py                            从聊天中保守提取关键信息
   ├── style_distill.py                      从本人发言提炼风格卡
   └── vision.py                             可选的单条图片消息视觉理解
```

## 线程与生命周期

- **主进程**：PySide6 事件循环，负责悬浮窗、设置、聊天控制器、回复任务与 UI 写入。
- **采集 worker**：独立子进程。`app.capture.Capture` 优先使用 Windows Graphics Capture (`windows-capture`)；若系统不支持或失败，回退到 GDI 屏幕截图。回退模式会检查目标窗口是否被其他窗口遮挡，并且永远不包含本应用自己的悬浮窗（`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`）。
- **截图/帧只在内存中**：不保存聊天截图。SQLite 只保存解析后的文本、少量消息元数据以及图片/表情等占位标记。
- **标题与切换确认**：采集到聊天切换后需要稳定的标题确认；标题不明确时不会开始分析，避免把窗口外内容误认成当前会话。
- **分析任务**：`main.analyze_bg` 在后台线程中运行；每个请求带会话标识与 revision，旧任务返回时会被丢弃。设置页修改模型或聊天切换会触发相应缓存失效。
- **自动发送**：`ConversationController` 独立管理监听/切换/等待/等待发送状态，任何发送前都重新确认当前会话、候选文本、回复权限与确认状态；发送通过点击微信输入框的发送按钮完成。

## 白名单、关系与数据模型

- `config.json` 的 `auto_reply_chats` 中，每个 `wechat:<标题>` 记录的 `enabled` 表示**分析白名单**。
- `auto_reply_permissions` 中同键记录 `auto_reply`，表示**该会话是否允许自动回复**；两个开关相互独立。
- `relationships` / `target_relationships` 按会话保存关系；主页选择当前会话后可修改目标关系，模型提示词会使用它。
- `key_info` 按会话保存年龄、生日、所在地、职业、喜好等；新消息分析时会用 `core/keyinfo.py` 做保守提取，只从对方发言中摘录明确信息，并把“喜好”类内容记入补充说明，再由你确认/修改。
- `style` 是自我蒸馏后的本人表达风格卡；`core/style_distill.py` 从分析白名单会话中筛选你自己发送的发言后生成。
- `auto_reply_enabled()` 的含义是“分析白名单开启”，`auto_reply_allowed()` 的含义是“该会话允许自动回复”；两者不要混用。

## 历史与 WeFlow

- `app/history_reader.py`：在需要时把微信聊天窗口向上滚动，逐页 OCR，把新见到的更早消息写入 SQLite `history_archive`；原窗口最后滚回底部。它只在白名单会话、标题确认且微信处于前台时工作。
- `app/wechat_data.py`：只读调用 WeFlow CLI，获取完整聊天记录、朋友圈缓存、本人发言样本和真实消息时间。WeFlow 未安装、未初始化或失败时，会抛出 `WeFlowError`，调用方降级到实时 OCR，而不是让实时流程崩掉。
- 完整历史（WeFlow）与可见历史（OCR / 归档）在分析前合并；提示词只选取最近 `context` 条（上限 120）；当助手主动发起聊天时，会在当前会话上下文内生成开场白，不需要额外一条“对方消息”。

## 安全边界

1. 只处理本机、当前用户可见且有权查看的会话。
2. 实时采集不 hook/注入微信进程；不读写微信私有数据库；WeFlow 是独立的外部只读通道，由用户自行安装与授权。
3. 密钥不写入仓库或 `config.json`；`LLM_API_KEY` 等保存在当前 Windows 用户的环境变量/注册表中。
4. 自动回复默认关闭，按会话开启并需要确认；不提供回车发送。
5. 不触碰转账、红包、收款等界面。
6. 关系信号、回复速度和好感度分数都是规则启发式，必须明确展示为参考，不能当作事实判断。

更多用户侧说明见 [README](../README.md)、[隐私说明](PRIVACY.md) 和 [排障](TROUBLESHOOTING.md)。
