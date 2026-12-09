# 微信预约通知第二轮验收记录

记录日期为 2026-12-09 UTC。

## 检查结果

本地控制台通过项目入口 `python3 -m G4W web --host 127.0.0.1 --port 18765` 运行，工作目录为本仓库。控制台 API 返回客服会话 0 条、目标用户 0 位、可发送用户 0 位、预约任务 0 条。客服消息能力状态为 `unconfigured`，公众号凭据未配置。运行状态目录 `/data/runtime/G4W-data` 中没有 `service-inbox.json` 或 `broadcast-scheduler.json`。

本轮没有创建预约或发送通知，也没有把模拟接口响应记录为真实送达。由于没有可选目标用户和公众号发送配置，无法验证真实目标用户、到时自动发送及逐用户发送结果。

## 本地检查

- `python3 -m pytest -q tests/test_broadcast_scheduler_console.py` 通过，结果为 `1 passed`。该检查覆盖应用调度循环和结果记录，微信 HTTP 响应由测试替身提供。
- `python3 tools/check_public_tree.py` 通过，结果为 `0 findings`。
- `git diff --check` 通过。

## 完成真实发送验收所需条件

在运行环境安全配置 `G4W_WECHAT_APP_ID` 和 `G4W_WECHAT_APP_SECRET`，并由获授权的微信测试用户在公众号客服消息窗口内先发起一条真实会话。随后从控制台选择该用户，预约未来的发送时间，等待调度循环发送，并在预约详情中核对收件人、逐用户 `sent` 状态及发送计数。本记录不包含凭据或用户标识。
