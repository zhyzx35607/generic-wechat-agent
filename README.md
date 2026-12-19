# G4W 微信智能助手

G4W 是一套可自行部署的微信智能助手，包含微信公众号消息回调、微信机器人通道和本地管理控制台。数据默认保存在本地工作区；不配置模型时也可运行基础功能。

## 功能

- **微信消息与管理**：处理微信公众号回调和微信机器人消息，在控制台查看运行状态、管理业务数据。
- **群聊引用消息回复**：将本次问题与引用正文分开处理，保留原消息标识及协议明确提供的发送者身份；引用作者未知时不推断，正文无法读取时会明确说明，不猜测或编造，并提示用户重述问题或复制文字。
- **群聊触发控制**：每群可选择被提及、回复引用、关键词、始终响应或关闭普通消息触发；没有单独配置的群保持现有行为。
- **群聊投票**：在群内创建投票、提交选项并查看结果；每位成员每项投票只能投一票，投票按微信账号和群聊隔离。
- **微信对话整理**：在微信中按最近条数或日期回顾自己与助手的已记录普通对话，返回可长按复制的中文主题要点和待办；按账号、发送者及群聊隔离，不混入其他人的对话。
- **会话预约发送**：在咨询会话的回复编辑器中编写消息并设定发送时间；可查看计划、编辑或取消待发送消息，并查看到时发送结果。
- **公众号批量定时通知**：在管理控制台编写并预览通知，选择已有服务会话中的微信用户，设置发送时间；可编辑、取消待发送任务，并查看逐位用户的发送结果。
- **聊天问卷**：发布单选题和短文本题，用户在微信中逐题作答，可暂停后继续。后台查看参与与完成情况、选项分布和逐份答案，并导出 CSV；每次发布保留独立题目版本。
- **运营工具**：电子资料领取、优惠券领取与核销、小型活动报名与签到、预约、订单查询、服务菜单和需求收集。
- **关键词自动回复**：在管理后台创建、编辑、启用、停用和删除回复规则，按精确匹配或包含匹配用户消息，并在保存前试问当前草稿的命中结果与回复内容。
- **常用回复**：按分类管理并搜索常见回复；可用 `{{称呼}}`、`{{日期}}` 等命名占位符，在会话中填写、预览后插入可编辑草稿，再由客服确认发送。
- **常见问题管理**：在独立页面维护问题、关键词和标准答复，预览命中结果；常见问题与关键词自动回复共用同一组规则。
- **微信公众号图文菜单**：在管理后台编辑菜单名称、排序、二级菜单及文字回复或网页链接，预览后发布到公众号；用户点击文字菜单可收到配置的回复，点击网页菜单会直接打开链接。
- **客户服务**：配置关键词常见问题，管理待跟进工单，并通过控制台接待和回复转人工咨询；可为微信咨询会话设置跟进状态、负责人和备注，在待办列表集中处理；也可从选中的会话提取待办并核对对应消息证据，提取结果按会话隔离。微信用户也可在聊天中发送「重置上下文」重置后续回复的模型上下文。
- **会话分类标签**：自定义标签并分配给会话，列表和详情显示保持一致；可同时选择多个标签筛选出全部匹配的会话，刷新后仍保留。
- **会话置顶与未读**：在咨询收件箱置顶重要微信会话、手动标记已读或未读，按未读状态筛选并查看未读数量；状态刷新后保留，可从会话列表快速取消置顶或清除未读。
- **会话消息搜索与导出**：按关键词、联系人、会话、发送者和时间范围查找已有咨询消息，查看发送人、时间和摘要；点击结果可直接打开对应会话并定位到命中消息，也可通过 CLI 或 API 将命中消息及上下文导出为 Markdown 或 JSON。
- **会话活动统计**：按会话和日期范围查看逐日消息总量及客户、客服发送者计数，可通过 CLI 或 API 查询并导出 CSV。
- **消息收藏**：收藏咨询会话中的特定消息并添加分类标签，可按标签回看收藏，也可调整标签或取消收藏。
- **微信会话记录导出**：在咨询收件箱中选择会话和日期范围，将该会话的消息导出为 Markdown。
- **待处理会话交接单**：从咨询收件箱为选中的会话生成交接单，可选择脱敏、预览核对后确认导出。
- **未发送回复草稿**：按当前操作员和会话自动保存文字回复，切换会话或刷新后可继续编辑；可筛选有草稿的会话并主动清除。
- **长期协作**：管理本地知识库和记忆、定时提醒，并按需启用模型能力。

## 安装与快速启动

需要 Python 3.11 或更新版本，并在仓库根目录执行以下命令。推荐使用虚拟环境；运行应用只需安装基础依赖，开发和测试可安装 `dev` 依赖：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv/g4w"
source "${TMPDIR:-/tmp}/venv/g4w/bin/activate"

# 运行应用
python -m pip install -e .

# 如需运行测试或 lint，改用：
# python -m pip install -e '.[dev]'
```

启动本地管理控制台：

```bash
python -m G4W web --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765> 使用管理控制台。应用默认以离线模式运行；会话搜索和导出不需要模型，但需要本地咨询收件箱中已有消息。配置模型后，可用 `python -m G4W web --use-model` 启用模型；也可在另一个已激活虚拟环境的终端运行 `python -m G4W cli` 进入终端对话。运行 `python -m G4W --help` 查看命令，`python -m G4W doctor` 检查配置。

使用微信机器人通道前，运行 `python -m G4W login` 扫码登录，再运行 `python -m G4W start` 启动服务。

## 普通消息收发恢复验证

可在本地运行真实应用进程，向 iLink 适配器投递脱敏的合成普通消息，并检查消息经过事件分发与会话处理后，回复请求确实到达本地协议接收端：

```bash
python scripts/smoke_message_recovery.py
```

该流程使用固定离线回复边界，不调用模型；它验证本地消息接收、分发和发送链路，不会连接或登录真实微信账号，也不代表微信客户端实机验收。真实使用仍需先完成上文的微信机器人扫码登录与服务启动。

可运行上下文重置隔离烟测，验证 A 发送「重置上下文」后只隐藏 A 的旧对话，B 的历史仍保留：

```bash
python scripts/smoke_context_reset.py
```

该流程通过真实服务分发合成 iLink 消息，使用固定离线回复并检查回复到达本地协议接收端；不会调用模型、连接真实微信账号或删除聊天记录与长期记忆。

2026-12-14 的一次脱敏端到端运行记录见 [`docs/context-reset-smoke.md`](docs/context-reset-smoke.md)。

## 群聊引用消息回复

在目标群里发送 `/群唤醒 mention` 后，可按以下方式使用：

- 直接提问：在微信输入框中实际选择机器人作为 `@` 对象，再输入问题；只手打 `@名称` 不一定会成为协议提及，不能作为可靠触发方式。若配置了机器人别名，正文包含该别名也会触发。
- 追问机器人：引用机器人的回复并补充新问题。只有引用发送者 ID 能确认是机器人时，`mention` 模式才会据此唤醒；若客户端没有提供可核验的 ID，请直接 `@` 机器人。
- 群聊保持安静：在已配置 `mention` 的群里，普通闲聊和只提及其他群友的消息不会触发；但未配置触发规则的旧群仍沿用原有行为。

群聊回复中，当前消息正文与引用内容分开处理。引用正文从收到的 `ref_msg.message_item` 中读取（文本取 `text_item.text`，语音转写取 `voice_item.text`）；原消息 ID 优先取 `ref_msg.svr_id`，再依次回退到 `ref_msg.message_item.msg_id`、`ref_msg.message_item.message_id`。结构化的 `quotedMessage` 分别保留引用正文 `text`、发送者 `senderId`、原消息 ID `messageId` 和摘要 `title`；其中 `ref_msg.title` 不是原文。引用发送者只采纳引用项或引用载荷中明确提供的身份；未提供时保持未知，不会根据摘要、显示名或当前发送者推断。

