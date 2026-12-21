# Round 2 验收证据

本目录补交 `9582aa1` 的审计证据；实现仍以该提交为准，本轮没有改写功能实现。测试、冒烟与 CI 命令的完整实际输出保存在 `evidence/`。

## 既有能力审计

父提交 `19a96f2` 已支持 `/群摘要` 按原消息日期和负责人筛选，见父版本 `README.md` 的“群聊摘要”用法，以及 `G4W/wechat/group_digest.py` 的现有筛选链路；也已有普通摘要及其他会话记录 Markdown 导出。但对父提交全树执行 `git grep -- '--export-markdown'` 无命中，群聊待办没有独立可勾选 Markdown 导出入口。因此本次不是重复实现已有的普通摘要或会话文件导出，而是复用已筛选摘要结果，新增 `--export-markdown` 清单导出。

## README 命令与筛选对照

`evidence/readme-example-command.sh` 是 README 中完整 Bash 代码块，按仓库根目录执行成功；状态记录在 `evidence/readme-example-execution-status.txt`，脱敏后的终端输出在 `evidence/readme-example-execution.txt`，实际生成文件在 `evidence/readme-exported-tasks.md`。导出文件 SHA-256：`2793c008046c2d1c26c300ba976b7d74c28a02279714f60ef5538fdc8bdbd9e0`。

样例按负责人“姓名:合成负责人甲”和原消息日期 `2026-12-18` 至 `2026-12-19` 筛选；导出文件与原输入逐项一致：

| 消息 ID | 原消息日期 | 负责人 | 筛选结果 | 导出内容 |
| --- | --- | --- | --- | --- |
| `m-001` | `2026-12-18` | 合成负责人甲 | 命中 | 联调支付接口；相对期限保留为“后天（2026-12-20）” |
| `m-002` | `2026-12-19` | 合成负责人甲 | 命中 | 核对验收清单；期限明确显示“未明确标注” |
| `m-003` | `2026-12-19` | 合成负责人乙 | 排除 | 负责人不匹配 |
| `m-004` | `2026-12-20` | 合成负责人甲 | 排除 | 原消息日期超范围；即使“昨天”换算为范围内日期也不改变原消息日期筛选 |
| `m-005` | `2026-12-18` | 未明确 | 排除 | 不把发言者推断为负责人 |

导出共两条，对应 `m-001`、`m-002`，每项均保留复选框和原文证据。姓名筛选只按原文精确匹配，不代表已确认成员身份；空结果验证见 `evidence/step-18.txt` 中 `emptyOwnerAndDateResultsVerified: true`。字段未说明时保留“未明确标注”，不补造日期或负责人。

## 回归与差异

`evidence/workflow-ci.txt` 和 `evidence/workflow-ci-exit-codes.tsv` 记录了 `.github/workflows/ci.yml` 中全部命令的实际执行结果：28 条退出码均为 0，`pytest -v` 为 `743 passed`，长程评估为 `100 passed`。默认群聊摘要演示与导出前后兼容性由 `evidence/step-18.txt` 的 `defaultSummaryVerified: true` 记录；默认首次试用回归见 `evidence/step-08.txt`，微信 `/对话整理` 回复回归见 `evidence/step-15.txt`。

`evidence/commit-9582aa1.patch` 是 `9582aa1` 相对父提交的完整实际补丁，包含工作流变更与新增测试。`evidence/tests-and-ci.diff` 单独给出测试树和 CI 工作流的完整差异；`evidence/tests-preservation.tsv` 列出父提交和 `9582aa1` 的逐文件 Git blob，79 个既有测试文件逐个保持 blob 完全相同，没有删改旧测试或旧断言，仅新增 `tests/test_wechat_action_markdown_export.py`。工作流旧有检查均保留，只追加默认首次试用和 Markdown 导出两条 smoke 命令。

## 脱敏与秘密检查

运行记录中的临时目录统一替换为 `[临时目录]`；Markdown 样例使用合成群、成员和消息 ID。执行状态和结果在 `evidence/final-checks.txt`，其中包括公开树检查、工作区差异空白检查、路径残留扫描及 Gitleaks。
