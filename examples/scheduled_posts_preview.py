"""在临时目录预览一条公众号消息，并用本地发送函数模拟到期投递。"""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generic_wechat_agent.scheduled_posts import ScheduledPosts


def main() -> None:
    now = [datetime.now().astimezone().timestamp()]
    send_at = now[0] + 5 * 60
    payload = {
        "title": "周末营业时间",
        "content": "本周六、周日营业时间为 10:00—18:00，欢迎到店。",
        "send_at": send_at,
        "recipients": [{"id": "local-preview-user", "name": "本地演示用户"}],
    }
    local_sends: list[dict[str, str]] = []

    def local_sender(user_id: str, content: str) -> dict[str, int]:
        local_sends.append({"user_id": user_id, "content": content})
        print(f"\n[本地模拟发送] 收件人：{user_id}\n{content}")
        return {"errcode": 0}

    with tempfile.TemporaryDirectory(prefix="g4w-scheduled-preview-") as state_dir:
        scheduled_posts = ScheduledPosts(state_dir, local_sender, clock=lambda: now[0])
        preview = scheduled_posts.preview(payload)
        print("公众号消息预览")
        print(f"标题：{preview['title']}")
        print(f"发送时间：{datetime.fromtimestamp(send_at).astimezone().isoformat(timespec='minutes')}")
        print(f"收件人数：{preview['recipient_count']}")
        print(f"内容：\n{preview['content']}")

        job = scheduled_posts.create(payload)
        print(f"\n已创建本地演示任务：{job['id']}（{job['status']}）")
        now[0] = send_at
        processed = scheduled_posts.dispatch_due()
        result = scheduled_posts.get(job["id"])
        print(f"到期处理任务数：{processed}")
        print(f"保存的发送结果：{result['status']}，成功 {result.get('sent_count', 0)} 条")
        print(f"本地发送记录数：{len(local_sends)}")


if __name__ == "__main__":
    main()
