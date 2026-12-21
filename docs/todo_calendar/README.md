# 群待办日历导出

此前入口仅有 Markdown；本功能把同一正式群摘要链路中的已筛选待办另存为本地 `.ics` 文件，不替换既有清单、负责人筛选或来源回查。

## 本地复制即跑

先在仓库根目录按根 README 安装基础依赖并激活虚拟环境，再运行：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
python scripts/demo_group_todos.py --workspace "$TMPDIR/wechat-todos-calendar-workspace" --export-calendar "$TMPDIR/wechat-todos-calendar/待办.ics"
```

默认导出合成负责人甲在 2026-12-18 的两项待办，分别成为 2026-12-19、2026-12-21 的全天事件。整个演示仅在本机回放合成消息，不读真实聊天、不登录或连接真实微信，也不需要模型。

也可直接指定仓库现有的单群合成消息夹具，自行指定原消息日期范围和负责人：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
export G4W_GROUP_DIGEST_TIMEZONE=Asia/Shanghai
python scripts/demo_wechat_actions.py --input examples/group_todo_demo/messages.json --owner '姓名:合成负责人甲' --start-date 2026-12-18 --end-date 2026-12-18 --export-calendar "$TMPDIR/wechat-todos-calendar/样例待办.ics"
```

该夹具中的负责人甲在所选原消息日期有两项带相对期限的待办，分别生成 2026-12-19、2026-12-21 的全天事件；夹具也包含另一负责人和范围外消息，便于确认筛选。演示会显示正式命令、导出路径和事件数，正式回复包含导出及跳过数量。该单群夹具不含明确时刻或无期限事项；如需验证这些边界，以及另一群消息隔离，请按 [`examples/todo_calendar/README.md`](../../examples/todo_calendar/README.md) 运行独立验收。`--export-calendar` 省略时不导出日历；仍可独立使用既有 `--export-markdown`。

## 筛选与期限

```text
/群摘要 2026-12-18 [2026-12-19] [负责人 自己|ID:<成员标识>|姓名:<姓名>] 导出日历
/群摘要 2026-12-18 负责人 姓名:合成负责人甲 导出日历
```

第一行是语法，方括号和尖括号不是要输入的字符；第二行可直接作为命令。日期范围筛选的是**原消息日期，不是待办期限**，仍按当前账号、群聊及既有负责人规则隔离；「自己」指发送命令的人。不加「导出日历」时保持原摘要行为；日历导出与「回查」不能放在同一条命令中。

- 只有日期（如 `2026-12-19`）时生成全天事件；「明天」等可确定相对日期以原消息时间和 `G4W_GROUP_DIGEST_TIMEZONE` 为准，不以导出当天为准，也不把「下午」猜成某个小时。
- 明确时刻建议写为 `2026-12-19T15:00:00+08:00`，按原时刻导出，不擅自补持续时长；手机会按自身日历时区显示，请核对。
- 没有明确期限、日期/时区无法可靠确定或格式不支持时跳过，并报告导出与跳过数量；跳过不代表原待办已完成或删除。没有可导出事件时，正式命令不生成 `.ics` 文件，首次演示入口也不会创建或覆盖目标路径；这不是导入失败，原待办仍保留在摘要中。
- 事件标题为待办内容，说明保留负责人、原消息时间/发送者、消息 ID 和原文证据，便于回到原清单按相同日期和负责人「回查」。消息 ID 不是可公开访问的聊天链接。

## 传到手机并导入

先把 `.ics` 当含聊天原文的私有文件保管。可用自己信任的线缆传输、隔空投送或其他文件传输方式；保留 `.ics` 后缀，不要只复制终端中的文件路径。若选择邮件、微信或云盘传文件，文件会离开原本机边界，请先确认收件人、共享范围及隐私要求。

| 常见客户端 | 可核对的导入路径与限制 |
| --- | --- |
| iPhone 自带日历 / Mac 日历 | 不承诺所有 iOS 版本都能从微信预览或「文件」直接导入。可靠的电脑路径是 Mac「日历」→「文件」→「导入」→选择 `.ics`→选择目标日历。「我的 Mac」可留在本机；若自行选了 iCloud 等账户日历，才会按该账户设置同步到手机。iPhone 的「添加订阅日历」需要 URL，不是本机文件导入入口，本工具不提供这种链接。[1][2] |
| Google 日历（Android / iPhone） | 官方将文件导入放在电脑网页端：设置→导入和导出→从计算机中选择文件→选 `.ics`、目标日历→导入。手机 App 不应被当作本机 `.ics` 导入入口；要在手机显示，需自行登录对应账户并启用该日历。[3] |
| Outlook（Android / iPhone） | 可用电脑 Outlook.com / 网页版日历→添加日历→从文件上传（Upload from file）→选 `.ics` 和目标日历→导入。本说明不承诺手机 App 可直接导入附件；手机显示由用户自己的账户和同步设置决定。[4] |
| 其他 Android 系统日历 | 仅在该客户端明确提供 `.ics`「导入」或「打开方式→日历」入口时使用；没有入口时改用电脑或已确认支持文件导入的客户端，不把改后缀、上传公共网站当作解决办法。 |

Google/Outlook 网页导入和选用云账户属于**用户主动选择的外部服务操作**，不是本地演示的必需步骤。本工具只写本地文件，不登录外部日历、不自动导入或同步、不提供公开链接，也不自动把 `.ics` 发到真实微信。若要求数据不出设备，请选本机日历；本机文件导入不是在线订阅。

## 重复导入与验收

先新建一个私有测试日历，导入后核对事件数、期限、全天/具体时刻及负责人和来源说明。文件是一次性快照，不会随原待办变动自动更新；同一来源、内容、负责人和期限重复导出会使用稳定的 `UID`，但不同客户端对再次导入的合并/覆盖行为不作保证。避免反复导入主日历；需要重试时先删除测试日历或旧事件，再导入新文件。修改内容或期限后也不要依赖 `UID` 自动清理旧事件。

独立解析验收需要开发依赖中的 `icalendar`，无需外部日历账号：

```bash
python -m pip install -e '.[dev]'
python scripts/smoke_wechat_todo_calendar.py
```

该验收针对本地正式链路和 `.ics` 文件，不等于已经在每个手机型号/客户端上实测。若要保留脱敏后的实际回放记录和解析样例，可按 `examples/todo_calendar/README.md` 指定 `--output-dir examples/todo_calendar`，生成的 `result.json` 包含正式命令、脱敏回复与解析结果。

## 官方操作依据

以下官方帮助于 2026-12-21 核对；菜单文字可能随客户端版本不同而变化。

1. Apple《在 Mac 上导入或导出日历》：`https://support.apple.com/zh-cn/guide/calendar/icl1023/mac`
2. Apple《在 iPhone 上设置多个日历》：`https://support.apple.com/zh-cn/guide/iphone/iph3d1110d4/ios`
3. Google《将活动导入到 Google 日历》（电脑及 Android 说明）：`https://support.google.com/calendar/answer/37118?hl=zh-Hans`
4. Microsoft《Import or subscribe to a calendar in Outlook.com or Outlook on the web》：`https://support.microsoft.com/en-us/outlook/import-or-subscribe-to-a-calendar-in-outlook-com-or-outlook-on-the-web`
