# 微信群聊待办责任人筛选 CI 取证记录

记录日期：2026-12-20。本记录区分既有主线结果、本次改动的本地验证和本次改动的远端检查，不能用前者替代后两者。

## 基线与完整差异

- 对比范围为 `origin/main...58dc664fa494c64e1542e4118b64dd81132d5496`；基线 `origin/main` 为 `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696`，待合并 `HEAD` 为 `58dc664fa494c64e1542e4118b64dd81132d5496`，分支为 `ai/auto-20261220-wechat-owner-action-filter`。
- 完整差异共 9 个文件，`1615 insertions(+), 3 deletions(-)`。文件级差异如下：

| 文件 | 插入 / 删除 | 内容 |
| --- | ---: | --- |
| `.github/workflows/ci.yml` | `+1 / 0` | 在 action-date smoke 后接入负责人筛选 smoke。 |
| `G4W/wechat/commands.py` | `+20 / -1` | 增加负责人/自己筛选命令参数和身份解析接线。 |
| `G4W/wechat/group_digest.py` | `+161 / -2` | 解析负责人证据、按成员筛选待办，并保留逐条任务与原文依据配对。 |
| `README.md` | `+20 / 0` | 补充负责人筛选的使用说明。 |
| `docs/ci-wechat-owner-action-filter-evidence.md` | `+103 / 0` | 首版本地/CI 取证记录；本轮将该证据记录更新为当前核对结果。 |
| `scripts/smoke_wechat_owner_action_filter.py` | `+479 / 0` | 增加合成 iLink 端到端回放。 |
| `tests/test_wechat_owner_action_filter.py` | `+326 / 0` | 增加负责人提取、筛选、证据及长回复测试。 |
| `tests/test_wechat_owner_command.py` | `+200 / 0` | 增加命令参数与筛选行为测试。 |
| `tests/test_wechat_owner_identity.py` | `+305 / 0` | 增加成员身份、同名歧义和 ID 消歧测试。 |

- 这些统计覆盖此次分支相对主线的完整差异，包含既有的三份新增测试和 CI 工作流变更，不只统计本轮文档修订。
- GitHub Actions 公开页面可核实运行概览、job 步骤状态和退出码注解；匿名 REST API 曾受 rate limit 限制，失败 job 原始日志正文不可见。网页状态和本地日志分开记录，不把页面概览冒充原始日志。

## 本轮逐页核实的近期运行

| 结果 | 运行编号 / ID | job / ID | 页面显示的提交 | 已确认事项 |
| --- | --- | --- | --- | --- |
| 成功 | #235 / `50674668641` | `quality` / `156366354320` | 分支 `ai/auto-20261220-wechat-owner-action-filter` / `58dc664fa494c64e1542e4118b64dd81132d5496` | job 页面各工作流步骤成功；job 和 run 均显示成功。检查页面 `data-log-url` 中含该完整 SHA，与本地待合并 `HEAD` 一致。页面另有 checkout 的 `Post Run actions/checkout@v4` `/usr/bin/git` exit 128 注记，照实保留但未把它误记为 job 失败。 |
| 成功 | #234 / `50665548266` | `quality` / `156337786810` | `main` / `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696` | 既有主线基线成功；`python scripts/replay_quoted_translation.py` 及其余步骤均成功 |
| 成功 | #233 / `50665303268` | `quality` / `156337015652` | PR #96 / `9039bab1ad234d880b87a4a7c0f98fa077750b96` | 相对日期改动的 PR 运行成功；文件摘要回放步骤成功 |
| 失败 | #223 / `50577910646` | `quality` / `156064335778` | PR #88 / `087add58c56de4d989c1c0a0ab73ac5b02536e49` | `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf` 失败，网页注解为 `Process completed with exit code 2.`；后续 smoke、pytest、long-horizon 未执行 |
| 失败 | #222 / `50569888887` | `quality` / `156039113690` | PR #88 / `4fed1758c98b99f806123c5f3dff76590ec2c098` | 同一文件摘要回放命令失败，网页注解同为退出码 2；后续 smoke、pytest、long-horizon 未执行 |

失败筛选页本轮列出的前两条为 #223、#222。两个失败 job 页面均把失败步骤标为 `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf`，其余此前列出的依赖安装、ruff、公开树检查和 `smoke_reply_quote_context.py` 已成功；后续步骤跳过。公开注解可核实该步骤退出码为 2，但没有给出首个业务断言或完整 traceback。**不能仅凭退出码 2 确认根因，也不能编造日志内容。** #233、#234 中同一回放命令及整体 job 已成功，说明后续已有恢复记录；这不证明本次责任人筛选改动已通过 CI。

核对顺序以运行编号为准：较早失败 #223/#222 不能覆盖后续 #235 对当前 head 的成功状态；#235 的完整 SHA 与待合并提交相同，因此本次远端结果应记为成功。失败记录只保留网页能证实的命令、退出码和后续跳过状态，不推断失败原因。两个失败 job 页还显示 checkout post-run exit 128 注记；该注记与失败命令的 exit 2 分开记录。

可复核的公开来源：

```text
https://github.com/zhyzx35607/generic-wechat-agent/actions?query=is%3Afailure
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665548266
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50665548266/job/156337786810
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50674668641
https://github.com/zhyzx35607/generic-wechat-agent/actions/runs/50674668641/job/156366354320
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
- 脱敏回放输入为 `/群摘要 2026-12-17 负责人 自己`，成员和任务文本均为合成数据。捕获到的实际回复含 2 条匹配事项，分别是「复核甲的灰度验收单」（负责人：合成成员甲，期限：2026-12-22）和「整理甲的交付检查表」（负责人：`ID:member-a`，原文期限“明天”，换算为 2026-12-18）；每条后附完整对应原文。实际发往 `/ilink/bot/sendmessage` 的这一段回复为 HTTP 200、`ret: 0`。完整 smoke 回放共 163 次 `getupdates`、39 次 `sendmessage`，39 次发送均 HTTP 200 / `ret=0`，长结果分为 2 段。该记录来自合成 iLink 回放，不代表真实微信平台投递。
- 机器可读脱敏材料记录合成成员、输入消息、逐场景断言、真实调用 `WeixinChannel.sendmessage` 捕获的请求与响应摘要；上下文 token、生成发送标识和临时路径均已脱敏。材料保存在 `$TMPDIR/owner-filter-evidence.json`；完整命令输出和逐命令退出码分别保存在 `$TMPDIR/round2-local-ci.log`、`$TMPDIR/round2-local-ci-status.txt`。
- 依照 `.github/workflows/ci.yml` 顺序本地重跑，26 个工作流命令全部退出码为 0；`pytest -v` 为 726 passed、1 条依赖弃用警告，30 天 / 100 场景 long-horizon 检查通过 100 项。`python tools/check_public_tree.py` 对当前 checkout 输出 0 findings；使用相同敏感信息模式扫描脱敏回放 JSON 也为 0 findings；`git diff --check` 通过。
- 远端 #235 (`50674668641`) 的 job `156366354320` 显示成功，检查页 `data-log-url` 路径包含完整提交 SHA `58dc664fa494c64e1542e4118b64dd81132d5496`，与当前本地 HEAD 和目标远端分支 SHA 一致。应以这条当前 head 的成功运行纳入验收；本记录不再沿用先前“远端验收未完成”的过时结论。
