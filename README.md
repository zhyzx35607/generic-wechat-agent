# G4W · Generic Agent for WeChat

> **把微信变成你的长期协作 AI 工作入口**：支持长期记忆检索、后台 Worker 异步执行、定时提醒与主动 Check-in、本地知识库摄取与可选向量检索。

---

## ✨ 核心特性

- **微信通道与可靠投递（`G4W/wechat/`）**：消息接收、命令路由、Outbox 回复合并与重传、媒体 AES-128-ECB 加解密。
- **Conductor + Worker 分层执行（`G4W/agents/`）**：即时对话由 Conductor 编排，耗时研究/代码/文档任务派发给后台 Worker 异步执行并自动回传结果。
- **定时调度与主动联系（`G4W/core/scheduler.py`, `G4W/memory/checkin.py`）**：支持一次性与周期性定时任务（`ScheduledStore` + `EventStore` 幂等去重队列）、专注监督与区间主动 Check-in。
- **长期记忆与日记时间线（`G4W/memory/`, `G4W/core/records.py`）**：基于上下文与 L4 语义挖掘维护长期事实，自动分类生成日/周/月时间线与日记归档。
- **本地知识库与向量检索（`G4W/knowledge/`, `G4W/memory/vector/`）**：支持 Markdown / TXT / PDF 质量门禁提取、标题/页码分块、HNSW 混合检索与确定性离线 Hash Embedding（可无缝切换 OpenAI / ARK 兼容接口）。

---

## 🏗️ 系统架构

```mermaid
flowchart TB
    USER["WeChat User"] -->|"Message / Command"| CHANNEL["WeixinChannel & Outbox"]
    CHANNEL --> SERVICE["G4WService (EventLoop · Scheduler · State)"]
    SERVICE --> CONDUCTOR["Conductor (Context · Tool Routing)"]
    CONDUCTOR -->|"Long Tasks"| WORKER["Background Worker"]
    SERVICE --> FEATURES["Reminders · Diary · Timeline · Check-in"]
    CONDUCTOR --> MEMORY["Long-Term Memory & SOPs"]
    CONDUCTOR --> KB["Knowledge Store & Ingest"]
    MEMORY -.-> VECTOR["Vector Index (Hash / OpenAI / ARK)"]
    KB -.-> VECTOR
```

---

## 🚀 快速开始

### 1. 环境准备

要求 Python >= 3.11：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

pip install -e '.[dev]'
```

### 2. 启动 WebChat 或终端演示

```bash
python -m G4W web
python -m G4W cli
```

浏览器打开 `http://localhost:8765`。WebChat、CLI 和 Webhook 使用同一个个人工作区。
默认离线运行，通过 `--use-model` 启用已配置的模型。可在聊天输入 `/help` 查看命令，
例如 `/remember me | current_city | Example City` 和 `/recall me`。
控制台可查看事实演化、分块检索、提醒、DAG 任务和工具审核记录，并可审批主题擦除。
Webhook 默认关闭，设置 `G4W_WEBHOOK_TOKEN` 后通过 `POST /webhook/messages` 接收带 Bearer 令牌的消息。
官方账号关键词 FAQ 配置、回调接入与本地 XML 演示见 [关键词 FAQ 指南](docs/keyword-faq.md)。
控制台中的 Guided help menu 编辑器可发布多级帮助菜单。公众号将回调地址配置为 `/wechat/callback`，并将 `G4W_WECHAT_CALLBACK_TOKEN` 设为同一校验令牌。关注者可通过菜单关键词进入，按数字浏览，并使用 `back`、`home` 和 `0` 返回或退出；退出后的消息继续走现有关键词 FAQ、知识库和模型回复路径。
商家也可在控制台发布 CSV 订单数据，让关注者发送 `查单 订单号 手机尾号` 获取对应订单的物流状态和后续指引。命令行导入、列映射和授权测试关注者的完整流程见 [微信订单状态查询指南](docs/order-lookup.md)。

控制台的 Appointments 区域可维护服务、每周开放时段、停约日期、每个时段的容量和确认消息模板。关注者发送「预约」后按编号选择服务和时段，再发送姓名与联系电话完成预约。确认消息会提供预约编号，关注者可发送「我的预约」查看状态，或发送「取消 编号」取消预约。预约记录和取消状态会显示在控制台。运行真实 XML 回调演示可使用 `bash tools/demo_appointment_booking.sh`，演示会发布合成服务、走完预约对话、查阅与取消预约，并核对时段重新开放。