当前消息中的显式提及名单规范化为 `mentionedUserIds`，只采集协议明确提供的 ID 列表，支持多个被提及者并去重；不会将引用内容中的提及名单当作当前消息的提及。`botMentioned` 只接受协议明确提供的布尔标记，不会从普通文字中的 `@` 推断机器人被提及。

消息通过触发检查后，如果包含引用载荷但引用正文为空或不可读，会回复「我看不到你引用的那条消息，请把原文复制过来，或简单说说它的内容。」，不猜测或编造引用内容。可复制原文或重述问题，再按照本群的触发规则重新提问。若入站消息完全没有引用载荷，系统无法恢复客户端没有传来的引用，也不会用摘要或先前的引用冒充本次原文。

### 群聊翻译

在群聊中发送 `/翻译 <目标语言> <原文>`，翻译命令中明确提供的文字；也可引用一条可读消息并发送 `/翻译 <目标语言>`，翻译该引用正文：

```text
/翻译 英文 早上好，今天方便开会吗？
# 引用一条可读消息后：
/翻译 中文
```

命令提供原文时优先翻译该原文；只指定目标语言时才使用本条消息的可读引用正文。缺少可读引用且未提供原文时，助手会提示补充内容。普通聊天不会自动翻译，也不会从摘要或其他消息推断原文。

翻译使用现有主控模型，不单独配置翻译模型。可在仓库根目录 `.env` 中设置模型名，例如 `G4W_CONDUCTOR_MODEL=deepseek-v4-flash`；模型服务凭据沿用主服务配置，保存在本机 `runtime/app/mykey.py` 或 `runtime/app/mykey.json` 中，不要将密钥发到群聊或提交到版本库。原文或引用正文会发送给配置的模型服务处理；请勿翻译不应提供给该服务商的敏感内容。

运行本地引用回复烟测：

```bash
bash scripts/smoke_quoted_reply.sh
```

运行包含群聊触发、引用上下文、失败恢复和重复投递检查的离线组合回放：

```bash
python scripts/smoke_reply_quote_context.py
```

烟测以脱敏的合成协议事件回放经过真实服务分发、上下文、发件箱和出站链路；不会调用在线模型，也不会连接真实微信账号或向微信真实发送消息。因此，它验证的是引用事件处理与出站流程，不代表真实微信客户端实机验收或在线模型回答质量验收。

## 群聊触发控制

群聊触发配置按群分别保存。没有配置记录的群继续使用现有触发行为；新建配置默认启用 `mention` 模式，唤醒词为空。显式配置的 `mention` 模式接受协议提供的机器人提及标记、当前消息提及名单中包含机器人 ID、可确认引用了机器人消息，或消息中包含配置的机器人别名；若协议明确提供了多个提及者但其中不含机器人，则保持静默。显式配置的 `reply` 模式按引用触发；已知机器人 ID 时，只接受引用发送者 ID 与机器人 ID 相同的消息，未提供机器人 ID 时兼容接受任意作者的引用。`keyword` 模式在消息正文包含任一唤醒词时触发（不区分大小写）；`always` 模式允许普通群消息触发；`off` 模式关闭普通消息触发。附件消息和已识别的命令不受普通消息触发过滤影响。

群内命令中，`status` 用于查询当前群设置：

```text
/群唤醒 status
/群唤醒 mention
/群唤醒 reply
/群唤醒 keyword 资料,报价
/群唤醒 always
/群唤醒 off
```

设置保存在应用状态目录的 `group-trigger-config.json` 中，重启后保留。`off` 对应内部的 `disabled` 模式。可用本地协议回放端到端烟测验证命令、消息分发和持久化：`python scripts/smoke_group_trigger_controls.py --work-dir "${TMPDIR:-/tmp}/g4w-group-trigger-smoke"`。

入站消息不包含发送者是否为群管理员的信息，因此无法据此验证管理员身份。运营方应通过群管理规范限制谁可以操作群触发配置；不要将命令视为具备管理员鉴权。

### 排查上下文与投递

要核对模型实际收到的当前消息、引用和提及信息，可在对应会话发送 `/input on`，重现一次问题后查看应用状态目录下 `memory/conversations/<发送者>/conductor/rounds/.../inputs/turnNN.json`。`contextSources.userMessageContexts` 按消息分别记录 `userText`、`quotedMessage` 和提及字段；`submittedRequest` 是规范化后的实际模型输入。排查后发送 `/input off`；快照包含完整模型输入和工具定义，可能含敏感信息，不要公开分享。

若机器人回复引用不可读提示，复制引用原文或重述问题后按本群触发方式重新发送。临时出站失败会记录在状态目录的 `outbox.json`（查看 `lastError`、`attempts`、`nextAttemptAt`），服务会退避重试；先检查网络和微信登录状态，再查看日志或运行 `python -m G4W doctor`。入站处理失败可在 `events.json` 查看事件的 `status` 和 `error`；`failed` 事件不会自动重新排队，修复原因后请重新发送问题。不要清空状态文件来尝试恢复。

## 群聊投票

在目标群中使用以下命令创建投票、投票或查看结果：

```text
/投票 周末活动 徒步｜聚餐｜看电影
/投票 1 2
/投票 1
```

第一条命令会创建投票并返回编号；选项之间使用全角竖线 `｜` 分隔。示例假设返回编号为 `1`，使用时请替换为实际编号。群成员可用选项编号（如第二条中的 `2`）或选项原文提交选择；纯数字始终按选项编号处理。发送 `/投票 <编号>` 可查看当前票数和参与人数。每位群成员在同一投票中只能投一票，提交后不能更改。投票按微信账号和群聊隔离，不同账号或群的投票与结果互不混用。

离线回放真实消息处理与回复链路：

```bash
python scripts/smoke_wechat_group_poll.py
```

## 微信对话整理

先按上文「安装与快速启动」安装依赖，并完成微信机器人登录与启动，即可在微信中发送：

```text
/对话整理
/对话整理 最近20条
/对话整理 2026-12-18
/对话整理 2026-12-01 2026-12-18
```

不带参数时回顾最近 50 条已记录的普通对话消息；`最近N条` 支持 1～200 条。日期必须写成 `YYYY-MM-DD`，单个日期只回顾当天，两个日期回顾起止日期之间的消息；按上海（`Asia/Shanghai`）时区划分自然日，包含起止两天。

无需预先给发言加上「主题」「待办」等标签，像平常一样讨论后再整理即可，例如：

```text
我们下周演示新版搜索，先把页面流程讲清楚。
我来整理演示材料，报名名单还需要核对。
/对话整理 最近20条
```

助手会返回可长按复制的纯文本中文，按主题列出要点和待办。整理采用轻量原文提取，不调用翻译，也不虚构原文未说明的负责人或期限；可用消息少于请求条数或没有可整理记录时，会清楚提示，不会补造内容。

回顾范围以当前微信账号、当前发送者及群 ID 隔离。私聊与群聊互不混用；在群里只整理当前发送者与助手的已记录往来，不包含其他群成员的发言。需要回顾全群讨论时，请使用 `/群摘要`。

仅使用本次升级后保存、已明确标记账号及私聊／群聊归属的普通对话记录；旧版缺少归属信息的日志不会混入，避免跨账号或跨群泄露。默认剔除命令、命令回复和系统进度提示，整理结果自身也不会在下次被重复整理。命令只读取本地已有记录，不会从微信补取历史消息。

安装依赖后，可在仓库根目录一键运行本地回放验证：

```bash
python scripts/smoke_wechat_chat_digest.py
```

脚本检查默认整理和指定日期整理的 `【主题要点】` 与 `【待办线索（原文提出）】`，并核对指定日期只涵盖当天的消息。选择无记录的日期应返回「所选范围内没有可整理消息」，发送 `/对话整理 最近1条` 应返回「未找到足够可整理内容」。脚本交错回放同一账号下的两条私聊，确认两边的整理结果都只引用各自会话的消息，且回复收件人与原消息发送者一致。

