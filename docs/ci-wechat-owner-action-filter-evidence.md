# 微信群聊待办责任人筛选 CI 取证记录

记录日期：2026-12-20。本记录区分既有主线结果、本次改动的本地验证和本次改动的远端检查，不能用前者替代后两者。

## 基线与证据边界

- 本轮开始时本地 `HEAD` 为 `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696`，分支为 `ai/auto-20261220-wechat-owner-action-filter`。
- `git ls-remote origin HEAD refs/heads/main` 返回远端 `HEAD`、`main` 均为上述 SHA；该查询不代表本次未提交改动已在远端验证。
- 2026-12-20 可通过 GitHub 公开网页查看运行概览、job 步骤状态和退出码注解。公开 Actions 列表出现不同缓存版本，因此下表只称“本轮逐页核实的近期运行”，不声称已穷尽全局最新运行。
- `gh auth status` 显示未登录；本轮匿名 REST 请求返回 `API rate limit exceeded`。未取得原始 job 日志正文，不公开响应中的出口 IP，也不将网页步骤状态冒充完整日志。

## 本轮逐页核实的近期运行

| 结果 | 运行编号 / ID | job / ID | 页面显示的提交 | 已确认事项 |
| --- | --- | --- | --- | --- |
| 成功 | #234 / `50665548266` | `quality` / `156337786810` | `main` / `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696` | 既有主线基线成功；`python scripts/replay_quoted_translation.py` 及其余步骤均成功 |
| 成功 | #233 / `50665303268` | `quality` / `156337015652` | PR #96 / `9039bab1ad234d880b87a4a7c0f98fa077750b96` | 相对日期改动的 PR 运行成功；文件摘要回放步骤成功 |
| 失败 | #223 / `50577910646` | `quality` / `156064335778` | PR #88 / `087add58c56de4d989c1c0a0ab73ac5b02536e49` | `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf` 失败，网页注解为 `Process completed with exit code 2.`；后续 smoke、pytest、long-horizon 未执行 |
| 失败 | #222 / `50569888887` | `quality` / `156039113690` | PR #88 / `4fed1758c98b99f806123c5f3dff76590ec2c098` | 同一文件摘要回放命令失败，网页注解同为退出码 2；后续 smoke、pytest、long-horizon 未执行 |

失败筛选页本轮列出的前两条为 #223、#222。两个失败 job 页面均把失败步骤标为 `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf`，其余此前列出的依赖安装、ruff、公开树检查和 `smoke_reply_quote_context.py` 已成功；后续步骤跳过。公开注解可核实该步骤退出码为 2，但没有给出首个业务断言或完整 traceback。**不能仅凭退出码 2 确认根因，也不能编造日志内容。** #233、#234 中同一回放命令及整体 job 已成功，说明后续已有恢复记录；这不证明本次责任人筛选改动已通过 CI。

可复核的公开来源：

```text
https://github.com/zhyzx35607/generic-wechat-agent/actions?query=is%3Afailure
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665548266
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665548266/job/156337786810
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665303268
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665303268/job/156337015652
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50577910646
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50577910646/job/156064335778
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50569888887
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50569888887/job/156039113690
```

需要有访问权限的已认证会话导出失败原始日志，例如：

```bash
gh run view 50577910646 --repo zhyzx35607/generic-wechat-agent --job 156064335778 --log
gh run view 50569888887 --repo zhyzx35607/generic-wechat-agent --job 156039113690 --log
```

## 仓库保留的更早历史证据

`docs/ci-wechat-chat-digest-evidence.md` 已保留另一组历史失败与恢复记录：

| 结果 | 运行编号 / ID | job / ID | SHA | 创建时间 |
| --- | --- | --- | --- | --- |
| 失败 | #198 / `50422160966` | `quality` / `155574874843` | `55b2e18f42cc13267a747bc3c10951301bf93968` | 2026-12-19 01:00:21 UTC |
| 成功 | #202 / `50446345397` | `quality` / `155654192608` | `6ccebe044d2cc36fd1e1d63b0aa4262f8e63554b` | 2026-12-19 05:00:15 UTC |

