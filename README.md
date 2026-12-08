# G4W 微信智能助手

G4W 是一个可自托管的微信智能助手，提供本地管理控制台、微信公众号回调和微信消息通道。应用把对话、知识库、预约、资料领取、提醒与后台任务保存在本地工作区，管理员可按需启用模型能力。

## 功能

- **微信消息与可靠投递**：接收消息和命令，管理回复队列，并通过现有微信素材接口发送文件。
- **电子资料领取**：管理员在控制台填写资料名称、说明和准确关键词，上传文件或填写下载链接，再即时发布或下架。用户发送「资料列表」查看已上架资料，发送准确关键词领取。控制台显示每份资料的领取次数。公众号回调以可访问的下载地址发送文件，微信机器人通道通过现有素材能力发送文件。
- **预约与客户服务**：管理预约时段、容量和预约记录，接入关键词 FAQ 与人工转接。微信公众号用户发送「转人工」后，运营人员可在控制台查看会话、领取接待并通过公众号客服消息接口回复；支持服务菜单、订单状态查询和需求收集。
- **知识与长期协作**：支持本地文档知识库、长期记忆、定时提醒、主动 Check-in，以及由 Conductor 与后台 Worker 协作执行的任务。
- **本地控制台与 API**：管理资料、预约、服务菜单、FAQ、工单、订单数据和运行状态。可通过访问令牌保护控制台与 Webhook。

## 安装与运行

要求 Python 3.11 或更高版本。下面把虚拟环境放在临时目录中，避免在仓库内生成环境目录。

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv/g4w"
source "${TMPDIR:-/tmp}/venv/g4w/bin/activate"
python -m pip install -e '.[dev]'
python -m G4W web
```

打开 `http://127.0.0.1:8765` 使用控制台和 WebChat。默认以离线模式运行。完成模型配置后，可通过 `python -m G4W web --use-model` 启用模型；也可运行 `python -m G4W cli` 使用终端对话。

## 发布电子资料

启动应用后，在控制台的「资料领取」区域新增资料。上传文件或填写下载链接，设置用户发送时需要匹配的准确关键词，然后发布。资料下架后不再出现在列表，也不会通过关键词发放。

仓库提供了一份课程讲义示例，内容位于 [`generic_wechat_agent/resource_pickup/sample_resource.json`](generic_wechat_agent/resource_pickup/sample_resource.json)。发布后，微信用户可发送「资料列表」浏览资料，或发送资料对应的准确关键词直接领取。资料领取与下架流程可通过下列脚本端到端验证，脚本会在隔离的状态目录中启动应用并清理临时数据：

```bash
python scripts/smoke_resource_pickup.py
```

公众号管理员可将消息回调地址设为 `/wechat/callback`，并在应用配置中设置 `G4W_WECHAT_CALLBACK_TOKEN` 为与平台一致的校验令牌。公众号回调目前需选择明文消息模式。通过实际公网部署时，文件下载地址必须能由微信用户访问。微信机器人登录和账号配置见下文。

公众号用户发送「转人工」后，咨询进入控制台的人工收件箱。待处理或接待中的后续消息会追加到会话；结束接待后，新消息恢复原有自动答复。控制台会标明客服接口权限尚未验证或已验证可用；微信明确拒绝权限调用后会显示不可回复。有关权限配置和逐步实机验收，请参阅[微信人工咨询收件箱](docs/service-inbox.md)。

当前验收环境没有配置微信测试号账号凭据，因此真实平台收件及微信客服消息发送尚未验收。本地 Smoke 脚本验证的是应用 HTTP 回调入口，不能代替从手机发送消息并确认实际收件。

## 微信与控制台配置

复制环境变量模板并按需配置：

```bash
cp .env.example .env
```

常用变量如下：

公众号凭据可配置在项目根目录的 `.env` 中。控制台和 Webhook 访问令牌需要配置在应用进程的环境变量中。

- `G4W_WEB_TOKEN`：通过进程环境变量设置后，控制台 API 需要 Bearer 访问令牌。仅供本机使用时可留空；公网部署时应设置并通过 HTTPS 提供访问。
- `G4W_WEBHOOK_TOKEN`：通过进程环境变量设置后，启用 `/webhook/messages` 和 Webhook 事件查询的 Bearer 令牌校验。
- `G4W_WECHAT_CALLBACK_TOKEN`：微信公众号回调签名校验令牌。
- `G4W_WECHAT_APP_ID` 与 `G4W_WECHAT_APP_SECRET`：公众号客服消息接口凭据，用于控制台回复人工咨询。需在公众平台确认客服消息接口权限并配置服务器出口 IP 白名单。
- `G4W_WORKSPACE_ROOT`：工作区根目录，默认为应用自动推导的位置。
- `G4W_CONDUCTOR_MODEL` 与 `G4W_WORKER_MODEL`：主控和后台 Worker 使用的模型。
- `EMBEDDING_PROVIDER`：可选 `hash`、`openai` 或 `ark`。默认哈希嵌入可离线使用。
- `G4W_VECTOR_RETRIEVAL`：向量检索开关。

使用微信机器人通道前，可运行 `python -m G4W login` 扫码登录，再用 `python -m G4W start` 启动服务。配置状态可用 `python -m G4W doctor` 查看。CLI 命令说明可通过 `python -m G4W --help` 查询。

## 微信用户指令

- 发送「资料列表」查看已上架的电子资料。
- 发送资料对应的准确关键词领取文件或下载地址。
- 发送「预约」选择服务和时段，发送「我的预约」查询记录，或发送「取消 编号」取消预约。
- 发送「转人工」或「人工客服」转接工作人员，并在接待期间继续发送问题。
- 发送 `/help` 查看微信机器人通道的可用命令。

资料关键词仅匹配已上架项目。资料领取不会触发营销群发，也不会建立新的客户管理流程。

## 其他指南

- [微信公众号关键词 FAQ](docs/keyword-faq.md)
- [订单状态查询](docs/order-lookup.md)
- [微信人工咨询收件箱与真实联调](docs/service-inbox.md)
- [FAQ 与未解决问题工单](docs/faq-handoff.md)
- [长周期仿真基准](docs/long-horizon-benchmark.md)

预约 XML 回调流程可运行 `bash tools/demo_appointment_booking.sh`。访客服务菜单示例位于 `generic_wechat_agent/service_menu/sample_menu.json`。启用签名校验后，可运行 `python -m generic_wechat_agent.service_menu.smoke --base-url http://127.0.0.1:8765` 验证真实 HTTP 回调。

## 开发检查

```bash
ruff check .
python tools/check_public_tree.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

持续集成工作流位于 `.github/workflows/ci.yml`。应用数据保存在配置的状态目录中，仓库本身不包含微信账号凭据。

## 目录结构

```text
generic-wechat-agent/
├── G4W/                         # 微信通道、运行时、控制台和长期协作能力
├── generic_wechat_agent/        # 预约、资料领取、FAQ、订单和服务菜单
├── wechat_backend/              # 微信回调网关
├── docs/                        # 功能指南
├── examples/                    # 示例数据
├── scripts/                     # 端到端验收脚本
├── tests/                       # 自动化检查
├── .env.example                 # 环境变量模板
└── pyproject.toml               # 项目配置
```

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
