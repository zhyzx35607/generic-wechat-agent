# 群聊待办日历导出：第二轮审查证据

本轮回应“缺少可审查证据”的阻塞，只补充审查文档、实际执行记录和合成产物，不修改产品实现、工作流或测试代码。被审查提交为 `4a02eff02fefeacef8e39d2f988bc381c4839c81`，父提交为 `9dddfcaec9c39595d87407eecea9448541da93f2`。

## 完整差异与既有检查保留

- [完整原始补丁](evidence/commit-4a02eff.patch)：20 个文件，新增 1739 行、删除 38 行；包含工作流、实现、依赖、文档、样例和全部新增测试，没有截取或省略。
- [工作流及测试完整差异](evidence/tests-and-ci.diff)：单列 `.github/workflows/`、`tests/` 和 `pyproject.toml`，便于检查是否弱化旧断言或 CI。
- [逐文件变更清单](evidence/commit-files.tsv)、[审计结论](evidence/commit-audit.json)、[既有测试逐文件 blob 对照](evidence/tests-preservation.tsv)：父提交的 **81 个既有测试文件全部逐字节不变**，没有既有测试修改或删除。因此不存在需要另行补交的旧测试修改；实际新增 5 个测试文件，均列在审计结论中。
- 唯一工作流为 `.github/workflows/ci.yml`。原有 **30 条命令原文和顺序全部保留**，只在首次体验冒烟之后增加 `python scripts/smoke_wechat_todo_calendar.py`，现共 31 条。`commands.py` 的本次变更仅为帮助与示例，原有 `/群摘要` 路由未改。

[可复现审计记录](evidence/verification.txt) 保留完整补丁、既有测试、工作流及实际 ICS 独立解析的审计源码、实际输出与退出码，可从仓库根目录直接复制其中的 heredoc 执行。

完整补丁与下列 Git 输出逐字节一致，SHA-256 为 `e720ece12b5906a80177734bdd4f3969cde0c10b42cb9778f32c67580cb51e93`：

```bash
git diff --no-ext-diff --no-renames --full-index 4a02eff^ 4a02eff
git diff --no-ext-diff --no-renames --full-index 4a02eff^ 4a02eff -- .github/workflows tests pyproject.toml
git diff --name-status 4a02eff^ 4a02eff
```

## 审查关注点索引

以下路径均相对仓库根目录；测试执行结果见 [pytest 完整日志](evidence/step-30.txt)，正式入口结果见 [入口执行日志](evidence/real-entry/execution.txt)。

| 关注点 | 实现入口 | 可核验的覆盖及结论 |
| --- | --- | --- |
| 权限与账户、群范围复用 | `G4W/core/service.py:561`、`G4W/wechat/commands.py:737`、`G4W/wechat/group_digest.py:218` | 正式入口要求既有 binding，群 ID 来自当前事件；原路由要求账户及群 ID，只读当前账户、当前群的消息，摘要层再次限定范围。旧 `tests/test_wechat_group_digest.py:373` 验证路由和缺群 ID；`tests/test_wechat_todo_calendar.py:71` 验证跨账户、跨群不混入。并非新增管理员或成员 ACL 鉴权。 |
| 日期与负责人筛选复用 | `G4W/wechat/group_digest.py:688`、`G4W/wechat/group_digest.py:735` | 先按原消息日期与负责人生成同一份 `DigestTodo` 选择，再分别渲染 Markdown 与日历，不另造筛选规则。`tests/test_wechat_todo_calendar.py:122` 覆盖自己、成员 ID、姓名；本机入口实际验证日期、姓名及另群排除。姓名只是原文精确匹配，不等于确认成员身份。 |
| 仅明确触发生成日历文件 | `G4W/wechat/group_digest.py:762`、`G4W/wechat/group_digest.py:784` | 无 `导出日历` / `--export-calendar` 时在日历渲染、建目录前返回；无可导出事件时也不写 ICS。`tests/test_wechat_calendar_entry.py:57`、`:88`、`:100` 和 `tests/test_wechat_todo_calendar.py:150` 分别覆盖默认、无可用日期、空结果、回查与导出冲突。**原有普通摘要的 Markdown 文件仍会生成**，不把“无 ICS”误称为“不产生任何文件”。 |
| 私有目录及本地路径 | `G4W/wechat/group_digest.py:788` | 日历目录 `0700`、文件以 `O_EXCL` 创建为 `0600`，拒绝日历目录符号链接；回复只给本机路径，不创建公开下载或自动转发。`tests/test_wechat_calendar_entry.py:69` 核验权限及回复。提交的样例拷贝权限不冒充服务目录权限。 |
| 全天日期与明确时刻 | `G4W/wechat/todo_calendar.py:169` | 仅日期用 `DTSTART;VALUE=DATE`，`DTEND` 为排他次日，不转成午夜 UTC。`tests/test_todo_calendar_serialization.py:40`、`:60` 验证全天及跨年；`:74`、`:95`、`:112` 验证明示时刻转 UTC、DST 不猜测、相对日期以原消息当地日期为基准。实际 ICS 经独立解析核验，见下表。 |
| 无日期跳过计数 | `G4W/wechat/group_digest.py:784`、`G4W/wechat/todo_calendar.py:154` | 只导出明确可用日期；缺失、不确定或非法期限跳过，不补造日期。`tests/test_todo_calendar_serialization.py:125`、`tests/test_wechat_todo_calendar.py:163` 以及真实入口的全量、负责人两种回复，均核验导出数和跳过数。 |
| 中文、换行与原文定位 | `G4W/wechat/todo_calendar.py:104`、`G4W/wechat/todo_calendar.py:110`、`G4W/wechat/todo_calendar.py:176` | 统一 CRLF/CR 到逻辑换行，转义 TEXT 中换行、逗号、分号、反斜线，按 UTF-8 字节折行，不拆中文或 emoji。`tests/test_todo_calendar_serialization.py:150`、`:163` 覆盖转义及折行；实际 ICS 的 `DESCRIPTION` 经独立解析后与源 fixture 的负责人、源时间、发送者、消息 ID、原文和逻辑换行逐字一致。见 [产物解析审计](evidence/real-entry/artifact-checks.json)。 |