脚本从本地 iLink 协议回放进入真实的 `G4WService`、`WeixinChannel`、消息分发和 `outbox` 发件箱链路；普通模型回复在测试边界替换为固定离线内容。它不会登录或连接真实微信账号，也不会调用云端模型，不能代替真实微信客户端或在线模型的实机验收。

## 群聊摘要

在目标群中发送以下命令，可按单日或日期范围汇总该群已记录的消息：

```text
/群摘要 2026-12-18
/群摘要 2026-12-01 2026-12-18
```

日期使用 `YYYY-MM-DD` 格式；日期范围包含起止两天，并按北京时间划分自然日。生成的 Markdown 摘要保存在应用状态目录的 `group-digests/` 子目录中；若设置了 `G4W_STATE_DIR`，该目录位于其指定的状态目录下。命令会返回实际导出路径，便于查找文件。

机器人会直接返回可复制的 Markdown 摘要正文，并将同一正文导出到文件。摘要按“讨论主题”“已确认决定”“待办事项”“明确标注的负责人和期限”分类；这些分类只提取消息中明确写出的 `主题：`、`决定：`、`待办：`、`负责人：`、`期限：` 等字段，不会猜测未说明的结论或任务，原始消息也会保留在摘要末尾。

所选日期内没有该群已记录的消息时，机器人会明确回复没有消息，不会生成摘要文件。摘要只读取当前群在本地已有的记录，不会从微信补取历史消息，也不会读取其他群或一对一会话；它不会修改原始消息。Markdown 文件可能包含群成员发言、昵称和时间等信息，请妥善保管，分享前检查并按需脱敏。

## 群聊历史消息搜索

在目标群中发送 `/群搜 <关键词> YYYY-MM-DD [YYYY-MM-DD]`，按关键词和日期查找本地已记录的群消息：

```text
/群搜 迁移 2026-12-18
/群搜 项目上线 2026-12-01 2026-12-18
```

关键词可以包含空格；日期使用 `YYYY-MM-DD` 格式，省略结束日期时只查询指定日期，日期范围包含起止两天并按北京时间划分。结果按时间顺序返回发送者 ID、北京时间和原文，便于直接复制；没有匹配项时会明确提示。命令只查询当前账号、当前群聊中已存消息，不会从微信补取历史消息，也不会读取其他群或一对一会话。入站协议不提供发送者是否为群管理员的信息，因此命令本身无法验证管理员身份。

## 接入微信公众号

复制环境变量模板，再按需填写：

```bash
cp .env.example .env
```

公众号管理后台的服务器地址需指向应用的 `/wechat/callback`；回调 Token 要与应用环境变量 `G4W_WECHAT_CALLBACK_TOKEN` 一致。首版回调使用明文消息模式，公众号需要能通过公网 HTTPS 访问应用。若设置 `G4W_WEB_TOKEN`，控制台接口需使用对应的 Bearer 令牌。

常用配置项：

| 配置项 | 用途 |
| --- | --- |
| `G4W_WECHAT_CALLBACK_TOKEN` | 校验微信公众号回调签名 |
| `G4W_WEB_TOKEN` | 保护管理控制台及其 API |
| `G4W_WEBHOOK_TOKEN` | 保护消息 Webhook |
| `G4W_PUBLIC_BASE_URL` | 对外提供优惠券等页面时使用的公网地址 |
| `G4W_WECHAT_APP_ID`、`G4W_WECHAT_APP_SECRET` | 调用公众号客服消息接口等能力 |
| `G4W_WORKSPACE_ROOT` | 指定工作区目录；未设置时由应用推导 |
| `G4W_CONDUCTOR_MODEL`、`G4W_WORKER_MODEL` | 配置主控与后台工作者模型 |

控制台令牌应设置在应用进程环境变量中。公众号 AppID 和 AppSecret 还需符合对应微信接口的权限和 IP 白名单要求。

## 公众号批量定时通知

启动管理控制台后，打开 <http://127.0.0.1:8765/scheduled-posts>（或从控制台导航进入「定时消息」）。选择服务台中已有会话的微信用户，填写标题和内容，设置发送时间，并先查看预览再创建任务。列表会显示待发送、发送中、已发送或失败状态；待发送消息可编辑或取消，发送后可查看逐位用户的实际结果。

公众号消息经现有客服消息接口发送。真实发送需要配置 `G4W_WECHAT_APP_ID` 和 `G4W_WECHAT_APP_SECRET`，公众号也需具备相应接口权限。微信客服消息受用户最近一条消息的 48 小时窗口限制；创建成功不代表预约时间仍在窗口内。若发送时窗口已结束或微信拒绝发送，后台会保留失败原因。请将发送时间安排在每位用户的窗口截止时间前。

不接入微信也可以在本地预览示例并查看模拟投递结果。此脚本使用临时状态目录和本地发送函数，不会连接微信：

```bash
python examples/scheduled_posts_preview.py
```

要在管理后台实测完整流程，可将发送模式设为 `local` 后启动应用。页面上创建的消息会通过本地发送方式记录在状态目录的 `scheduled-posts-local-deliveries.jsonl` 中，不会调用微信接口：

```bash
G4W_BROADCAST_SEND_MODE=local python -m G4W web --host 127.0.0.1 --port 8765
```

访问 <http://127.0.0.1:8765/scheduled-posts>，创建一条未来时间的消息，保存后可以编辑或取消；保留待发送任务并等待到设定时间，即可在列表查看本地投递结果。管理后台使用旧的 `/api/broadcast-schedules` 接口的客户端仍可继续工作。

## 会话预约发送

启动控制台并打开首页的「咨询收件箱」，选择要联系的微信会话。在回复编辑器中输入消息并设置发送时间，提交后即可预约；在会话的计划列表中查看待发送内容、发送时间和状态，也可编辑或取消尚未发送的消息。计划状态包括待发送、发送中、已发送、发送失败和已取消；发送成功后消息也会记入原会话。

应用运行期间会持续检查到期计划，并调用现有客服消息发送流程。需让应用保持运行直到预约发送完成；应用停止期间不会执行发送，重启后会处理仍处于待发送状态且已到期的计划。

会话预约发送是一对一回复，适合为当前咨询安排后续答复；「公众号批量定时通知」则用于选择多位用户并统一安排通知。两者的计划和结果分别管理。

发送仍受微信公众号客服消息规则约束：需配置 `G4W_WECHAT_APP_ID` 和 `G4W_WECHAT_APP_SECRET`，公众号需具备客服消息接口权限，且用户最近一条消息的 48 小时客服窗口在实际发送时仍须有效。消息长度不能超过 2048 个 UTF-8 字节。若窗口失效或微信接口拒绝发送，计划会保留失败状态及原因，便于在列表检查。

## 管理关键词自动回复

启动管理控制台后，打开 <http://127.0.0.1:8765/keyword-replies>（或从控制台导航进入「关键词回复」），可新增或编辑规则，启用、停用或删除规则。每条规则可设置名称、一个或多个关键词、匹配方式和回复内容；关键词可逐行填写，也可用逗号分隔。匹配前会移除消息和关键词中的空白并统一大小写。「精确匹配」要求规范化后的消息与某个关键词相同；「包含关键词」要求规范化后的消息包含任一关键词。规则列表显示已保存的匹配方式。在表单中填写测试消息并点击「试问」，可直接预览当前表单草稿的命中结果、匹配方式和回复内容；试问不会保存规则。

例如，填写名称「营业时间」、关键词「营业时间」、匹配方式「包含关键词」、回复内容「每天 9:00-18:00」并启用后，可先试问「请问营业时间？」确认命中和回复，再保存规则。编辑已有规则时，草稿按该规则在列表中的原顺序参与试问；新建规则草稿排在已保存规则之后，因此已有规则优先命中时，预览会显示实际优先回复。规则只有保存后才会参与微信消息回复。

