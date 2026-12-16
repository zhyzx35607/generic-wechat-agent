import json


def render_report(job: dict, result: dict, progress: dict, model_events: list[dict]) -> str:
    data = result.get("data")
    details = ""
    if data not in (None, "", {}, []):
        details = "\n\n## 结构化结果\n\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2, default=str)[:20000] + "\n```"
    switches = "\n".join(
        f"- {item.get('from', '')} → {item.get('to', '')}：{item.get('reason', '')}"
        for item in model_events
    ) or "- 无"
    return (
        f"# Worker任务报告：{job.get('topic') or job.get('capabilityId', 'worker')}\n\n"
        f"- Worker：`{job.get('id', '')}`\n"
        f"- Run：{job.get('runIndex', 0)}\n"
        f"- 能力：`{job.get('capabilityId', '')}`\n"
        f"- 生命周期：{job.get('lifecycle', '')}\n"
        f"- 状态：{result.get('status', '')}\n"
        f"- 最终模型：{result.get('model', '')}\n"
        f"- GA Turn：{progress.get('turn', 0)}\n\n"
        "## 任务\n\n"
        f"{str(job.get('task', '')).strip()}\n\n"
        "## 总结\n\n"
        f"{str(result.get('summary', '')).strip() or 'Worker未提供总结。'}"
        f"{details}\n\n"
        "## 模型切换\n\n"
        f"{switches}\n"
    )
