# 微信预约通知第三轮验收记录

记录日期：2026-12-09 UTC。

## 实时发送验收

本轮检查未发现可用于真实发送的公众号凭据或有效客服会话：运行环境中的 `G4W_WECHAT_APP_ID`、`G4W_WECHAT_APP_SECRET` 均未设置，仓库没有本地 `.env`，运行状态目录 `/data/runtime/G4W-data` 中没有 `service-inbox.json` 或 `broadcast-scheduler.json`。本地 `127.0.0.1:18765` 的监听服务对预约通知 API 返回 `404`，不能用作当前版本控制台的验收依据。

因此本轮没有创建预约、发送通知或记录真实发送结果，也没有将测试替身的响应描述为实际送达。缺少凭据和由获授权测试用户发起的有效客服会话，无法核验到时发送、逐用户状态或发送计数。

## 本地检查

- `python3 -m pytest -q tests/test_broadcast_scheduler_console.py`：通过，`1 passed`；该测试用测试替身模拟微信发送接口，不是实时发送验收。
- `python3 tools/check_public_tree.py`：通过，`0 findings`。
- `git diff --check`：通过。
- 未在本记录中保存密钥、用户标识或会话内容。

## 后续真实验收条件

在运行环境安全配置 `G4W_WECHAT_APP_ID` 和 `G4W_WECHAT_APP_SECRET`，并由获授权测试用户先在该公众号的客服消息窗口内发起真实会话。随后在当前版本控制台选择该用户，将预约时间设在其客服发送窗口结束之前，等待自动发送，并在预约详情中核对真实收件人、逐用户 `sent` 状态及发送计数。验收记录仅记录汇总结果，不保存凭据或用户标识。
