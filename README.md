# G4W 微信智能助手

G4W 是一套可自行部署的微信智能助手，包含微信公众号消息回调、微信机器人通道和本地管理控制台。数据默认保存在本地工作区；不配置模型时也可运行基础功能。

## 功能

- **微信消息与管理**：处理微信公众号回调和微信机器人消息，在控制台查看运行状态、管理业务数据。
- **聊天问卷**：发布单选题和短文本题，用户在微信中逐题作答，可暂停后继续。后台查看参与与完成情况、选项分布和逐份答案，并导出 CSV；每次发布保留独立题目版本。
- **运营工具**：电子资料领取、优惠券领取与核销、小型活动报名与签到、预约、订单查询、服务菜单和需求收集。
- **关键词自动回复**：在管理后台创建、编辑、启用、停用和删除回复规则，按精确匹配或包含匹配用户消息，并预览已保存规则的命中结果与回复内容。
- **客户服务**：配置关键词常见问题，管理待跟进工单，并通过控制台接待和回复转人工咨询。
- **长期协作**：管理本地知识库和记忆、定时提醒，并按需启用模型能力。

## 安装与快速启动

需要 Python 3.11 或更新版本。以下命令会把虚拟环境放在临时目录：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv/g4w"
source "${TMPDIR:-/tmp}/venv/g4w/bin/activate"
python -m pip install -e '.[dev]'
python -m G4W web --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765> 使用管理控制台。应用默认以离线模式运行。配置模型后，可用 `python -m G4W web --use-model` 启用模型；也可运行 `python -m G4W cli` 进入终端对话。运行 `python -m G4W --help` 查看命令，`python -m G4W doctor` 检查配置。

使用微信机器人通道前，运行 `python -m G4W login` 扫码登录，再运行 `python -m G4W start` 启动服务。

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

## 管理关键词自动回复

启动管理控制台后，打开 <http://127.0.0.1:8765/keyword-replies>（或从控制台导航进入「关键词回复」），可新增或编辑规则，启用、停用或删除规则。每条规则可设置名称、一个或多个关键词、匹配方式和回复内容；关键词可逐行填写，也可用逗号分隔。匹配前会移除消息和关键词中的空白并统一大小写。「精确匹配」要求规范化后的消息与某个关键词相同；「包含关键词」要求规范化后的消息包含任一关键词。规则列表显示已保存的匹配方式。输入测试消息可预览当前已保存且启用的规则、匹配方式和回复内容，因此新建或编辑规则后需保存，再测试命中效果。

例如，创建名称为「营业时间」、关键词为「营业时间」、匹配方式为「包含关键词」、回复内容为「每天 9:00-18:00」的规则并启用后，测试「请问营业时间？」应预览这条规则及回复。将匹配方式改为「精确匹配」并保存后，同一条测试消息不再命中，发送「营业时间」才会命中。

只有启用的规则会参与自动回复。微信公众号收到文本消息时，应用在 `/wechat/callback` 中匹配规则，并通过既有微信文本回复回调发送配置的内容。若多条规则都能匹配，按管理列表中的先后顺序使用第一条命中规则。已有的客服接待、订单、预约、资料领取、问卷等互动流程会按各自状态先处理消息，关键词规则在这些流程未接管消息时参与匹配。

关键词规则通过管理 API 读写应用状态目录中的 `keyword-replies.json` 文件，与现有常见问题配置分开保存。管理页面受 `G4W_WEB_TOKEN` 保护时，需先使用对应令牌解锁控制台。

本地可运行真实应用的隔离 HTTP 冒烟流程，验证新增、编辑、包含与精确匹配、命中预览、签名 XML 回调回复、启用与停用、重启后的持久化及删除：

```bash
python3 scripts/smoke_keyword_replies.py
```

2026-12-09 本地验收中，上述冒烟流程通过，关键词回复定向测试为 `2 passed`。本次环境没有微信测试号登录会话或公众号回调凭据，因此验证覆盖本地 HTTP 管理接口和签名 XML 回调，尚未完成微信客户端实机验收。

脚本使用临时状态目录和合成微信用户，不需要公众号 AppID 或 AppSecret，也不代表已通过微信测试账号实机验收。接入公众号前仍需按上一节配置明文消息模式、回调 Token 和可访问的 HTTPS 回调地址。

## 在微信中发布聊天问卷

打开控制台的「聊天问卷」页面，创建问卷并添加单选题或短文本题，然后发布。用户向公众号发送问卷名称或关键词即可开始；单选题回复选项序号，发送「退出」可暂停，之后发送「继续」恢复。答题完成后，后台可以查看参与人数、完成人数、单选题分布和逐份答案，并下载 CSV。编辑后再次发布会生成新版本，已有答卷仍按开始时的题目展示。

应用首次启动时会创建原创的三题「满意度问卷」。本地回调检查命令如下：

```bash
python3 -m pytest -q tests/test_conversation_surveys_callback.py
```

这项检查覆盖应用的 HTTP 回调流程，不代表微信平台实机验收。实际微信答题需要已获准的测试账号、微信客户端和可访问的 HTTPS 回调地址；当前是否完成实机验收以[问卷指南](docs/conversation-surveys.md)记录为准。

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

持续集成配置位于 `.github/workflows/ci.yml`。可运行同一组检查：

```bash
ruff check .
python tools/check_public_tree.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

项目数据保存在配置的状态目录中，仓库不包含微信账号凭据。项目采用 MIT 许可证，详见 [LICENSE](LICENSE)。
