# CI Ruff 与群聊待办回放证据（Round 3）

## 结论与范围

本轮只补充可追溯证据，不改产品代码、不删改 CI 检查，也不重复开发已有功能。原失败发生在 GitHub Actions run [50696087079](https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50696087079)，job `156434071929`，失败提交为 `11e96d12af4df7ce4aac86651c3c24b27a95d03d`。该 job 的第 6 步 `Run ruff check .` 失败；公开 job 页面没有展示逐步日志正文。

### 三类 Ruff 材料不可混用

- **原始 GitHub Actions 完整日志**：截至本说明编写时尚未成功下载。job 日志页面提示登录；匿名 REST 日志端点返回 403（共享匿名 API 配额耗尽），而直接步骤日志页面匿名访问返回 404。完整原始日志没有被本地复现材料冒充；待成功获取后应原样保存并补入本目录。
- **本地失败源码复现**：[`evidence/ruff-failure-source-reproduction.log`](evidence/ruff-failure-source-reproduction.log) 是从失败 SHA 的 `git archive` 源码运行 `ruff check .` 的输出，不是 Actions 原日志。它复现出 `F401`：`scripts/demo_wechat_actions.py:6:32` 的 `datetime.timedelta` 未使用（import 位于第 6 行）。
- **修复后 Ruff 输出**：[`evidence/ruff-fixed-output.txt`](evidence/ruff-fixed-output.txt) 是现有基底源码运行 `ruff check .` 的结果：`All checks passed!`。CI 失败所指的多余导入已在现有基底提交 `ffbdb9f3225976bddbc6b62f8db874346157c688` 中消除；该提交将导入收敛为 `from datetime import datetime`。本轮没有另造代码修复提交。

## CI 原命令回放

工作流 [`../../.github/workflows/ci.yml`](../../.github/workflows/ci.yml) 中的 26 条 `run` 命令按原顺序在独立 checkout 执行，来源提交为 `6b3aa28b250e21c64ff0bbbb53070e41cac16f92`，Python 为 3.12.3；26/26 条退出码均为 0。逐命令原始 stdout/stderr 在 `evidence/step-01.txt` 至 `step-26.txt`，退出码汇总在 `evidence/workflow-ci-exit-codes.tsv`，合并输出在 `evidence/workflow-ci.txt`。这三者均是**本地 workflow 回放输出**，不是 GitHub Actions 日志。

[`evidence/execution.json`](evidence/execution.json) 记录源码 tree、工作流 SHA-256、每条原命令、开始时间、时长、退出码及对应输出 SHA-256。当前工作流 SHA-256 为 `09c619659feae700c8b893dbbabfb305a69605d5c3486b73ef237a276339d89e`。验证结果包括 Ruff 全绿、公开树检查 0 findings、所有 smoke 通过、`pytest -v` 为 726 passed / 1 个既有依赖弃用警告，以及 100/100 long-horizon 场景通过。

隔离证据也在 `execution.json`：使用独立 git clone 和新建 Python venv；checkout 初始与结束均干净；只传入记录的 allowlist 环境变量，不继承应用凭据或登录环境；没有复制 ignored runtime 状态。依赖安装使用记录的公共 PyPI 镜像，因此**环境不是断网沙箱**；回放脚本的合成 iLink fixture 使用 loopback。不要将这项隔离描述成网络完全禁用。

工作流第 16 条 CI 命令实际为 `python scripts/smoke_wechat_owner_action_filter.py`；其输出 JSON 中的 `command: python3 ...` 是脚本自身写出的静态标签，不是 runner 执行命令。以 `execution.json` 的实际执行命令及其输出 hash 为准。

## 群聊待办处理链路与边界

回放并非只测独立筛选函数。测试入口 `scripts/smoke_wechat_owner_action_filter.py:279` 启动本地 iLink fixture 并创建真实 `G4WService` 子进程（`scripts/smoke_wechat_owner_action_filter.py:293`），通过 getupdates 投递合成群消息，再走服务事件处理、命令路由、群摘要和 outbox 发件流程。`/群摘要` 分支位于 `G4W/wechat/commands.py:731`；服务入口为 `G4W/core/service.py:200`；发送通过 `G4W/wechat/weixin.py:433` 的 `send_text` 及 iLink fixture 收集请求。共享 fixture 在 `scripts/smoke_wechat_digest.py:78`、`:141`、`:144`、`:214`，其中 `BoundarySession` / `BoundaryAgent` 是确定性离线替身，不是真实模型会话。

本轮第 16 步回放证据 `evidence/step-16.txt` 记录 154 次 `getupdates`、39 次 `sendmessage`、37 组 exchange、服务正常退出。10 类断言覆盖完整摘要、自己、成员 ID、唯一姓名、无匹配、同名歧义、重名时按 ID、重名时自己、未知字面姓名和长回复。对任务/负责人/期限/完整原文同段、顺序、排除其他任务均有断言；长回复为 5267 字符并分成 2 个协议段。

执行证据含合成成员、消息和上下文值；上下文 token 已脱敏，未记录真实账号凭据。合成身份和本地 `sendmessage` 成功仅表示 fixture 收到请求：**不证明连接过真实微信账号、调用过真实模型，或微信平台/群成员实际收到消息**。Round 2 已提交的 JSON 是不同的一次运行，不能与本轮第 16 步的请求数混为同一轮。

## 远程 CI 关联

此前绿色 run [50717048135](https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50717048135)，job `156500482717`，对应 Round 2 提交 `6b3aa28b250e21c64ff0bbbb53070e41cac16f92`，不是本 Round 3 证据提交。它不能替代对最终提交 SHA 的 CI 核验。最终证据提交推送后，应核对新 run 的 `head_sha` 与最终提交完全一致且 job 结论成功，再报告绿色结果。
