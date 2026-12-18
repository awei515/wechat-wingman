# 仓库维护约定

本仓库是 WeChat Wingman。后续修改需要遵守以下约定。

## 每次修改都同步到 GitHub

1. 完成修改后先运行相关测试（至少 app 与 core 测试；涉及界面或打包时补充相应检查）。
2. 用 `git status` 检查改动，确认没有把 `config.json`、`messages.sqlite3*`、`logs/`、`log/`、`.venv/`、真实聊天内容或任何 API Key 加入提交。
3. 提交到 `main` 分支，然后执行 `git push origin main`。
4. 推送后确认 GitHub Actions 结果；如果远端有更新，先 `git pull --rebase` 再推送，不要使用强制推送覆盖远端历史。
5. 如果某次修改暂时不能推送，需要明确告诉用户原因和待推送的提交。

## 文档与来源同步

- 新增参考项目、上游代码或第三方组件时，同步更新 `REFERENCES.md`、`README.md` 和 `NOTICE`。
- 行为、隐私边界或安装方式发生变化时，同步更新对应文档和 `CHANGELOG.md`。
