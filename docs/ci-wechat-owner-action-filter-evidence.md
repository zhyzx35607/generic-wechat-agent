# 微信群聊待办责任人筛选 CI 取证记录

记录日期：2026-12-20。本记录区分既有主线结果、本次改动的本地验证和本次改动的远端检查，不能用前者替代后两者。

## 基线与完整差异

- 任务基线固定为 `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696`；评审指定检查点为 `8e984837548a6d0046b9d921c96914d9c7ed736b`。以下完整差异使用这两个固定 SHA，不随 `origin/main` 或 `HEAD` 移动；分支为 `ai/auto-20261220-wechat-owner-action-filter`。
- 完整差异共 9 个文件，`1632 insertions(+), 3 deletions(-)`。文件级差异如下：

| 文件 | 插入 / 删除 | 内容 |
| --- | ---: | --- |
| `.github/workflows/ci.yml` | `+1 / 0` | 在 action-date smoke 后接入负责人筛选 smoke。 |
| `G4W/wechat/commands.py` | `+20 / -1` | 增加负责人/自己筛选命令参数和身份解析接线。 |
| `G4W/wechat/group_digest.py` | `+161 / -2` | 解析负责人证据、按成员筛选待办，并保留逐条任务与原文依据配对。 |
| `README.md` | `+20 / 0` | 补充负责人筛选的使用说明。 |
| `docs/ci-wechat-owner-action-filter-evidence.md` | `+120 / 0` | 截至指定检查点的本地/CI 取证记录；不包含本轮后续文档修订。 |
| `scripts/smoke_wechat_owner_action_filter.py` | `+479 / 0` | 增加合成 iLink 端到端回放。 |
| `tests/test_wechat_owner_action_filter.py` | `+326 / 0` | 增加负责人提取、筛选、证据及长回复测试。 |
| `tests/test_wechat_owner_command.py` | `+200 / 0` | 增加命令参数与筛选行为测试。 |
| `tests/test_wechat_owner_identity.py` | `+305 / 0` | 增加成员身份、同名歧义和 ID 消歧测试。 |

- 这些统计覆盖此次分支相对主线的完整差异，包含既有的三份新增测试和 CI 工作流变更，不只统计本轮文档修订。
- 完整补丁保存在 `/data/factory-tmp/auto-20261220-wechat-owner-action-filter/baseline-to-8e98483.patch`，由 `git diff --binary --full-index d53b70ff9e6d9252d88543d8b3d5d7ee74b56696 8e984837548a6d0046b9d921c96914d9c7ed736b` 生成，包含全部实现、测试、README、工作流和检查点文档，而非只附文件统计。
- 本轮在该检查点后仅修订本证据文档。最终提交 SHA、远端分支 SHA、最终完整补丁、工作流命令退出码和产物 SHA-256 见同目录的 `final-attestation.json`；文中 `8e98483` 始终指指定检查点，不冒充后续文档提交。
- GitHub Actions 公开页面可核实运行概览、job 步骤状态和退出码注解；匿名 REST API 曾受 rate limit 限制，失败 job 原始日志正文不可见。网页状态和本地日志分开记录，不把页面概览冒充原始日志。

## 附带的远端运行核对

附带的成功 GitHub Actions 运行 #235 的 `head_sha` 是 `58dc664fa494c64e1542e4118b64dd81132d5496`，不是指定检查点 `8e984837548a6d0046b9d921c96914d9c7ed736b`，也不是本轮后续文档提交。因此 #235 是旧提交的真实成功记录，不能冒充最终 `HEAD` 的远端验收；最终提交的验证以绑定其 SHA 的隔离本地 CI 记录为准。

