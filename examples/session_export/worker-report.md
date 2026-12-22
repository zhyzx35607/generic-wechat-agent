# Worker 任务报告：合成数据整理

> 脱敏格式演示：本文件仅展示 Markdown 结构，不是任何真实 Worker 的执行结果，也不代表真实微信运行或真实业务结果。

- Worker：`<演示 ID>`
- Run：1
- 能力：`worker.synthetic_demo`
- 生命周期：ephemeral
- 状态：completed
- 最终模型：演示模型
- GA Turn：4

## 任务

根据虚构的三条样例记录，统计各类别数量并给出简短说明。

## 总结

样例记录共三条，类别甲有两条，类别乙有一条。此结论仅对应本文件中的虚构样例。

## 结构化结果

```json
{
  "sampleCount": 3,
  "categoryCounts": {
    "类别甲": 2,
    "类别乙": 1
  },
  "note": "仅用于演示格式"
}
```

## 模型切换

- 无
