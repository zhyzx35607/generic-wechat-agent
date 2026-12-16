# 常用回复预览本地验收记录

## 验收目标

本记录用于检查咨询收件箱中的常用回复工作流，重点覆盖待回复会话选择常用短语、填写变量并预览、将内容放入草稿、核对发送目标和正文，以及通过现有发送路由完成一次本地发送。

验收使用真实运行的 G4W 应用回调、控制台 UI 和发送路由。微信客服平台 API 由 `G4W_WECHAT_CUSTOMER_SERVICE_API_ROOT` 指向的本地外部 API 适配器模拟。该适配器只模拟外部平台接口，不替代应用内部回调、界面或发送处理流程。

## 脱敏数据策略

- 使用脚本创建的隔离状态目录和合成会话、合成用户标识及示例回复内容。
- 不使用真实客户消息、真实微信用户标识、公众号凭据或生产 API 地址。
- 报告只登记覆盖项、通过或失败状态及产物相对路径。截图只保留合成数据界面。
- 不在报告或截图中保存令牌、密钥、真实用户标识或真实消息正文。

## 运行命令

在仓库根目录执行：

```bash
python scripts/smoke_quick_reply_preview.py --output-dir "${TMPDIR:-/tmp}/g4w-quick-reply-preview-acceptance"
```

`G4W_WECHAT_CUSTOMER_SERVICE_API_ROOT` 应指向本次烟测启动或使用的本地外部 API 适配器。适配器地址由测试运行环境提供，验收报告仅登记其为本地适配器，不记录可能包含敏感信息的配置值。

## 报告与截图位置

输出根目录为命令中 `--output-dir` 指定的位置，默认示例为 `${TMPDIR:-/tmp}/g4w-quick-reply-preview-acceptance`。烟测运行后，在此处登记脚本生成的报告和截图路径；具体文件名及清单以脚本最终实现和运行结果为准。

## 本次运行记录

状态为待运行。尚未执行上述命令，因此没有通过或失败结果，也没有生成可登记的报告和截图。

- 运行命令为 `python scripts/smoke_quick_reply_preview.py --output-dir "${TMPDIR:-/tmp}/g4w-quick-reply-preview-acceptance"`。
- 验收结果待实际运行后填写。
- 报告路径待实际运行后登记。
- 截图路径待实际运行后登记。
