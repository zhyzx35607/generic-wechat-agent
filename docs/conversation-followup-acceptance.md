# 会话计划跟进验收记录

## 提交差异

完整差异以 `7d84c5f023cb3ee21b7351f16b9c33667e163736`（本分支合并基线）为准：

```bash
git diff --binary 7d84c5f023cb3ee21b7351f16b9c33667e163736 HEAD
```

相对该基线，完整差异涉及下列 10 个功能文件；本验收记录另新增为第 11 个文件。可用上述命令查看实现、既有测试及工作流的逐行完整 patch：

- `generic_wechat_agent/service_inbox/store.py` 增加带时区的 UTC 计划时间存取、旧数据默认值、到期/未到期分类；未到期的待处理会话从普通待处理列表暂时隐藏，到期后按原会话回流。
- `G4W/web/app.py` 校验计划时间必须带时区，并让普通及置顶列表支持到期筛选。
- `G4W/assets/console/index.html`、`console.js`、`console.css` 增加状态和时间筛选、计划时间本地输入/显示、保存与清除入口及样式。
- `README.md` 说明使用方式，并明确计划时间不触发自动提醒/发送，也不改变微信客服时限。
- `tests/test_service_inbox_store.py` 扩展收件箱存储覆盖，检查到期、未到期、无计划时间的筛选分组，以及未到期会话从普通待处理入口隐藏。
- `tests/test_conversation_followups.py` 扩展既有 API 测试：覆盖计划时间设置/修改/清除、拒绝无时区输入、待办/完成状态筛选、负责人/备注及原消息保持、待处理隐藏、重建应用后的计划时间与完成态回读。回复测试覆盖未领取时拒绝、领取后回复、保留计划时间与原消息，以及回复后清空未答等待并更新排序。
- `.github/workflows/ci.yml` 在现有 `smoke_reply_quote_context.py` 与 `smoke_conversation_markdown_export.py` 之间新增 `python scripts/smoke_conversation_followup.py`。其他 lint、公开树检查、烟测、全量测试与基准命令均保留，完整执行顺序见下节。
- `scripts/smoke_conversation_followup.py` 将原有进程内 API 烟测扩展为隔离的 HTTP 实跑，细节见下节。

## HTTP 烟测证据

执行 `python scripts/smoke_conversation_followup.py`。脚本通过 `G4W.web.app.create_app` 启动真实 Uvicorn 子进程，使用临时状态目录和随机本机端口，并以 HTTP 请求访问应用的控制台、脚本、收件箱及跟进/领取/回复 API。服务进程停止后使用同一状态目录重启，验证持久化回读。

脱敏后的实跑输出：

```text
本地时间：HTTP 控制台脚本验证 UTC 03:04 → Asia/Shanghai 11:04，保存后回到原 UTC 时间。
设置/修改/取消：HTTP 200；部分更新保留计划时间和备注；无时区输入 HTTP 422。
未到期入口：scheduled 可见、due/pending 隐藏；取消后原会话返回 pending。
到期回流：等待真实时钟越过截止时间，同一会话 scheduled → due/pending，未改状态文件。
重启回读：停止并重启 HTTP 进程，同一状态目录恢复原会话及计划时间。
回复后同步：领取及回复 HTTP 200；保留计划时间和原消息，详情/列表均为 active，未答计时清空。
会话跟进 HTTP 实跑通过：设置/修改/取消、本地时间、未到期入口、到期回流、重启回读与回复后同步均正常；仅使用合成数据，外发已隔离。
```

到期场景由 HTTP API 安排在约 5 秒后，烟测轮询真实系统时钟（最长等待 20 秒）；没有改写时钟或状态文件来伪造到期。所有会话 ID、消息、客服回复和 token 均为临时合成值，服务只绑定 `127.0.0.1`；`reply_status` 与 `send_text` 在子进程内替身化，因此不会连接或发送至微信。

本地时间部分从应用实际返回的控制台 JavaScript 中提取日期 helper，在 `TZ=Asia/Shanghai` 的 Node.js 进程中执行并断言 UTC → 本地时间 → UTC round-trip。它验证已服务的 helper 函数，不等同于完整浏览器 DOM/交互验收；回复步骤验证应用 API 状态同步，不代表微信端送达。

## 自动化门禁

`.github/workflows/ci.yml` 的全部命令按原顺序在 Python 3.12 环境执行：

```bash
python -m pip install --upgrade pip
pip install -e '.[dev]'
ruff check .
python tools/check_public_tree.py
python scripts/smoke_reply_quote_context.py
python scripts/smoke_conversation_followup.py
python scripts/smoke_conversation_markdown_export.py
python scripts/smoke_handoff_export.py
python scripts/smoke_unanswered_triage.py
pytest -v
python -m benchmarks.long_horizon_eval --check
```

完整工作流结果将在命令全部结束后回填；运行期间的第三方弃用提示不影响测试通过结果。

## 脱敏检查

提交前对公开树及本次改动执行密钥/隐私扫描；只记录扫描结果，不输出潜在匹配值。烟测不保存真实客服数据，临时状态和服务器日志均在临时目录清理，不纳入提交。
