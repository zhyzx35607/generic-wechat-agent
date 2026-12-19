# 微信会话 `/查找` 复审证据

## 范围与基线

- 被复审提交：`0020fc0`（`feat(continuous_business_upgrades): 在当前微信会话中查找机器人已接收的消息`）。
- 本文记录提交 `0020fc0` 的实际差异、CI 工作流命令执行结果和离线协议烟测断言；第三轮另补充了服务退出后的本地 transcript 复读验证。
- 本轮未修改业务实现；新增验证只使用本地合成消息，并由 `G4WService` 写入临时会话存储。

## `0020fc0` 实际代码差异

`git show --stat 0020fc0` 的文件级差异为：

| 文件 | 实际变更 |
| --- | --- |
| `.github/workflows/ci.yml` | 增加 `python scripts/smoke_wechat_conversation_search.py` CI 步骤。 |
| `G4W/wechat/commands.py` | 注册 `/查找 <关键词>`；从当前绑定读取账号、发送者和群 ID；读取 `chat_digest_messages`；只保留 `role == "user"`；复用 `search_messages`；输出北京时间、倒序结果和无匹配/历史不可用提示。 |
| `README.md` | 增加命令用法、匹配规则、结果限制、范围边界和烟测说明。 |
| `scripts/smoke_wechat_conversation_search.py` | 通过本地 iLink 夹具启动真实 `G4WService`，回放两个隔离私聊，检查入站事件、命令结果和真实 `/ilink/bot/sendmessage` 请求。 |
| `tests/test_chat_digest_command.py` | 增加当前会话检索、文本匹配、截断、倒序、助手消息排除、查找指令排除、无匹配、历史不可用和帮助注册测试。 |

以下为 `0020fc0` 中与功能主路径对应的实际代码差异（摘自 `git show 0020fc0^..0020fc0`）：

```diff
+        if name == "查找":
+            if not args:
+                return "用法：/查找 <关键词>"
+            account_id = str(binding.get("accountId") or "").strip()
+            sender_id = str(binding.get("senderId") or "").strip()
+            group_id = str(binding.get("groupId") or "").strip()
+            if not account_id or not sender_id:
+                return "无法确定当前对话，请从微信会话重新发送 /查找 <关键词>。"
+            conversations = getattr(self.service, "conversations", None)
+            read_history = getattr(conversations, "chat_digest_messages", None)
+            if not callable(read_history):
+                return "⚠️ 当前会话历史记录暂不可用，无法查找。仅能检索机器人已接收并仍保留的当前会话消息，不会读取其他会话或补取微信历史。"
+            try:
+                history = read_history(account_id, sender_id, group_id)
+            except Exception:
+                return "⚠️ 当前会话历史记录暂不可用，无法查找。仅能检索机器人已接收并仍保留的当前会话消息，不会读取其他会话或补取微信历史。"
+            if not isinstance(history, list):
+                return "⚠️ 当前会话历史记录暂不可用，无法查找。仅能检索机器人已接收并仍保留的当前会话消息，不会读取其他会话或补取微信历史。"
+            messages = [
+                {
+                    "role": "customer",
+                    "text": message.get("text") or "",
+                    "created_at": message.get("timestamp") or "",
+                }
+                for message in history
+                if isinstance(message, dict)
+                and str(message.get("role") or "").casefold() == "user"
+            ]
+            results = search_messages(
+                [{"id": "current-session", "follower_id": "用户", "messages": messages}],
+                args,
+                limit=11,
+                context_window=0,
+            )
+            return _format_conversation_search_results(args, sender_name, results)
```

`0020fc0` 没有修改 `G4W/memory/conversation.py` 或
`generic_wechat_agent/conversation_search/__init__.py`；它直接复用提交前已有的
`ConversationStore.chat_digest_messages(account_id, sender_id, group_id)` 和
`search_messages(...)`。前者负责按账号、发送者、群 ID 精确筛选留存消息并过滤命令，后者负责普通文本匹配、时间倒序和片段生成。上面的主路径差异因此是新增命令接入，而不是新增历史存储或检索算法。