该文档记录 #198 的工作流调用了提交树中不存在的 `scripts/smoke_wechat_chat_digest.py`，并保存了失败快照的本地复现：Python 无法打开脚本，退出码为 2。#202 是后续恢复记录；其本地完整命令日志保存在 `docs/ci-wechat-chat-digest-6ccebe0-local.txt`，历史结果为 580 passed、公开树 0 findings、long-horizon 100/100。

本段只是引用仓库已有材料，**未在本轮重新下载上述历史日志或复跑历史 SHA**，也不是本轮最新失败、当前基线或责任人筛选改动的检查结果。

## 本次工作流接线

本次仅在 `python scripts/smoke_wechat_action_dates.py` 后加入：

```bash
python scripts/smoke_wechat_owner_action_filter.py
```

原有 19 条 smoke / replay 命令及其顺序不变，其他原命令不变；新增后为 20 条。完整 `run` 命令顺序如下，供统一执行和保留日志：

```bash
python -m pip install --upgrade pip
pip install -e '.[dev]'
ruff check .
python tools/check_public_tree.py
python scripts/smoke_reply_quote_context.py
python scripts/replay_quoted_translation.py
python scripts/smoke_wechat_group_poll.py
python scripts/smoke_conversation_followup.py
python scripts/smoke_conversation_export.py
python scripts/smoke_conversation_markdown_export.py
python scripts/smoke_conversation_search.py
python scripts/smoke_conversation_message_search.py
python scripts/smoke_conversation_daily_digest.py
python scripts/smoke_wechat_chat_digest.py
python scripts/smoke_wechat_action_dates.py
python scripts/smoke_wechat_owner_action_filter.py
python scripts/smoke_wechat_session_markdown_export.py
python scripts/smoke_wechat_conversation_search.py
python scripts/smoke_wechat_search_context.py
python scripts/smoke_message_bookmarks.py
python scripts/smoke_conversation_message_bookmarks.py
python scripts/smoke_conversation_notes.py
python scripts/smoke_handoff_export.py
python scripts/smoke_unanswered_triage.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

## 本次改动验证状态

- 工作流差异核对已完成：既有 19 条 smoke / replay 命令及顺序均保留，仅在日期 smoke 后新增责任人筛选 smoke。
- `python3 scripts/smoke_wechat_owner_action_filter.py` 已启动正式应用进程并经合成 iLink 消息入口回放，退出码为 0。回放覆盖全量、自己、指定成员 ID、唯一姓名、无匹配、同名歧义、ID 消歧和长列表；共 154 次 `getupdates`、39 次 `sendmessage`。所有检查确认实际发送请求 HTTP 200 且 `ret=0`，长结果分为 2 段，任务与原文证据保持配对，期限按原消息时间显示具体日期。此为本地协议回放，不是微信平台验收。
- 脱敏输入、合成成员配置、分场景断言及实际发送请求 / 响应摘要保存在 `$TMPDIR/auto-20261220-wechat-owner-action-filter/owner-filter-evidence.json`；完整本地命令退出码记录在 `$TMPDIR/auto-20261220-wechat-owner-action-filter/local-ci-status.txt`。两份材料均来自合成数据；消息上下文、发送标识和临时路径已脱敏。
- 按本工作流顺序执行的本地检查全部退出码为 0：依赖安装、Ruff、公开树检查、全部 smoke / replay、`pytest -v`（726 passed）及 long-horizon 检查均通过。
- 脱敏检查已通过：扫描 456 个文件，0 项敏感信息发现。
- 提交前本地基线为 `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696`，#234 对应的是未包含本次改动的基线 SHA，不能视为本次 CI 通过。功能提交 `9daa34ac37d9755160c7dc509b40a65cd81b9da8` 已推送至目标分支；推送后 `git ls-remote` 与本地 `git rev-parse HEAD` 一致。当前 `gh auth status` 显示未认证，匿名 GitHub REST 查询返回 HTTP 403（速率限制），因此未取得本次 PR 的 `head_sha` 或必需检查结果；不宣称远端 CI 通过，也不据此放行合并。
