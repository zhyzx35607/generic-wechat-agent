# 微信对话要点清单 CI 实跑证据

记录日期：2026-12-19（UTC）。本记录只补充 CI 与回放证据，不扩大产品改动范围。

## 运行与提交对应关系

| 结果 | 运行编号 / ID | job / ID | 代码提交 SHA | 结论 |
| --- | --- | --- | --- | --- |
| 失败 | #198 / `50422160966` | `quality` / `155574874843` | `55b2e18f42cc13267a747bc3c10951301bf93968` | `failure` |
| 成功 | #202 / `50446345397` | `quality` / `155654192608` | `6ccebe044d2cc36fd1e1d63b0aa4262f8e63554b` | `success` |

失败运行于 2026-12-19 01:00:21 UTC 创建，成功运行于 2026-12-19 05:00:15 UTC 创建。GitHub Actions job 元数据确认失败运行第 16 步 `python scripts/smoke_wechat_chat_digest.py` 失败，之后 smoke、`pytest` 和 long-horizon 步骤跳过；成功运行的工作流每一步均成功。成功 CI 的 SHA **就是**最终产品提交 `6ccebe0`，不是本证据文档提交。

## 失败首错与根因

失败提交 `55b2e18f42cc13267a747bc3c10951301bf93968` 的工作流已调用 `scripts/smoke_wechat_chat_digest.py`，但该提交树中没有这个文件。将该提交归档到临时目录并运行工作流中的原命令，得到首个有效错误（临时路径已脱敏）：

```text
$ python scripts/smoke_wechat_chat_digest.py
python: can't open file '<失败提交快照>/scripts/smoke_wechat_chat_digest.py': [Errno 2] No such file or directory
exit status: 2
```

归因：**冒烟脚本 / 工作流接线缺失**，不是摘要产品实现或依赖安装失败。失败 job 元数据显示依赖安装、ruff 和此前 smoke 均成功；失败点是该脚本路径无法打开。失败提交快照的本地复现确认了错误位置和退出码。

**GitHub 原始日志的访问限制：**当前环境的 `gh auth status` 显示未登录。本轮匿名调用 GitHub Actions 下载 job 日志接口返回 HTTP 403，响应为 `API rate limit exceeded`（响应中的出口 IP 不公开）。因此这里不把本地复现冒充 GitHub 原始日志，也不伪称已取得原始日志正文。可核验的 GitHub job 状态与步骤元数据已列在上表；原始日志正文仍待有访问权限的已认证会话导出 job `155574874843` 日志，命令为 `gh run view 50422160966 --repo zhyzx35607/generic-wechat-agent --job 155574874843 --log`。

## `6ccebe0` 本地实跑与回归

在 SHA `6ccebe044d2cc36fd1e1d63b0aa4262f8e63554b` 本地执行 `.github/workflows/ci.yml` 所有 `run` 命令，顺序与 workflow 一致：