## 检索范围和行为核实

- **私聊范围**：`groupId == ""` 且 `accountId`、`senderId` 同时精确相等才会进入当前私聊结果；其他账号、其他发送者、群聊记录均被排除。
- **群聊范围**：`groupId` 作为同一 scope 的一部分精确匹配；`tests/test_chat_digest_command.py::test_search_command_limits_results_to_current_group_scope` 验证当前群命中、其他群/私聊/其他账号/助手消息均排除。
- **跨会话隔离**：两个不同私聊 sender 的输入分别只返回本会话消息；群聊同样不能穿透到其他群或私聊。
- **普通文本匹配**：`generic_wechat_agent.conversation_search.search_messages` 使用普通连续文本查找；烟测覆盖中文关键词、链接和时间文本，不依赖正则或向量检索。
- **时间倒序**：`search_messages` 返回 newest-first；命令最多展示 10 条，输出明确标注“按时间倒序”；单测和烟测均断言较新的 14:35 先于较旧的 09:15。
- **排除查找指令**：`chat_digest_messages` 过滤以 `/` 开头的正文，亦过滤 `重置上下文`；重复 `/查找 会议` 仍只得到原始两条消息，不会把查找命令自身索引为结果。
- **无匹配**：返回 `当前会话没有找到包含关键词「…」的用户消息`，并附当前会话范围说明；单测和烟测均断言。
- **历史不足/不可用**：当 `chat_digest_messages` 缺失、抛异常或返回非列表时，返回 `当前会话历史记录暂不可用，无法查找`，并明确不会读取其他会话或补取微信历史；单测覆盖缺少存储入口的情况。历史条数少于关键词匹配数量时只返回已有留存消息，不伪造或补取历史。
- **助手消息**：命令只把历史中 `role == "user"` 的条目转换为检索输入，助手回复不会成为命中结果。

## 与已有历史检索功能的复用关系

- `/查找` 和 `/对话整理` 共用 `ConversationStore.chat_digest_messages(account_id, sender_id, group_id)`，因此账号、发送者、群 ID 精确 scope、留存投影和命令过滤规则一致。
- `/查找` 复用 `generic_wechat_agent.conversation_search.search_messages` 的普通文本匹配、时间排序和片段生成能力，只将结果格式化成微信短回复，并设置 `context_window=0`。
- `/群搜` 仍复用 `G4W/wechat/group_search.py` 的按群、按日期历史检索；它的日期参数和群历史边界与当前会话 `/查找` 有意不同，不互相扩大范围。

## CI 工作流本地执行记录

使用临时 Python 3.12 虚拟环境（避免系统 Python 的 PEP 668 限制），按 `.github/workflows/ci.yml` 原顺序执行以下原样命令；全部退出码均为 `0`：