只有启用的规则会参与自动回复。微信公众号收到文本消息时，应用在 `/wechat/callback` 中匹配规则，并通过既有微信文本回复回调发送配置的内容。若多条规则都能匹配，按管理列表中的先后顺序使用第一条命中规则。已有的客服接待、订单、预约、资料领取、问卷等互动流程会按各自状态先处理消息，关键词规则在这些流程未接管消息时参与匹配。

关键词回复规则通过管理 API 读写应用状态目录中的 `keyword-replies.json` 文件，并与常见问题页面共用。管理页面受 `G4W_WEB_TOKEN` 保护时，需先使用对应令牌解锁控制台。

## 管理常见问题

启动管理控制台后，打开 <http://127.0.0.1:8765/faq-manager>（或从控制台导航进入「常见问题」）。新增或编辑问题时填写问题、关键词和标准答复，并选择「精确匹配」或「包含关键词」；可随时启用或停用规则。点击「试问」可用当前草稿预览命中的问题与答复，确认后保存。

匹配时会移除消息和关键词中的空白并统一大小写。「精确匹配」要求规范化后的消息与某个关键词相同；「包含关键词」要求消息包含任一关键词。常见问题页面和「关键词回复」页面读写同一组规则，统一保存在状态目录的 `keyword-replies.json` 中，因此在任一页面所做的修改都会反映到另一页面。只有启用的规则会参与微信消息回调的现有兜底匹配流程，按列表顺序使用第一条命中规则。

管理 API 使用 `/api/faq-manager/faqs` 读取、新增和编辑问题，使用 `/api/faq-manager/preview` 试问。规则字段包括 `question`、`keywords`、`match_mode`、`answer` 和 `enabled`。

## 配置微信公众号图文菜单

启动管理控制台后，打开 <http://127.0.0.1:8765/rich-menus>（或从控制台导航进入「图文菜单」）。添加一级菜单，按需为其添加二级菜单，为每个可点击菜单选择「文字回复」或「网页链接」，填写回复内容或以 `https://` 开头的目标地址。菜单可调整顺序；页面会显示结构预览。保存会更新本地草稿，确认预览无误后再发布，发布操作会同步到公众号。

公众号自定义菜单最多支持 3 个一级菜单，每个一级菜单最多包含 5 个二级菜单。带有二级菜单的一级项作为分组使用；可点击的叶子菜单配置一种动作。点击文字回复菜单时，微信向应用的 `/wechat/callback` 发送菜单点击事件，应用按最近一次发布的配置返回文字消息。网页链接使用微信的网页跳转动作，用户点击后直接打开目标页面，不会经过消息回调。

发布需要在应用环境变量中配置 `G4W_WECHAT_APP_ID` 和 `G4W_WECHAT_APP_SECRET`，并确保公众号已允许应用使用自定义菜单接口。公众号消息服务器仍需配置与应用一致的 `G4W_WECHAT_CALLBACK_TOKEN` 和可从微信访问的 HTTPS `/wechat/callback` 地址；管理控制台若启用了 `G4W_WEB_TOKEN`，管理 API 需携带该令牌。发布前保存的草稿可继续编辑；用户端生效的是成功发布的菜单。

管理接口为 `GET` / `PUT /api/rich-menus`（读取或保存草稿）和 `POST /api/rich-menus/publish`（发布）。菜单结构使用 `buttons` 列表，一级分组通过 `children` 包含子菜单，动作类型为 `text` 或 `url`。建议先在测试公众号发布少量菜单，再分别点击文字回复项和网页链接项确认实际效果。

本地可运行真实应用的隔离 HTTP 冒烟流程，验证新增、编辑、包含与精确匹配、命中预览、签名 XML 回调回复、启用与停用、重启后的持久化及删除：

```bash
python3 scripts/smoke_keyword_replies.py
```

2026-12-09 本地验收中，已通过浏览器管理页面填写并保存规则、重启后重新加载规则，以及向微信 XML 回调入口发送消息并收到配置答复。上述隔离 HTTP 冒烟流程和关键词回复定向测试通过。本次环境没有微信测试号登录会话或公众号回调凭据，因此尚未完成微信客户端实机验收。

脚本使用临时状态目录和合成微信用户，不需要公众号 AppID 或 AppSecret，也不代表已通过微信测试账号实机验收。接入公众号前仍需按上一节配置明文消息模式、回调 Token 和可访问的 HTTPS 回调地址。

## 在微信中发布聊天问卷

打开控制台的「聊天问卷」页面，创建问卷并添加单选题或短文本题，然后发布。用户向公众号发送问卷名称或关键词即可开始；单选题回复选项序号，发送「退出」可暂停，之后发送「继续」恢复。答题完成后，后台可以查看参与人数、完成人数、单选题分布和逐份答案，并下载 CSV。编辑后再次发布会生成新版本，已有答卷仍按开始时的题目展示。

应用首次启动时会创建原创的三题「满意度问卷」。本地回调检查命令如下：

```bash
python3 -m pytest -q tests/test_conversation_surveys_callback.py
```

这项检查覆盖应用的 HTTP 回调流程，不代表微信平台实机验收。实际微信答题需要已获准的测试账号、微信客户端和可访问的 HTTPS 回调地址；当前是否完成实机验收以[问卷指南](docs/conversation-surveys.md)记录为准。

## 管理与使用常用回复

启动管理控制台后，打开 <http://127.0.0.1:8765/reply-snippets>（也可从控制台导航进入「常用回复」）：

```bash
python3 -m G4W web --host 127.0.0.1 --port 8765
```

先按业务用途创建分类，再新增回复并填写标题、分类和正文。管理页支持按标题、正文或分类名称搜索、按分类筛选，并可编辑、调整顺序或删除回复；删除分类后，原来归属该分类的回复会保留为未分类。不需要分类的内容也可直接保存为未分类。

需要每次变化的信息可写成命名占位符，例如：

```text
{{称呼}}，您好！您的预约日期是 {{日期}}，如需调整请回复我们。
```

占位符使用双花括号，变量名可用中文。创建或编辑时可预览填写结果；未填写的变量会提示补齐，保存的话术仍保留原占位符，供每次会话单独填写。

处理咨询时，在首页「咨询收件箱」中选择会话，在回复框附近打开常用回复入口，按分类筛选或搜索标题、正文和分类名称。选择含变量的回复后，按提示填写称呼、日期等信息并检查预览，再点击「填入草稿」将结果插入当前光标位置（如选中了文字，则替换所选部分）；不含变量的回复则直接插入草稿。无论哪种情况，插入后都仍是普通可编辑草稿，不会自动发送；客服应人工核对当前收件会话和最终回复内容，再点击现有发送按钮。

例如，可在两个会话中分别选择同一条「{{称呼}}，您好！您的预约日期是 {{日期}}」回复，填入各自的信息，修改草稿后再分别发送。话术和分类保存在应用状态目录的 `reply-snippets.json` 中，所有会话共用同一份内容，页面刷新或应用重启后仍可使用。填入只会修改当前会话的回复草稿，不会自动发送或向多个会话群发；客服检查当前收件会话和草稿后，仍需点击现有发送按钮。若控制台启用了 `G4W_WEB_TOKEN`，需先按提示解锁。

### 常用回复预览本地验收

可运行隔离的本地烟测，检查合成待回复会话中的常用短语选择、变量预览、草稿插入、发送前确认和发送路由：

```bash
python scripts/smoke_quick_reply_preview.py --output-dir "${TMPDIR:-/tmp}/g4w-quick-reply-preview-acceptance"
```

烟测使用脱敏合成数据。应用内部回调、控制台 UI 和发送路由由本地运行的 G4W 进程实际处理；只有微信客服平台 API 边界由 `G4W_WECHAT_CUSTOMER_SERVICE_API_ROOT` 指向的本地外部 API 适配器模拟。流程不会连接真实微信，也不能证明微信平台接受或用户实际收到消息。验收报告和界面截图写入 `--output-dir` 指定的目录，实际文件名以脚本运行时生成的产物为准。覆盖范围、脱敏规则和结果登记见[常用回复预览本地验收记录](docs/quick-reply-preview-acceptance.md)。