```text
python -m pip install --upgrade pip
pip install -e '.[dev]'
ruff check .
python tools/check_public_tree.py
python scripts/smoke_reply_quote_context.py
python scripts/smoke_wechat_group_poll.py
python scripts/smoke_conversation_followup.py
python scripts/smoke_conversation_export.py
python scripts/smoke_conversation_markdown_export.py
python scripts/smoke_conversation_search.py
python scripts/smoke_conversation_message_search.py
python scripts/smoke_conversation_daily_digest.py
python scripts/smoke_wechat_chat_digest.py
python scripts/smoke_message_bookmarks.py
python scripts/smoke_conversation_message_bookmarks.py
python scripts/smoke_conversation_notes.py
python scripts/smoke_handoff_export.py
python scripts/smoke_unanswered_triage.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

以上命令均以退出码 0 结束；`ruff check .` 输出 `All checks passed!`，公开树检查为 0 findings，`pytest -v` 为 580 passed、1 warning，long-horizon 检查为 100/100 场景通过。pytest 汇总中的 1 warning 是 Starlette 对 AnyIO `BlockingPortal` 别名的弃用提示，启动时另有 `pytest-asyncio` fixture loop scope 配置提示；均不影响通过结果。检查覆盖 30 天，全部覆盖率指标为 1.0，`security_gate_bypass` 为 0.0。该轮逐命令执行原日志保存在本机 `/tmp/ci-6ccebe0-round2.log`，完整脱敏副本随本记录提交为 `docs/ci-wechat-chat-digest-6ccebe0-local.txt`，不是仅保存通过摘要。副本只替换工作区、虚拟环境和构建临时路径、合成对话正文及 marker，保留全部命令、输出行、测试结果与警告。

以下是 `python scripts/smoke_wechat_chat_digest.py` 实际运行输出的脱敏摘录；范围、条数、提示和命令来自该 SHA 的执行日志，合成对话正文与 marker 已替换为占位文本：

```text
+ python scripts/smoke_wechat_chat_digest.py
commands: ["/对话整理", "/对话整理 2026-12-18", "/对话整理 最近1条", "/对话整理 2016-12-20"]
defaultReply: 范围：最近50条；实际6条（上海时间 2026-12-17 至 2026-12-19）；【主题要点】[合成对话正文已脱敏]；【待办线索（原文提出）】[合成对话正文已脱敏]
selectedReply: 范围：2026-12-18；实际2条（上海时间 2026-12-18）；[所选日期的合成对话正文已脱敏]
adjacentReply: 范围：2026-12-18；实际1条（上海时间 2026-12-18）；[仅相邻发送者的合成对话正文已脱敏]
insufficientReply: 未找到足够可整理内容；用法：/对话整理 [最近N条 | YYYY-MM-DD [YYYY-MM-DD]]（N 为 1～200）
emptyRangeReply: 所选范围内没有可整理消息；用法：/对话整理 [最近N条 | YYYY-MM-DD [YYYY-MM-DD]]（N 为 1～200）
receivedMessages: 4
boundary: 真实 G4WService/iLink 入站、命令分发、会话记录读取和协议发件箱；固定离线普通回复，不调用在线模型或真实微信账号。
```

每条命令由 smoke 通过 `send_and_wait` 发送并等待完成事件、delivery 和协议发送记录；测试断言接收事件中的 `senderId`、群 ID、正文、delivery 来源、非空回复及协议目标 `to_user_id` 与该消息发送者相符。回放另断言默认和指定日期结果排除其他发送者的 marker，而相邻发送者结果只包含其自身内容。以上是本地合成 iLink/G4WService 回放，不代表真实微信账号或平台送达。GitHub 运行 #202 / job `155654192608` 则独立确认同一 SHA 的正式 CI 全部成功。

## 两个冒烟脚本的完整差异

以下为 `git diff --unified=0 7231991..6ccebe0 -- scripts/smoke_wechat_chat_digest.py scripts/smoke_wechat_digest.py` 的完整差异（0 行未变上下文，包含全部新增与删除行）：

```diff
diff --git a/scripts/smoke_wechat_chat_digest.py b/scripts/smoke_wechat_chat_digest.py
index 425e34b..fccf610 100644
--- a/scripts/smoke_wechat_chat_digest.py
+++ b/scripts/smoke_wechat_chat_digest.py
@@ -21,0 +22 @@ EMPTY_DATE = (datetime.fromisoformat(REPORT_DATE).date() - timedelta(days=3650))
+ADJACENT_SENDER_ID = f"{replay_support.SENDER_ID}-adjacent"
@@ -24,0 +26 @@ OLDER_MARKER = "SMOKE-CHAT-DIGEST-OLDER-5D77"
+ADJACENT_MARKER = "SMOKE-CHAT-DIGEST-ADJACENT-4C16"
@@ -70,0 +73,8 @@ def replay(root: Path) -> dict:
+                replay_support.raw_message(
+                    "chat-digest-adjacent-message",
+                    "",
+                    f"{ADJACENT_MARKER} 仓库盘点安排在周五下午，清单由值班同事准备。",
+                    REPORT_DATE,
+                    hour=11,
+                    sender_id=ADJACENT_SENDER_ID,
+                ),
@@ -102,0 +113,15 @@ def replay(root: Path) -> dict:
+            assert ADJACENT_MARKER not in default_reply, "default digest included another sender's messages"
+
+            adjacent_command = replay_support.raw_message(
+                "chat-digest-adjacent-command", "", f"/对话整理 {REPORT_DATE}", REPORT_DATE,
+                hour=13, sender_id=ADJACENT_SENDER_ID,
+            )
+            adjacent_event, adjacent_delivery, adjacent_reply = replay_support.send_and_wait(
+                fixture, process, root, adjacent_command,
+            )
+            assert adjacent_event["type"] == "wechat.command", adjacent_event
+            assert adjacent_delivery.get("source") == "command", adjacent_delivery
+            assert f"范围：{REPORT_DATE}；实际1条" in adjacent_reply, adjacent_reply
+            assert ADJACENT_MARKER in adjacent_reply, adjacent_reply
+            for excluded in (TOPIC_MARKER, TODO_MARKER, OLDER_MARKER):
+                assert excluded not in adjacent_reply, f"adjacent digest included {excluded!r}: {adjacent_reply}"
@@ -122,0 +148 @@ def replay(root: Path) -> dict:
+            assert ADJACENT_MARKER not in selected_reply, "selected digest included another sender's messages"
@@ -156,0 +183 @@ def replay(root: Path) -> dict:
+                "adjacentReply": adjacent_reply,
diff --git a/scripts/smoke_wechat_digest.py b/scripts/smoke_wechat_digest.py
index e44dfcf..347c488 100644
--- a/scripts/smoke_wechat_digest.py
+++ b/scripts/smoke_wechat_digest.py
@@ -225 +225,3 @@ class ILinkFixture:
-def raw_message(message_id: str, group_id: str, text: str, date: str, hour: int = 10) -> dict:
+def raw_message(
+    message_id: str, group_id: str, text: str, date: str, hour: int = 10, *, sender_id: str = SENDER_ID,
+) -> dict:
@@ -231 +233 @@ def raw_message(message_id: str, group_id: str, text: str, date: str, hour: int
-        "from_user_id": SENDER_ID,
+        "from_user_id": sender_id,
@@ -272,0 +275,2 @@ def send_and_wait(fixture: ILinkFixture, process, root: Path, message: dict):
+    sender_id = message["from_user_id"]
+    assert payload.get("senderId") == sender_id, (message_id, payload)
@@ -281 +285 @@ def send_and_wait(fixture: ILinkFixture, process, root: Path, message: dict):
-    assert all(item.get("to_user_id") == SENDER_ID for item in sends)
+    assert all(item.get("to_user_id") == sender_id for item in sends), (message_id, sends)
```

差异只增加相邻发送者隔离覆盖，并强化入站发送者和协议发送目标断言。新增命令仍经过 `send_and_wait` 并等待发送；没有增加跳过发送的分支、吞掉异常的处理或放宽既有断言。

## 脱敏与密钥检查

回放使用本地合成消息和合成发送者 ID，不包含真实账号、真实聊天内容、在线模型结果或凭据。上文回放片段仅保留范围、数量、执行边界及结果类别，marker 内容已脱敏。`python tools/check_public_tree.py` 扫描工作树未发现私钥、API/GitHub/AWS 密钥、数据库凭据、微信 app ID、私有文件或本机 Windows 路径；提交前另对文档差异执行密钥模式扫描。