| 结果 | 运行编号 / ID | job / ID | 页面显示的提交 | 已确认事项 |
| --- | --- | --- | --- | --- |
| 成功 | #235 / `50674668641` | `quality` / `156366354320` | 分支 `ai/auto-20261220-wechat-owner-action-filter` / `head_sha=58dc664fa494c64e1542e4118b64dd81132d5496` | job 页面各工作流步骤成功；job 和 run 均显示成功。检查页面 `data-log-url` 中含该完整 SHA。页面另有 checkout 的 `Post Run actions/checkout@v4` `/usr/bin/git` exit 128 注记，照实保留但未把它误记为 job 失败。该运行不对应指定检查点或本轮最终提交。 |
| 成功 | #234 / `50665548266` | `quality` / `156337786810` | `main` / `d53b70ff9e6d9252d88543d8b3d5d7ee74b56696` | 既有主线基线成功；`python scripts/replay_quoted_translation.py` 及其余步骤均成功 |
| 成功 | #233 / `50665303268` | `quality` / `156337015652` | PR #96 / `9039bab1ad234d880b87a4a7c0f98fa077750b96` | 相对日期改动的 PR 运行成功；文件摘要回放步骤成功 |
| 失败 | #223 / `50577910646` | `quality` / `156064335778` | PR #88 / `087add58c56de4d989c1c0a0ab73ac5b02536e49` | `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf` 失败，网页注解为 `Process completed with exit code 2.`；后续 smoke、pytest、long-horizon 未执行 |
| 失败 | #222 / `50569888887` | `quality` / `156039113690` | PR #88 / `4fed1758c98b99f806123c5f3dff76590ec2c098` | 同一文件摘要回放命令失败，网页注解同为退出码 2；后续 smoke、pytest、long-horizon 未执行 |

既有失败筛选记录中的前两条为 #223、#222。两个失败 job 页面均把失败步骤标为 `python scripts/replay_file_summary.py --file samples/fixtures/brief.pdf`，其余此前列出的依赖安装、ruff、公开树检查和 `smoke_reply_quote_context.py` 已成功；后续步骤跳过。公开注解可核实该步骤退出码为 2，但没有给出首个业务断言或完整 traceback。**不能仅凭退出码 2 确认根因，也不能编造日志内容。** #233、#234 中同一回放命令及整体 job 已成功，说明后续已有恢复记录；这些历史运行不证明本次责任人筛选改动已通过远端 CI，也不构成指定检查点或本轮最终提交的故障。

核对顺序以运行编号和 `head_sha` 为准：#235 是旧提交 `58dc664fa494c64e1542e4118b64dd81132d5496` 的成功状态，不能覆盖指定检查点或最终提交的本地验证，也不能被写成它们的远端验收。隔离本地 CI 26/26 命令全绿；本记录没有新的远端运行可证明最终提交已在 GitHub Actions 上执行。失败记录只保留网页能证实的命令、退出码和后续跳过状态，不推断失败原因。两个失败 job 页还显示 checkout post-run exit 128 注记；该注记与失败命令的 exit 2 分开记录。未发现对应新 SHA 的远端运行，不等于发现当前 CI 故障。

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
- 脱敏回放入口是 `python scripts/smoke_wechat_owner_action_filter.py`，其中实际输入 `/群摘要 2026-12-17 负责人 自己` 由合成 iLink `getupdates` 注入，经 `G4WService.run`、命令路由、群聊摘要和 outbox 后调用真实 `WeixinChannel.sendmessage`。成员和任务文本均为合成数据。捕获到的实际回复含 2 条匹配事项：`复核甲的灰度验收单`（负责人：合成成员甲，期限：2026-12-22）和 `整理甲的交付检查表`（负责人：`ID:member-a`，原文期限“明天”，换算为 2026-12-18）；每条后附完整对应原文。该段实际发往 `/ilink/bot/sendmessage`，HTTP `200`、响应 `{"ret": 0}`；完整 smoke 回放共 39 次 `sendmessage`，39 次发送均 HTTP `200` / `ret=0`，长结果分为 2 段。`getupdates` 轮询次数受调度影响，以同次运行 JSON 的 `getupdatesRequests` 为准，不作为固定断言。该记录来自合成 iLink 回放，不代表真实微信平台投递。
- 机器可读脱敏材料记录合成成员、输入消息、逐场景断言、真实调用 `WeixinChannel.sendmessage` 捕获的请求与响应摘要；上下文 token、生成发送标识和临时路径均已脱敏。材料保存在 `/data/factory-tmp/auto-20261220-wechat-owner-action-filter/owner-filter-evidence.json`；最终提交的完整隔离命令输出和逐命令退出码分别保存在同目录 `round3-final-ci.log`、`round3-final-ci-status.txt`。该 JSON 直接取自这次完整工作流中负责人筛选 smoke 的标准输出，不混用另一次独立回放。
- 依照 `.github/workflows/ci.yml` 顺序本地重跑，26 个工作流命令全部退出码为 0；`pytest -v` 为 726 passed、1 条依赖弃用警告，30 天 / 100 场景 long-horizon 检查通过 100 项。`python tools/check_public_tree.py` 对当前 checkout 输出 0 findings；使用相同敏感信息模式扫描脱敏回放 JSON 也为 0 findings；`git diff --check` 通过。
- 远端 #235 (`50674668641`) 的 job `156366354320` 显示成功，检查页 `data-log-url` 路径包含 `head_sha=58dc664fa494c64e1542e4118b64dd81132d5496`；该 SHA 是旧提交，不是指定检查点或最终 `HEAD`。本轮重新获取的 job 网页保存在同目录 `attached-ci-job.html`；不把旧远端运行写成当前远端验收，也不把旧失败记录写成当前 CI 故障。