## 切换会话时保留未发送草稿

在「咨询收件箱」打开会话后，可直接在详情中的回复框编写或修改未发送内容。文字会按当前操作员和会话自动保存，并显示保存状态；切换到其他会话再切回来，或刷新控制台页面后，原会话的草稿和编辑位置会恢复。要删除草稿，在该会话详情中点击「清除草稿」。

「咨询收件箱」还会列出当前操作员的「未发送草稿」，按最近更新时间从新到旧显示会话、内容摘要和更新时间。点击列表中的草稿即可打开对应会话，并在回复框中继续编辑或使用现有发送按钮发送。也可选择「有草稿」筛选会话列表。草稿只是尚未发送的编辑内容，不会显示为会话中的已发送消息；只有发送成功后，回复才会记录在消息历史中并清除该会话草稿。发送失败时草稿仍保留，可继续编辑和重试。

草稿按控制台客户端提供的操作员标识和会话分区；该标识仅用于区分草稿，不是独立客服身份认证。当前控制台没有客服账号登录；共用控制台访问令牌的使用者（或未启用令牌时的控制台访问者）可以提交其他标识并读取对应草稿，因此草稿分区不构成账号级访问控制。

## 微信咨询会话跟进

启动管理控制台后，在首页找到「咨询收件箱」。用户向公众号发送「转人工」后会生成真实咨询会话；该会话后续收到的新消息会追加到原会话。选择会话后，在详情中的「会话跟进」填写跟进状态、负责人和内部备注，再点击「保存跟进」。状态有「待跟进」「跟进中」和「已完成」三种；负责人可填写处理人员姓名，备注可记录联系情况或下一步事项。跟进信息会保存在应用状态目录，刷新页面或重启应用后仍可查看。

需要安排回访时，在所选会话详情的「会话跟进」中填写「计划跟进时间（本地时间）」，并点击「保存跟进」。例如，约好在 2026 年 12 月 18 日 15:00 再联系，就将该时间设为计划跟进时间；客户改约后，更新为新时间并再次保存。无需再安排时，点击「清除时间」后再点击「保存跟进」即可取消计划时间，不会删除会话，也不会清除状态、负责人或备注。

集中处理时，在「咨询收件箱」的「跟进待办」区域按状态筛选「全部」「待跟进」「跟进中」或「已完成」，再按时间筛选「已到期」或「尚未到期」。约定时间到后，选择「已到期」并按状态找到该条待办；卡片会显示负责人、计划跟进时间、最近消息时间和备注。点击卡片中的「查看会话」会选中原会话并显示完整消息详情。工作人员可核对历史消息及后续追加内容，在原会话中继续接待和回复微信用户，处理后更新状态与备注；标记为「已完成」的会话仍可通过「已完成」筛选找回。

计划跟进时间只用于管理和筛选待办，不会自动提醒或发送消息，也不会延长微信客服回复时限。待处理会话需先按控制台流程领取接待；发送回复仍受公众号客服消息权限和用户最近一次互动后的 48 小时客服窗口限制，窗口失效时需等用户重新发来消息后再回复。

真实微信消息需先按[人工咨询收件箱指南](docs/service-inbox.md)配置公众号回调和客服消息能力。未接入微信时，也可在本地运行应用并通过会话 API 或相关测试验证跟进状态和计划时间的保存、修改、取消、筛选及会话跳转。

## 按未回复等待时间排序与筛选

在「咨询收件箱」中，可对「待跟进」和「跟进中」会话按未回复等待时间排序，优先查看等待较久的会话；也可筛选未回复超过 24 小时的会话。列表会以易读的等待时长徽标标示等待时间。点击会话卡片或「查看会话」可打开原会话详情，在原回复框中核对上下文并按现有客服流程手动发送回复；筛选和排序不会自动发送消息。

筛选和排序只影响列表展示，不会修改会话或消息数据。只有客服回复成功发送后，该会话的未回复等待状态才会清除。

## 从微信咨询会话提取待办

在首页「咨询收件箱」中选择一条微信咨询会话，在会话详情中使用「提取待办」。系统只整理当前选中会话中已经记录的消息，并为识别出的待办附上对应消息作为依据。点击待办卡片中的「查看来源上下文」可打开该条待办的来源查看入口；客服可据此核实原始对话，再决定如何跟进。

打开来源上下文后，系统会根据来源消息 ID，在当前会话中精确定位并突出显示对应的原始消息；点击「查看更早消息」或「查看更新消息」可继续查看同一会话内的相邻消息，补足对话语境，且不会跨到其他会话。如果待办没有来源消息 ID，界面会提示「未提供来源消息 ID，无法查看来源上下文。」；如果来源消息无法定位，则会提示「未找到该会话或来源消息，无法显示上下文。」此时应回到会话记录人工核实，不要把待办内容当作已验证的原话。

提取范围始终限定在当前会话。切换到另一会话后，应只使用新会话的消息和证据，不会把其他会话的内容混入结果。如果没有可用于整理的已记录消息，或消息中没有明确的后续事项，控制台会显示相应的空结果或未发现明确待办提示，不会补造任务。提取不会读取咨询收件箱之外的聊天记录，也无法使用尚未进入该会话记录的微信历史消息；如缺少必要上下文，请先在会话中补充相关信息。

提取待办和查看来源上下文均为只读操作：不会修改原始消息、代替客服回复，也不会向微信用户发送内容。需要联系用户时，请在确认待办后通过正常客服回复流程另行处理。无需真实微信账号即可用合成会话运行本地控制台回放；首次运行需安装 Python Playwright 及 Chromium：

```bash
python -m pip install playwright
python -m playwright install chromium
python scripts/replay_todo_source_context.py
```

## 导出待处理会话交接单

在首页「咨询收件箱」中选择需要交接的会话，勾选或取消「脱敏」，先预览并核对内容，再确认导出。交接单包含会话标识、从该会话提取的待办、各项待办的来源消息及相关时间，方便接手人员核实对话依据。

勾选脱敏后，导出内容会尝试遮蔽手机号、邮箱地址、身份证号、微信标识，以及姓名等身份信息；取消勾选则按原内容导出。自动识别并不完备，导出前应在预览中人工检查，必要时补充处理。脱敏和导出只作用于交接单副本，不会修改原会话或消息记录。

## 导出微信会话记录

在管理控制台的「咨询收件箱」中选择要导出的会话，在详情区域填写起始日期和结束日期，再点击「导出 Markdown」。下载文件只包含该会话在所选日期范围内的消息，所选日期均包含在范围内。任一日期留空时，对应一端不设时间限制。日期按北京时间处理。

也可在仓库根目录运行 CLI 导出。将 `conv-example` 替换为咨询收件箱中的实际会话 ID；`--start` 和 `--end` 均可省略，日期按北京时间处理且包含所选日期，省略某一端表示该端不设限制。`--output` 指定 Markdown 文件路径，相对路径以当前工作目录为准：

```bash
python -m G4W export --conversation conv-example \
  --start 2026-12-01 --end 2026-12-16 --output 会话记录.md
```

单会话导出默认使用 Markdown。若需逐条处理消息，可将格式设为 JSONL；每行是一个 JSON 对象，包含记录类型、版本、会话与消息标识、消息时间、角色、正文及发送状态等字段。`--format` 与 `--export-format` 是等价选项：

```bash
python -m G4W export --conversation conv-example \
  --start 2026-12-01 --end 2026-12-16 \
  --output 会话记录.jsonl --format jsonl
```

JSONL 格式仅适用于此处的单会话 `export` 命令；下文「导出搜索结果」的 `search --export-format` 仅支持 Markdown 或 JSON。指定的会话和日期范围内没有消息时，CLI 会提示「所选会话在指定日期范围内没有消息，未创建导出文件。」且不会创建文件。

