# FAQ 与未解决问题工单

控制台中的 FAQ 目录用于新建、导入、编辑、发布和归档答案。已发布答案会附上来源链接和匹配置信度。

未找到可靠答案的问题会进入「FAQ 未解决工单」列表。工作人员可分配工单、添加内部备注、生成建议回复并复制后自行发送。直接请求人工客服的消息会进入「咨询收件箱」，由工作人员领取接待并通过微信公众号客服消息接口回复，配置步骤见[微信人工咨询收件箱](service-inbox.md)。

CSV 导入需要 `category,question,keywords,answer,source_url,effective_date` 列。关键词可用逗号、分号或竖线分隔。JSON 可使用 FAQ 对象数组，也可使用包含 `entries` 数组的对象。导入内容会先保存为草稿，需要发布后才会用于回答。

FAQ 与未解决问题工单保存在 G4W 状态目录中的 `faq-handoff.json` 和 `faq-handoff-tickets.json` 文件中。