## 正式入口冒烟与实际产物

实际执行命令、脱敏后的完整标准输出及退出码保存在 [real-entry/execution.txt](evidence/real-entry/execution.txt)：

```bash
python scripts/smoke_wechat_todo_calendar.py --output-dir docs/todo_calendar/review-round2/evidence/real-entry
```

该脚本启动真实 `G4WService` 子进程，通过本机 iLink 协议 fixture 投入 9 条合成群消息，再把以下三条命令送入正式消息入口。并非只调用日历序列化函数或返回预制日历；[result.json](evidence/real-entry/result.json) 保存完整正式回复和检查结果。

| 正式命令 | 实际结果 |
| --- | --- |
| `/群摘要 2026-12-18` | 普通群消息和普通摘要均没有生成 ICS；原有 Markdown 摘要仍正常生成。 |
| `/群摘要 2026-12-18 导出日历` | 1 个 ICS、3 个事件；回复“已导出：3 条；跳过：1 条（无明确可用日期）”。实际文件：[unfiltered.ics](evidence/real-entry/unfiltered.ics)。 |
| `/群摘要 2026-12-18 负责人 姓名:合成负责人甲 导出日历` | 1 个 ICS、2 个事件；回复“已导出：2 条；跳过：1 条（无明确可用日期）”。实际文件：[sample.ics](evidence/real-entry/sample.ics)。 |

全量日历中的源消息均发生在 **2026-12-18，Asia/Shanghai**；相对期限锚定这个源日期，而不是运行日期。负责人甲只保留第一、第三条：

| 中文标题 | 原消息 ID / 发送者 / 当地时间 | 全天开始 | 排他结束 |
| --- | --- | --- | --- |
| 整理支付迁移检查表 | `first-run-action-002` / `synthetic-member-b` / `09:00:00` | `2026-12-19` | `2026-12-20` |
| 复核数据回滚步骤 | `first-run-action-003` / `synthetic-member-a` / `10:00:00` | `2026-12-20` | `2026-12-21` |
| 提交灰度验收记录 | `first-run-action-005` / `synthetic-member-c` / `13:00:00` | `2026-12-21` | `2026-12-22` |

“确认演示交接说明”没有日期，两种导出均跳过 1 条；不会把原消息日期充当截止日期。另群和日期范围外的事项不混入，负责人甲的文件不包含负责人乙的“复核数据回滚步骤”。原群消息存储和输入 fixture 均逐字节不变。12 次 `sendmessage` 本机调用均返回 HTTP 200、`ret=0`，命令事件及 outbox 分别完成为 `done`、`sent`。

