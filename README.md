# G4W 微信智能助手

G4W 是一个可自托管的微信智能助手，提供本地管理控制台、微信公众号回调和微信消息通道。应用把对话、知识库、预约、资料领取、提醒与后台任务保存在本地工作区，管理员可按需启用模型能力。

## 功能

- **微信消息与可靠投递**：接收消息和命令，管理回复队列，并通过现有微信素材接口发送文件。
- **电子资料领取**：管理员可在控制台创建、编辑、上架和下架文件或链接资料。用户发送「资料列表」查看已上架资料，发送准确关键词领取。控制台显示持久化的领取次数。公众号回调为上传文件回复可访问的下载地址，微信机器人通道通过现有素材能力发送文件。
- **预约与客户服务**：管理预约时段、容量和预约记录，接入关键词 FAQ 与人工转接，支持服务菜单、订单状态查询和需求收集。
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

启动应用后，在控制台的「资料管理」区域新增资料。上传文件或填写下载链接，设置用户发送时需要匹配的准确关键词，然后发布。管理员可编辑名称、说明、关键词和下载链接，也可上架或下架资料。资料下架后不再出现在列表，也不会通过关键词发放。

仓库提供了一份课程讲义示例，内容位于 [`generic_wechat_agent/resource_pickup/sample_resource.json`](generic_wechat_agent/resource_pickup/sample_resource.json)。发布后，微信用户可发送「资料列表」浏览资料，或发送资料对应的准确关键词直接领取。资料领取与下架流程可通过下列脚本端到端验证，脚本会在隔离的状态目录中启动应用并清理临时数据：

```bash
python scripts/smoke_resource_pickup.py
```

微信公众号接入时，在公众号后台将服务器地址设为 `https://你的域名/wechat/callback`，消息加解密方式选择「明文模式」，并将平台 Token 配置为相同的 `G4W_WECHAT_CALLBACK_TOKEN`。启动示例：

```bash
export G4W_WECHAT_CALLBACK_TOKEN='替换为公众号后台配置的令牌'
python -m G4W web --host 0.0.0.0 --port 8765
```

应用会校验公众号签名、解析 XML 文本消息并用公众号被动回复协议返回关键词匹配结果。上传文件的下载地址使用回调请求的主机名和协议生成，因此公网反向代理需要保留 `Host` 并传递 `X-Forwarded-Proto`，同时确保 `/resource-pickup/files/` 可由微信用户访问。链接资料会直接返回管理员配置的 HTTP 或 HTTPS 地址。

Smoke 脚本会启动应用并通过 HTTP 向 `/wechat/callback` 发送带公众号签名格式的 XML 消息，完整检查回调、文件下载、资料编辑、下架和重启后的领取统计。该脚本覆盖应用的真实回调入口，不连接微信平台账号。微信机器人登录和账号配置见下文。

## 微信与控制台配置

复制环境变量模板并按需配置：

```bash
cp .env.example .env
```

常用变量如下：

- `G4W_WEB_TOKEN`：设置后，控制台 API 需要 Bearer 访问令牌。仅供本机使用时可留空。
- `G4W_WEBHOOK_TOKEN`：启用 `/webhook/messages` 和 Webhook 事件查询时使用的 Bearer 令牌。
- `G4W_WECHAT_CALLBACK_TOKEN`：微信公众号回调签名校验令牌。
- `G4W_WORKSPACE_ROOT`：工作区根目录，默认为应用自动推导的位置。
- `G4W_CONDUCTOR_MODEL` 与 `G4W_WORKER_MODEL`：主控和后台 Worker 使用的模型。
- `EMBEDDING_PROVIDER`：可选 `hash`、`openai` 或 `ark`。默认哈希嵌入可离线使用。
- `G4W_VECTOR_RETRIEVAL`：向量检索开关。

使用微信机器人通道前，可运行 `python -m G4W login` 扫码登录，再用 `python -m G4W start` 启动服务。配置状态可用 `python -m G4W doctor` 查看。CLI 命令说明可通过 `python -m G4W --help` 查询。

## 微信用户指令

- 发送「资料列表」查看已上架的电子资料。
- 发送资料对应的准确关键词领取文件或下载地址。
- 发送「预约」选择服务和时段，发送「我的预约」查询记录，或发送「取消 编号」取消预约。
- 发送「人工客服」转接工作人员。
- 发送 `/help` 查看微信机器人通道的可用命令。

资料关键词仅匹配已上架项目。资料领取不会触发营销群发，也不会建立新的客户管理流程。

## 其他指南

- [微信公众号关键词 FAQ](docs/keyword-faq.md)
- [订单状态查询](docs/order-lookup.md)
- [人工客服工单](docs/faq-handoff.md)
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