此处适合按单个会话和日期范围导出；如需再按发送者筛选，或一次搜索多个会话，请使用下文的「导出搜索结果」。

## 导出筛选后的会话清单 CSV

在首页「咨询收件箱」按接待状态和创建日期筛选会话，再点击「导出 CSV」。日期按北京时间处理，起始和结束日期均包含在范围内；留空日期表示对应一端不设限制。CSV 每行对应一个会话，包含会话 ID、微信用户标识、所属平台、会话状态、创建时间、最近活动时间、消息数量和带时间的消息记录。

管理接口为 `GET /api/service-inbox/export.csv`，可传入 `start_date`、`end_date` 和 `status`。日期参数支持 `YYYY-MM-DD` 或 ISO 日期时间，状态值为 `pending`、`active` 或 `closed`。CSV 使用 UTF-8 编码，列名依次为「会话ID」「微信用户标识」「所属平台」「会话状态」「创建时间」「最近活动时间」「消息数量」「消息记录」。没有匹配会话时，接口返回 HTTP 404 和中文错误说明。

## 重置微信当前会话上下文

在微信中向助手发送 `重置上下文`（也可发送 `/重置上下文`），即可重置之后开始处理的回复所使用的模型上下文。此操作不会删除聊天记录或长期记忆，也不会中断已经开始处理的回复；若后续回复需要参考之前的聊天内容，可在新对话中重新说明相关信息。仍可使用 `/对话整理` 按日期回顾已明确归属当前账号和会话的历史记录，不受模型上下文重置影响。

## 管理会话分类标签

在首页的「咨询收件箱」中，可为微信咨询创建自定义分类，方便客服或运营人员快速找到待跟进对话：

1. 点击「管理标签」，输入名称（例如「待跟进」或「已解决」），选择颜色并创建。可在标签列表中编辑标签名称和颜色，也可删除不再使用的标签；删除标签会同时从所有会话移除。
2. 选择一条咨询，在详情右侧的「会话标签」区域选择标签并点击「添加标签」。详情中会显示该会话已分配的标签；点击其中一个标签即可从当前会话移除它。
3. 在列表的「标签筛选」中可选择多个标签（按住 Ctrl，macOS 按住 ⌘ 并点击）。列表只显示同时拥有所有已选标签的会话；清除选择即可恢复显示全部会话。筛选后的会话仍可直接打开详情并继续接待或回复。

标签及其会话分配保存在应用状态目录的 `conversation-labels.json` 文件中，因此在会话列表与详情之间切换、刷新页面或重启应用后仍会保留。若控制台启用了 `G4W_WEB_TOKEN`，需先输入令牌解锁。

## 置顶重要会话并标记未读

启动控制台并打开首页的「咨询收件箱」：

```bash
python -m G4W web --host 127.0.0.1 --port 8765
```

会话卡片上的「置顶／取消置顶」可将重要对话固定到「置顶会话」区；「标记未读／标记已读」可手动管理待跟进状态。使用「全部」「未读」或「已读」筛选列表，页面顶部会显示未读会话数量，置顶区也会按当前阅读筛选显示。打开会话不会自动清除未读状态，需手动标记已读。置顶和未读状态保存在会话数据中，刷新页面或重启应用后仍会保留；顾客发来新消息后，该会话会重新标为未读。

点击置顶区或筛选结果中的会话，仍会进入原有消息详情，可查看历史消息并使用现有回复框发送消息。可运行以下精简功能检查验证会话置顶和未读状态的保存：

```bash
python3 -m pytest -q tests/test_conversation_pins_store.py
```

本地与真实控制台的验收步骤和本轮脱敏结果见[微信会话置顶与未读验收记录](docs/conversation-pins-acceptance.md)。

## 搜索微信会话消息

### 安装与启动

会话搜索随管理控制台提供。先按上文「安装与快速启动」创建并激活虚拟环境；如果尚未安装项目，再从仓库根目录运行：

```bash
python -m pip install -e .
python -m G4W web --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765/conversation-search>，也可点击控制台顶部的「会话搜索」。会话搜索页面、CLI 和 API 都只读取本地咨询收件箱，不会把搜索内容发送给模型或外部服务。也可在另一个终端使用 `search` 子命令；省略会话条件即可跨已记录的多个会话搜索，需要缩小范围时再按会话、发送人和日期筛选：

```bash
python -m G4W search --keyword 订单号

python -m G4W search --keyword 订单 --conversation conv-example --sender openid-123 \
  --start-time 2026-12-01 --end-time 2026-12-16 --context-window 2
```

`--keyword`（也可写作 `--query`）指定消息正文关键词，可以省略以仅按筛选条件查找；`--conversation` 按会话标识或联系人信息筛选，`--sender` 按消息发送者筛选，`--start-time`、`--end-time` 限定消息时间范围。运行 `python -m G4W --help` 查看 CLI 用法。没有匹配结果时，CLI 会提示「没有找到匹配消息。请检查关键词、会话、发送者和时间范围；也可省略关键词，仅按筛选条件搜索。」

### 搜索与筛选

搜索范围是咨询收件箱已记录的消息正文；提供关键词时，按不区分大小写的连续文本匹配。也可以省略关键词，仅按联系人、会话、发送者或时间范围筛选；至少提供一项关键词或筛选条件。页面、CLI 和 API 均支持联系人微信标识或姓名、会话标识或联系人信息、发送者及消息起止时间筛选。会话筛选按不区分大小写的部分文本匹配会话标识，以及联系人的微信标识或姓名；发送者筛选可匹配客户的微信标识、客服操作人标识，也可填写「客户」或「客服」按角色筛选。日期按北京时间的自然日计算，日期时间可使用带时区或不带时区的 ISO 格式（无时区时按北京时间解释）。接口不提供服务端的会话状态或平台筛选。结果会附带会话状态、平台和时间，若需按状态筛选，可在调用 API 的客户端中处理，例如使用 `jq` 只保留待处理会话：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search' \
  --data-urlencode 'q=订单号' \
  --data-urlencode 'limit=200' \
  | jq '.results[] | select(.status == "pending")'
```

`q` 可省略，最长为 200 个字符；`limit` 可设为 1 至 200，默认值为 100。页面空结果时会提示检查筛选条件，API 的 `message` 字段也会提示检查筛选条件或尝试其他关键词。`snippet` 是命中消息的摘要，长消息会截取命中位置附近的片段；API 也会返回原消息正文。若控制台设置了 `G4W_WEB_TOKEN`，API 请求需添加 Bearer 令牌，例如在上述 `curl` 命令中加入 `-H "Authorization: Bearer ${G4W_WEB_TOKEN}"`；未设置令牌时无需此请求头。

### 导出搜索结果

可将搜索结果保存为本地 Markdown 或 JSON 文件。CLI 导出沿用搜索命令的关键词（可省略）、联系人、会话、发送者、时间范围、上下文和数量筛选：

| 参数 | 说明 |
| --- | --- |
| `--export PATH` | 写入导出文件；相对路径以当前工作目录为基准 |
| `--export-format` | 导出格式，可选 `markdown` 或 `json`，默认是 `markdown` |
| `--context-window N` | 命中消息前后各附带 `N` 条上下文，范围为 0–100，默认 5 |
| `--limit N` | 最多导出的命中消息数，范围为 1–200，默认 100 |

Markdown 报告会列出命中消息及其所属会话、发送者、时间和前后文；JSON 文件是结果对象数组，适合交给脚本继续处理。省略 `--conversation` 可导出跨会话结果；需要缩小范围时再添加会话、发送者或时间筛选。例如（`conv-example` 和 `openid-123` 是占位值，请替换为实际会话或微信标识）：

