# 参考项目与来源说明

本项目独立维护，下面列出的项目是代码上游、方法参考、数据接口或调研对象。列出名称只表示参考关系，**不表示任何上游作者对本项目出品、维护或背书**。

## 直接上游与代码基础

| 项目 | 用途 | 地址 |
| --- | --- | --- |
| LACERBA/local-ai-chat | 本仓库的历史直接上游，本仓库基于该本地化分支继续开发（原仓库目前公开访问返回 404，保留历史署名） | https://github.com/LACERBA/local-ai-chat |
| jev-chat/jev-chat-windows | 上游 Jev 聊天助手 Windows 版；Jev 判断内核、问题口径与桌面交互基础 | https://github.com/jev-chat/jev-chat-windows |
| jev-chat/jev-chat-JARVIS | Jev 聊天助手的判断方法与问题口径来源 | https://github.com/jev-chat/jev-chat-JARVIS |
| LACERBA/jev-chat-windows-hzh-20260928 | LACERBA 的 Jev Windows 分支（Local AI Chat）；其本地历史、自动切换等方案曾用于早期调研 | https://github.com/LACERBA/jev-chat-windows-hzh-20260928 |

## 方法、话术与技能参考

| 项目 | 用途 | 地址 |
| --- | --- | --- |
| shengjidaguai-china/goutoujunshi | 恋爱军师与情绪支持方法：五步分析、互惠与退出、证据边界、长期记忆同意与安全框架；用于整合本地 DSH skill `goutoujunshi-jev-chat` | https://github.com/shengjidaguai-china/goutoujunshi |
| shengjidaguai-china/goutoujunshi-chat | 官方桌面伴侣与 OCR 接入参考；本仓库不采用其 OCR 采集，只参考其对话边界与技能衔接方式 | https://github.com/shengjidaguai-china/goutoujunshi-chat |
| ChatLab/ChatLab | 聊天记录分析与外部 Agent / skill 的数据边界参考（技能侧参考，主程序不直接调用） | https://github.com/ChatLab/ChatLab |
| ZhenyuanPAN822/relationship-candlestick-lab | 关系趋势可视化的可选探索参考（仅技能方法参考，主程序未集成） | https://github.com/ZhenyuanPAN822/relationship-candlestick-lab |

## 数据与运行依赖

| 项目 | 用途 | 地址 |
| --- | --- | --- |
| zhuobichen/weflow-cli | 必需的运行时 CLI；本应用通过它只读获取会话、消息和缓存朋友圈，不随本仓库分发 | https://github.com/zhuobichen/weflow-cli |
| hicccc77/WeFlow | WeFlow 数据工具生态与本地数据管理参考；微信数据库与密钥由 WeFlow 自行管理 | https://github.com/hicccc77/WeFlow |
| sherlock-project/sherlock | 公开账号检索运行时依赖（通过 pip 安装）；用户首次打开白名单私聊时，按 WeFlow 联系人库中的微信昵称和微信号各检索一次，范围限定为主流平台 GitHub、Twitter、Instagram、YouTube、Reddit、TikTok、LinkedIn、Telegram、Pinterest、threads、Bluesky；合并去重并标明来源，可关闭，不用于自动确认身份 | https://github.com/sherlock-project/sherlock |
| 微博 / 哔哩哔哩公开接口 | 国内公开账号检索来源；应用按微信昵称/微信号查询公开资料与用户搜索，只接受昵称精确匹配；微博使用匿名访客 cookie，哔哩哔哩使用匿名基础 cookie，不登录账号、不保存 cookie、不读取聊天内容 | https://weibo.com/ 、 https://www.bilibili.com/ |
| yinkaisheng/Python-UIAutomation-for-Windows | Windows UI Automation 封装（pip 包 uiautomation）；用于只读跟随当前会话标题、用户点击「填入」时写入当前输入框，以及用户手动开启自动回复且条件满足、微信处于前台时写入候选、聚焦输入框并发送一次回车；不切换会话、不带入其他窗口 | https://github.com/yinkaisheng/Python-UIAutomation-for-Windows |
| laggykiller/sqlcipher3 | SQLCipher Python 绑定（pip 包 sqlcipher3-wheels）；只读打开 WeFlow 联系人库以查询微信昵称和微信号，不修改数据库 | https://github.com/laggykiller/sqlcipher3 |
| pyca/cryptography | 本地加密库（pip 包 cryptography）；解密 WeFlow 配置中的 `lock:` 值以只读连接联系人库 | https://github.com/pyca/cryptography |
| wttr.in | 对方所在地天气与当天高低温/降水的公开 JSON 数据服务；仅在天气感知开启时发送从对方消息/朋友圈/关键信息识别出的城市名，识别不到时才发送用户填写的备用城市，不按本机网络出口定位，也不发送聊天内容 | https://wttr.in/ |

## 早期调研（未直接集成代码）

| 项目 | 用途 | 地址 |
| --- | --- | --- |
| SsssssSynqa/WeChat-ClaudeCode-MCP | 调研过基于 MCP 的微信只读读取方案，用于比较数据接口与权限边界 | https://github.com/SsssssSynqa/WeChat-ClaudeCode-MCP |
| cluic/wxauto | 调研过 Windows 微信自动化方案；因需要窗口/输入自动化而未采用 | https://github.com/cluic/wxauto |

## 声明

- 直接上游代码的原始版权、MIT 许可证与声明保留在 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。
- 其余项目仅作方法、接口或方案参考，本仓库不包含其源代码或二进制；各项目的许可证与使用条款以其原仓库为准。
- 新增参考项目或引入新的上游代码时，请同步更新本文件、`README.md` 与 `NOTICE`。