```text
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
python scripts/smoke_wechat_session_markdown_export.py
python scripts/smoke_wechat_conversation_search.py
python scripts/replay_session_search.py
python scripts/smoke_wechat_search_context.py
python scripts/smoke_message_bookmarks.py
python scripts/smoke_conversation_message_bookmarks.py
python scripts/smoke_conversation_notes.py
python scripts/smoke_handoff_export.py
python scripts/smoke_unanswered_triage.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

`pytest -v` 结果为 `613 passed, 1 warning`；长程评估结果为 `100` 个场景通过。除此之外，本轮还执行 `git diff --check`、`python tools/check_public_tree.py` 和提交差异秘密扫描；均通过。未提交真实 token、密钥、上下文令牌或原始个人数据。

## CI 烟测：两个隔离私聊和真实发送请求

`scripts/smoke_wechat_conversation_search.py` 的输入为本地合成、已脱敏的两条一对一会话：

- **会话 A**（sender `smoke-wechat-search-user-a`）：较早消息 `09:15`、较新消息 `14:35`，都含普通中文关键词 `会议`、链接和时间；随后发送两次 `/查找 会议`，最后发送无匹配词 `/查找 不存在的离线检索词`。
- **会话 B**（sender `smoke-wechat-search-user-b`）：只有一条含 `会议` 的隔离消息，随后发送 `/查找 会议`。

烟测通过正式服务入口接收入站消息，并断言每个事件的 `type` 为 `wechat.user_message` 或 `wechat.command`、投递来源为 `conductor` 或 `command`。命令响应没有直接调用 `CommandRouter`，而是从 iLink 夹具捕获实际发送请求并逐条检查：

- 路径为 `/ilink/bot/sendmessage`；
- `to_user_id` 与输入会话 sender 一致（A/B 不串）；
- `context_token` 存在但输出统一显示为 `[合成令牌已脱敏]`；
- HTTP 状态为 `200`；
- 协议响应 `{"ret": 0}`；
- 返回正文包含匹配条数、倒序结果、无匹配提示，且不包含另一会话内容或 `/查找` 指令本身。

第三轮 `python scripts/smoke_wechat_conversation_search.py` 回放结束后，服务已退出；烟测随即重新创建 `ConversationStore`，从实际落盘的临时本地 transcript 复读并核对 `chat_digest_messages` 投影。以下摘要对应 `/tmp/ci-wechat-session-search-round3.log` 中的 CI 回放记录，可用 transcript 字节数和 SHA-256 复核文件身份：

```json
{
  "本地存储复核": {
    "存储来源": "真实 G4WService 写入的本地合成会话 transcript；服务退出后重新打开 ConversationStore 复读",
    "会话A": {
      "文件": "state/memory/conversations/smoke-wechat-search-user-a/transcript.md",
      "字节数": 9719,
      "SHA256": "c83fd4a62a88722b4990c55c3ff595d93bb63b15a0d6a4c7abc6397a01d7ed36",
      "可检索用户消息数": 2,
      "原始记录含查找命令": true,
      "检索结果排除命令": true
    },
    "会话B": {
      "文件": "state/memory/conversations/smoke-wechat-search-user-b/transcript.md",
      "字节数": 2311,
      "SHA256": "351feeb10e8fa631d8f1e7a9a60763764c9fff52fce8aaa01e48987f9a722ebb",
      "可检索用户消息数": 1,
      "原始记录含查找命令": true,
      "检索结果排除命令": true
    },
    "跨会话隔离已复核": true,
    "无结果关键词未出现在可检索记录": true
  },
  "assertions": {
    "oneToOneSessionsIsolated": true,
    "chineseKeywordLinksAndTimesReturned": true,
    "senderNamesReturned": true,
    "singleDateFilter": true,
    "inclusiveDateRangeFilter": true,
    "resultLimit": true,
    "matchesOrderedNewestFirst": true,
    "noMatchReported": true,
    "searchCommandExcludedFromResults": true,
    "repeatSearchDidNotIndexItsOwnCommand": true,
    "crossSessionContentExcluded": true,
    "persistedTranscriptsReadBack": true,
    "storedSearchCommandsExcluded": true,
    "persistedNoMatchScenarioVerified": true,
    "outboundProtocolRequestsObserved": 33
  },
  "boundary": "仅验证本地合成消息经真实 G4WService、iLink 协议夹具和发件箱的离线回放；不代表真实微信平台接受或验收。"
}
```

会话 A 的原始 transcript 包含两次 `/查找 会议` 和 `/查找 不存在的离线检索词`，会话 B 的原始 transcript 包含 `/查找 会议`；复读后的检索投影分别只含 2 条和 1 条普通用户消息。检索命令虽然保留在原始记录中，但不进入可搜索消息；关键词 `不存在的离线检索词` 未出现在任一会话的可检索记录中。回放正文、发送方和协议令牌均为合成/脱敏数据，不能作为真实微信聊天记录或平台验收证明。

## 结论

`0020fc0` 已满足当前会话 `/查找` 的私聊、群聊、隔离、匹配、排序、指令排除、无匹配和历史不可用边界；本轮增加服务停止后读取已落盘会话记录的复核证据，没有改变业务行为。回放只证明本地合成会话路径，不代表真实微信平台验收。