```bash
python -m G4W search --conversation conv-example --sender openid-123 \
  --start-time 2026-12-01 --end-time 2026-12-16 --context-window 0 \
  --export 搜索结果.md

python -m G4W search --keyword 订单 --contact openid-123 \
  --start-time 2026-12-01 --end-time 2026-12-16 --context-window 2 \
  --export 搜索结果.json --export-format json
```

CLI 会把文件写到本机指定路径；相对路径以运行命令时的当前目录为基准，指定的上级目录需已存在。导出只读取本地咨询收件箱记录，不会将关键词、筛选条件或结果发送给外部服务；没有匹配结果时不会创建导出文件。
`--context-window` 默认值为 5，会在命中消息前后附带上下文；上下文消息可能不符合发送者或日期筛选。设为 `0` 可只导出满足筛选条件的命中消息。

也可通过 `GET /api/conversation-search/export` 下载导出文件。该接口沿用搜索 API 的筛选参数：`q`（可省略）、`contact`、`conversation`、`sender`、`start_time`、`end_time`、`context_window`、`context_before`、`context_after` 和 `limit`，并用 `format=markdown` 或 `format=json` 选择格式。以下请求导出 Markdown：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search/export' \
  --data-urlencode 'conversation=conv-example' \
  --data-urlencode 'sender=openid-123' \
  --data-urlencode 'start_time=2026-12-01' \
  --data-urlencode 'end_time=2026-12-16' \
  --data-urlencode 'context_window=0' \
  --data-urlencode 'format=markdown' \
  --output 搜索结果.md
```

省略 `q` 即可只按会话、发送者和日期筛选；`context_before`、`context_after` 可分别覆盖前后文条数。API 默认导出 Markdown，也可传入 `format=json` 导出 JSON：API 的 JSON 会额外包含 `query`、筛选条件、`results` 和 `message` 字段。无匹配时，Markdown 文件会包含中文提示，JSON 的 `results` 为空且 `message` 会说明没有匹配消息。浏览器通常保存到默认下载目录或按下载设置提示选择位置，`curl` 示例则通过 `--output` 指定本地文件名。

例如导出 JSON：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search/export' \
  --data-urlencode 'q=订单' \
  --data-urlencode 'contact=openid-123' \
  --data-urlencode 'context_before=2' \
  --data-urlencode 'context_after=2' \
  --data-urlencode 'limit=100' \
  --data-urlencode 'format=json' \
  --output 搜索结果.json
```

如果启动控制台时设置了 `G4W_WEB_TOKEN`，CLI 无需额外参数；API 请求需要添加 Bearer 令牌：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search/export' \
  -H "Authorization: Bearer ${G4W_WEB_TOKEN}" \
  --data-urlencode 'q=订单' \
  --data-urlencode 'format=markdown' \
  --output 搜索结果.md
```

未设置 `G4W_WEB_TOKEN` 时省略 `-H` 请求头即可。API 使用运行中的 G4W 控制台，不会把搜索结果转发给外部服务。

### API 与上下文

直接调用的接口为 `GET /api/conversation-search`，筛选条件通过查询参数传入；`q` 为可选关键词，省略后可纯按筛选条件查询。`conversation` 按会话标识或联系人微信标识/姓名筛选，`sender` 按客户微信标识、客服操作人标识，或「客户」「客服」角色筛选；`contact` 单独按联系人微信标识或姓名筛选，`start_time`、`end_time` 限定消息时间范围。至少提供关键词或一项筛选条件。例如以下请求会返回最多 50 条匹配消息，并为每条命中消息附上前后各两条上下文消息：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search' \
  --data-urlencode 'q=订单号' \
  --data-urlencode 'conversation=conv-example' \
  --data-urlencode 'sender=openid-123' \
  --data-urlencode 'contact=openid-123' \
  --data-urlencode 'start_time=2026-12-01' \
  --data-urlencode 'end_time=2026-12-16' \
  --data-urlencode 'context_window=2' \
  --data-urlencode 'limit=50'
```

时间范围可使用 `YYYY-MM-DD` 或 ISO 日期时间，日期结束值包含整天。`context_window` 可设为 0 至 100，默认值为 5，设为 0 时不附带上下文；也可分别指定 `context_before` 和 `context_after` 控制命中消息前后的条数。响应包含 `query`、筛选条件、`results` 和空结果时的 `message`；没有匹配时 `results` 为空，`message` 会提示检查筛选条件或尝试其他关键词。每条结果带有 `conversation_id`、`message_index`、`sender`、`role`、`platform`、`status`、`created_at`、`snippet`、`text`、`before` 和 `after` 等字段。点击控制台中的搜索结果后，会返回「咨询收件箱」，选中该会话并滚动到命中消息；也可用结果里的会话标识和消息序号构造链接，直接定位示例会话中的第 2 条消息：

```text
http://127.0.0.1:8765/?conversation=conv-example&message_index=1
```

`message_index` 从 0 开始。若要通过 API 查看命中消息前后的完整对话，可使用结果里的 `conversation_id` 读取会话详情，再根据 `message_index` 查看 `conversation.messages` 中对应的消息：

```bash
curl 'http://127.0.0.1:8765/api/service-inbox/conv-example' \
  | jq '.conversation.messages[1]'
```

请将示例中的 `conv-example` 和索引 `1` 替换为实际搜索结果。搜索仅覆盖已经记录在咨询收件箱中的消息，不会检索尚未进入会话记录的微信历史消息。

## 查看微信咨询会话活动趋势

可按单个会话和日期范围统计每日消息总量，以及客户和客服发送者的消息计数。CLI 日期使用 `YYYY-MM-DD`。起止日期均按上海时区处理，且都包含在统计范围内。

```bash
python -m G4W activity --conversation conv-example \
  --start-date 2026-12-01 --end-date 2026-12-07
```

添加 `--export-csv` 可将统计结果写入指定路径：

```bash
python -m G4W activity --conversation conv-example \
  --start-date 2026-12-01 --end-date 2026-12-07 \
  --export-csv 活跃趋势.csv
```

也可调用 `GET /api/conversation-activity` 查询，或调用 `GET /api/conversation-activity/export.csv` 下载 CSV。查询参数为 `conversation_id`、`start_date` 和 `end_date`。以下请求分别查询活动统计并下载 CSV：

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-activity' \
  --data-urlencode 'conversation_id=conv-example' \
  --data-urlencode 'start_date=2026-12-01' \
  --data-urlencode 'end_date=2026-12-07'

curl --get 'http://127.0.0.1:8765/api/conversation-activity/export.csv' \
  --data-urlencode 'conversation_id=conv-example' \
  --data-urlencode 'start_date=2026-12-01' \
  --data-urlencode 'end_date=2026-12-07' \
  --output 活跃趋势.csv
```

无消息时，CLI 和 API 会明确提示该日期范围内没有消息。

## 生成会话每日简报

先确认使用 Python 3.11 或更新版本，并在仓库根目录安装项目依赖。推荐使用虚拟环境：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv/g4w"
source "${TMPDIR:-/tmp}/venv/g4w/bin/activate"
python -m pip install -e .
```

使用 `daily-digest` 按上海（`Asia/Shanghai`）时区的自然日回顾已有咨询会话。日期必须写成 `YYYY-MM-DD`；当天起止边界均包含。将日期替换为要查看的日期：

```bash
python -m G4W daily-digest --date 2026-12-16
```

可用 `--output` 将简报另存为 Markdown 文件：

```bash
python -m G4W daily-digest --date 2026-12-16 --output 每日简报.md
```

简报仅统计指定日期内的消息总数、活跃会话及每个会话的一条代表性消息。它只读取本地咨询收件箱中已有的会话和消息，不读取微信远端历史，不调用模型或其他外部服务，也不会修改会话或发送消息。

如果该上海自然日没有会话消息：

- 不指定 `--output` 时，终端打印 `2026-12-16 没有会话消息。`，且不会创建文件。
- 指定 `--output` 时，仍会生成 Markdown 文件，其中包含 `消息总数：0` 和 `当天没有会话消息。`。