## 脱敏入口输入与实际发送

合成群为 `smoke-wechat-owner-filter-group`，成员 `member-a` 先通过 `/name 合成成员甲` 建立唯一姓名映射。以下是回放中两条原始输入，均由 `member-b` 发出，说明消息作者不会被误当作负责人；时间均为 `Asia/Shanghai`：

| 消息 ID | 原消息时间 | 完整原文 |
| --- | --- | --- |
| `owner-source-a-name` | `2026-12-17 10:00:00` | 合成证据[a-name] 行动项：复核甲的灰度验收单。负责人：合成成员甲。期限：2026-12-22。这是仅用于本地回放的合成任务证据。 |
| `owner-source-a-id` | `2026-12-17 23:50:00` | 合成证据[a-id] 行动项：整理甲的交付检查表。负责人：ID:member-a。期限：明天。这是仅用于本地回放的合成任务证据。 |

`member-a` 发出的入口消息如下；其时间是 `2026-12-20 10:00:00+08:00`，不用于推算任务原文中的“明天”：

```json
{
  "from_user_id": "member-a",
  "message_id": "owner-command-self",
  "message_type": 1,
  "context_token": "[已脱敏上下文]",
  "create_time_ms": 1797732000000,
  "group_id": "smoke-wechat-owner-filter-group",
  "item_list": [{"type": 1, "text_item": {"text": "/群摘要 2026-12-17 负责人 自己"}}]
}
```

以下正文取自 `exchanges[case=self].actualSends[0].request.item_list[0].text_item.text`，不是单独调用渲染函数生成的期望值；仅将末尾临时导出文件路径整项替换为 `[已脱敏导出路径]`，两条任务、来源与原文均逐字保留：