[独立产物审计](evidence/real-entry/artifact-checks.json) 使用 `icalendar` 解析这两个实际文件，共 5 个事件，逐项核对 `VALUE=DATE`、日期、排他结束及完整 `DESCRIPTION`；同时检查文件仅使用 CRLF、每条物理行不超过 75 字节且可独立解码为 UTF-8。源消息来自 `examples/group_todo_demo/messages.json` 及 `examples/todo_calendar/extra_messages.json`，均为合成资料。

**验证边界：**这是真实业务入口加本机协议回放。普通模型回复使用确定性演示后端，待办筛选、日历生成、事件及回复队列走正式代码。没有连接真实微信，不能据此声称微信平台接受、用户送达或手机日历导入成功。文件须由用户自行安全转移并导入手机日历。

## 工作流本机重放

[workflow-ci.txt](evidence/workflow-ci.txt) 保存全部实际输出；[workflow-ci-exit-codes.tsv](evidence/workflow-ci-exit-codes.tsv) 逐条列出原命令和退出码；[execution.json](evidence/execution.json) 记录环境、耗时及时间；`step-01.txt` 至 `step-31.txt` 分别可独立审查。命令从唯一 `.github/workflows/ci.yml` 的全部 `run` 项读取，原文、原序执行，没有缩减测试、附加跳过参数或改写超时。

最终完整重放 **31/31 条命令全部退出码为 0**；`pytest -v` 为 **807 passed、1 warning**，长程评估 **100/100 场景通过**。逐项结果、实际耗时及输出均已保存。本机重放不冒充 GitHub Actions 远程运行。

### 包源故障与重试留痕

首次完整重放的 31 条中有 30 条通过，首次体验步骤在独立干净 venv 安装时，默认 PyPI 拒绝连接；[原执行记录](evidence/retries/attempt-1-execution.json)、[原退出码](evidence/retries/attempt-1-exit-codes.tsv)、[失败步骤日志](evidence/retries/attempt-1-step-09.txt) 均保留。之后显式改用远程公开镜像重试该步骤，逐包下载超过原有 240 秒超时，见 [第二次失败日志](evidence/retries/mirror-timeout-step-09.txt)。两次失败均不冒充成功，也没有通过增加超时掩盖。

随后预下载 pip、构建依赖和全部项目/dev 依赖的 42 个 wheel，建立完整本地 PEP 503 包索引，通过 `PIP_INDEX_URL=file://<仓库根目录>/.tmp/todo-calendar-round2/simple/` 提供给全新 `.venv-ci`，重新执行全部 31 条原命令。独立首次体验仍自行创建全新 venv，保留非 editable 安装和构建隔离。[package-source.json](evidence/package-source.json) 记录此环境调整、每个 wheel 的版本和 SHA-256；[resolved-packages.txt](evidence/resolved-packages.txt) 记录实际解析版本。不提交 wheel、虚拟环境或缓存。

## 脱敏与秘密检查

仅提交合成群、成员、消息及日历。执行日志中的仓库、临时目录、包索引位置及可能的 URL 凭据已脱敏，业务回复保留本机私有目录占位符；完整 Git 补丁本身不做内容改写，以维持逐字节核验。原始补丁中父提交已有的公开临时目录演示命令保留原文，路径扫描仅对此文件中的该条公开示例作精确例外，不整体跳过任何文件或凭据规则。公开文件检查、Gitleaks、绝对路径及凭据残留扫描、补丁字节校验和空白检查的最终记录见 [final-checks.txt](evidence/final-checks.txt)。这些检查不覆盖被忽略的本机缓存，也不替代运行时权限验证。

Gitleaks 对公开树的原始扫描退出码为 **1，命中 4 处**，不将其改写为“原始扫描零命中”。[逐项核验记录](evidence/secret-scan-review.json) 保留规则、文件、行号、源文件 SHA-256 和来源结论：3 处为既有合成离线回复的同一个客户端消息 ID，按正式发送代码的 UUIDv5 公式重算，并与协议、投递审计和 outbox 逐字相等；另 1 处为合成会话备注的固定搜索关键词。4 个源文件与 `4a02eff^` 均逐字节相同，核验结果为 **4 处误报、0 处待处理**；未加忽略名单、baseline 或修改扫描规则。本轮新增审查目录另行独立扫描，原始退出码为 **0、零命中**。本次扫描范围为公开文件树，不是 Git 全历史。

本目录的 `.gitattributes` 仅限定证据文件，保留补丁必需的上下文空格、命令原始输出的行尾空白及 ICS 的 CRLF 字节，不对这些生成内容作格式化；不改变产品、工作流或测试的空白检查规则。
