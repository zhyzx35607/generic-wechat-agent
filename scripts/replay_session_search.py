"""回放当前会话查找命令并验证真实服务的消息收发链路。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

import smoke_wechat_conversation_search as replay_support


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-session-search-replay-") as temporary_directory:
        result = replay_support.replay(Path(temporary_directory))
    result["replay"] = "session_search"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
