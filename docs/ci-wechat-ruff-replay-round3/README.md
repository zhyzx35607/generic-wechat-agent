# CI Ruff 与群聊待办回放证据（Round 3）

记录日期：2026-12-22（UTC）。这里区分 GitHub Actions 原始日志、失败源码本地复现和当前候选树本地回放；本地输出不冒充远端日志。

## 目标失败与日志获取阻塞

- 目标运行：GitHub Actions run **#239**，run ID `50696087079`，job ID `156434071929`（`quality`）。
- 失败提交完整 SHA：`11e96d12af4df7ce4aac86651c3c24b27a95d03d`。
- 据可见运行元数据，失败步骤是第 6 步 `ruff check .`。该 SHA 在本地仓库可读取并可复现该失败。
- **阻塞：未能取得目标 job 的完整 GitHub Actions 原始日志。** `gh run view 50696087079 --repo zhyzx35607/generic-wechat-agent --job 156434071929 --log` 因当前 `gh` 未登录退出 4；匿名 `GET /repos/zhyzx35607/generic-wechat-agent/actions/jobs/156434071929/logs` 返回 HTTP 403，匿名 REST 剩余额度为 0。脱敏后的实际获取记录见 [`evidence/github-log-fetch.txt`](evidence/github-log-fetch.txt)。
- 因此本次不能核对完整服务端日志，不能声称已经修复目标远端运行或已得到目标原日志。具备仓库权限的用户需登录后再运行：

  ```bash
  gh auth login
  gh run view 50696087079 --repo zhyzx35607/generic-wechat-agent --job 156434071929 --log
  ```

## 首个异常与因果关系

将失败 SHA 导出为源码树后，在该树上执行 CI 的**原命令** `ruff check .`。原命令完整 stdout/stderr 见 [`evidence/ruff-before.log`](evidence/ruff-before.log)，其首个且唯一有效异常为：

```text
F401 [*] `datetime.timedelta` imported but unused
 --> scripts/demo_wechat_actions.py:6:32
Found 1 error.
exit_code=1
```

失败 SHA 的第 6 行确实是 `from datetime import datetime, timedelta`。未使用的 `timedelta` 触发 Ruff `F401`，使 `ruff check .` 退出 1；这是本地失败源码复现，不是目标 run 的原始日志。历史提交 `ffbdb9f3225976bddbc6b62f8db874346157c688` 已将导入收敛为 `from datetime import datetime`。当前候选树对同一原命令的完整输出见 [`evidence/ruff-after.log`](evidence/ruff-after.log)，结果为 `All checks passed!`、退出 0。

因果结论：该 lint 红灯由失败 SHA 中多余导入导致，后续历史提交已经移除该导入；本 Round 3 没有修改 `scripts/demo_wechat_actions.py`，不能把旧 Ruff 修复归功于本轮证据补充。当前树绿灯只说明同命令在当前候选树通过。

## 当前工作流原命令回放

工作流是 [`../../.github/workflows/ci.yml`](../../.github/workflows/ci.yml)。以下按 YAML 顺序逐字列出其 32 条 `run` 命令；本地证据逐条按原命令执行，不删改、不替换：

```text
01 python -m pip install --upgrade pip 'setuptools>=77'
02 pip install -e '.[dev]'
03 ruff check .
04 python tools/check_public_tree.py
05 python scripts/smoke_reply_quote_context.py
06 python scripts/replay_quoted_translation.py
07 python scripts/smoke_wechat_group_poll.py
08 python scripts/smoke_wechat_first_try.py
09 python scripts/smoke_wechat_first_run_demo.py
10 python scripts/smoke_wechat_first_run.py
11 python scripts/smoke_wechat_todo_calendar.py
12 python scripts/smoke_conversation_followup.py
13 python scripts/smoke_conversation_export.py
14 python scripts/smoke_conversation_markdown_export.py
15 python scripts/smoke_conversation_search.py
16 python scripts/smoke_conversation_message_search.py
17 python scripts/smoke_conversation_daily_digest.py
18 python scripts/smoke_wechat_chat_digest.py
19 python scripts/smoke_wechat_action_dates.py
20 python scripts/smoke_wechat_owner_action_filter.py
21 python scripts/smoke_wechat_action_source_context.py
22 python scripts/smoke_wechat_action_markdown_export.py
23 python scripts/smoke_wechat_session_markdown_export.py
24 python scripts/smoke_wechat_conversation_search.py
25 python scripts/smoke_wechat_search_context.py
26 python scripts/smoke_message_bookmarks.py
27 python scripts/smoke_conversation_message_bookmarks.py
28 python scripts/smoke_conversation_notes.py
29 python scripts/smoke_handoff_export.py
30 python scripts/smoke_unanswered_triage.py
31 pytest -v
32 python -m benchmarks.long_horizon_eval --check
```

最终本地执行的逐条原始 stdout/stderr 在 [`evidence/step-01.txt`](evidence/step-01.txt) 至 [`evidence/step-32.txt`](evidence/step-32.txt)，合并日志在 [`evidence/workflow-ci.txt`](evidence/workflow-ci.txt)，命令及退出码在 [`evidence/workflow-ci-exit-codes.tsv`](evidence/workflow-ci-exit-codes.tsv)，命令、耗时与输出 SHA-256 在 [`evidence/execution.json`](evidence/execution.json)。只有记录显示 32/32 退出码均为 0 时，才称当前候选树本地工作流全绿。这些始终是本地回放材料，不是 Actions 原始日志。

## 待办回放脚本及实际输出

新增的可审查脚本是 [`../../scripts/smoke_wechat_current_todo_recovery.py`](../../scripts/smoke_wechat_current_todo_recovery.py)，实际执行命令为：

```bash
python scripts/smoke_wechat_current_todo_recovery.py \
  > docs/ci-wechat-ruff-replay-round3/evidence/current-todo-recovery-output.json
```

完整实际 JSON 输出见 [`evidence/current-todo-recovery-output.json`](evidence/current-todo-recovery-output.json)。回放先断言临时目录为空且没有预制业务结果；再启动真实 `G4WService` 子进程及本机 iLink fixture，通过正式 `wechat.user_message` / `conductor` 和 `wechat.command` / `command` 分发消息，并逐条检查事件状态 `done`、发件状态 `sent`。普通消息处理后才确认 `state/group-messages.json` 已创建，再查询和回查两个群，并核对查询前后存储消息 ID 不变。

该次实际输出记录：空目录起步；9 条普通消息与 4 条待办命令经正式分发；真实状态文件查询前后均为 9 条；群甲、群乙的待办和原文回查各自只含本群内容；离线模型边界收到 9 条普通消息而不是待办命令；fixture 收到 13 次本机 `sendmessage`，HTTP 200、协议 `ret=0`。这证明的是临时存储、本地合成消息与 iLink fixture 的处理链路，不代表真实微信账号、真实模型或微信平台实际送达。

## 交付结论与远端核验

- 本轮是回放脚本与证据补全，不是再次修复历史 Ruff 导入，也没有基于缺失的 Actions 原日志宣称“目标远端失败已修好”。
- push 后必须核对 `quality` 成功 run 的 `head_sha` 与最终提交完整 SHA 完全一致。当前 workflow 仅监听 push 到 `main` 和针对 `main` 的 PR；feature 分支 push 本身不保证触发 CI。若找不到匹配最终 SHA 的绿色运行，结论应为远端核验阻塞，而非远端 CI 已绿。