```text
# 群聊待办：2026-12-17

- 群 ID：`smoke-wechat-owner-filter-group`
- 负责人筛选：自己（ID:member-a）
- 日期时区：Asia/Shanghai；相对日期以原消息时间为准，不补充具体时刻。
- 匹配待办：2 条
- 未分配事项：1 条；未归给任何成员，可不带负责人条件查看详情。
- 身份待确认：2 条；包含同名或缺少可靠姓名映射的事项，不擅自归给提问者。

## 待办事项

- 复核甲的灰度验收单；负责人：合成成员甲；期限：2026-12-22（来源：2026-12-17 10:00:00 · member-b · 消息 ID：`owner-source-a-name`）
  原文证据：
  > 合成证据[a-name] 行动项：复核甲的灰度验收单。负责人：合成成员甲。期限：2026-12-22。这是仅用于本地回放的合成任务证据。
- 整理甲的交付检查表；负责人：ID:member-a；期限：明天（2026-12-18）（来源：2026-12-17 23:50:00 · member-b · 消息 ID：`owner-source-a-id`）
  原文证据：
  > 合成证据[a-id] 行动项：整理甲的交付检查表。负责人：ID:member-a。期限：明天。这是仅用于本地回放的合成任务证据。
📄 Markdown 导出路径：[已脱敏导出路径]
```

同次捕获的发送路径为 `/ilink/bot/sendmessage`，收件人为 `member-a`，`message_type=2`、`message_state=2`，上下文与入口一致（已脱敏）。该请求收到 HTTP `200` 和响应 `{"ret": 0}`，outbox 状态为 `sent`。回放同时断言入口仅消费一次、收件人与上下文一致、发送分段按序拼接后等于完整 outbox 正文，且每条任务与完整原文位于同一协议段。它证明本地合成 HTTP 链路成功，不证明真实微信平台接受或用户可见送达。

完整输入与请求/响应可直接提取，不必依赖上述展示性脱敏片段：

```bash
jq '.exchanges[] | select(.case == "source-a-name" or .case == "source-a-id" or .case == "self")' /data/factory-tmp/auto-20261220-wechat-owner-action-filter/owner-filter-evidence.json
```

## 脱敏与秘密检查

- `python tools/check_public_tree.py` 为 0 findings；同样的敏感模式扫描回放 JSON 为 0 findings。`git diff --check` 通过。
- Gitleaks 对任务基线至最终提交的新增差异、回放 JSON 均无泄漏；分别保存为 `gitleaks-final-range.json`、`gitleaks-evidence.json`。不为本任务新增宽泛忽略规则。
- 全仓无 Git 扫描原始结果命中 4 条 `generic-api-key`：`.artifacts/smoke-round2-baseline/protocol.jsonl:8`、`.artifacts/smoke-round2-baseline/state/delivery-audit.json:18`、`.artifacts/smoke-round2-baseline/state/outbox.json:39` 和 `scripts/smoke_conversation_notes.py:23`。前三条是既有 smoke 的固定合成凭据，最后一条是备注搜索的固定合成关键词，并非真实凭据。
- 上述四个文件与任务基线逐字节一致。另对 `git archive d53b70ff9e6d9252d88543d8b3d5d7ee74b56696` 导出的干净基线运行相同扫描，保留脱敏报告 `gitleaks-baseline.json`；使用该精确基线报告复扫最终 checkout 后无新增命中，报告为 `gitleaks-final-baselined.json`。原始全仓报告 `gitleaks-repo.json` 仍保留，不能把“无新增”写成“原始全仓零命中”。

## 最终一致性核对

- 在最终文档提交上，使用 Python 3.12 隔离环境逐条执行 `.github/workflows/ci.yml` 中原样提取的 26 条 `run` 命令；不以缩减的测试集或改写的命令替代工作流。
- `round3-final-ci-status.txt` 保留每条原始命令及退出码，末尾 `ALL_OK=1`；`round3-final-ci.log` 保留完整输出。`owner-filter-evidence.json` 与日志里的同次 smoke 输出一致，`final-attestation.json` 绑定最终提交、Git 树、工作流摘要和各产物摘要。
- `baseline-to-final.patch` 提供基线至最终提交的完整补丁；最终提交相对 `8e98483` 只有本文件修订，实现、测试、回放脚本和工作流均未变化。提交后的完整工作流验证与推送后 `git ls-remote` 核对结果均写入交付清单，复审时先核对 SHA，再核对运行和产物。