可运行一键隔离烟测验证上海日期边界、活跃会话计数、消息摘录和空日期输出：

```bash
python scripts/smoke_conversation_daily_digest.py
```

烟测使用临时状态目录，不会改动现有会话数据或连接真实微信。

## 收藏咨询消息

先按上文「安装与快速启动」安装依赖。CLI 和控制台 API 都直接读取咨询收件箱中的会话消息，收藏会保存消息快照和简短备注，数据写入状态目录的 `message-bookmarks.json`，应用重启后仍可查询。

在仓库根目录运行以下本地验证命令，无需准备微信账号或 API 密钥。脚本会创建临时会话数据并启动真实的本地 HTTP 服务，验证收藏、组合筛选、备注和标签更新、上下文、重启恢复及取消收藏，结束时停止服务并清理临时数据。

```bash
python scripts/smoke_conversation_message_bookmarks.py
```

CLI 按消息索引收藏，索引从 0 开始。以下示例先搜索消息，再用得到的会话标识和消息索引创建收藏，并筛选已有收藏。

```bash
python -m G4W search --keyword 订单号
python -m G4W bookmark --conversation 会话ID --message-index 1 --note '核实订单进度' --tag 待跟进
python -m G4W bookmarks --conversation 会话ID --sender 客服甲 --start-time 2026-12-01 --end-time 2026-12-16
```

`bookmarks` 支持 `--conversation`、`--sender`、`--start-time`、`--end-time`、可重复的 `--tag`、`--limit` 和 `--context-window` 筛选或控制展示。默认同时显示收藏消息及前后各 5 条原会话上下文。`bookmark-note` 修改备注，`unbookmark` 取消收藏。无匹配项时会显示简体中文提示。

```bash
python -m G4W bookmark-note --bookmark-id 收藏ID --note '已联系，等待回复'
python -m G4W unbookmark --bookmark-id 收藏ID
```

也可在一个终端从仓库根目录启动控制台，再在另一个终端运行下方的 API 示例。

```bash
python -m G4W web --host 127.0.0.1 --port 8765
```

`GET /api/conversation-search` 支持关键词 `q`，以及 `contact`、`conversation`、`sender`、`start_time` 和 `end_time` 筛选。省略关键词时至少提供一项筛选条件。搜索结果提供 `conversation_id` 和 `message_index`，可用于后续收藏请求。

```bash
curl --get 'http://127.0.0.1:8765/api/conversation-search' \
  --data-urlencode 'q=订单号' \
  --data-urlencode 'contact=openid-123'
```

下面的 `POST /api/message-bookmarks` 请求收藏一条消息，并添加标签和备注。

```bash
curl --request POST 'http://127.0.0.1:8765/api/message-bookmarks' \
  --header 'Content-Type: application/json' \
  --data '{"conversation_id":"conv-example","message_index":1,"tags":["待跟进","订单"],"note":"核实订单进度"}'
```

收藏记录会保存原消息的会话标识、索引、时间、发送人和正文快照，以及联系人、标签和备注。后续可从收藏结果中回看快照。

通过 `GET /api/message-bookmarks` 查看收藏，响应中的收藏列表位于 `bookmarks` 字段。可用 `conversation_id`、`sender`、`start_time` 和 `end_time` 按会话、发送者和消息时间筛选，也可附加 `tag` 或 `tags` 参数按标签筛选。标签按完整值、不区分大小写匹配，重复传入标签时结果需同时包含所有指定标签。日期使用 `YYYY-MM-DD` 时，结束日期包含整天。也支持带时区或不带时区的 ISO 日期时间，不带时区时按上海时间解释。以下请求同时筛选会话、发送者、时间范围和两个标签。

```bash
curl --get 'http://127.0.0.1:8765/api/message-bookmarks' \
  --data-urlencode 'conversation_id=conv-example' \
  --data-urlencode 'sender=openid-123' \
  --data-urlencode 'start_time=2026-12-01' \
  --data-urlencode 'end_time=2026-12-16' \
  --data-urlencode 'tag=待跟进' \
  --data-urlencode 'tag=订单'
```

收藏请求返回的对象包含收藏 ID。用 `GET /api/message-bookmarks/{bookmark_id}/context` 查看原会话上下文，`window` 控制前后条数，默认 5，范围 0 至 100。以下请求读取收藏消息及前后各 3 条消息。

```bash
curl 'http://127.0.0.1:8765/api/message-bookmarks/bookmark-example/context?window=3'
```

`PUT /api/message-bookmarks/{bookmark_id}` 保存请求中提供的标签和备注。下面的请求同时更新这两项。

```bash
curl --request PUT 'http://127.0.0.1:8765/api/message-bookmarks/bookmark-example' \
  --header 'Content-Type: application/json' \
  --data '{"tags":["已处理"],"note":"已回复，等待确认"}'
```

以下 `DELETE /api/message-bookmarks/{bookmark_id}` 请求取消收藏。

```bash
curl --request DELETE 'http://127.0.0.1:8765/api/message-bookmarks/bookmark-example'
```

请从真实搜索结果读取 `conversation_id`、`message_index` 和 `sender`，替换收藏及筛选示例里的占位值，再用收藏响应的 `id` 替换 `bookmark-example`。若控制台设置了 `G4W_WEB_TOKEN`，调用这些接口时需添加 `Authorization: Bearer ${G4W_WEB_TOKEN}` 请求头。

## 会话个人备注

可为咨询会话单独保存联系人背景、项目名称等内部备注。备注独立保存在状态目录的 `conversation-notes.json` 中，不会改动会话消息或消息收藏；使用会话标识进行新增、修改、查看和删除，也可按备注内容搜索会话。

```bash
# 新增或修改备注
python -m G4W conversation-note --conversation 会话ID --note '联系人背景或项目名称'

# 查看备注：省略 --note
python -m G4W conversation-note --conversation 会话ID

# 按备注内容搜索
python -m G4W search-conversation-notes --keyword 项目名称

# 删除个人备注
python -m G4W delete-conversation-note --conversation 会话ID
```

这些命令要求 `--conversation` 使用本地已有的咨询会话标识，可从现有会话搜索或导出结果中获取。要在隔离的临时数据中验证完整 CLI 流程（包含创建合成会话），运行：

```bash
python scripts/smoke_conversation_notes.py
```

烟测使用合成会话标识，不需要微信账号或 API 密钥，结束后会清理临时数据。

## 其他指南

- [微信聊天问卷](docs/conversation-surveys.md)
- [微信公众号关键词常见问题](docs/keyword-faq.md)
- [优惠券领取与扫码核销](docs/coupon-redemption.md)
- [小型活动报名与签到](docs/event-signup.md)
- [微信人工咨询收件箱](docs/service-inbox.md)
- [常见问题与待处理工单](docs/faq-handoff.md)
- [订单状态查询](docs/order-lookup.md)
- [预约](docs/appointment-booking.md)

电子资料领取指南见控制台「资料领取」区域及 `generic_wechat_agent/resource_pickup/sample_resource.json` 示例。隔离状态目录冒烟命令为 `python scripts/smoke_resource_pickup.py`。其他本地演示脚本位于 `tools/` 和 `scripts/`。

## 开发检查

在仓库根目录运行以下命令，使用 Python 3.12 在新建的临时虚拟环境中依次执行 [CI 的全部检查](.github/workflows/ci.yml)。

```bash
(
  set -e
  G4W_CI_VENV="$(mktemp -d "${TMPDIR:-/tmp}/g4w-ci-XXXXXX")"
  trap 'rm -rf -- "$G4W_CI_VENV"' EXIT
  python3.12 -m venv "$G4W_CI_VENV"
  source "$G4W_CI_VENV/bin/activate"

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
)
```

项目数据保存在配置的状态目录中，仓库不包含微信账号凭据。项目采用 MIT 许可证，详见 [LICENSE](LICENSE)。
