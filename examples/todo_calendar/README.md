# 脱敏群待办日历回放

本例复用 `examples/group_todo_demo/messages.json`，再通过 `extra_messages.json` 补入一条无截止日期待办及同一账户的另一群待办。所有成员、群和事项均为合成数据；不登录或连接真实微信。

在仓库根目录安装开发依赖后运行：

```bash
python scripts/smoke_wechat_todo_calendar.py
```

零参数运行只在临时目录内生成并解析日历，不更新本目录。需要保存本次真实回放产物时显式指定：

```bash
python scripts/smoke_wechat_todo_calendar.py --output-dir examples/todo_calendar
```

冒烟只启动一个正式 `G4WService`，复用 `scripts/demo_wechat_actions.py` 的本机 iLink 协议接收端与普通消息演示后端。入群消息、群摘要、负责人筛选与日历生成均走正式入口，不替换待办业务处理。

依次回放的正式命令：

```text
/群摘要 2026-12-18
/群摘要 2026-12-18 导出日历
/群摘要 2026-12-18 负责人 姓名:合成负责人甲 导出日历
```

- 第一条普通摘要不生成 `.ics`。
- 全量日历有三条事件，负责人筛选后的 `sample.ics` 有两条事件；中文标题与来源消息一致。
- 相对期限按原消息在 `Asia/Shanghai` 的日期换算，全天 `DTSTART` 为截止日、排他的 `DTEND` 为次日。筛选后分别为 2026-12-19 至 2026-12-20、2026-12-21 至 2026-12-22。
- 无日期待办仍保留在消息中，回复明确提示一条未导出；另一群、其它负责人和范围外事项不会混入对应日历。
- 使用开发依赖中的真正 `icalendar.Calendar.from_ical` 解析文件，并逐字节核对原群消息存储及输入样例未变。

显式保存时，`sample.ics` 是负责人甲的实际日历文件，`unfiltered.ics` 是全量实际日历，`result.json` 包含命令、实际回复与解析结果。回复中的临时本地路径只用于证明当次正式文件来源，运行结束后临时服务目录会清理。

这些都是本地文件，不提供公开下载链接，也不会自动上传或额外转发到微信。本机 `/sendmessage` 接收成功不代表真实微信平台接受投递或用户端可见。