关注者可发送「评价」选择 1–5 分并留下可选短评；发送「跳过」可略过短评，发送「0」或「退出」可结束对话。控制台的 Customer feedback 区域提供按日期、评分和跟进状态筛选、评分分布、对应客户记录链接、跟进状态与内部备注、邀请文案设置和 CSV 导出。回复操作会生成可复制的草稿，由商家在现有微信消息能力允许的方式下自行发送；控制台不会承诺自动或无限制的主动消息。

运行真实应用的签名回调及控制台 API smoke：

```bash
G4W_WECHAT_CALLBACK_TOKEN=... G4W_WEB_TOKEN=... \
  python scripts/smoke-customer-feedback.py --base-url http://127.0.0.1:8000
```

此 smoke 会提交一条含短评和一条跳过短评的多轮评价，检查退出、保存、分布、跟进备注和 CSV；它只验证应用回调处理器与控制台 API，不代表消息已经通过微信平台投递。若有可用的 staging 公众号与测试关注者凭据，请另行在真实 staging 对话中依次发送「评价」、`5`、短评并确认收到答复；再发送「评价」和 `0` 检查退出。随后在 staging 控制台用评分筛选核对记录和导出 CSV，以独立验证平台投递、对话转换和导出结果。

访客帮助菜单示例位于 `generic_wechat_agent/service_menu/sample_menu.json`。应用启动并在控制台发布菜单后，可运行签名回调 smoke：

```bash
python -m generic_wechat_agent.service_menu.smoke --base-url http://127.0.0.1:8000
```

Docker Compose 将控制台端口发布到本机并使用持久卷：

```bash
export G4W_WEB_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose up --build -d
docker compose down --remove-orphans
```

用 `G4W_WEB_TOKEN` 登录控制台。仅绑定回环地址的本地 Python 服务可省略该令牌。

### 3. 配置环境变量

复制 `.env.example` 为 `.env`，按需填写模型供应商与运行参数（仓库内不含任何硬编码密钥或个人账号信息）：

```bash
cp .env.example .env
```

常用配置项：
- `G4W_WORKSPACE_ROOT`：工作区根目录（默认自动推导）
- `G4W_CONDUCTOR_MODEL` / `G4W_WORKER_MODEL`：主控与后台 Worker 模型名称
- `EMBEDDING_PROVIDER`：`hash`（默认离线确定性向量）或 `openai` / `ark`
- `G4W_VECTOR_RETRIEVAL`：`1` 启用向量检索，`0` 一键回退

### 4. 运行离线单元测试

```bash
ruff check .
python tools/check_public_tree.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

测试套件全部离线运行（不依赖外部网络或微信真实登录），覆盖存储原子写、事件去重、定时调度、日记分类、知识库质量门禁与分块、确定性向量编码、int8 量化、AES 加解密及远程异常处理，也覆盖时序记忆、DAG 恢复、工具权限、提醒和本地通道。虚拟 30 天基准报告见 [长周期仿真](docs/long-horizon-benchmark.md)。

---

## 📁 目录结构

```text
generic-wechat-agent/
├── G4W/
│   ├── agents/             # Conductor、Worker 调度与回合日志
│   ├── assets/             # 时间线仪表盘静态资源
│   ├── cli/                # CLI 入口与监控工具
│   ├── core/               # 配置加载、原子存储、事件队列、定时调度与日记时间线
│   ├── features/           # 主动监督、位置感知、时间线发布等扩展能力
│   ├── knowledge/          # 知识库质量门禁、分块摄取与检索存储
│   ├── memory/             # 长期记忆维护、SOP 模板与向量索引引擎
│   ├── templates/          # 初始化模板与提示词契约
│   ├── tools/              # 存储观测等辅助工具
│   └── wechat/             # 微信协议适配、AES 加解密与 Outbox 投递
├── tools/                  # 向量环境注入与索引辅助脚本
├── tests/                 # 离线测试
├── .env.example            # 环境变量配置模板
├── pyproject.toml
├── LICENSE                 # MIT License
└── .github/workflows/ci.yml
```

---

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。
